"""The model layer against a local fake endpoint: retry, fallback, deadlines, unreadable answers, a benched model, a
refused key. No network. Run: python tests/test_models.py"""
import http.server, json, os, sys, threading, time
from helpers import Checks
from class_attendance_agent.llm import LLM, Failed, parse_act, parse_gate, Malformed

check = Checks()
PLAN, SEEN = {}, []          # model -> list of replies, the last one repeats


class Endpoint(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers['Content-Length']))
        if self.headers['Content-Type'].startswith('multipart'):
            model = raw.split(b'name="model"\r\n\r\n')[1].split(b'\r\n')[0].decode()
        else:
            model = json.loads(raw)['model']
        SEEN.append((self.path, model))
        replies = PLAN.get(model) or [(200, {'choices': [{'message': {'content': '{"check":false}'}}]})]
        code, body = replies.pop(0) if len(replies) > 1 else replies[0]
        if code == 'hang':
            time.sleep(body)
            code, body = 200, {'choices': [{'message': {'content': 'late'}}]}
        data = json.dumps(body).encode() if not isinstance(body, bytes) else body
        try:
            self.send_response(code); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Endpoint)
srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = 'http://127.0.0.1:%d/v1' % srv.server_address[1]


def say(text, cost=0.001):
    return (200, {'choices': [{'message': {'content': text}}], 'usage': {'cost': cost}})


def llm(**models):
    PLAN.clear(); SEEN.clear()
    log, notes = [], []
    m = {r: {'model': r, 'timeout': 1} for r in ('asr', 'asr_fallback', 'gate', 'gate_fallback', 'actor', 'actor_fallback')}
    m.update(models)
    L = LLM({'base_url': BASE, 'models': m}, log.append, note=notes.append)
    L.logged, L.notes = log, notes
    return L


def asked():
    return [m for _, m in SEEN]


ACT = '{"tx":"x","acts":[{"do":"send_chat","text":"1"}],"why":"y"}'

check('gate answers', parse_gate('{"check":true}') and not parse_gate('{ "check": false }') and parse_gate('true'))
for bad in ('', 'maybe', '{"check": perhaps}'):
    try:
        parse_gate(bad); check('gate rejects %r' % bad, False)
    except Malformed:
        check('gate rejects %r' % bad, True)
check('a decision inside prose or a code fence is read', parse_act('Sure:\n```json\n%s\n```' % ACT)['acts'][0]['text'] == '1')
check('the first object with acts wins over a stray brace', parse_act('{oops} {"a":1} ' + ACT)['why'] == 'y')
for bad in ('', 'no json', '{"acts":"send"}', '{"tx":"x"}', ACT[:25]):
    try:
        parse_act(bad); check('decision rejects %r' % bad, False)
    except Malformed:
        check('decision rejects %r' % bad, True)

L = llm(); PLAN['actor'] = [(500, {'error': 'x'}), say(ACT)]
d = L.act('s', 'log', None, 'now')
check('one retry on the same model', asked() == ['actor', 'actor'] and d['slot'] == 'actor' and d['acts'] and not L.logged, (asked(), L.logged))
L = llm(); PLAN['actor'] = [say('I think you should say hi')]; PLAN['actor_fallback'] = [say(ACT)]
d = L.act('s', 'log', None, 'now')
check('unreadable twice: the fallback decides', asked() == ['actor', 'actor', 'actor_fallback'] and d['slot'] == 'actor_fallback', asked())
check('cost counts the unreadable answers too', abs(L.cost_by_role['actor'] - 0.003) < 1e-9, L.cost_by_role)
SEEN.clear(); d = L.act('s', 'log', None, 'now')
check('a model that failed twice in a row is skipped for a while', asked() == ['actor_fallback'], asked())
L.bench = {}; SEEN.clear(); PLAN['actor'] = [say(ACT)]
check('and used again afterwards', L.act('s', 'log', None, 'now')['slot'] == 'actor')

L = llm(); PLAN['actor'] = [('hang', 4)]; PLAN['actor_fallback'] = [say(ACT)]
t = time.time(); d = L.act('s', 'log', None, 'now'); dt = time.time() - t
check('a hanging model is left at its deadline', d['slot'] == 'actor_fallback' and dt < 3.5, dt)

L = llm(); PLAN['gate'] = [(404, {'error': 'no such model'})]; PLAN['gate_fallback'] = [say('{"check":true}')]
check('a missing model is not asked twice', L.gate('s', 'log', 'now') is True and asked() == ['gate', 'gate_fallback'], asked())

