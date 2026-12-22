"""Adobe Connect adapter against the offline fixture (tests/fixtures/adobeconnect). No network, no models.
Run: python tests/test_adobeconnect.py   (needs playwright and Chrome or `python -m playwright install chromium`)
Checks: guest join (radio, name, Enter Room, "Continue in this browser", never the app), lobby, state() (participants,
roles, statuses, me, chat, open poll), audio captured through the init tap, and every action including no-op toggles."""
import functools, http.server, json, os, sys, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from playwright.sync_api import sync_playwright
from class_attendance_agent import platforms
from class_attendance_agent.browser import RECORDER, TICK, RUN

FIX = os.path.join(HERE, 'fixtures', 'adobeconnect')
NAME = 'سارا کریمی'


def serve():
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    h = functools.partial(Quiet, directory=FIX)
    s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), h)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def main():
    srv = serve(); url = 'http://127.0.0.1:%d/myclass/' % srv.server_address[1]
    ok = True
    def check(name, cond, got=None):
        nonlocal ok
        ok &= bool(cond); print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  got: %r' % (got,)))
    with sync_playwright() as pw:
        kw = dict(headless=True, args=['--autoplay-policy=no-user-gesture-required'])
        try:
            b = pw.chromium.launch(channel='chrome', **kw)
        except Exception:
            b = pw.chromium.launch(**kw)
        ctx = b.new_context()
        for s in platforms.init_scripts():
            ctx.add_init_script(s)
        page = ctx.new_page(); page.goto(url)
        plat = platforms.resolve('auto', url, page)
        check('detected on a self-hosted URL by @detect', plat and plat['name'] == 'adobeconnect', plat)
        logs = []
        r = platforms.join_adobeconnect(page, NAME, logs.append, 90)
        print('   join log:', logs)
        check('joined', r == 'joined', r)
        check('waited in the lobby', any('waiting for the host' in m for m in logs), logs)
        check('never chose the desktop app', not page.evaluate("localStorage.getItem('acAppClicked')"))
        page.evaluate('() => { ' + open(plat['path'], encoding='utf-8').read() + '\n}')
        page.evaluate(RECORDER)
        def tick():
            return json.loads(page.evaluate(TICK))
        def act(n, a):
            return json.loads(page.evaluate(RUN, [n, a, {'me': NAME}]))
        time.sleep(3)
        d = tick(); st = d['state']
        check('state() without error', not d['err'], d['err'])
        check('me found', st['me'] == NAME, st['me'])
        ppl = {p['name']: p['status'] for p in st['participants']}
        check('participants with roles', 'host' in ppl.get('دکتر محمدی', []) and len(ppl) == 6, ppl)
        check('chat oldest first', st['chat'] and st['chat'][0]['from'] == 'دکتر محمدی', st['chat'])
        time.sleep(14)
        d = tick()
        levels = [c['level'] for c in d['c']]
        check('audio captured through the tap', d['sources'] >= 1 and max(levels or [0]) > 0.01, (d['sources'], levels))
        check('chat wave seen', [m['text'] for m in d['state']['chat']].count('حاضر') == 3, d['state']['chat'])
        print('   ', act('send_chat', {'text': 'حاضر'}) )
        page.keyboard.insert_text('حاضر'); page.keyboard.press('Enter'); time.sleep(0.5)
        check('send_chat posted as me', tick()['state']['chat'][-1] == {'from': NAME, 'text': 'حاضر', 'mine': True}, tick()['state']['chat'][-1:])
        check('set_hand up', act('set_hand', {'up': True}) == 'clicked'); time.sleep(0.5)
        me = lambda: {p['name']: p['status'] for p in tick()['state']['participants']}[NAME]
        check('my hand is up', 'hand raised' in me(), me())
        check('set_hand up again is a no-op', act('set_hand', {'up': True}) == 'already up')
        check('react agree', act('react', {'kind': 'agree'}) == 'clicked'); time.sleep(0.5)
        check('agree + hand together', set(me()) >= {'hand raised', 'agree'}, me())
        check('react agree again is a no-op', act('react', {'kind': 'agree'}) == 'already agree')
        check('set_hand down', act('set_hand', {'up': False}) == 'clicked'); time.sleep(0.5)
        check('hand down, agree kept', 'hand raised' not in me() and 'agree' in me(), me())
        check('react clear', act('react', {'kind': 'clear'}) == 'cleared'); time.sleep(0.5)
        check('status cleared', not [s for s in me() if s not in ('guest',)], me())
        check('no poll yet', act('answer_poll', {'option': '1'}) == 'no open poll')
        time.sleep(30)
        d = tick(); st = d['state']
        ppl = {p['name']: p['status'] for p in st['participants']}
        check('others raised hands', sum('hand raised' in v for v in ppl.values()) == 3 and 'agree' in ppl['نیما احمدی'], ppl)
        check('poll in notes', 'Poll open' in st['notes'] and 'حضوری' in st['notes'], st['notes'])
        check('answer_poll by text', act('answer_poll', {'option': 'حضوری'}) == 'answered حضوری')
        check('answer_poll again is a no-op', act('answer_poll', {'option': '2'}) == 'already answered حضوری')
        check('answer_poll never changes a vote', act('answer_poll', {'option': '1'}) == 'already answered حضوری, not changing it')
        check('answer_poll without an option fails', act('answer_poll', {}) == {'ok': False, 'error': 'no option given'})
        check('send_chat with empty text fails', act('send_chat', {'text': ' '}) == {'ok': False, 'error': 'empty text'})
        check('my answer in notes', '[my answer: حضوری]' in tick()['state']['notes'], tick()['state']['notes'])
        print('   fake room saw:', page.evaluate("() => document.querySelector('#html-meeting-frame').contentWindow.__fake.actions"))

        # a stale guest name in the form and a namesake in the room: types the display name over it, finds itself by
        # the client's "You" marker, and cannot tell its own chat from the namesake's by name (mine: null)
        ctx = b.new_context()
        for s in platforms.init_scripts():
            ctx.add_init_script(s)
        ctx.add_init_script("localStorage.setItem('fake.prefill', 'Old Name'); localStorage.setItem('fake.samename', '1')")
        page = ctx.new_page(); page.goto(url)
        logs = []
        r = platforms.join_adobeconnect(page, NAME, logs.append, 90)
        print('   join log:', logs)
        check('namesake: joined', r == 'joined', r)
        check('namesake: typed the display name over the stale one', any(m == 'Adobe Connect: typed guest name ' + NAME for m in logs), logs)
        check('namesake: the room shows the display name for me', ('Adobe Connect: in the room as "%s"' % NAME) in logs, logs)
        page.evaluate('() => { ' + open(plat['path'], encoding='utf-8').read() + '\n}')
        time.sleep(1)
        st = json.loads(page.evaluate(TICK))['state']
        rows = [p for p in st['participants'] if p['name'] == NAME]
        check('namesake: two rows with my name, exactly one marked mine', len(rows) == 2 and [p['self'] for p in rows].count(True) == 1, st['participants'])
        twin = [m for m in st['chat'] if m['text'] == 'سلام استاد']
        check('namesake: a message under my name is unknown (null), not mine', twin and twin[0]['mine'] is None, st['chat'])
        others = [m for m in st['chat'] if m['from'] == 'دکتر محمدی']
        check('namesake: others\' messages are not mine', others and all(m['mine'] is False for m in others), others)
        ctx.close()
        b.close()
    srv.shutdown()
    print('ALL PASS' if ok else 'SOME FAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
