"""Chat send times: reading them in any timezone and past midnight, and what a (re)join does with them. The models are
stubbed; no network. Run: python tests/test_chat_times.py   (the Skyroom part needs playwright and Chrome)
Cases: walking in on a roll call, walking in long after one, rejoining after having answered, a page that shows no
times, a browser in another timezone than caa, and midnight."""
import json, os, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
from class_attendance_agent import platforms, browser as browser_mod, timeline as TL
import helpers
from class_attendance_agent.agent import Agent, align_chat, fmt_chat_item
from class_attendance_agent.browser import RECORDER, TICK
from class_attendance_agent.chattime import time_of_day, sent_times
from class_attendance_agent.events import read

ok = True
def check(name, cond, got=None):
    global ok
    ok &= bool(cond); print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  got: %r' % (got,)))


# ---- reading the shown time ----
for shown, want in [('۱۳:۳۸', 13 * 3600 + 38 * 60), ('13:38', 49080), ('13:38:05', 49085), ('١٣:٣٨', 49080),
                    ('01:38 PM', 49080), ('1:38\u202fpm', 49080), ('\u200f۱:۳۸ ب.ظ.', 49080), ('12:05 AM', 300),
                    ('12:05 PM', 43500), ('۰۰:۰۵', 300), ('', None), (None, None), ('2 min ago', None),
                    ('25:00', None), ('13:38 PM', None), ('401101234', None)]:
    check('time_of_day %r' % shown, time_of_day(shown) == want, time_of_day(shown))

NOW = 1_800_000_000.0
def ages(shown, clock):
    return [None if s is None else round((NOW - s) / 60, 1) for s in sent_times(shown, clock, NOW)]
check('ages against the browser clock', ages(['12:10', '12:38', '12:39'], '12:40:00') == [30.0, 2.0, 1.0], ages(['12:10', '12:38', '12:39'], '12:40:00'))
check('no clock: nothing is read (the timezone is unknown)', ages(['12:39'], None) == [None])
check('unreadable lines are None, the rest still read', ages(['', '12:39', 'now'], '12:40:00') == [None, 1.0, None], ages(['', '12:39', 'now'], '12:40:00'))
check('past midnight: 23:59 read at 00:01 is 2 minutes old', ages(['۲۳:۵۹', '۰۰:۰۰'], '00:01:00') == [2.0, 1.0], ages(['۲۳:۵۹', '۰۰:۰۰'], '00:01:00'))
check('a minute a little ahead of the clock is now, not yesterday', ages(['12:41'], '12:40:10') == [0.0], ages(['12:41'], '12:40:10'))
check('a time well ahead of the clock is from yesterday', ages(['18:00'], '12:00:00') == [1080.0], ages(['18:00'], '12:00:00'))
check('a line cannot be newer than the one after it: an earlier day', ages(['12:39', '09:00'], '12:40:00') == [1441.0, 220.0], ages(['12:39', '09:00'], '12:40:00'))


def agent(**cfg_agent):
    a = helpers.agent(Agent_cfg(cfg_agent), gate=False)
    return a


def Agent_cfg(cfg_agent):
    return {'profile': {'name': 'Sara Karimi', 'display_name': 'Sara Karimi'}, 'class': {}, 'agent': cfg_agent,
            'llm': {'models': {}}, 'notify': {'urls': []}, 'permissions': {'default': 'auto'},
            'log': {'dir': tempfile.mkdtemp(prefix='caa-times-'), 'transcript': 'off', 'summary': False}}


def state(chat, clock='12:40:00', my_chat=None):
    st = {'me': 'Sara Karimi', 'participants': [{'name': 'Sara Karimi', 'self': True, 'status': []}],
          'chat': [{'from': f, 'text': x, 'mine': f == 'Sara Karimi', **({'time': t} if t else {})} for f, x, t in chat]}
    if clock:
        st['clock'] = clock
    if my_chat:
        st['my_chat'] = [{'text': x, 'time': t} for x, t in my_chat]
    return {'state': st, 'c': [{'t': time.time() * 1000, 'level': 0.2, 'b64': ''}]}


def first_check(a, d):
    """Join on `d` and look once: what the deciding model was given."""
    a.asked.clear()
    helpers.join(a, d['state'])
    a.step(d, d['c'])
    helpers.settle(a)
    return a.asked


def wave(t, n=3):
    return [('Student %d' % i, str(401100100 + i), t) for i in range(n)]


def lines(a, part='chat ['):
    return [l for _, _, l in a.clog.entries if part in l]


# ---- walking in on a roll call ----
a = agent(); s = first_check(a, state(wave('12:39', 4)))
check('mid roll call: the deciding model is asked on the first look', len(s) == 1, s)
now = s[0]['now']
check('mid roll call: chat lines carry the time they were sent and that it was just before joining',
      len(lines(a)) == 4 and all('(just before I joined)' in l and len(l.split()[0]) == 5 for l in lines(a)), lines(a))
