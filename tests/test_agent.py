"""The agent's loop with stub models: what reaches the deciding model, what is checked before a post, and what happens when
a model is slow, broken or gone. No network. Run: python tests/test_agent.py"""
import sys, time, threading
from helpers import agent, state, step, settle, join, typed, Checks, Clock, ME
from class_attendance_agent.llm import Failed
from class_attendance_agent.events import read

check = Checks()
clock = Clock()
CALL = [{'do': 'send_chat', 'text': 'حاضر'}]


def numbers(start, n):
    return [('Student %d' % i, str(401100300 + i)) for i in range(start, start + n)]


def fresh(chat=(), **kw):
    a = agent(**kw)
    join(a, state(chat))
    step(a, state(chat), fake=clock)
    a.asked.clear()
    return a


# ---- what wakes it ----
a = fresh()
clock.move(5); step(a, state(numbers(0, 2)), fake=clock)
check('new chat lines go to the deciding model without the gate and without sound', len(a.asked) == 1 and not a.gated, (len(a.asked), a.gated))
clock.move(2); step(a, state(numbers(0, 5)), fake=clock)
clock.move(2); step(a, state(numbers(0, 9)), fake=clock)
check('every later burst is looked at too (no cooldown hides a new wave)', len(a.asked) == 3, len(a.asked))
check('it is told how many classmates posted numbers', 'Classmates who posted a number in the chat in the last 2 minutes: 9 different people' in a.asked[-1]['now'], a.asked[-1]['now'])
a = fresh()
clock.move(5); step(a, state([('A', '401100999')]), fake=clock)
check('one late number is stated as one person', 'last 2 minutes: 1 different person' in a.asked[0]['now'], a.asked[0]['now'])
a = fresh(chat=numbers(0, 3))
clock.move(200); step(a, state(numbers(0, 3) + [('B', 'سلام')]), fake=clock)
check('numbers older than 2 minutes are not counted', 'No classmate has posted a number' in a.asked[0]['now'], a.asked[0]['now'])
a = fresh()
clock.move(5); step(a, state([('A', 'بله'), ('B', 'بله'), ('C', 'بله')]), fake=clock)
check('the same words from three classmates are stated, whatever they are', '3 classmates posted "بله"' in a.asked[0]['now'], a.asked[0]['now'])

a = fresh(heard='این مثال خیلی معروفه', gate=False)
clock.move(5); step(a, state(), sound=True, fake=clock)
check('plain lecture: the gate reads it, the deciding model is not asked', len(a.gated) == 1 and not a.asked and 'heard: این مثال' in a.gated[0][0], (a.gated, a.asked))
a = fresh(heard='همه بنویسید حاضر', gate=True)
clock.move(5); step(a, state(), sound=True, fake=clock)
check('gate yes: asked, with the sound and the whole log', len(a.asked) == 1 and a.asked[0]['audio'] and 'heard: همه بنویسید' in a.asked[0]['log'], a.asked)
a = fresh(heard='همه بنویسید حاضر.', agent={'gate': False, 'decide_audio_s': 0})
step(a, state(), sound=True, fake=clock)
check('default: the deciding model reads every sentence itself, no gate, no sound', len(a.asked) == 1 and not a.gated and a.asked[0]['audio'] is None
      and 'heard: همه بنویسید' in a.asked[0]['log'] and 'automatic transcript' in a.asked[0]['system'] and '"tx"' not in a.asked[0]['system'], a.asked)
