"""Skyroom join helper and rejoin against the offline fixture (tests/fixtures/skyroom). No network, no models.
Run: python tests/test_skyroom.py   (needs playwright and Chrome or `python -m playwright install chromium`)
Checks: the guest name is typed into Skyroom's hidden nickname field (shift-click on Guest), over the name of a past
visit; a guest stuck in the queue after the teacher arrives gets in by opening the room again; a full agent run
that drops out of the room ("Reload the page") enters again by itself; Skyroom's in-room name dialog is filled when
the version has no nickname field; a guest shown under an old name renames through its own row; and with someone else
in the room under the student's own name, the agent finds itself by Skyroom's own markers (my-user, my-chat-msg),
never by name, and warns about the namesake."""
import functools, http.server, json, os, re, sys, tempfile, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from playwright.sync_api import sync_playwright
from class_attendance_agent import platforms, browser as browser_mod
from class_attendance_agent.browser import RECORDER, TICK, RUN
from class_attendance_agent.agent import Agent
from class_attendance_agent.events import read

FIX = os.path.join(HERE, 'fixtures', 'skyroom')
NAME = 'سارا کریمی'
OLD = 'Old Name'   # what Skyroom remembers from an earlier visit


def serve():
    class Room(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
        def translate_path(self, path):   # every /ch/<room>/ is the same page; the room name picks the case
            return os.path.join(FIX, 'index.html')
    s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Room, directory=FIX))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def main():
    srv = serve(); base = 'http://127.0.0.1:%d/ch/' % srv.server_address[1]
    ok = True
    def check(name, cond, got=None):
        nonlocal ok
        ok &= bool(cond); print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  got: %r' % (got,)))
    with sync_playwright() as pw:
        kw = dict(headless=True)
        try:
            b = pw.chromium.launch(channel='chrome', **kw)
        except Exception:
            b = pw.chromium.launch(**kw)

        # 1. guest name: typed into the hidden field, replacing the one Skyroom remembers
        ctx = b.new_context(); ctx.add_init_script("localStorage.setItem('nickname', %s)" % json.dumps(OLD))
        page = ctx.new_page(); page.goto(base + 'normal/')
        plat = platforms.resolve('auto', page.url, page)
        check('Skyroom adapter picked by URL', plat and plat['name'] == 'skyroom', plat)
        check('Skyroom rejoins after 180 s of socket silence', plat and plat['rejoin_silence'] == 180, plat)
        logs = []
        r = platforms.join_skyroom(page, NAME, logs.append, 30)
        print('   join log:', logs)
        check('joined', r == 'joined', r)
        check('waited in the queue', any('waiting in the queue' in m for m in logs), logs)
        check('entered once, under the student\'s name', page.evaluate('__fake.joins') == [NAME], page.evaluate('__fake.joins'))
        check('logged the name the room shows', ('Skyroom: in the room as "%s"' % NAME) in logs, logs)
        ctx.close()

        # 2. queue: guests waiting when the teacher arrives are never let in; opening the room again gets in
        ctx = b.new_context(); page = ctx.new_page(); page.goto(base + 'stuck/')
        logs = []
        r = platforms.join_skyroom(page, NAME, logs.append, 10, queue_recheck_s=0)
        check('without a recheck it stays stuck in the queue', r == 'timeout', r)
        logs = []
        r = platforms.join_skyroom(page, NAME, logs.append, 40, url=base + 'stuck/', queue_recheck_s=4)
        print('   join log:', logs)
        check('with a recheck it gets in', r == 'joined', r)
        check('logged the recheck', any('still in the queue' in m for m in logs), logs)
        ctx.close()

        # 3. a version without the nickname field: enters as "user-89185", then Skyroom's own name dialog in the room
        ctx = b.new_context(); page = ctx.new_page(); page.goto(base + 'noname/')
        logs = []
        r = platforms.join_skyroom(page, NAME, logs.append, 30)
        print('   join log:', logs)
        check('noname: joined under the display name', r == 'joined', r)
        check('noname: entered first under Skyroom\'s made-up name', page.evaluate('__fake.joins') == ['user-89185'], page.evaluate('__fake.joins'))
        check('noname: filled the in-room name dialog', page.evaluate('__fake.renames') == [NAME] and any('typed the name in the room' in m for m in logs), (page.evaluate('__fake.renames'), logs))
        check('noname: the room shows the display name', page.evaluate(platforms.SKY_ME) == NAME, page.evaluate(platforms.SKY_ME))
        ctx.close()

        # 4. entered under an old saved name and no dialog: renames through its own row in the participant list
        ctx = b.new_context(); ctx.add_init_script("localStorage.setItem('nickname', %s)" % json.dumps(OLD))
        page = ctx.new_page(); page.goto(base + 'rename/')
        logs = []
        r = platforms.join_skyroom(page, NAME, logs.append, 40)
        print('   join log:', logs)
        check('rename: joined under the display name', r == 'joined', r)
        check('rename: renamed itself from the old name', page.evaluate('__fake.joins') == [OLD] and page.evaluate('__fake.renames') == [NAME], (page.evaluate('__fake.joins'), page.evaluate('__fake.renames')))
        check('rename: logged the change', any('changed the name' in m for m in logs), logs)
        ctx.close()

        # 5. a namesake in the room: self found by Skyroom's markers, chat mine flags, never by name
        ctx = b.new_context(); page = ctx.new_page(); page.goto(base + 'samename/')
        logs = []
        r = platforms.join_skyroom(page, NAME, logs.append, 30)
        check('samename: joined', r == 'joined', r)
        page.evaluate('() => { ' + open(plat['path'], encoding='utf-8').read() + '\n}'); page.evaluate(RECORDER)
        tick = lambda: json.loads(page.evaluate(TICK))['state']
        st = tick()
        rows = [p for p in st['participants'] if p['name'] == NAME]
        check('samename: two participants with my name, one marked mine', len(rows) == 2 and [p['self'] for p in rows].count(True) == 1, st['participants'])
        check('samename: me from the marker', st['me'] == NAME, st['me'])
        twin = [m for m in st['chat'] if m['text'] == 'سلام استاد']
        check('samename: the namesake\'s message is not mine', twin and twin[0]['mine'] is False and twin[0]['from'] == NAME, st['chat'])
        res = json.loads(page.evaluate(RUN, ['send_chat', {'text': 'بله'}, {'me': NAME}]))
        page.keyboard.insert_text(res['keyboard']['text']); page.keyboard.press('Enter'); time.sleep(0.4)
        last = tick()['chat'][-1]
        sent = last.pop('time', '')
        check('samename: my own message has the time Skyroom shows', re.fullmatch(r'[۰-۹]{2}:[۰-۹]{2}', sent), sent)
        check('samename: my own message is mine (my-chat-msg), text without the time', last == {'from': NAME, 'text': 'بله', 'mine': True, 'uid': '89185'}, last)
        check('samename: my user id from my own message', tick()['my_id'] == '89185', tick().get('my_id'))
        ctx.close()
        b.close()

    # 3. a whole agent run (models stubbed) that drops out of the room and enters again by itself
    browser_mod.PROFILE = tempfile.mkdtemp(prefix='caa-skyroom-profile-')
    cfg = {'profile': {'name': NAME, 'display_name': NAME},
           'class': {'url': base + 'drop/', 'language': 'Persian', 'headless': True, 'join_timeout_min': 1},
           'permissions': {'default': 'tell'}, 'llm': {'models': {}}, 'notify': {'urls': []},
           'log': {'dir': tempfile.mkdtemp(prefix='caa-skyroom-'), 'transcript': 'off', 'summary': False}}
    a = Agent(cfg)
    a.llm.transcribe = lambda *x, **k: ''
    a.llm.gate = lambda *x, **k: False
    a.llm.act = lambda *x, **k: {'acts': []}
    a.end = time.time() + 35
    a.run()
    ev = read(a.ev.dir)
    joins = [e['state'] for e in ev if e['kind'] == 'join']
    notes = [e.get('text', '') for e in ev if e['kind'] == 'note']
    print('   join states:', joins)
    check('noticed the drop', any(t.startswith('out of the room: Skyroom asks to reload') for t in notes), notes)
    check('in the room, rejoined, in the room again', 'rejoining' in joins and 'in_room' in joins[joins.index('rejoining'):], joins)
    check('rejoined once', a.n['rejoins'] == 1, a.n['rejoins'])
    check('ran until the end time', a.ended_by is None or a.ended_by == 'until', a.ended_by)
    check('no errors', not [e for e in ev if e['kind'] == 'error'], [e for e in ev if e['kind'] == 'error'])

    # 6. a whole agent run in the namesake room: identifies itself by marker, warns once about the namesake
    browser_mod.PROFILE = tempfile.mkdtemp(prefix='caa-skyroom-profile-')
    cfg2 = json.loads(json.dumps(cfg)); cfg2['class']['url'] = base + 'samename/'
    cfg2['profile'] = {'first_name': 'سارا', 'last_name': 'کریمی', 'first_name_en': 'Sara', 'last_name_en': 'Karimi',
                       'display_name': NAME, 'student_id': '', 'called_by': ['خانم کریمی']}
    cfg2['log']['dir'] = tempfile.mkdtemp(prefix='caa-skyroom-')
    a = Agent(cfg2)
    a.llm.transcribe = lambda *x, **k: ''
    a.llm.gate = lambda *x, **k: False
    a.llm.act = lambda *x, **k: {'acts': []}
    a.end = time.time() + 25
    a.run()
    ev = read(a.ev.dir)
    idn = [e for e in ev if e['kind'] == 'identity']
    notes = [e for e in ev if e['kind'] == 'note' and e.get('me')]
    print('   identity events:', [(e['change'], e.get('name') or e.get('shown')) for e in idn])
    check('agent: identified itself by the room\'s marker', notes and notes[0].get('by') == 'marker' and notes[0]['me'] == NAME, notes)
    check('agent: warned once about the namesake', [e['change'] for e in idn].count('same_name') == 1, idn)
    check('agent: told the student about the namesake', any(e['kind'] == 'notify' and 'Someone else' in e['body'] for e in ev))
    check('agent: no name mismatch (it is shown under its display name)', not [e for e in idn if e['change'] == 'name_mismatch'], idn)
    chats = [e for e in ev if e['kind'] == 'chat']
    check('agent: the namesake\'s chat is not logged as mine', any(e['text'] == 'سلام استاد' and e['mine'] is False for e in chats), chats)
    check('agent: no errors', not [e for e in ev if e['kind'] == 'error'], [e for e in ev if e['kind'] == 'error'])

    # 7. chat already on screen at (re)join is history: own old message is marked history, not in already_done_by_me or report
    browser_mod.PROFILE = tempfile.mkdtemp(prefix='caa-skyroom-profile-')
    cfg3 = json.loads(json.dumps(cfg)); cfg3['class']['url'] = base + 'rejoin_hist/'
    cfg3['log']['dir'] = tempfile.mkdtemp(prefix='caa-skyroom-')
    a = Agent(cfg3)
    a.llm.transcribe = lambda *x, **k: ''
    a.llm.gate = lambda *x, **k: False
    a.llm.act = lambda *x, **k: {'acts': []}
    a.end = time.time() + 40
    a.run()
    ev = read(a.ev.dir)
    chats = [e for e in ev if e['kind'] == 'chat']
    hazer = [e for e in chats if e['text'] == 'حاضر']
    qadimi = [e for e in chats if e['text'] == 'قدیمی']
    live_new = [e for e in chats if e['text'] == 'سلام مجدد']
    rep_js = json.load(open(os.path.join(a.ev.dir, 'report.json'), encoding='utf-8'))
    rep_md = open(os.path.join(a.ev.dir, 'report.md'), encoding='utf-8').read()
    check('rejoin_hist: rejoined once', a.n['rejoins'] == 1, a.n['rejoins'])
    check('rejoin_hist: old own "حاضر" at join marked history', bool(hazer) and all(e.get('history') is True for e in hazer), hazer)
    check('rejoin_hist: replayed own "قدیمی" at rejoin marked history', bool(qadimi) and all(e.get('history') is True for e in qadimi), qadimi)
    check('rejoin_hist: new post-rejoin chat is live (not history)', bool(live_new) and all(not e.get('history') for e in live_new), live_new)
    check('rejoin_hist: old own messages never added to already_done_by_me', a.done == [], a.done)
    check('rejoin_hist: report what_the_agent_did is empty (no replayed own msg)', rep_js['what_the_agent_did'] == [] and rep_js['actions'] == 0, rep_js['what_the_agent_did'])
    check('rejoin_hist: report.md does not list "حاضر" as an agent action', 'حاضر' not in rep_md and 'قدیمی' not in rep_md, rep_md)
    check('rejoin_hist: no errors', not [e for e in ev if e['kind'] == 'error'], [e for e in ev if e['kind'] == 'error'])
    srv.shutdown()
    print('ALL PASS' if ok else 'SOME FAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
