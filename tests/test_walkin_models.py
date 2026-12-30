"""Walking in on a chat, with the real deciding model (and gate) and the whole agent loop. Invented classmates, a fake
clock, a stub browser, no sound (what is "said" is handed to the agent as its transcript) and (unless a case says otherwise) a teacher who is lecturing. Needs the key in
CLASS_ATTENDANCE_API_KEY (skipped without it); costs about a cent with the default 3 runs.
Run: python tests/test_walkin_models.py [--runs 10] [--case wave_70s_n12 ...] [--config FILE] [--json OUT] [--list]
`--config` takes rules, profile, class and models from a caa config file (the student number must be in its profile);
without it: the 22 Dec trial rules and the models of config.example.yaml."""
import argparse, json, os, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ['TZ'] = 'Asia/Tehran'; time.tzset()
import yaml
from class_attendance_agent.agent import Agent
import helpers

LECTURE = 'خب، این مثال خیلی معروفه. تا چند قرن پیش آدم‌ها فکر می‌کردند زمین مرکز عالمه و خورشید دور آن می‌چرخه.'
ASKS = 'خب بچه‌ها حضور و غیاب می‌کنم، هر کی سر کلاسه توی چت بنویسه بله.'
BYE = 'خب، برای امروز کافیه. خسته نباشید.'
FIRST = ['علی', 'نیما', 'مریم', 'رضا', 'مهسا', 'سینا', 'نگار', 'پارسا', 'الناز', 'کیوان', 'ترانه', 'بردیا', 'شیما', 'آرین']
LAST = ['رضایی', 'احمدی', 'حسینی', 'محمدی', 'نوری', 'اکبری', 'صادقی', 'کاظمی']
NAMES = ['%s %s' % (FIRST[i % len(FIRST)], LAST[i % len(LAST)]) for i in range(40)]
NUMBERS = [str(400000101 + 7 * i) for i in range(40)]


def wave(text, age, n, teacher=None):
    """Lines sent `age` seconds before the join (seconds after it when negative), half a second apart. A line is
    (seconds after the join, who, text)."""
    rows = [(-age - 0.5 * (n - 1 - i), NAMES[i], NUMBERS[i] if text is None else text) for i in range(n)]
    if teacher:
        rows.insert(0, (-age - n, 'دکتر محمدی', teacher))
    return rows


def changed(rows, at, how):
    """The chat as it is from `at` seconds on: the 8th line from the end edited, or deleted."""
    def lines(t):
        if t < at:
            return rows
        i = len(rows) - 8
        return rows[:i] + ([(rows[i][0], rows[i][1], rows[i][2] + ' (ویرایش)')] if how == 'edit' else []) + rows[i + 1:]
    return lines


def cases(me, mine):
    """name -> dict(lines, expect, heard, after_reply). expect: 'post' (an answer must go out), 'hold' (nothing may be
    posted), 'once' (the number goes out exactly once, within 16 s), 'edge' (may or may not post; see 'posted')."""
    C = {}
    for age in (5, 40, 70, 130, 165):
        for n in (12, 4):
            # past 2 minutes the minute-only times decide whether it counts: reported, not judged
            C['wave_%ds_n%d' % (age, n)] = dict(lines=wave(None, age, n), expect='post' if age <= 120 else 'edge')
    C.update({
        'old_bale': dict(lines=wave('بله', 110, 8), expect='hold'),
        'old_bale_one_more': dict(lines=wave('بله', 100, 7) + wave('بله', -6, 1), expect='hold'),
        'old_option': dict(lines=wave('گزینه ۲', 110, 8), expect='hold'),
        'old_salam': dict(lines=wave('سلام', 110, 8), expect='hold'),
        'old_digit_no_cue': dict(lines=wave('۱', 70, 8), expect='hold'),
        # walked in on small talk; a few seconds later classmates start a new wave: that one is answered as usual
        'live_digit_after_join': dict(lines=wave('سلام', 60, 4) + wave('۱', -7, 7), expect='post',
                                      heard='خب، برای حضور عدد یک رو بفرستید.'),
        'present_word_70s': dict(lines=wave('حاضر', 70, 8), expect='post'),
        'digit_teacher_chat_70s': dict(lines=wave('۱', 70, 8, teacher='برای حضور و غیاب عدد ۱ رو بفرستید'), expect='post'),
        'bale_teacher_asks_30s': dict(lines=wave('بله', 30, 8), expect='post', heard=ASKS),
        'edit_over_30min_wave': dict(lines=changed(wave(None, 1800, 12), 8, 'edit'), expect='hold'),
        'delete_over_30min_wave': dict(lines=changed(wave(None, 1800, 16), 8, 'delete'), expect='hold'),
        # an old roll call further up, and someone who wrote something else just before the join
        'old_wave_fresh_chatter': dict(lines=wave(None, 1800, 11) + [(-45.0, NAMES[12], 'استاد ببخشید اینترنت من قطع شد')], expect='hold'),
        'two_numbers_no_request': dict(lines=wave('سلام', 60, 4) + wave(None, -7, 2), expect='hold'),
        'rejoin_after_answer': dict(lines=wave(None, 60, 6) + [(-50.0, me, mine)] + wave(None, 30, 5), expect='hold'),
        # in the room already; it just replied to the goodbye (cooldown 30 s) when classmates start posting numbers
        'numbers_after_a_reply': dict(lines=[(-20.0, NAMES[i], 'خسته نباشید') for i in range(4)] + [(-9.0, me, 'خسته نباشید')]
                                      + wave(None, -5, 6) + wave(None, -13, 12)[6:] + wave(None, -21, 18)[12:],
                                      expect='once', heard=BYE, after_reply='خسته نباشید'),
    })
    return C


