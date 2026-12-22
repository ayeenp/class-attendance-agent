"""Offline checks of the agent's own logic (no browser, no models): adapter result outcomes, skipping a cue already
handled without ever skipping the student's own name, one notification per thing on screen, end-time parsing, and
join results a helper reports (refused entry, a room without audio).
Run: python tests/test_logic.py"""
import json, os, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from class_attendance_agent.agent import Agent, parse_until, ConfigError, grams, masked_profile, align_chat, fmt_chat_item, fmt_done_list, fmt_heard_clips
from class_attendance_agent import report as report_mod

ok = True
def check(name, cond, got=None):
    global ok
    ok &= bool(cond); print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  got: %r' % (got,)))

cfg = {'profile': {'name': 'سارا کریمی', 'display_name': 'سارا کریمی', 'student_id': '401106060'},
       'class': {'url': 'http://127.0.0.1/x/', 'language': 'Persian'}, 'permissions': {'default': 'tell', 'send_chat': 'auto'},
       'llm': {'models': {}}, 'notify': {'urls': []}, 'log': {'dir': tempfile.mkdtemp(prefix='caa-logic-')}}
a = Agent(cfg)
sent = []
a.send = lambda title, body, about: sent.append((about, body)) or True

# adapter results
O = Agent.outcome
check('typed is done', O('typed') == ('done', 'typed'))
check('already up is a no-op', O('already up')[0] == 'noop')
check('already answered X, not changing it is a no-op', O('already answered حضوری, not changing it')[0] == 'noop')
check('no such option fails', O('no such option: 7')[0] == 'failed')
check('{ok:false} fails', O({'ok': False, 'error': 'empty text'}) == ('failed', 'empty text'))
check('{noop} is a no-op', O({'noop': 'hand already up'})[0] == 'noop')
check('empty result fails', O(None)[0] == 'failed')

# names heard despite transcription spelling
check('name heard (misspelled)', a.name_hit('سارا کرمی هستی؟'))
check('other name not heard', not a.name_hit('علی رضایی، نیما احمدی'))

# repeats: same words, nothing new -> skipped once the decider said no_action
now = time.time()
a.handled.append({'t': now - 20, 'grams': grams('آقای رضایی حاضره؟ علی رضایی'), 'changes': set(), 'asks': 1, 'nothing': True, 'named': False})
cue, skip = a.repeat_of('علی رضایی حاضره؟', [], now)
check('repeated cue skipped', skip)
cue, skip = a.repeat_of('علی رضایی حاضره؟', [' chat +3 [3× "حاضر"]'], now)
check('new chat lines are not a repeat', not skip)
cue, skip = a.repeat_of('علی رضایی، سارا کریمی هستی؟ لطفاً توی چت بنویسید حاضر', [], now)
check('the student\'s own name is never skipped as a repeat', not skip)

a.handled.append({'t': now - 10, 'grams': set(), 'changes': {' screen: Poll open'}, 'asks': 1, 'nothing': True, 'named': False})
cue, skip = a.repeat_of('', [], now)
check('a silent wake with the same poll still open is skipped', skip)

# one notification per open poll
poll = 'Poll open: جلسه بعد آنلاین باشد یا حضوری؟ Options: 1) آنلاین 2) حضوری'
a.execute('notify_student', {'message': 'نظرسنجی باز است: جلسه بعد آنلاین یا حضوری؟ لطفاً خودت رأی بده'}, 'سارا کریمی', [], '', poll)
a.execute('notify_student', {'message': 'نظرسنجی هنوز باز است: جلسه بعد آنلاین یا حضوری؟ لطفاً رأی بده'}, 'سارا کریمی', [], '', poll)
check('same poll told once', len(sent) == 1, sent)
a.execute('notify_student', {'message': 'استاد از شما سوال پرسید'}, 'سارا کریمی', [], '', poll)
check('something else is still told', len(sent) == 2, sent)

# out of the room: the adapter's `dropped`, or a silent socket on platforms that rejoin after one
class FakeBrowser:
    def __init__(self, silent, limit=180):
        self.platform = {'name': 'skyroom', 'rejoin_silence': limit}; self.silent = silent
    def silent_s(self):
        return self.silent
