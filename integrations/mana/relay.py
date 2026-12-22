"""caa -> Mana iMessage relay. Runs inside a Mana user's own sandbox (installed by install.py, supervised by Mana).

caa on any machine sends its notifications here with a plain Apprise JSON URL (jsons://...); this service checks a
shared secret on every request and sends one short plain-text iMessage to the Mana user's own connected phone through
Mana's Linq route (mana_router.provider('linq'), POST chats/me/messages). Nothing in caa depends on it.

  POST /         body: Apprise JSON ({"version", "title", "message", "type"}) or {"title", "body"}
                 header X-Caa-Token: <secret>   (or Authorization: Bearer <secret>)
                 -> 200 {"ok": true} once the message was accepted; 401 wrong secret; 400 bad body; 429 too many
  GET /healthz   -> 200 "ok" (no secret needed, says nothing else)

The secret is read from the config's secret_file (outside any git checkout, mode 600) and never logged; message
texts are never logged either (only their length). Run: python relay.py --config /workspace/.caa-mana-relay/config.json
For tests, --linq-url (and --linq-headers) replace the Mana route with a mock endpoint."""
import argparse, hashlib, hmac, http.server, json, os, re, sys, threading, time, urllib.request

MAX_CHARS = 1500           # one short message; a long report is cut with a note
PER_HOUR = 60              # more than this in an hour is refused (429): a stuck loop must not flood the phone


def plain(text):
    """Markdown -> plain text for an iMessage: no #, **, `, list markers or link syntax."""
    t = text or ''
    t = re.sub(r'```.*?```', lambda m: m.group(0).strip('`'), t, flags=re.S)
    t = re.sub(r'^\s{0,3}#{1,6}\s*', '', t, flags=re.M)
    t = re.sub(r'\[([^\]]+)\]\((https?://[^)]+)\)', r'\1 (\2)', t)
    t = re.sub(r'(\*\*|__)(.+?)\1', r'\2', t)
    t = re.sub(r'(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])', r'\1', t)
    t = t.replace('`', '')
    t = re.sub(r'^\s*[-*+]\s+', '- ', t, flags=re.M)
    t = re.sub(r'\n{3,}', '\n\n', t)
    return t.strip()


def compose(title, body):
    """One message: the title on the first line, then the body, plain text, at most MAX_CHARS."""
    title, body = plain(title), plain(body)
    msg = title + ('\n' + body if body else '') if title else body
    note = '\n... (cut, see caa report)'
    if len(msg) > MAX_CHARS:
        msg = msg[:MAX_CHARS - len(note)].rstrip() + note
    return msg


class Sender:
    """Sends one text to the Mana user's phone chat. Default: Mana's Linq route; tests pass a mock URL."""
    def __init__(self, linq_url=None, linq_headers=None):
        self.url, self.headers = linq_url, linq_headers or {}

    def send(self, text, key):
        body = {'message': {'parts': [{'type': 'text', 'value': text}], 'idempotency_key': key}}
        if self.url:
            url, headers = self.url.rstrip('/') + '/chats/me/messages', dict(self.headers)
        else:
            import mana_router   # only inside a Mana sandbox
            lq = mana_router.provider('linq')
            url, headers = lq.url + '/chats/me/messages', dict(lq.headers)   # read fresh each time: they re-mint
        headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method='POST')
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status