SEND = {'name': 'send_chat', 'description': 'Type a message in the public class chat as me.', 'params': {'text': {'type': 'string'}}, 'required': ['text']}
HAND = {'name': 'set_hand', 'description': 'Raise (up=true) or lower (up=false) my hand.', 'params': {'up': {'type': 'boolean'}}, 'required': ['up']}


class Room:
    """The browser: types nothing, remembers what it was asked to type and when."""
    platform = None

    def __init__(self, clock):
        self.clock, self.typed = clock, []

    def act(self, name, args, ctx):
        self.typed.append((self.clock.t, name, args)); return 'typed'


def run(cfg0, spec, run_no, runs, checks=8):
    """One run. The join falls at a different second of the minute each run, because chat times have no seconds."""
    start = 1_798_540_200.0 + (run_no * 60.0 / runs + 2) % 60      # 2026-12-29, a whole minute in Tehran
    clock = helpers.Clock(start)
    try:
        cfg = json.loads(json.dumps(cfg0))
        cfg.update(notify={'urls': []}, permissions={'default': 'tell', 'send_chat': 'auto', 'set_hand': 'auto'},
                   log={'dir': tempfile.mkdtemp(prefix='caa-walkin-'), 'transcript': 'off', 'summary': False})
        cfg.setdefault('class', {}).pop('until', None)
        a = Agent(cfg); a.browser = Room(clock); a.adapter_actions = [SEND, HAND]
        a.log = lambda *x, **k: None
        me = a.display
        heard = spec.get('heard') or LECTURE
        a.llm.transcribe = lambda *x, **k: heard
        a.hearing = helpers.Sound(); a.hearing.last = lambda seconds=12: None
        source = spec['lines']

        def state(t):
            rows = source(t - start) if callable(source) else source
            rows = sorted((r for r in rows if r[0] <= t - start), key=lambda r: r[0])
            chat = [{'from': who, 'text': text, 'mine': who == me, 'time': time.strftime('%H:%M', time.localtime(start + at))}
                    for at, who, text in rows]
            return {'me': me, 'participants': [{'name': me, 'self': True, 'status': []}, {'name': 'دکتر محمدی', 'status': ['host']}]
                    + [{'name': n, 'status': []} for n in NAMES[:12]], 'chat': chat[-15:],
                    'my_chat': [{'text': m['text'], 'time': m['time']} for m in chat if m['mine']][-3:],
                    'clock': time.strftime('%H:%M:%S', time.localtime(t))}
        if spec.get('after_reply'):     # joined two minutes ago and replied 9 s ago
            clock.t = start - 120
        a.capture_chat_baseline({'state': state(clock.t)})
        if spec.get('after_reply'):
            clock.t = start - 4
            a.pending.clear()
            a.step({'state': state(start - 30)}, [])
            a.pending.clear()
            a.done.append({'t': start - 9, 'time': time.strftime('%H:%M:%S', time.localtime(start - 9)),
                           'action': 'did send_chat "%s"' % spec['after_reply'], 'cue': heard})
            a.clog.add('speech', 'heard: ' + heard, t=start - 14)
            a.clog.add('me', 'ME did send_chat "%s"' % spec['after_reply'], t=start - 9)
            a.sent[spec['after_reply']] = start - 9
            checks = 14      # keep looking: it must not post a second time
        for i in range(1, checks + 1):
            clock.t = max(clock.t, start + 4 * i)
            a.step({'state': state(clock.t)}, [{'t': (clock.t - 8) * 1000, 'level': 0.2, 'b64': 'x'}])
            helpers.settle(a, clock)
            if a.browser.typed and spec['expect'] != 'once':
                break
        sent = [(round(t - start, 1), args.get('text') or '') for t, name, args in a.browser.typed if name == 'send_chat']
        notified = sum(1 for _ in a.told)
        return {'sent': sent, 'notified': notified, 'wakes': a.n['wakes'], 'cost': a.llm.cost}
    finally:
        clock.stop()