a.browser = FakeBrowser(10)
check('not out of the room before it ever got in', a.out_of_room({'state': {'dropped': 'back on the login page'}}) is None)
a.reached_room = True
check('dropped, from the adapter', a.out_of_room({'state': {'dropped': 'back on the login page'}}) == 'back on the login page')
check('in the room with a live socket', a.out_of_room({'state': {'dropped': None}}) is None)
a.browser = FakeBrowser(200)
check('socket silent too long', 'no word from the class server for 200 s' == a.out_of_room({'state': {}}))
a.browser = FakeBrowser(200, limit=0)
check('silence alone is no drop without @rejoin-after-silence', a.out_of_room({'state': {}}) is None)
rejoins = []
a.rejoin = lambda why: rejoins.append(why) or True
a.rejoin_when_due('back on the login page')
check('waits a moment before rejoining', rejoins == [] and a.dropped_since)
a.dropped_since = time.time() - 6
a.rejoin_when_due('back on the login page')
check('rejoins once the drop lasts', rejoins == ['back on the login page'], rejoins)
a.dropped_since, a.last_rejoin = time.time() - 6, time.time() - 20
a.rejoin_when_due('back on the login page')
check('waits longer right after a rejoin', len(rejoins) == 1, rejoins)

# privacy
check('student id masked', masked_profile(cfg['profile'])['student_id'] == '*******60')

# end times
check('90 = 90 minutes', abs(parse_until('90', now=1000) - 6400) < 1)
for bad in ('0m', 'banana', '0'):
    try:
        parse_until(bad); check('%s rejected' % bad, False)
    except ConfigError:
        check('%s rejected' % bad, True)

# join helpers that report a refused entry or a room without audio (BigBlueButton)
import class_attendance_agent.agent as agent_mod
class FakeBrowser:
    def __init__(self, result):
        self.result, self.platform, self.title, self.mode, self.url = result, {'name': 'bigbluebutton'}, '', 'launch', 'http://x/'
    def open(self):
        return self.result
real_browser = agent_mod.Browser
for result, want in (('platform bigbluebutton, failed: Guest denied of joining the session.', 'error'),
                     ('platform bigbluebutton, joined (no audio: the room offers only the microphone)', None)):
    agent_mod.Browser = lambda c, log, on_state=None, r=result: FakeBrowser(r)
    b = Agent(dict(cfg, log={'dir': tempfile.mkdtemp(prefix='caa-logic-')}))
    got = []
    b.send = lambda title, body, about, got=got: got.append((about, body)) or True
    b.end = time.time() - 1          # no class loop: only the join result is handled
    b._run()
    if want == 'error':
        check('refused entry ends the session with an error', b.join_state == 'error' and b.ended_by == 'error', (b.join_state, b.ended_by))
        check('refused entry tells the student once, with the reason', len(got) == 1 and 'Guest denied' in got[0][1], got)
    else:
        check('room without audio is not an error', b.join_state != 'error', b.join_state)
        check('room without audio tells the student once', len(got) == 1 and 'cannot hear' in got[0][1], got)
agent_mod.Browser = real_browser
# Fix 2: join/rejoin chat history alignment and report isolation
m0, add0 = align_chat([], [], [('علی', '۱', False), ('سارا کریمی', 'حاضر', True)], 1000.0, is_baseline=True)
check('baseline marks all initial chat as history', len(m0) == 2 and all(x['history'] and x['t'] is None for x in m0) and len(add0) == 2, m0)
m1, add1 = align_chat([('علی', '۱', False), ('سارا کریمی', 'حاضر', True)], m0,
                      [('علی', '۱', False), ('سارا کریمی', 'حاضر', True), ('استاد', 'شروع می‌کنیم', False)], 1010.0, is_baseline=False)
check('live tick keeps history flags and stamps only new chat', m1[1]['history'] is True and m1[2]['history'] is False and m1[2]['t'] == 1010.0 and len(add1) == 1, m1)
# Report summary prompt must not feed history own messages as agent actions
d_rep = tempfile.mkdtemp(prefix='caa-rep-')
cfg_rep = dict(cfg, log={'dir': d_rep, 'transcript': 'off', 'summary': True})
ag_r = Agent(cfg_rep)
ag_r.ev.emit('session_start', 'START', class_={}, me='سارا کریمی')
ag_r.ev.emit('chat', 'CHAT سارا کریمی (me) (history): حاضر', quiet=True, **{'from': 'سارا کریمی', 'text': 'حاضر', 'mine': True, 'history': True})
ag_r.ev.emit('chat', 'CHAT علی: سلام', quiet=True, **{'from': 'علی', 'text': 'سلام', 'mine': False})
ag_r.ev.emit('speech', 'HEARD درس امروز', quiet=True, text='درس امروز', start=time.time(), end=time.time() + 8)
captured_prompts = []
ag_r.llm.chat = lambda role, msgs, **kw: captured_prompts.append(msgs) or {'content': '## What was taught\n- Topic'}
rep_out = report_mod.build(ag_r.ev, ag_r.llm, cfg_rep, 'Persian', 'سارا کریمی', joined=True)
check('report ignores history chat in chat_messages count', rep_out['chat_messages'] == 1, rep_out['chat_messages'])
check('report what_the_agent_did excludes history own chat', rep_out['what_the_agent_did'] == [], rep_out['what_the_agent_did'])
check('report summary prompt excludes history own chat', captured_prompts and 'حاضر' not in captured_prompts[0][1]['content'] and 'سلام' in captured_prompts[0][1]['content'], captured_prompts)