a = fresh(heard='لطفا همه', agent={'gate': False, 'decide_audio_s': 0})
step(a, state(), sound=True, settle_it=False); time.sleep(0.2); a.pump(); time.sleep(0.1)
check('default: an unfinished sentence waits for its next piece', a.ungated and not a.asked, a.asked)
a = agent()
check('starts without a speech-to-text fallback', a.llm.spec('asr_fallback').get('model') is None)
a.browser = None; a._run = lambda: None; a.finish = lambda: None
a.run()     # writes the session_start line, which names every model
check('session start names the models', True)
a = fresh(heard='لطفا همه', gate=True)
step(a, state(), sound=True, settle_it=False); time.sleep(0.2); a.pump()
check('an unfinished sentence waits for its next piece before the gate reads it', a.ungated and not a.gate_job and not a.gated, (a.ungated, a.gated))
a = fresh(heard='لطفا همه بنویسید حاضر.', gate=False)
step(a, state(), sound=True, settle_it=False); time.sleep(0.2); a.pump(); time.sleep(0.1)
check('a finished sentence goes to the gate at once', len(a.gated) == 1, a.gated)
a = fresh(heard='خانم کریمی هستید؟ Sara Karimi', gate=False)
clock.move(5); step(a, state(), sound=True, fake=clock)
check('the student\'s name in the transcript wakes it even when the gate says no', len(a.asked) == 1, a.asked)
a = fresh(heard='', gate=True)
clock.move(5); step(a, state(), sound=True, fake=clock)
check('no words: neither model is asked', not a.gated and not a.asked, (a.gated, a.asked))
a = fresh(people=[])
clock.move(5); step(a, state(people=[{'name': 'Ali', 'status': ['hand raised']}]), fake=clock)
check('a classmate raising a hand is looked at', len(a.asked) == 1 and '[Ali] hand raised on' in a.asked[0]['log'], a.asked)
a = fresh()
clock.move(5); step(a, state(people=[{'name': 'Dr', 'status': ['host']}]), fake=clock)
check('a teacher appearing with a role status is not an event', not a.asked, a.asked)
a = fresh()
clock.move(5); step(a, state(notes='Poll open: now? Options: 1) yes 2) no'), fake=clock)
check('something new on screen is looked at', len(a.asked) == 1 and 'screen: Poll open' in a.asked[0]['log'], a.asked)
said = iter(['لطفاً همه توی چت', 'بنویسید حاضر'])
a = fresh(heard=lambda: next(said), gate=lambda log, new: 'حاضر' not in new, act=lambda *x: {'acts': [], 'wait': True})
clock.move(5); step(a, state(), sound=True, fake=clock)
clock.move(4); step(a, state(), sound=True, fake=clock)
check('a request cut in two: after "wait" the next speech is asked about without the gate', len(a.asked) == 2 and 'continue' not in a.asked[0]['now']
      and 'cut off last time' in a.asked[1]['now'], [x['now'] for x in a.asked])

# ---- before posting ----
a = fresh(act=CALL)
clock.move(5); step(a, state([('A', 'حاضر')]), fake=clock)
check('an answer is posted and written into the class log', typed(a) == ['حاضر'] and 'ME did send_chat "حاضر" (because: test)' in a.clog.text(), (typed(a), a.clog.text()))
clock.move(5); step(a, state([('A', 'حاضر'), ('B', 'حاضر')]), fake=clock)
check('the same answer is not posted twice within 15 s', typed(a) == ['حاضر'], typed(a))
clock.move(60); step(a, state([('A', 'حاضر'), ('B', 'حاضر'), ('C', 'حاضر')]), fake=clock)
check('a later one is the model\'s call', typed(a) == ['حاضر', 'حاضر'], typed(a))


def slow(acts_by_call, chat_after):
    """The first answer comes back 30 s late, after `chat_after` appeared."""
    n = [0]
    def act(*x):
        n[0] += 1
        return acts_by_call[min(n[0], len(acts_by_call)) - 1]
    return act, n


for label, later, want in (('called off', [[{'do': 'send_chat', 'text': '401106060'}], []], []),
                           ('still wanted', [[{'do': 'send_chat', 'text': '401106060'}], [{'do': 'send_chat', 'text': '401106060'}]], ['401106060'])):
    hold = threading.Event()
    n = [0]
    def act(*x, later=later, n=n, hold=hold):
        n[0] += 1
        if n[0] == 1:
            hold.wait(10)
        return later[n[0] - 1]
    a = fresh(act=act)
    clock.move(5); step(a, state(numbers(0, 3)), settle_it=False)
    clock.move(1); a.pump(); time.sleep(0.05)
    clock.move(30); step(a, state(numbers(0, 3) + [('Teacher', 'نه الان ننویسید')]), settle_it=False)
    hold.set(); settle(a, clock)
    check('a late answer is checked again against what happened since: %s' % label, typed(a) == want and n[0] == 2
          and 'you were about to send_chat' in a.asked[1]['now'], (typed(a), n[0], [x['now'] for x in a.asked[1:]]))

a = fresh(act=[{'do': 'send_chat', 'text': '401106060'}])
a.cfg['profile']['may_share'] = []
clock.move(5); step(a, state(numbers(0, 3)), fake=clock)
check('a fact not in may_share is never posted, and the student is told', typed(a) == [] and any('did not allow' in b for _, b, _ in a.sent_notes), (typed(a), a.sent_notes))
a = fresh(act=[{'do': 'send_chat', 'text': '۴۰۱۱۰۰۳۰۱'}])
clock.move(5); step(a, state(numbers(0, 3)), fake=clock)
check('a classmate\'s or made-up student number is never posted', typed(a) == [] and any('not yours' in b for _, b, _ in a.sent_notes), (typed(a), a.sent_notes))
a = fresh(heard='بنویسید', gate=True, act=lambda *x: {'acts': [], 'wait': True} if len(x[1]) and not a.asked[1:] else [])
clock.move(5); step(a, state(), sound=True, fake=clock)
clock.move(9); settle(a, clock)
check('"wait" and then silence: asked again anyway', len(a.asked) == 2, len(a.asked))
a = fresh(gate=False); a.join_state = 'in_room'; a.joined_at = time.time()
for i in range(12):
    clock.move(55); a.listen([{'t': time.time() * 1000, 'level': 0.0, 'b64': ''}]); settle(a, clock)