check('mid roll call: told when it joined, and given the walk-in instructions', 'You joined a short while ago' in now and 'you just joined' in now, now)
check('mid roll call: told how many posted numbers', '4 different people' in now, now)
ev = [e for e in read(a.ev.dir) if e['kind'] == 'chat']
check('mid roll call: events keep history and carry sent', len(ev) == 4 and all(e['history'] and 40 <= e['t'] - e['sent'] <= 100 for e in ev), ev)
check('the walk-in instructions are not in the system prompt (it stays the same all class)', 'You joined a short while ago' not in s[0]['system'])

# a message that lands between joining and the first look is new, not history
a = agent(); helpers.join(a, state(wave('12:10', 3))['state'])
a.step(state(wave('12:10', 3) + [('Late Student', '401100999', '12:40')]), [])
helpers.settle(a)
check('a message between the join and the first look is new, the old wave is not',
      len(a.asked) == 1 and 'chat [Late Student]: 401100999' in a.asked[0]['log'] and 'new chat lines' in a.asked[0]['now'], a.asked)

# ---- walking in long after one ----
a = agent(); s = first_check(a, state(wave('12:10', 5)))
check('old wave (30 min): not asked', s == [], s)
check('old wave: history with its real time, not recent', len(lines(a)) == 5 and all('(before I joined)' in l for l in lines(a)), lines(a))
a = agent(join_recent_s=0); s = first_check(a, state(wave('12:39', 4)))
check('join_recent_s 0 turns it off', s == [], s)
a = agent(); s = first_check(a, state(wave('12:36', 4)))
check('a wave 4 minutes old is over', s == [], s)

# ---- rejoining after having answered ----
a = agent()
first_check(a, state(wave('12:39', 3)))
a.done.append({'t': time.time(), 'time': '12:40:05', 'action': 'did send_chat "401106060"', 'cue': 'chat'})
a.clog.add('me', 'ME did send_chat "401106060"')
a.chat_baseline = True; a.epoch += 1      # what rejoin() does
s = first_check(a, state(wave('12:39', 3) + [('Sara Karimi', '401106060', '12:40')] + wave('12:40', 2)))
check('rejoin: the recent chat is looked at', len(s) == 1, s)
check('rejoin: the model sees my answer, in the chat and as something I did',
      'chat [me] (just before I joined): 401106060' in s[0]['log'] and 'ME did send_chat "401106060"' in s[0]['log']
      and 'My own recent chat messages: "401106060"' in s[0]['now'], s[0])
# my own answer from before this run, pushed out of the last 15 by the others
a = agent(); s = first_check(a, state(wave('12:39', 15), my_chat=[('401106060', '12:38')]))
check('answer pushed out of the visible chat is still given to the model', 'My own recent chat messages: "401106060" 2m' in s[0]['now'], s[0]['now'])
check('and is never counted as something this run did', a.done == [] and 'ME did' not in s[0]['log'], a.done)

# ---- a page that shows no times ----
a = agent(); s = first_check(a, state([(f, x, None) for f, x, _ in wave('12:39', 4)], clock=None))
items = [fmt_chat_item(e, time.time(), 180) for e in a.chat_seen]
check('no times: history is "before join", nothing is new, not asked',
      all(x == {'from': x['from'], 'text': x['text'], 'history': True, 'time': 'before join'} for x in items)
      and s == [] and all('(before I joined)' in l for l in lines(a)), (items, s))
check('no times: no sent in the events', all('sent' not in e for e in read(a.ev.dir) if e['kind'] == 'chat'))
a = agent(); s = first_check(a, state(wave('12:39', 4), clock=None))
check('times but no clock: treated as no times', s == [] and all('sent' not in e for e in a.chat_seen), a.chat_seen)


# ---- a line edited or deleted: the other lines stay what they were ----
def old_chat(n=15):
    return [('Student %d' % i, str(401100200 + i), False, 1000.0 + i) for i in range(n)]


def after(change, history=True):
    before = old_chat()
    m, _ = align_chat([], [], before, 3000.0, is_baseline=history)
    now = change(list(before))
    m2, added = align_chat(before, m, now, 3004.0)
    return now, m2, added, TL.new_msgs([x[:2] for x in before], [x[:2] for x in now])


def edit_line(i):
    return lambda c: c[:i] + [(c[i][0], 'changed', False, c[i][3])] + c[i + 1:]


def delete_line(i):   # the line deleted leaves room for an older one at the top
    return lambda c: [('Early', 'hello', False, 990.0)] + c[:i] + c[i + 1:]


for i in (0, 7, 14):
    cur, m, added, new = after(edit_line(i))
    check('edit of line %d: all 15 stay history, only it is logged, as edited' % i,
          len(m) == 15 and all(e['history'] for e in m) and m[i]['text'] == 'changed' and len(added) == 1 and added[0].get('edited'), (added, m[i]))
    cur, m, added, new = after(delete_line(i))
    check('delete of line %d: all history, only the older line comes into view' % i,
          len(m) == 15 and all(e['history'] for e in m) and [e['text'] for e in added] == ['hello'], added)
    check('delete of line %d: the timeline shows nothing new' % i, new == [], new)
