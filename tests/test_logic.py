"""Offline checks of the agent's own logic (no browser, no models): adapter result outcomes, hearing the student's name, one notification per thing on screen, end-time parsing, and
join results a helper reports (refused entry, a room without audio).
Run: python tests/test_logic.py"""
import json, os, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from class_attendance_agent.agent import Agent, parse_until, ConfigError, grams, masked_profile, align_chat, fmt_chat_item, fmt_done_list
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
# Timestamps on chat lines and on what was already done
now_t = 1797921972.0
ci_live = fmt_chat_item({'from': 'علی', 'text': '۱', 'mine': False, 't': now_t - 12, 'history': False}, now_t)
ci_hist = fmt_chat_item({'from': 'سارا', 'text': 'حاضر', 'mine': True, 't': None, 'history': True}, now_t)
check('chat lines carry clock + relative age for live and before join for history', ci_live.get('age') == '-12s' and ':' in ci_live.get('time', '') and ci_hist.get('history') is True and ci_hist.get('time') == 'before join', (ci_live, ci_hist))
dl = fmt_done_list(ag1.done, time.time())
check('what was done carries time, age, action and cue', dl and all(k in dl[0] for k in ('time', 'age', 'action', 'cue')) and 'عدد یک' in dl[0]['cue'], dl)

# why the agent did something: in the decision event, in the notification and on the action
from class_attendance_agent.events import read as read_events
import concurrent.futures as cf
ag5 = Agent(dict(cfg, log={'dir': tempfile.mkdtemp(prefix='caa-fix5-')}))
sent5 = []
ag5.send = lambda title, body, about: sent5.append((title, body, about)) or True
ag5.adapter_actions = [{'name': 'send_chat', 'description': 'Type in chat.', 'params': {'text': {'type': 'string'}}, 'required': ['text']}]
ag5.browser = ActBrowser()


def decide(heard, answer):
    ag5.heard.append((time.time(), heard))
    ag5.llm.act = lambda *x: dict(answer, model='meta/muse-ember-1.1', slot='actor')
    ag5.trigger('speech')
    ag5.pump()
    cf.wait([ag5.act_job['fut']])
    ag5.pump()


decide('بچه‌هایی که حاضر هستن عدد یک بذارن', {'acts': [{'do': 'send_chat', 'text': '۱'}], 'why': 'teacher asks for 1 at 10:16',
                                             'reasoning': 'A new request.'})
ev5 = read_events(ag5.ev.dir)
dec5 = [e for e in ev5 if e['kind'] == 'decision']
act5 = [e for e in ev5 if e['kind'] == 'action']
check('decision event logs reasoning, model, role, calls and ctx summary',
      dec5 and dec5[0].get('reasoning') == 'A new request.' and dec5[0].get('model') == 'meta/muse-ember-1.1' and dec5[0].get('role') == 'actor'
      and dec5[0]['calls'][0]['tool'] == 'send_chat' and 'عدد یک' in dec5[0]['ctx'].get('heard', ''), dec5)
check('decision ctx summary omits private student_profile / student_id',
      dec5 and '401106060' not in json.dumps(dec5[0]['ctx']) and 'student_profile' not in dec5[0]['ctx'], dec5)
check('action notification includes one-line Why with teacher quote and reason',
      sent5 and 'Why: ' in sent5[0][1] and 'عدد یک' in sent5[0][1] and '10:16' in sent5[0][1] and sent5[0][1].count('\n') == 1, sent5)
check('action event carries why field', act5 and 'Why: ' in (act5[0].get('why') or ''), act5)
decide('خانم کریمی مقاومت معادل چنده؟', {'acts': [{'do': 'notify_student', 'message': 'استاد ازت سوال پرسید'}], 'why': 'a technical question'})
check('notify_student includes one-line Why with teacher quote and reason',
      len(sent5) == 2 and 'Why: ' in sent5[1][1] and 'مقاومت معادل' in sent5[1][1] and 'technical question' in sent5[1][1], sent5)

print('ALL PASS' if ok else 'SOME FAILED')
sys.exit(0 if ok else 1)