check('only silence for 10 minutes: told once', len(a.sent_notes) == 1 and 'only silence' in a.sent_notes[0][1], a.sent_notes)
a = fresh(act=[{'do': 'send_chat', 'text': 'Here is my reasoning: ' + 'x' * 300}])
clock.move(5); step(a, state(numbers(0, 3)), fake=clock)
check('a run-on answer is not posted', typed(a) == [] and a.sent_notes, typed(a))
a = fresh(act=[{'do': 'send_chat', 'text': 'بله\nبله'}, {'do': 'send_chat', 'text': 'two'}, {'do': 'format_disk'}, {'do': 'chat'}, 5 and {}])
clock.move(5); step(a, state(numbers(0, 3)), fake=clock)
check('malformed actions are dropped; one chat message at most, on one line', typed(a) == ['بله بله'], typed(a))
a = fresh(act=[{'do': 'hand', 'up': True}, {'do': 'notify', 'text': 'quiz next week'}])
clock.move(5); step(a, state(numbers(0, 3)), fake=clock)
check('short action names work', [x[1] for x in a.browser.typed] == ['set_hand'] and any('quiz next week' in b for _, b, _ in a.sent_notes), (a.browser.typed, a.sent_notes))
a = fresh(act=[{'do': 'notify_student', 'message': 'کوییز هفتهٔ بعد است'}])
for i in range(3):
    clock.move(5); step(a, state(numbers(0, 3 + i)), fake=clock)
check('the same notice is sent once, not on every look', len(a.sent_notes) == 1, a.sent_notes)

# decided before a drop: asked again, nothing posted blind
hold = threading.Event(); n = [0]
def act_drop(*x):
    n[0] += 1
    if n[0] == 1:
        hold.wait(10)
        return CALL
    return []
a = fresh(act=act_drop)
clock.move(5); step(a, state(numbers(0, 3)), settle_it=False)
clock.move(1); a.pump(); time.sleep(0.05)
a.epoch += 1
hold.set(); settle(a, clock)
check('an answer from before a rejoin is not posted; it is asked again', typed(a) == [] and n[0] == 2, (typed(a), n[0]))

# ---- when a model is down ----
def down(*x, **k):
    raise Failed('x', 'no answer')

a = fresh()
a.llm.act = down
clock.move(5); step(a, state([('A', '1')]), fake=clock)
check('no deciding model: the student is told at once', len(a.sent_notes) == 1 and 'cannot reach any model that decides' in a.sent_notes[0][1], a.sent_notes)
check('and it tries again later', 'retry' in a.pending, a.pending)
clock.move(11); settle(a, clock); clock.move(11); settle(a, clock); clock.move(11); settle(a, clock)
check('told once per outage', len(a.sent_notes) == 1, a.sent_notes)
a.llm.act = lambda *x: {'acts': [], 'why': '', 'slot': 'actor', 'model': 'stub'}
clock.move(5); step(a, state([('A', '1'), ('B', '2')]), fake=clock)
check('back again: the student is told', len(a.sent_notes) == 2 and 'Working again' in a.sent_notes[1][1], a.sent_notes)

# an outage in the middle of a roll call, longer than a few retries, and nothing new in the chat afterwards
up, tries = [False], [0]
def outage(*x, **k):
    tries[0] += 1
    if not up[0]:
        raise Failed('actor: 500')
    return {'acts': [], 'why': 'x'}
a = fresh(); a.llm.act = lambda s, log, audio, now: (a.asked.append({'now': now}), outage())[1]
for i in range(1, 6):
    clock.move(3); step(a, state(numbers(0, i)), fake=clock)
for _ in range(4):
    clock.move(11); step(a, state(numbers(0, 5)), fake=clock)
seen = tries[0]; up[0] = True
clock.move(11); step(a, state(numbers(0, 5)), fake=clock)
check('a long outage: it keeps trying, and once back it is told that part went unjudged',
      seen >= 8 and tries[0] == seen + 1 and 'no model could be reached' in a.asked[-1]['now'], (seen, tries[0], a.asked[-1]['now']))
