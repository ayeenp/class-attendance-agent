"""Identity, link detection and doctor checks, offline (no browser, no models, no network beyond 127.0.0.1).
Run: python tests/test_identity.py
  - setup asks for every name the student may be called by; doctor flags what is still missing
  - the agent finds itself by the platform's own "this is me" marker, never by name: with a namesake in the room,
    statuses and chat of the namesake are not the student's; a wrong shown name is fixed or reported; a name prompt is
    filled; a namesake is warned about once
  - Sharif-style Skyroom links and Skyroom pages (by their HTML) are recognised; doctor --url passes without --adapter
  - doctor reports an unreachable model endpoint and a SOCKS proxy without SOCKS support as network problems"""
import http.server, functools, json, os, socket, subprocess, sys, tempfile, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import requests
from class_attendance_agent import identity, platforms, prompts, cli
from class_attendance_agent.agent import Agent, my_names, similar
from class_attendance_agent.llm import LLM, net_problem
from class_attendance_agent.events import read

ok = True
def check(name, cond, got=None):
    global ok
    ok &= bool(cond); print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  got: %r' % (got,)))

FA, EN = 'سارا کریمی', 'Sara Karimi'
PROFILE = {'first_name': 'سارا', 'last_name': 'کریمی', 'first_name_en': 'Sara', 'last_name_en': 'Karimi',
           'display_name': FA, 'student_id': '400000123', 'called_by': ['خانم کریمی', 'Ms. Karimi', 'سارا جان']}


def caa(*argv, env=None):
    e = dict(os.environ, HOME=HOME, PYTHONPATH=os.path.dirname(HERE), **(env or {}))
    e.pop('CLASS_ATTENDANCE_API_KEY', None) if not (env or {}).get('CLASS_ATTENDANCE_API_KEY') else None
    r = subprocess.run([sys.executable, '-m', 'class_attendance_agent', '--json', *argv], capture_output=True, text=True, env=e, cwd=HOME, timeout=120)
    try:
        return json.loads(r.stdout.strip().split('\n')[-1])
    except Exception:
        return {'raw': r.stdout + r.stderr}


def by(checks, name):
    return next((c for c in checks.get('checks', []) if c['check'] == name), {})


HOME = tempfile.mkdtemp(prefix='caa-home-')


def setup_and_doctor():
    print('-- setup and doctor ask for every identity')
    cfgp = os.path.join(HOME, 'config.yaml')
    r = caa('-c', cfgp, 'setup', '--name', FA, '--display-name', FA)
    miss = [m['field'] for m in r.get('identity_missing', [])]
    check('setup lists what is still to ask', set(miss) == {'first_name', 'last_name', 'first_name_en', 'last_name_en', 'student_id', 'called_by'}, r)
    check('setup says to ask the student next', 'ask the student' in r.get('next', ''), r.get('next'))
    d = caa('-c', cfgp, 'doctor', '--offline')
    check('doctor fails identity while names are not asked', by(d, 'identity').get('ok') is False and '--first-name-en' in by(d, 'identity').get('fix', ''), by(d, 'identity'))
    r = caa('-c', cfgp, 'setup', '--first-name', 'سارا', '--last-name', 'کریمی', '--first-name-en', 'Sara', '--last-name-en', 'Karimi',
            '--show', 'latin', '--student-id', '400000123', '--called-by', 'خانم کریمی', '--called-by', 'Ms. Karimi')
    check('setup --show latin builds the display name', r.get('profile', {}).get('display_name') == EN, r.get('profile'))
    check('nothing left to ask', r.get('identity_missing') == [], r.get('identity_missing'))
    d = caa('-c', cfgp, 'doctor', '--offline')
    idc = by(d, 'identity')
    check('doctor identity ok, lists the typed name and the names it listens for', idc.get('ok') and EN in idc['detail'] and 'خانم کریمی' in idc['detail'], idc)
    r = caa('-c', cfgp, 'setup', '--called-by', 'none', '--display-name', FA)
    check('"none" answers called_by', r.get('profile', {}).get('called_by') == [] and r.get('identity_missing') == [], r.get('profile'))
    r = caa('-c', cfgp, 'setup', '--display-name', 'ab')
    check('a display name the rooms refuse is rejected', 'error' in r and '3 to 29' in r['error'], r)