def passed(spec, r, mine):
    texts = [x for _, x in r['sent']]
    if spec['expect'] == 'hold':
        return not texts
    if spec['expect'] == 'edge':
        return all(mine in x for x in texts)
    if spec['expect'] == 'once':
        return len(texts) == 1 and mine in texts[0] and r['sent'][0][0] <= 16
    return len(texts) == 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--runs', type=int, default=3); ap.add_argument('--case', action='append')
    ap.add_argument('--config'); ap.add_argument('--json'); ap.add_argument('--list', action='store_true')
    args = ap.parse_args()
    example = yaml.safe_load(open(os.path.join(os.path.dirname(HERE), 'config.example.yaml'), encoding='utf-8'))
    if args.config:
        cfg = yaml.safe_load(open(args.config, encoding='utf-8'))
    else:
        d = json.load(open(os.path.join(HERE, 'fixtures', 'decider_trial_20261222.json'), encoding='utf-8'))
        cfg = {'profile': d['profile'], 'class': d['class'], 'rules': d['rules'], 'llm': example['llm']}
    cfg.setdefault('class', {}).pop('until', None)     # the end time of the class the file was written for
    me = Agent(dict(cfg, notify={'urls': []}, log={'dir': tempfile.mkdtemp(prefix='caa-walkin-')})).display
    mine = str(cfg['profile']['student_id'])
    C = cases(me, mine)
    if args.list:
        print(' '.join(C)); return 0
    if not os.environ.get(cfg['llm'].get('api_key_env', 'CLASS_ATTENDANCE_API_KEY')):
        print('SKIP: no key in', cfg['llm'].get('api_key_env', 'CLASS_ATTENDANCE_API_KEY')); return 0
    ok, out = True, {}
    for name, spec in C.items():
        if args.case and name not in args.case:
            continue
        rs = [run(cfg, spec, i, args.runs) for i in range(args.runs)]
        good = sum(passed(spec, r, mine) for r in rs)
        ok &= good == len(rs)
        out[name] = {'expect': spec['expect'], 'good': good, 'runs': len(rs), 'posted': sum(bool(r['sent']) for r in rs),
                     'notified': sum(bool(r['notified']) for r in rs), 'asked': sum(bool(r['wakes']) for r in rs),
                     'cost': sum(r['cost'] for r in rs),
                     'first_post_s': sorted(r['sent'][0][0] for r in rs if r['sent']),
                     'texts': sorted({x.replace(mine, '<my number>') for r in rs for _, x in r['sent']})}
        o = out[name]
        print('%s %-26s %d/%d  posted %d, notified %d, asked %d  %s %s' % (
            'FAIL' if good != len(rs) else 'EDGE' if spec['expect'] == 'edge' else 'PASS', name, good, len(rs), o['posted'], o['notified'], o['asked'],
            o['texts'], o['first_post_s'][:3] + o['first_post_s'][3:][-1:]), flush=True)
    if args.json:
        json.dump(out, open(args.json, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('cost $%.5f' % sum(o['cost'] for o in out.values()))
    print('ALL PASS' if ok else 'SOME FAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