L = llm(); PLAN.update({m: [(503, {'error': 'down'})] for m in ('gate', 'gate_fallback')})
try:
    L.gate('s', 'log', 'now'); check('every model down raises', False)
except Failed as e:
    check('every model down raises Failed and is logged once', not e.account and len(L.logged) == 1, L.logged)

L = llm(); PLAN['asr'] = [(402, {'error': 'insufficient credits'})]
try:
    L.transcribe('AAAA', 'ogg'); check('no credit raises', False)
except Failed as e:
    check('no credit: said as an account problem, not retried', e.account and asked() == ['asr'], asked())

L = llm(); PLAN['asr'] = [(200, {'text': ' حاضر ', 'usage': {'cost': 0.5}})]
check('speech is written down; OpenAI-style upload off OpenRouter', L.transcribe('AAAA', 'ogg', 'Persian') == 'حاضر' and SEEN[0][0].endswith('/audio/transcriptions')
      and L.cost_by_role['asr'] == 0.5, (SEEN, L.cost_by_role))
L = llm(); PLAN['asr'] = [(400, {'error': 'NO_WORDS'})]
check('no words is not a failure', L.transcribe('AAAA', 'ogg') == '' and asked() == ['asr'], asked())
L = llm(asr_fallback={'model': 'asr_fallback', 'api': 'chat', 'timeout': 1}); PLAN['asr'] = [(200, {'nothing': 1})]; PLAN['asr_fallback'] = [say('سلام')]
check('an odd answer: retried, then the audio chat model writes it down', L.transcribe('AAAA', 'ogg') == 'سلام' and SEEN[-1][0].endswith('/chat/completions'), SEEN)
L = llm(asr_fallback=False); PLAN['asr'] = [(500, {})]
try:
    L.transcribe('AAAA', 'ogg'); check('no fallback raises', False)
except Failed:
    check('fallback can be turned off', asked() == ['asr', 'asr'], asked())
# ---- speech-to-text on this machine ----
import array
from class_attendance_agent import localasr
PCM = array.array('h', bytes(32000))
real = localasr.transcribe
def local(fn):
    localasr.transcribe = fn
    L = llm(asr={'model': 'tinyasr', 'api': 'local', 'timeout': 0.3}); PLAN['asr_fallback'] = [(200, {'text': 'from the fallback'})]
    return L
L = local(lambda pcm, code, lead: 'محلی %s %.0f' % (code, lead))
check('local speech-to-text: no call goes out', L.transcribe('AAAA', 'ogg', 'Persian', pcm=PCM, lead=4.0) == 'محلی fa 4' and asked() == [], asked())
def gone(*a): raise localasr.Unavailable('not installed')
L = local(gone)
check('not installed: the fallback is asked once', L.transcribe('AAAA', 'ogg', 'Persian', pcm=PCM) == 'from the fallback' and asked() == ['asr_fallback'], asked())
L = local(lambda *a: time.sleep(1)); t0 = time.time()
check('machine too busy: straight to the fallback, no second wait', L.transcribe('AAAA', 'ogg', 'Persian', pcm=PCM) == 'from the fallback' and time.time() - t0 < 0.8, time.time() - t0)
localasr.transcribe = real

L = llm(); PLAN['actor'] = [(200, b'<html>gateway</html>')]; PLAN['actor_fallback'] = [say(ACT)]
check('an answer that is not JSON counts as a failure', L.act('s', 'l', None, 'n')['slot'] == 'actor_fallback')

from class_attendance_agent.llm import trim
log = '\n'.join(['10:00:00 ME did send_chat "1"'] + ['10:%02d:00 heard: %s' % (i, 'x' * 50) for i in range(1, 60)])
cut = trim(log, 600)
check('a trimmed log keeps the newest lines and what the agent did', len(cut) < 800 and 'ME did send_chat' in cut and cut.endswith(log[-60:])
      and cut.startswith('(earlier') and all(l.startswith(('(', '10:')) for l in cut.split('\n')), cut)
check('a short log is left alone', trim(log, 100000) == log and trim(log, None) == log)

d = LLM({'models': {'gate': 'other/model'}}, print).spec('gate')
check('another model does not inherit the default model\'s provider settings', d['extra'] == {} and d['timeout'] == 4, d)
check('defaults stand without a models block', LLM({}, print).spec('actor')['model'] == 'meta/muse-ember-1.1')
srv.shutdown()

sys.exit(check.done())