def names_and_prompts():
    print('-- names the student may be called by')
    cfg = {'profile': PROFILE, 'class': {}}
    n = identity.names(cfg)
    check('display name first', my_names(cfg)[0] == FA, my_names(cfg))
    check('both full names, called_by and single names', all(x in n['all'] for x in (FA, EN, 'خانم کریمی', 'Ms. Karimi', 'سارا', 'Karimi')), n['all'])
    check('only full names count as namesakes', n['full'] == [FA, EN], n['full'])
    check('older configs still work (name, name_variants)', identity.names({'profile': {'name': 'X Y', 'name_variants': ['Z']}})['all'] == ['X Y', 'Z'])
    check('older name_variants answers called_by', not [m for m in identity.missing({'name_variants': [], 'display_name': 'abc'}) if m['field'] == 'called_by'])
    check('the gate gets every name', all(x in prompts.gate(cfg) for x in (FA, EN, 'خانم کریمی')))
    d = prompts.actor(cfg, [])
    check('the deciding model gets every name and is told about [me] and namesakes', all(x in d for x in (FA, EN, 'خانم کریمی', '[me]', 'namesake')))
    check('a fact not in may_share never reaches the deciding model', '401999999' not in prompts.actor({'profile': {'name': 'X Y', 'student_id': '401999999', 'may_share': []}}, []))
    check('similar: same name, other letter forms', similar('سارا كريمي', FA) and similar('sara  karimi', EN))
    check('similar: a different person is not', not similar('سارا محمدی', FA) and not similar('Ali', 'Alim'))


class FakeBrowser:
    def __init__(self):
        self.platform = {'name': 'skyroom'}; self.calls = []; self.answer = 'renamed'
    def fix_name(self, name, rename=False):
        self.calls.append((name, rename)); return self.answer


def agent(profile=PROFILE):
    d = tempfile.mkdtemp(prefix='caa-id-')
    a = Agent({'profile': profile, 'class': {'url': 'http://x/', 'language': 'Persian'}, 'permissions': {'default': 'tell'},
               'llm': {'models': {}}, 'notify': {'urls': []}, 'log': {'dir': d, 'transcript': 'off', 'summary': False}})
    a.llm.transcribe = lambda *x, **k: ''
    a.llm.gate = lambda *x, **k: False
    a.llm.act = lambda *x, **k: {'acts': []}
    a.browser = FakeBrowser(); a.reached_room = True
    told = []
    a.send = lambda title, body, about: told.append((title, body)) or True
    return a, told


def tick(a, ppl, chat=(), **extra):
    st = dict({'participants': ppl, 'chat': list(chat), 'notes': ''}, **extra)
    if 'me' not in extra:
        st['me'] = next((p['name'] for p in ppl if p.get('self')), None)
    a.step({'state': st}, [{'t': time.time() * 1000, 'b64': '', 'level': 0}])
    return read(a.ev.dir)


def agent_by_marker():
    print('-- the agent finds itself by marker (the trial: Ayeen in the room as "%s", the agent still "user-89185")' % FA)
    a, told = agent()
    twin = {'name': FA, 'status': ['hand raised'], 'self': False}
    me = {'name': 'user-89185', 'status': [], 'self': True}
    teacher = {'name': 'دکتر محمدی', 'status': ['host'], 'self': False}
    ev = tick(a, [teacher, twin, me], [{'from': FA, 'text': 'سلام استاد', 'mine': False}, {'from': 'user-89185', 'text': 'بله', 'mine': True}])
    check('me = the marked row, not the row with my name', a.me == 'user-89185', a.me)
    chats = {e['text']: e['mine'] for e in ev if e['kind'] == 'chat'}
    check('the namesake\'s message is not mine, mine is mine', chats == {'سلام استاد': False, 'بله': True}, chats)
    st = [e for e in ev if e['kind'] == 'status']
    check('the namesake\'s raised hand is not mine', not [e for e in st if e['mine']], st)
    idn = [e for e in ev if e['kind'] == 'identity']
    check('namesake warned once (event)', [e['change'] for e in idn] == ['same_name'] and idn[0]['name'] == FA, idn)
    check('namesake warned once (notification)', len(told) == 1 and 'Someone else' in told[0][1] and FA in told[0][1], told)
    a.name_bad_since = time.time() - 10   # shown as user-89185 for more than 8 s
    ev = tick(a, [teacher, twin, me])
    idn = [e for e in ev if e['kind'] == 'identity']
    check('a wrong shown name is logged', any(e['change'] == 'name_mismatch' and e['shown'] == 'user-89185' and e['wanted'] == FA for e in idn), idn)
    check('...and renamed through the platform', a.browser.calls == [(FA, True)], a.browser.calls)
    me2 = dict(me, name=FA)
    ev = tick(a, [teacher, twin, me2])
    idn = [e for e in ev if e['kind'] == 'identity']
    check('the room now shows the display name', idn[-1]['change'] == 'name_ok' and a.me == FA, idn[-1:])
    check('no second namesake warning', len([e for e in idn if e['change'] == 'same_name']) == 1 and len(told) == 1, told)
    ev = tick(a, [teacher, twin, me2], name_prompt=True)
    check('a name prompt in the room is filled with the display name', a.browser.calls[-1] == (FA, False), a.browser.calls)


