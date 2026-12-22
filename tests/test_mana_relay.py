"""The optional Mana iMessage relay (integrations/mana/relay.py) against a mock Linq endpoint. No Mana, no network.
Run: python tests/test_mana_relay.py
Checks: caa's own Notifier with a plain Apprise jsons-style URL (json:// here, no TLS) reaches the relay; the relay checks
the shared secret on every request, sends one plain-text message (title, then body, Markdown removed) with an
idempotency key, drops a duplicate delivery, refuses a wrong secret, and never logs the secret or the text."""
import http.server, json, os, socket, subprocess, sys, tempfile, threading, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'integrations', 'mana'))
import relay
from class_attendance_agent.notify import Notifier

ok = True
def check(name, cond, got=None):
    global ok
    ok &= bool(cond); print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  got: %r' % (got,)))


def free():
    s = socket.socket(); s.bind(('127.0.0.1', 0)); p = s.getsockname()[1]; s.close(); return p


got = []
class Linq(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        got.append({'path': self.path, 'auth': self.headers.get('Authorization'), 'body': json.loads(self.rfile.read(n))})
        b = b'{"id": "m1"}'
        self.send_response(202); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)


def main():
    # plain-text composition
    check('markdown removed, title first', relay.compose('Class report', '## What was taught\n- **Ohm\'s law**\n- `V = IR`') ==
          "Class report\nWhat was taught\n- Ohm's law\n- V = IR", relay.compose('Class report', '## What was taught\n- **Ohm\'s law**\n- `V = IR`'))
    check('long text cut', len(relay.compose('t', 'x' * 5000)) <= relay.MAX_CHARS)
    lq = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Linq)
    threading.Thread(target=lq.serve_forever, daemon=True).start()
    d = tempfile.mkdtemp(prefix='caa-relay-')
    secret = 'S3cr3t-' + 'x' * 30
    sf = os.path.join(d, 'secret'); open(sf, 'w').write(secret)
    port = free()
    logf = open(os.path.join(d, 'relay.log'), 'w')
    p = subprocess.Popen([sys.executable, os.path.join(ROOT, 'integrations', 'mana', 'relay.py'), '--port', str(port), '--secret-file', sf,
                          '--linq-url', 'http://127.0.0.1:%d/api/partner/v3' % lq.server_address[1], '--linq-headers', '{"Authorization": "Bearer mock"}'],
                         stdout=logf, stderr=subprocess.STDOUT)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen('http://127.0.0.1:%d/healthz' % port, timeout=1).read(); break
            except Exception:
                time.sleep(0.1)
        check('healthz answers without the secret', urllib.request.urlopen('http://127.0.0.1:%d/healthz' % port).read() == b'ok')
        # 1. caa's own notifier with the URL a Mana user puts in config (json:// instead of jsons:// for the local test)
        url = 'json://127.0.0.1:%d/?+X-Caa-Token=%s' % (port, secret)
        n = Notifier({'urls': [url]}, lambda m: None, lambda m: print('   notifier error:', m))
        check('notifier loads the URL', n.ok)
        sent = n.send('Class needs you', 'The teacher asked **you** a question: "what is Ohm\'s law?"')
        check('delivered through the relay', sent)
        time.sleep(0.3)
        check('one message reached the phone route', len(got) == 1, got)
        if got:
            m = got[0]
            check('sent to chats/me/messages with the route\'s headers', m['path'] == '/api/partner/v3/chats/me/messages' and m['auth'] == 'Bearer mock', m)
            parts = m['body']['message']['parts']
            check('one plain-text part: title, then body, no Markdown', parts == [{'type': 'text', 'value': 'Class needs you\nThe teacher asked you a question: "what is Ohm\'s law?"'}], parts)
            check('with an idempotency key', m['body']['message']['idempotency_key'].startswith('caa-'), m['body'])
        # 2. wrong secret: refused, nothing sent
        bad = Notifier({'urls': ['json://127.0.0.1:%d/?+X-Caa-Token=not-the-secret-123' % port]}, lambda m: None, lambda m: None)
        check('wrong secret refused', bad.send('x', 'y') is False and len(got) == 1, len(got))
        # 3. the same delivery twice (a retry) is sent once
        def post(hdrs):
            r = urllib.request.Request('http://127.0.0.1:%d/' % port, data=json.dumps({'title': 'Class agent', 'message': 'did send_chat'}).encode(),
                                       headers=dict({'Content-Type': 'application/json', 'X-Caa-Token': secret}, **hdrs), method='POST')
            return json.loads(urllib.request.urlopen(r).read())
        a = post({'X-Mana-Webhook-Id': 'dlv-1'}); b = post({'X-Mana-Webhook-Id': 'dlv-1'})
        check('a redelivery is not sent twice', a == {'ok': True} and b.get('duplicate') and len(got) == 2, (a, b, len(got)))
        # 4. a new secret (install.py --rotate) works at once, the old one stops, without a restart
        new = 'N3w-' + 'y' * 30; open(sf, 'w').write(new)
        old_n = Notifier({'urls': [url]}, lambda m: None, lambda m: None)
        new_n = Notifier({'urls': ['json://127.0.0.1:%d/?+X-Caa-Token=%s' % (port, new)]}, lambda m: None, lambda m: None)
        check('after rotation the old secret is refused', old_n.send('a', 'old') is False and len(got) == 2, len(got))
        check('after rotation the new secret works', new_n.send('a', 'new') is True and len(got) == 3, len(got))
        # 4b. action notification with one-line Why (teacher quote + decider reasoning) arrives intact
        why_body = 'I did: send_chat "۱".\nWhy: teacher said "بچه\u200cهایی که حاضر هستن عدد یک بذارن" | New 10:16 attendance request.'
        check('action notice with Why delivered through relay', new_n.send('Class agent', why_body) is True and len(got) == 4, len(got))
        if len(got) >= 4:
            txt4 = got[-1]['body']['message']['parts'][0]['value']
            check('relay preserves one-line Why and Persian quote', 'Why: teacher said "بچه\u200cهایی که حاضر هستن عدد یک بذارن"' in txt4 and 'New 10:16 attendance request.' in txt4, txt4)
        # 5. the log has no secret and no message text
        logf.flush(); time.sleep(0.2)
        log = open(os.path.join(d, 'relay.log')).read()
        check('log has no secret and no text', secret not in log and new not in log and 'not-the-secret-123' not in log and 'Ohm' not in log and 'sent one message' in log, log)
    finally:
        p.terminate(); p.wait(5); lq.shutdown()
    print('ALL PASS' if ok else 'SOME FAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