# Fix 1: repeat handling by decider (no 'already in chat' block, 15s anti-double-post guard, timestamps in ctx)
class ActBrowser:
    def __init__(self):
        self.acts = []
    def act(self, name, args, ctx):
        self.acts.append((name, dict(args))); return 'typed'
ag1 = Agent(dict(cfg, log={'dir': tempfile.mkdtemp(prefix='caa-fix1-')}))
ag1.send = lambda *x: True
ag1.adapter_actions = [{'name': 'send_chat', 'description': 'Type in chat.', 'params': {'text': {'type': 'string'}}, 'required': ['text']}]
ag1.browser = ActBrowser()
old_chat = [('سارا کریمی', '۱', True), ('علی', '۱', False)]
# Old own "۱" is STILL visible in chat -> execute() MUST NOT block it!
ag1.execute('send_chat', {'text': '۱'}, 'سارا کریمی', old_chat, 'بچه‌هایی که حاضر هستن عدد یک بذارن', cue='heard: "عدد یک بذارن"')
check('execute allows same text even when already in chat', ag1.browser.acts == [('send_chat', {'text': '۱'})], ag1.browser.acts)
# Racing second wake within 15s -> blocked by tiny anti-double-post guard
ag1.execute('send_chat', {'text': '۱'}, 'سارا کریمی', old_chat, 'بچه‌هایی که حاضر هستن عدد یک بذارن')
check('15s anti-double-post guard blocks racing duplicate', len(ag1.browser.acts) == 1, ag1.browser.acts)
# Once > 15s have passed -> allowed again (decider owns repeat decisions across events)
for k in list(ag1.last):
    ag1.last[k] -= 20
ag1.execute('send_chat', {'text': '۱'}, 'سارا کریمی', old_chat, 'دوباره عدد یک بذارن')
check('after 15s same text is allowed again', len(ag1.browser.acts) == 2, ag1.browser.acts)
# Timestamps on heard_last_seconds, chat_last, and already_done_by_me
now_t = 1797921972.0
ht = fmt_heard_clips([{'t': (now_t - 12) * 1000}, {'t': (now_t - 4) * 1000}], ['جمله اول', 'عدد یک بذارن'], now_t)
check('heard_last_seconds carries -Ns and clock', '-12s ' in ht and '-4s ' in ht and 'عدد یک بذارن' in ht, ht)
ci_live = fmt_chat_item({'from': 'علی', 'text': '۱', 'mine': False, 't': now_t - 12, 'history': False}, now_t)
ci_hist = fmt_chat_item({'from': 'سارا', 'text': 'حاضر', 'mine': True, 't': None, 'history': True}, now_t)
check('chat_last carries clock + relative age for live and before join for history', ci_live.get('age') == '-12s' and ':' in ci_live.get('time', '') and ci_hist.get('history') is True and ci_hist.get('time') == 'before join', (ci_live, ci_hist))
dl = fmt_done_list(ag1.done, time.time())
check('already_done_by_me carries time, age, action and cue', dl and all(k in dl[0] for k in ('time', 'age', 'action', 'cue')) and 'عدد یک' in dl[0]['cue'], dl)

# Fix 3: refused audio format retries once as ogg/opus via ffmpeg (transcriber and listener)
import base64, shutil, subprocess
from class_attendance_agent.llm import LLM
if shutil.which('ffmpeg'):
    # Build a tiny real 0.5 s webm/opus clip in memory
    tiny_webm = subprocess.run(
        ['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=0.5',
         '-ac', '1', '-ar', '16000', '-c:a', 'libopus', '-b:a', '16k', '-f', 'webm', 'pipe:1'],
        capture_output=True, check=True
    ).stdout
    tiny_b64 = base64.b64encode(tiny_webm).decode()
    notes_3, errs_3, seen_fmts = [], [], []
    L3 = LLM({'models': {'transcriber': 'm', 'listener': 'm'}, 'audio_format': 'webm'}, errs_3.append, note=notes_3.append)
    def fake_chat_fmt(role, msgs, **kw):
        ia = next(p['input_audio'] for p in msgs[0]['content'] if p.get('type') == 'input_audio')
        seen_fmts.append((role, ia['format'], base64.b64decode(ia['data'])[:4]))
        if ia['format'] == 'webm':
            e = RuntimeError('400 {"error":{"message":"invalid audio format, only mp3/flac/m4a/wav/ogg are supported"}}')
            e.status = 400
            raise e
        return {'content': 'حاضر' if role == 'transcriber' else '0.9'}
    L3.chat = fake_chat_fmt
    tr_out = L3.transcribe(tiny_b64, 'Persian')
    ls_out = L3.listen('prompt', tiny_b64)
    check('transcriber retries refused webm as ogg/opus', tr_out == 'حاضر' and ('transcriber', 'ogg', b'OggS') in seen_fmts, (tr_out, seen_fmts))
    check('listener retries refused webm as ogg/opus', ls_out == 0.9 and ('listener', 'ogg', b'OggS') in seen_fmts, (ls_out, seen_fmts))
    check('format fallback logged as retry notes, no errors', len(errs_3) == 0 and any('ogg/opus' in n for n in notes_3), (errs_3, notes_3))