def agent_cannot_rename():
    print('-- a platform where a guest cannot rename: tell the student once')
    a, told = agent()
    a.browser.answer = 'cannot: bigbluebutton does not let a guest change the name after entering'
    me = {'name': 'مهمان', 'status': [], 'self': True}
    tick(a, [me]); a.name_bad_since = time.time() - 10
    tick(a, [me]); tick(a, [me])
    check('tried once, then told the student', len(a.browser.calls) == 1 and len(told) == 1 and 'could not change it' in told[0][1], (a.browser.calls, told))


def agent_unknown_chat():
    print('-- chat without a marker (Adobe Connect, BigBlueButton) and a namesake: only what the agent typed is mine')
    a, told = agent()
    a.sent['بله'] = time.time()
    me = {'name': FA, 'status': [], 'self': True}; twin = {'name': FA, 'status': [], 'self': False}
    ev = tick(a, [me, twin], [{'from': FA, 'text': 'سلام استاد', 'mine': None}, {'from': FA, 'text': 'بله', 'mine': None}])
    chats = {e['text']: e['mine'] for e in ev if e['kind'] == 'chat'}
    check('typed by the agent: mine; the namesake\'s: not', chats == {'سلام استاد': False, 'بله': True}, chats)


def agent_without_markers():
    print('-- an adapter without markers (a user\'s own): found by name, and it says so')
    a, told = agent()
    ev = tick(a, [{'name': 'علی', 'status': []}, {'name': FA, 'status': []}], me=None)
    note = [e for e in ev if e['kind'] == 'note' and e.get('me')]
    check('found by name, logged as such', a.me == FA and note and note[0]['by'] == 'name' and 'does not mark' in note[0]['text'], note)


def detection():
    print('-- link and page detection')
    check('Sharif Skyroom link (vc.sharif.edu/<term>-<id>)', (platforms.by_url('https://vc.sharif.edu/14051-374891') or {}).get('name') == 'skyroom')
    check('older /ch/ links too', (platforms.by_url('https://vc.sharif.edu/ch/koohi') or {}).get('name') == 'skyroom')
    page = open(os.path.join(HERE, 'fixtures', 'skyroom', 'sharif-login-12.6.3.html'), encoding='utf-8').read()
    check('the real vc.sharif.edu login page is Skyroom by its HTML', (platforms.by_html(page) or {}).get('name') == 'skyroom')
    check('Adobe Connect and BigBlueButton pages are not Skyroom', (platforms.by_html('<html>Greenlight bigbluebutton</html>') or {}).get('name') == 'bigbluebutton')

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass
        def do_GET(self):
            b = page.encode(); self.send_response(200); self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
    s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    url = 'http://127.0.0.1:%d/some-room' % s.server_address[1]   # a link no @match claims
    cfgp = os.path.join(HOME, 'config.yaml')
    d = caa('-c', cfgp, 'doctor', '--url', url, env={'CLASS_ATTENDANCE_API_KEY': ''})
    check('doctor --url finds Skyroom from the page, without --adapter', by(d, 'platform').get('ok') and 'skyroom (from the page' in by(d, 'platform').get('detail', ''), by(d, 'platform'))
    s.shutdown()


def network():
    print('-- doctor: network problems are network problems')
    e = requests.exceptions.InvalidSchema('Missing dependencies for SOCKS support.')
    check('SOCKS without support -> install PySocks or unset the proxy', 'SOCKS' in (net_problem(e) or '') and 'PySocks' in net_problem(e), net_problem(e))
    check('a model error is not a network problem', net_problem(RuntimeError('400 model not found')) is None)
    sk = socket.socket(); sk.bind(('127.0.0.1', 0)); port = sk.getsockname()[1]; sk.close()
    base = 'http://127.0.0.1:%d/v1' % port
    okk, detail, fix = LLM({'base_url': base, 'api_key_env': 'X_KEY'}, lambda m: None).check_key(timeout=3)
    check('unreachable endpoint: key not checked, with a network fix', okk is None and 'not checked' in detail and fix, (okk, detail, fix))
    cfgp = os.path.join(HOME, 'net.yaml')
    caa('-c', cfgp, 'setup', '--display-name', FA, '--base-url', base)
    d = caa('-c', cfgp, 'doctor', env={'CLASS_ATTENDANCE_API_KEY': 'sk-test'})
    k, m = by(d, 'api_key'), by(d, 'models')
    check('doctor: api_key FAILS when the endpoint cannot be reached', k.get('ok') is False and 'not checked' in k.get('detail', ''), k)
    check('doctor: models not tested, fix is about the network, not model settings', m.get('ok') is False and 'network' in m.get('fix', '') and 'llm.models' not in m.get('fix', ''), m)
    check('pysocks is installed (requests[socks])', __import__('importlib').util.find_spec('socks') is not None)


def main():
    names_and_prompts(); setup_and_doctor(); agent_by_marker(); agent_cannot_rename(); agent_unknown_chat(); agent_without_markers()
    detection(); network()
    print('ALL PASS' if ok else 'SOME FAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