clock.move(5); step(a, state(numbers(0, 6)), fake=clock)
check('told that only once', 'no model could be reached' not in a.asked[-1]['now'], a.asked[-1]['now'])

a = fresh(gate=False)
a.llm.transcribe = down
for i in range(4):
    clock.move(9); step(a, state(), sound=True, fake=clock)
check('speech-to-text down: the student is told after it fails twice', [b for _, b, _ in a.sent_notes if 'speech-to-text' in b] and len(a.sent_notes) == 1, a.sent_notes)
check('and the deciding model listens itself every few seconds', len(a.asked) >= 2 and a.asked[-1]['audio'] and 'speech-to-text is not working' in a.asked[-1]['now'], len(a.asked))

a = fresh(heard='استاد حرف می‌زند')
a.llm.gate = down
clock.move(9); step(a, state(), sound=True, fake=clock)
check('gate down: the deciding model is asked directly', len(a.asked) == 1 and not a.sent_notes, (a.asked, a.sent_notes))
clock.move(2); step(a, state(), sound=True, fake=clock)
check('but not after every few words', len(a.asked) == 1, len(a.asked))

a = fresh()
a.llm.act = lambda *x: (_ for _ in ()).throw(Failed('actor', '402 no credit', account=True))
clock.move(5); step(a, state([('A', '1')]), fake=clock)
check('no credit: told plainly, no retry loop', len(a.sent_notes) == 1 and 'out of credit' in a.sent_notes[0][1] and 'retry' not in a.pending, (a.sent_notes, a.pending))

a = fresh(); a.join_state = 'in_room'; a.last_audio = time.time()
clock.move(100); a.pump(); a.pump()
check('no class sound for 90 s: told once', len(a.sent_notes) == 1 and 'No class sound' in a.sent_notes[0][1], a.sent_notes)

# a slow model never stops the agent from looking at the room
hold = threading.Event()
a = fresh(act=lambda *x: hold.wait(10) and [])
clock.move(5); step(a, state([('A', '1')]), settle_it=False)
clock.move(1); a.pump()
t = time.perf_counter(); step(a, state([('A', '1'), ('B', '2')]), settle_it=False); dt = time.perf_counter() - t
check('the room is still read while the model thinks', dt < 0.5 and '[B]: 2' in a.clog.text(), dt)
hold.set(); settle(a, clock)
check('and what arrived meanwhile is asked about afterwards', len(a.asked) == 2 and '[B]: 2' in a.asked[1]['log'], len(a.asked))

# ---- walked in ----
hhmm = time.strftime('%H:%M', time.localtime(time.time() - 40))
a = agent(act=[{'do': 'send_chat', 'text': '401106060'}])
rows = [(f, x, hhmm) for f, x in numbers(0, 5)]
join(a, state(rows)); step(a, state(rows), sound=True, fake=clock)
check('chat sent just before joining: asked right away, with the walk-in instructions', len(a.asked) == 1 and 'You joined a short while ago' in a.asked[0]['now']
      and '(just before I joined): 401100300' in a.asked[0]['log'], a.asked)
a = agent()
old = [(f, x, time.strftime('%H:%M', time.localtime(time.time() - 1800))) for f, x in numbers(0, 5)]
join(a, state(old)); step(a, state(old), sound=True, fake=clock)
check('an old wave is history: not asked', not a.asked and '(before I joined)' in a.clog.text(), a.asked)
hm = lambda ago: time.strftime('%H:%M', time.localtime(time.time() - ago))
a = agent(); old = [(n, x, hm(1800)) for n, x in numbers(0, 9)] + [('B', 'my power went out', hm(60))]
join(a, state(old)); clock.move(9); step(a, state(old), fake=clock)
check('an old wave with one fresh unrelated line: the model is told nobody posted a number just before the join',
      len(a.asked) == 1 and '1 different classmates wrote in the chat; 0 of them posted a number' in a.asked[0]['now'], [x['now'] for x in a.asked])

# the class log stays bounded, and keeps what the agent did
a = fresh()
a.clog.max_chars, a.clog.keep_chars = 3000, 1500
a.clog.add('me', 'ME did send_chat "x"')
for i in range(200):
    a.clog.add('speech', 'heard: ' + 'واژه ' * 8)
check('a long class is cut back, but not the agent\'s own acts', a.clog.size <= 3000 and 'ME did send_chat' in a.clog.text() and a.clog.text().startswith('(earlier'), a.clog.size)

ev = read(a.ev.dir)
clock.stop()
sys.exit(check.done())