cur, m, added, new = after(edit_line(7), history=False)
check('edit of a line seen arriving keeps when it was seen', m[7]['t'] == 3000.0 and not m[7]['history'], m[7])
cur, m, added, new = after(lambda c: edit_line(3)(c)[5:] + [('New %d' % i, 'x%d' % i, False, 3003.0) for i in range(5)])
check('new lines in the same tick as an edit are new', [e['text'] for e in added if not e['history']] == ['x0', 'x1', 'x2', 'x3', 'x4']
      and len(new) == 5, (added, new))
again = [(f, x, mine, 3003.0) for f, x, mine, _ in old_chat()]
again = [again[i] for i in (7, 2, 11, 0, 13, 5, 9, 14, 1, 8, 3, 12, 6, 10, 4)]     # a second roll call, another order
cur, m, added, new = after(lambda c: again)
check('the same words again from a whole new wave are new', len(added) == 15 and not any(e['history'] for e in m), (len(added), new))

# a wrong browser clock must not age a line that was seen arriving
m, _ = align_chat([('A', 'x', False, 900.0)], [{'from': 'A', 'text': 'x', 'mine': False, 't': 1800.0, 'history': False}],
                  [('A', 'x', False, 900.0), ('B', 'y', False, 1700.0)], 1900.0)
check('clock 200 s slow: the new line is aged from when it was seen', fmt_chat_item(m[1], 1900.0)['age'] == '-0s', fmt_chat_item(m[1], 1900.0))

# the edge of the window: recent is measured from the join, so a line logged a few seconds later is still recent
a = agent(); t = time.time(); a.joined_at = t - 10
for name, age in (('old', 190), ('edge', 175)):
    a.log_chat({'from': name, 'text': 'x', 'mine': False, 'history': True, 't': None, 'sent': a.joined_at - age})
check('recent is measured from the join', ['just before' in l for l in lines(a)] == [False, True], lines(a))

# a line first seen long after it was sent (the list re-aligned) keeps its real age
m, _ = align_chat([], [], [('A', 'x', False, 1000.0)], 1900.0)
check('a late-seen line (no earlier line to place it by) shows when it was sent', fmt_chat_item(m[0], 1900.0)['age'] == '-15m', fmt_chat_item(m[0], 1900.0))
m, _ = align_chat([], [], [('A', 'x', False, 1890.0)], 1900.0)
check('a live line keeps the second it was seen', fmt_chat_item(m[0], 1902.0)['age'] == '-2s', fmt_chat_item(m[0], 1902.0))


# ---- the real Skyroom adapter, in a browser in another timezone than caa ----
def skyroom():
    from playwright.sync_api import sync_playwright
    from test_skyroom import serve
    srv = serve(); base = 'http://127.0.0.1:%d/ch/' % srv.server_address[1]
    plat = next(p for p in platforms.available() if p['name'] == 'skyroom')
    zone = os.environ.get('TZ')
    os.environ['TZ'] = 'Asia/Tehran'; time.tzset()
    try:
        with sync_playwright() as pw:
            try:
                b = pw.chromium.launch(channel='chrome', headless=True)
            except Exception:
                b = pw.chromium.launch(headless=True)
            for browser_tz in ('America/Los_Angeles', 'Asia/Tokyo'):
                for room, mins in (('rollcall', 1), ('oldwave', 30), ('answered', 1)):
                    ctx = b.new_context(timezone_id=browser_tz); page = ctx.new_page(); page.goto(base + room + '/')
                    platforms.join_skyroom(page, 'Sara Karimi', lambda m: None, 30)
                    page.evaluate('() => { ' + open(plat['path'], encoding='utf-8').read() + '\n}'); page.evaluate(RECORDER)
                    st = json.loads(page.evaluate(TICK))['state']
                    a = agent(); helpers.join(a, st)
                    got = [(time.time() - e['sent']) for e in a.chat_seen]
                    name = '%s, browser in %s' % (room, browser_tz.split('/')[1])
                    check(name + ': ages right though caa is in Tehran', len(got) == 15 and all(mins * 60 - 1 <= g <= mins * 60 + 75 for g in got), got[:3])   # a minute of rounding, plus the run
                    check(name + ': time stripped from the text', st['chat'][-1]['text'] == '401100119', st['chat'][-1])
                    if room == 'answered':
                        check(name + ': my answer found beyond the last 15', [t for t, _ in a.my_chat] == ['401100009'] and not any(m['mine'] for m in st['chat']), (a.my_chat, st.get('my_chat')))
                    recent = 'joined' in a.pending
                    check(name + (': old, not looked at' if room == 'oldwave' else ': looked at as recent'), recent == (room != 'oldwave'), a.pending)
                    ctx.close()
            b.close()
    finally:
        if zone is None:
            os.environ.pop('TZ', None)
        else:
            os.environ['TZ'] = zone
        time.tzset(); srv.shutdown()


skyroom()
print('ALL PASS' if ok else 'SOME FAILED')
sys.exit(0 if ok else 1)
