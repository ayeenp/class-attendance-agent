"""Skyroom join helper and rejoin against the offline fixture (tests/fixtures/skyroom). No network, no models.
Run: python tests/test_skyroom.py   (needs playwright and Chrome or `python -m playwright install chromium`)
Checks: the guest name is typed into Skyroom's hidden nickname field (shift-click on Guest), over the name of a past
visit; a guest stuck in the queue after the teacher arrives gets in by opening the room again; and a full agent run
that drops out of the room ("Reload the page") enters again by itself."""
import functools, http.server, json, os, sys, tempfile, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from playwright.sync_api import sync_playwright
from class_attendance_agent import platforms, browser as browser_mod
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
        b.close()

    # 3. a whole agent run (models stubbed) that drops out of the room and enters again by itself
    browser_mod.PROFILE = tempfile.mkdtemp(prefix='caa-skyroom-profile-')
    cfg = {'profile': {'name': NAME, 'display_name': NAME},
           'class': {'url': base + 'drop/', 'language': 'Persian', 'headless': True, 'join_timeout_min': 1},
           'permissions': {'default': 'tell'}, 'llm': {'models': {}}, 'notify': {'urls': []},
           'log': {'dir': tempfile.mkdtemp(prefix='caa-skyroom-'), 'transcript': 'off', 'summary': False}}
    a = Agent(cfg)
    a.llm.listen = a.llm.room = lambda *x, **k: 0.0
    a.llm.transcribe = lambda *x, **k: ''
    a.llm.chat = lambda *x, **k: {'content': ''}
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
    srv.shutdown()
    print('ALL PASS' if ok else 'SOME FAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