def make_handler(secret, sender, log):
    """secret: the shared secret, or a callable returning it (read on every request, so --rotate takes effect at once)."""
    current = secret if callable(secret) else (lambda: secret)
    sent_at, seen, lock = [], {}, threading.Lock()

    class H(http.server.BaseHTTPRequestHandler):
        server_version = 'caa-mana-relay'

        def log_message(self, *a):   # the default would log paths and client addresses; keep the log to our lines
            pass

        def reply(self, code, data):
            b = json.dumps(data).encode()
            self.send_response(code); self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            if self.path.rstrip('/').endswith('/healthz') or self.path.rstrip('/') == '':
                b = b'ok'
                self.send_response(200); self.send_header('Content-Type', 'text/plain'); self.send_header('Content-Length', '2')
                self.end_headers(); self.wfile.write(b)
            else:
                self.reply(404, {'ok': False, 'error': 'not found'})

        def do_POST(self):
            given = self.headers.get('X-Caa-Token') or ''
            auth = self.headers.get('Authorization') or ''
            if not given and auth.lower().startswith('bearer '):
                given = auth[7:].strip()
            try:
                want = current()
            except Exception:
                log('cannot read the secret file')
                return self.reply(500, {'ok': False, 'error': 'relay misconfigured'})
            if not (want and given and hmac.compare_digest(given.encode(), want.encode())):
                log('refused a request: missing or wrong secret')
                return self.reply(401, {'ok': False, 'error': 'missing or wrong secret'})
            try:
                n = int(self.headers.get('Content-Length') or 0)
                d = json.loads(self.rfile.read(min(n, 200000)) or b'{}')
                title = str(d.get('title') or '')
                body = str(d.get('message') if d.get('message') is not None else d.get('body') or '')
            except Exception:
                return self.reply(400, {'ok': False, 'error': 'body must be JSON with title and message'})
            text = compose(title, body)
            if not text:
                return self.reply(400, {'ok': False, 'error': 'empty notification'})
            now = time.time()
            # one delivery per notification: Mana's webhook id when present, else the text within the same minute
            key = self.headers.get('X-Mana-Webhook-Id') or hashlib.sha256(('%s|%d' % (text, now // 60)).encode()).hexdigest()[:32]
            key = 'caa-' + re.sub(r'[^A-Za-z0-9_-]', '', key)[:120]
            with lock:
                while sent_at and now - sent_at[0] > 3600:
                    sent_at.pop(0)
                if key in seen:
                    return self.reply(200, {'ok': True, 'duplicate': True})
                if len(sent_at) >= PER_HOUR:
                    log('refused: more than %d messages in the last hour' % PER_HOUR)
                    return self.reply(429, {'ok': False, 'error': 'too many notifications this hour'})
                seen[key] = now; sent_at.append(now)
                for k in [k for k, t in seen.items() if now - t > 86400]:
                    seen.pop(k, None)
            try:
                st = sender.send(text, key)
            except Exception as e:
                with lock:
                    seen.pop(key, None)
                log('send failed: %s' % type(e).__name__)
                return self.reply(502, {'ok': False, 'error': 'could not send the message (%s)' % type(e).__name__})
            log('sent one message (%d characters, HTTP %s)' % (len(text), st))
            return self.reply(200, {'ok': True})
    return H


def main(argv=None):
    ap = argparse.ArgumentParser(description='caa -> Mana iMessage relay')
    ap.add_argument('--config', help='JSON with port and secret_file (written by install.py)')
    ap.add_argument('--port', type=int); ap.add_argument('--secret-file')
    ap.add_argument('--linq-url', help='tests: a mock endpoint instead of Mana\'s Linq route')
    ap.add_argument('--linq-headers', help='tests: JSON headers for --linq-url')
    a = ap.parse_args(argv)
    cfg = json.load(open(a.config)) if a.config else {}
    port = a.port or cfg.get('port')
    secret_file = a.secret_file or cfg.get('secret_file')
    if not port or not secret_file:
        sys.exit('relay: needs --port and --secret-file (or --config)')
    read_secret = lambda: open(secret_file, encoding='utf-8').read().strip()
    if len(read_secret()) < 24:
        sys.exit('relay: the secret in %s is too short' % secret_file)
    log = lambda m: print(time.strftime('%Y-%m-%d %H:%M:%S ') + m, flush=True)
    sender = Sender(a.linq_url, json.loads(a.linq_headers) if a.linq_headers else None)
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', int(port)), make_handler(read_secret, sender, log))
    log('listening on 127.0.0.1:%s' % port)
    srv.serve_forever()


if __name__ == '__main__':
    main()