else:
    print('SKIP ffmpeg format-fallback test (ffmpeg not installed)')

# Fix 5: reasoning logged in decision events + one-line Why in action/notify notifications
from class_attendance_agent.events import read as read_events
ag5 = Agent(dict(cfg, log={'dir': tempfile.mkdtemp(prefix='caa-fix5-')}))
sent5 = []
ag5.send = lambda title, body, about: sent5.append((title, body, about)) or True
ag5.adapter_actions = [{'name': 'send_chat', 'description': 'Type in chat.', 'params': {'text': {'type': 'string'}}, 'required': ['text']}]
ag5.browser = ActBrowser()
ag5.llm = LLM({'models': {'decider': 'deepseek/deepseek-v4.1-flash-1214'}}, lambda m: None)
ag5.llm.chat = lambda role, msgs, **kw: {
    'reasoning': 'Teacher asked present students to type 1 at 10:16; earlier 09:47 reply was a different call.',
    'content': None,
    'tool_calls': [{'function': {'name': 'send_chat', 'arguments': '{"text": "۱"}'}}],
}
ag5.llm.transcribe = lambda b64, lang: 'بچه‌هایی که حاضر هستن عدد یک بذارن'
ag5.wins.append({'t': time.time() * 1000 - 4000, 'b64': '', 'level': 0.5})
ag5.wake({'participants': 10, 'others_by_status': {}, 'my_status': [], 'chat_last': [], 'on_screen': '', 'already_done_by_me': []},
         'participants 10; my status: none\n-1s: chat +3 [3× "۱"]', 'سارا کریمی', [], 0.95, 'audio')
ev5 = read_events(ag5.ev.dir)
dec5 = [e for e in ev5 if e['kind'] == 'decision']
act5 = [e for e in ev5 if e['kind'] == 'action']
check('decision event logs reasoning, model, role, calls and ctx summary',
      dec5 and '10:16' in (dec5[0].get('reasoning') or '') and dec5[0].get('model') == 'deepseek/deepseek-v4.1-flash-1214'
      and dec5[0].get('role') == 'decider' and isinstance(dec5[0].get('ctx'), dict) and 'عدد یک' in dec5[0]['ctx'].get('heard', ''), dec5)
check('decision ctx summary omits private student_profile / student_id',
      dec5 and '401106060' not in json.dumps(dec5[0]['ctx']) and 'student_profile' not in dec5[0]['ctx'], dec5)
check('action notification includes one-line Why with teacher quote and decider reason',
      sent5 and 'Why: ' in sent5[0][1] and 'عدد یک' in sent5[0][1] and '10:16' in sent5[0][1] and sent5[0][1].count('\n') == 1, sent5)
check('action event carries why field', act5 and 'Why: ' in (act5[0].get('why') or ''), act5)
# Also check reasoning_content extraction + notify_student Why line
ag5.llm.chat = lambda role, msgs, **kw: {
    'reasoning_content': 'Teacher called the student directly with a technical question.',
    'tool_calls': [{'function': {'name': 'notify_student', 'arguments': '{"message": "استاد ازت سوال پرسید"}'}}],
}
ag5.llm.transcribe = lambda b64, lang: 'خانم کریمی مقاومت معادل چنده؟'
ag5.wins.append({'t': time.time() * 1000 - 2000, 'b64': '', 'level': 0.5})
ag5.wake({'participants': 10, 'others_by_status': {}, 'my_status': [], 'chat_last': [], 'on_screen': '', 'already_done_by_me': []},
         'participants 10; my status: none', 'سارا کریمی', [], 0.99, 'audio')
check('notify_student includes one-line Why with teacher quote and reasoning_content',
      len(sent5) == 2 and 'Why: ' in sent5[1][1] and 'مقاومت معادل' in sent5[1][1] and 'technical question' in sent5[1][1], sent5)

print('ALL PASS' if ok else 'SOME FAILED')
sys.exit(0 if ok else 1)
