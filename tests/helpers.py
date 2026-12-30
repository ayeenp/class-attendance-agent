"""Shared stubs for the offline tests: a room that records what is typed, sound that needs no ffmpeg, scripted models and
a clock the test moves itself."""
import concurrent.futures as cf, os, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from class_attendance_agent.agent import Agent

REAL_TIME = time.time
SEND = {'name': 'send_chat', 'description': 'Type a message in the public class chat as me.', 'params': {'text': {'type': 'string'}}, 'required': ['text']}
HAND = {'name': 'set_hand', 'description': 'Raise (up=true) or lower (up=false) my hand.', 'params': {'up': {'type': 'boolean'}}, 'required': ['up']}
ME = 'Sara Karimi'


class Clock:
    """time.time() for the test: stands still until moved."""

    def __init__(self, t=1_800_000_000.0):
        self.t = t
        time.time = lambda: self.t

    def move(self, s):
        self.t += s

    def stop(self):
        time.time = REAL_TIME


class Room:
    platform = None

    def __init__(self):
        self.typed = []

    def act(self, name, args, ctx):
        self.typed.append((time.time(), name, dict(args)))
        return 'typed'

    def fix_name(self, *a, **k):
        return 'cannot: test'


class Sound:
    """In place of hearing.Hearing: every window is one piece to transcribe, and there is always something to hear."""

    def add(self, w):
        return [{'start': time.time() - 4, 'end': time.time(), 'b64': w.get('b64', ''), 'format': 'ogg', 'level': w.get('level', 1)}]

    def last(self, seconds=12):
        return ('AAAA', 'ogg')

    def flush(self):
        return []


def config(**over):
    cfg = {'profile': {'name': ME, 'display_name': ME, 'student_id': '401106060', 'may_share': ['student_id']}, 'class': {},
           'llm': {'models': {}}, 'notify': {'urls': []}, 'permissions': {'default': 'tell', 'send_chat': 'auto', 'set_hand': 'auto'},
           'agent': {'gate': True, 'decide_audio_s': 20},     # the optional parts on, so they stay tested
           'log': {'dir': tempfile.mkdtemp(prefix='caa-test-'), 'transcript': 'all', 'summary': False}}
    for k, v in over.items():
        cfg[k] = dict(cfg.get(k) or {}, **v) if isinstance(v, dict) and k != 'llm' else v
    return cfg


def agent(cfg=None, heard='', gate=False, act=None, **over):
    """An agent in the room with stub models. `heard`, `gate` and `act` may be values or functions; `act` gets
    (system, log, audio, now) and returns the acts list, a whole decision dict, or raises."""
    a = Agent(cfg or config(**over))
    a.browser = Room(); a.adapter_actions = [SEND, HAND]; a.hearing = Sound(); a.join_state = None
    a.sent_notes = []
    a.send = lambda title, body, about: a.sent_notes.append((title, body, about)) or True
    a.asked, a.gated = [], []

    def transcribe(*x, **k):
        return heard() if callable(heard) else heard

    def do_gate(system, log, newest):
        a.gated.append((log, newest))
        return gate(log, newest) if callable(gate) else gate

    def do_act(system, log, audio, now):
        a.asked.append({'system': system, 'log': log, 'audio': audio, 'now': now})
        d = act(system, log, audio, now) if callable(act) else (act or [])
        d = d if isinstance(d, dict) else {'acts': d, 'why': 'test'}
        return dict({'acts': [], 'why': '', 'model': 'stub', 'slot': 'actor', 'reasoning': None}, **d)
    a.llm.transcribe, a.llm.gate, a.llm.act = transcribe, do_gate, do_act
    return a


def state(chat=(), clock=None, me=ME, people=(), notes='', my_status=()):
    """An adapter tick's state. chat rows are (from, text) or (from, text, 'HH:MM')."""
    st = {'me': me, 'participants': [{'name': me, 'self': True, 'status': list(my_status)}] + list(people), 'notes': notes,
          'chat': [dict({'from': r[0], 'text': r[1], 'mine': r[0] == me}, **({'time': r[2]} if len(r) > 2 and r[2] else {})) for r in chat][-15:]}
    st['clock'] = clock or time.strftime('%H:%M:%S', time.localtime(time.time()))
    return st


def join(a, st):
    a.capture_chat_baseline({'state': st})
    a.join_state = 'in_room'


def step(a, st, sound=False, settle_it=True, fake=None):
    a.step({'state': st}, [{'t': time.time() * 1000, 'level': 0.2, 'b64': 'x'}] if sound else [])
    if settle_it:
        settle(a, fake)


def settle(a, fake=None, limit=40):
    """Run the background work to the end. With a Clock, time is moved past the short merge delays."""
    end = REAL_TIME() + limit
    while REAL_TIME() < end:
        a.pump()
        running = [f for f in a.running() if not f.done()]
        if running:
            cf.wait(running, timeout=0.05, return_when=cf.FIRST_COMPLETED)
            continue
        due = [t for t in a.pending.values() if t - time.time() <= 1]
        if a.ungated and not (a.asr_jobs or a.gate_job or a.act_job):     # an unfinished sentence waits for its next piece
            if fake:
                fake.move(5)
            else:
                a.ungated_at = 0
            continue
        if a.asr_jobs or a.gate_job or a.ungated or a.act_job:
            continue
        if not due:
            return
        if fake:
            fake.move(max(0, min(due) - time.time()) + 0.01)
        else:
            time.sleep(0.05)


def typed(a):
    return [args.get('text') for _, name, args in a.browser.typed if name == 'send_chat']


class Checks:
    def __init__(self):
        self.ok = True

    def __call__(self, name, cond, got=None):
        self.ok &= bool(cond)
        print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  got: %r' % (got,)))

    def done(self):
        print('ALL PASS' if self.ok else 'SOME FAILED')
        return 0 if self.ok else 1
