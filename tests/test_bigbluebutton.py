"""BigBlueButton adapter against the offline fixture (tests/fixtures/bigbluebutton). No network, no models.
Run: python tests/test_bigbluebutton.py   (needs playwright and Chrome or `python -m playwright install chromium`)
Three rooms, all in Persian like Iranian servers:
  1. Greenlight v3 join page -> 3.0 client: picked by URL, guest name + recording notice, "not started yet" wait, guest
     lobby, Listen only (never the microphone), state() (roles, me, chat with grouped senders), audio from
     <audio id="remote-media">, every action incl. no-op toggles, raised-hands list, poll, activity check.
  2. An Iranian provider's own join page (name box + «ورود به کلاس») -> 2.7 client: forced adapter, generic join, 2.7
     markup (name spans, "مدیر" label, ✋ in the avatar), hand and reactions through the reactions menu, typed poll.
  3. A room whose audio dialog offers only the microphone: entered without audio, microphone never pressed.
Plus URL/HTML detection without a browser."""
import functools, http.server, json, os, sys, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from playwright.sync_api import sync_playwright
from class_attendance_agent import platforms
from class_attendance_agent.browser import RECORDER, TICK, RUN

FIX = os.path.join(HERE, 'fixtures', 'bigbluebutton')
NAME = 'سارا کریمی'
ok = True


def check(name, cond, got=None):
    global ok
    ok &= bool(cond); print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  got: %r' % (got,)))


def serve():
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=FIX))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def detection():
    by = lambda u: (platforms.by_url(u) or {}).get('name')
    check('JOIN has bigbluebutton', 'bigbluebutton' in platforms.JOIN)
    check('Greenlight v3 room link', by('https://bbb.example.edu/rooms/abc-xyz-123/join') == 'bigbluebutton')
    check('Greenlight v2 room link', by('https://meet.example.ir/b/ali-x7k-2pq') == 'bigbluebutton')
    check('client link', by('https://class.example.ir/html5client/?sessionToken=abc') == 'bigbluebutton')
    check('API join link', by('https://class.example.ir/bigbluebutton/api/join?fullName=x&meetingID=y&checksum=z') == 'bigbluebutton')
    check('bbb host', by('https://bbb.ut.ac.ir/whatever') == 'bigbluebutton')
    check('Iranian provider host (bigbluebuton.ir)', by('https://bbb2.bigbluebuton.ir/room/123') == 'bigbluebutton')
    check('Skyroom link still Skyroom', by('https://vc.sharif.edu/ch/koohi') == 'skyroom')
    check('Adobe Connect link still Adobe Connect', by('https://acme.adobeconnect.com/room1/') == 'adobeconnect')
    check('unrelated link not claimed', by('https://lms.example.ir/course/view.php?id=3') is None)
    check('doctor recognises a Greenlight page', (platforms.by_html(open(os.path.join(FIX, 'rooms/abc-xyz-123/join/index.html'), encoding='utf-8').read()) or {}).get('name') == 'bigbluebutton')
    acts = platforms.action_names(platforms.find('bigbluebutton')['path'])
    check('actions offered', acts == ['send_chat', 'set_hand', 'react', 'answer_poll', 'confirm_attendance'], acts)


def room(b, url, adapter='auto', join_name=NAME, join_timeout=90):
    ctx = b.new_context(viewport={'width': 1280, 'height': 800})
    for s in platforms.init_scripts():
        ctx.add_init_script(s)
    page = ctx.new_page(); page.goto(url)
    plat = platforms.resolve(adapter, url, page)
    logs, states = [], []
    r = platforms.join_bigbluebutton(page, join_name, logs.append, join_timeout, state=states.append)
    print('   join log:', logs, '->', r)
    return ctx, page, plat, r, logs, states


def attach(page, plat):
    page.evaluate('() => { ' + open(plat['path'], encoding='utf-8').read() + '\n}')
    page.evaluate(RECORDER)
    tick = lambda: json.loads(page.evaluate(TICK))
    act = lambda n, a: json.loads(page.evaluate(RUN, [n, a, {'me': NAME}]))
    return tick, act


def type_out(page, r):   # what browser.Browser.act does with {keyboard: ...}
    if isinstance(r, dict) and r.get('keyboard'):
        page.keyboard.insert_text(r['keyboard']['text']); page.keyboard.press(r['keyboard']['press']); time.sleep(0.5)
        return True
    return False


def v30(b, base):
    print('-- Greenlight v3 -> BigBlueButton 3.0 client')
    url = base + '/rooms/abc-xyz-123/join'
    ctx, page, plat, r, logs, states = room(b, url)
    check('picked by URL', plat and plat['name'] == 'bigbluebutton', plat)
    check('joined', r == 'joined', r)
    check('typed the guest name', any('typed guest name ' + NAME in m for m in logs), logs)
    check('ticked the recording notice', any('recording notice' in m for m in logs), logs)
    check('waited (not started / guest lobby): state queued', 'queued' in states, states)
    check('chose Listen only', any('Listen only' in m for m in logs), logs)
    check('never pressed the microphone', not page.evaluate('window.__fake.mic') and not page.evaluate("localStorage.getItem('bbbMicClicked')"))
    check('the room shows the guest name', page.evaluate("localStorage.getItem('bbbGuestName')") == NAME)
    tick, act = attach(page, plat)
    time.sleep(3)
    d = tick(); st = d['state']
    check('state() without error', not d['err'], d['err'])
    check('me found', st['me'] == NAME, st['me'])
    ppl = {p['name']: p['status'] for p in st['participants']}
    check('six participants, names without (شما)', len(ppl) == 6 and NAME in ppl, list(ppl))
    check('moderator + presenter', {'moderator', 'presenter'} <= set(ppl.get('دکتر محمدی', [])), ppl.get('دکتر محمدی'))
    check('guest label', 'guest' in ppl.get(NAME, []), ppl.get(NAME))
    check('chat oldest first, grouped sender carried', st['chat'][:2] == [{'from': 'دکتر محمدی', 'text': 'سلام، چند دقیقه دیگر شروع می‌کنیم', 'mine': False, 'time': '12:00'},
                                                                         {'from': 'دکتر محمدی', 'text': 'لطفاً صدا را با «تنها شنونده» وصل کنید', 'mine': False, 'time': '12:00'}], st['chat'])
    time.sleep(13)
    d = tick(); levels = [c['level'] for c in d['c']]
    check('audio captured from <audio id="remote-media">', d['sources'] >= 1 and max(levels or [0]) > 0.01, (d['sources'], levels))
    check('chat wave seen', [m['text'] for m in d['state']['chat']].count('حاضر') == 3, d['state']['chat'])
    check('send_chat with empty text fails', act('send_chat', {'text': ' '}) == {'ok': False, 'error': 'empty text'})
    check('send_chat posted as me', type_out(page, act('send_chat', {'text': 'حاضر'})) and tick()['state']['chat'][-1] == {'from': NAME, 'text': 'حاضر', 'mine': True, 'time': '12:00'}, tick()['state']['chat'][-2:])
    type_out(page, act('send_chat', {'text': 'سلام استاد'}))
    check('second message from me keeps my name (no header)', tick()['state']['chat'][-1] == {'from': NAME, 'text': 'سلام استاد', 'mine': True, 'time': '12:00'}, tick()['state']['chat'][-1:])
    me = lambda: {p['name']: p['status'] for p in tick()['state']['participants']}[NAME]
    check('set_hand up', act('set_hand', {'up': True}) == 'clicked'); time.sleep(0.3)
    check('my hand is up (raised-hands list)', 'hand raised' in me(), me())
    check('set_hand up again is a no-op', act('set_hand', {'up': True}) == 'already up')
    check('set_hand down', act('set_hand', {'up': False}) == 'clicked'); time.sleep(0.3)
    check('hand down', 'hand raised' not in me(), me())
    check('set_hand down again is a no-op', act('set_hand', {'up': False}) == 'already down')
    check('react thumbs_up', act('react', {'kind': 'thumbs_up'}) == 'clicked'); time.sleep(0.3)
    check('my 👍 shows', 'thumbs up' in me(), me())
    check('react thumbs_up again is a no-op', act('react', {'kind': 'thumbs_up'}) == 'already thumbs up')
    check('react applause replaces it', act('react', {'kind': 'applause'}) == 'clicked' and (time.sleep(0.3) or 'applause' in me()), me())
    check('react clear', act('react', {'kind': 'clear'}) == 'cleared'); time.sleep(0.3)
    check('reaction cleared', not [s for s in me() if s != 'guest'], me())
    check('react clear again is a no-op', act('react', {'kind': 'clear'}) == 'already clear')
    check('no poll yet', act('answer_poll', {'option': '1'}) == 'no open poll')
    check('no activity check yet', act('confirm_attendance', {}) == 'no open activity check')
    time.sleep(16)
    st = tick()['state']; ppl = {p['name']: p['status'] for p in st['participants']}
    check('others raised hands', sum('hand raised' in v for v in ppl.values()) == 3, ppl)
    check('another participant\'s 👍', 'thumbs up' in ppl.get('رضا کاظمی', []), ppl.get('رضا کاظمی'))
    check('poll in notes with options', 'Poll open' in st['notes'] and '2) حضوری' in st['notes'], st['notes'])
    check('answer_poll with a wrong question fails', act('answer_poll', {'option': '1', 'question': 'ناهار'}).startswith('no open poll with that question'))
    check('answer_poll by number', act('answer_poll', {'option': '2'}) == 'answered حضوری'); time.sleep(0.3)
    check('poll gone from notes', 'Poll open' not in tick()['state']['notes'], tick()['state']['notes'])
    check('answer_poll again is a no-op', act('answer_poll', {'option': '1'}) == 'already answered حضوری')
    check('answer_poll without an option fails', act('answer_poll', {}) == {'ok': False, 'error': 'no option given'})
    time.sleep(11)
    st = tick()['state']
    check('activity check in notes', 'Activity check' in st['notes'], st['notes'])
    check('confirm_attendance', act('confirm_attendance', {}) == 'confirmed'); time.sleep(0.3)
    check('activity check gone', 'Activity check' not in tick()['state']['notes'])
    fake = page.evaluate('window.__fake.actions')
    print('   fake room saw:', fake)
    check('the room saw exactly these actions', fake == ['listenOnly', 'chat:حاضر', 'chat:سلام استاد', 'hand:true', 'hand:false', 'reaction:👍', 'reaction:👏', 'reaction:none', 'vote:حضوری', 'activityConfirmed'], fake)
    ctx.close()


def v27(b, base):
    print('-- Iranian provider join page -> BigBlueButton 2.7 client')
    url = base + '/join/'
    check('provider page not claimed by URL', platforms.by_url(url) is None)
    ctx, page, plat, r, logs, states = room(b, url, adapter='bigbluebutton')
    check('joined', r == 'joined', r)
    check('pressed «ورود به کلاس»', any('ورود به کلاس' in m for m in logs), logs)
    check('client page detected by @detect', (platforms.resolve('auto', 'http://x/', page) or {}).get('name') == 'bigbluebutton')
    check('never pressed the microphone', not page.evaluate('window.__fake.mic'))
    tick, act = attach(page, plat)
    time.sleep(3)
    d = tick(); st = d['state']
    check('state() without error', not d['err'], d['err'])
    check('me found (2.7 markup)', st['me'] == NAME, st['me'])
    ppl = {p['name']: p['status'] for p in st['participants']}
    check('names from the row span, "(شما)" removed', NAME in ppl and len(ppl) == 6, list(ppl))
    check('"مدیر" label -> moderator', 'moderator' in ppl.get('دکتر محمدی', []), ppl.get('دکتر محمدی'))
    check('2.7 chat grouped by sender', st['chat'][:2] == [{'from': 'دکتر محمدی', 'text': 'سلام، چند دقیقه دیگر شروع می‌کنیم', 'mine': False, 'time': '12:00'},
                                                          {'from': 'دکتر محمدی', 'text': 'لطفاً صدا را با «تنها شنونده» وصل کنید', 'mine': False, 'time': '12:00'}], st['chat'])
    me = lambda: {p['name']: p['status'] for p in tick()['state']['participants']}[NAME]
    check('set_hand up through the reactions menu', act('set_hand', {'up': True}) == 'clicked'); time.sleep(0.3)
    check('✋ in my avatar', 'hand raised' in me(), me())
    check('set_hand up again is a no-op', act('set_hand', {'up': True}) == 'already up')
    check('set_hand down', act('set_hand', {'up': False}) == 'clicked'); time.sleep(0.3)
    check('hand down', 'hand raised' not in me(), me())
    check('react thumbs_up', act('react', {'kind': 'thumbs_up'}) == 'clicked'); time.sleep(0.3)
    check('👍 in my avatar', 'thumbs up' in me(), me())
    check('react clear (picks the same reaction again)', act('react', {'kind': 'clear'}) == 'cleared'); time.sleep(0.3)
    check('reaction cleared', 'thumbs up' not in me(), me())
    time.sleep(28)
    st = tick()['state']; ppl = {p['name']: p['status'] for p in st['participants']}
    check('others raised hands (✋ avatars)', sum('hand raised' in v for v in ppl.values()) == 3, ppl)
    check('typed poll in notes', 'Poll (typed answer) open' in st['notes'] and 'شماره دانشجویی' in st['notes'], st['notes'])
    r = act('answer_poll', {'option': '40112345'})
    check('typed answer goes through the keyboard', type_out(page, r), r)
    check('typed poll answered and closed', 'Poll' not in tick()['state']['notes'], tick()['state']['notes'])
    check('answer again is a no-op', act('answer_poll', {'option': '1'}) == 'already answered 40112345')
    fake = page.evaluate('window.__fake.actions')
    print('   fake room saw:', fake)
    check('the room saw exactly these actions', fake == ['listenOnly', 'hand:true', 'hand:false', 'reaction:👍', 'reaction:none', 'vote:40112345'], fake)
    ctx.close()


def mic_only(b, base):
    print('-- a room that offers only the microphone')
    url = base + '/html5client/?sessionToken=t&nolisten'
    ctx, page, plat, r, logs, states = room(b, url, join_timeout=40)
    check('picked by URL', plat and plat['name'] == 'bigbluebutton', plat)
    check('entered without audio', r.startswith('joined (no audio'), r)
    check('never pressed the microphone', not page.evaluate('window.__fake.mic'))
    check('audio dialog closed', not page.locator('[data-test="audioModal"]').count())
    ctx.close()


def namesake(b, base):
    print('-- stale name on the join page, a namesake in the room')
    url = base + '/rooms/abc-xyz-123/join'
    ctx = b.new_context(viewport={'width': 1280, 'height': 800})
    ctx.add_init_script("localStorage.setItem('fake.prefill', 'Old Name'); localStorage.setItem('fake.samename', '1')")
    page = ctx.new_page(); page.goto(url)
    plat = platforms.resolve('auto', url, page)
    logs = []
    r = platforms.join_bigbluebutton(page, NAME, logs.append, 90)
    print('   join log:', logs, '->', r)
    check('namesake: joined', r == 'joined', r)
    check('namesake: typed the display name over the stale one', any(m == 'BigBlueButton: typed guest name ' + NAME for m in logs), logs)
    check('namesake: the room shows the display name for me', ('BigBlueButton: in the room as "%s"' % NAME) in logs, logs)
    tick, act = attach(page, plat)
    time.sleep(1)
    st = tick()['state']
    rows = [p for p in st['participants'] if p['name'] == NAME]
    check('namesake: two rows with my name, exactly one marked mine', len(rows) == 2 and [p['self'] for p in rows].count(True) == 1, st['participants'])
    twin = [m for m in st['chat'] if m['text'] == 'سلام استاد']
    check('namesake: a message under my name is unknown (null), not mine', twin and twin[0]['mine'] is None, st['chat'])
    check('namesake: set_hand reads my own row, not the namesake', act('set_hand', {'up': False}) == 'already down')
    ctx.close()


def main():
    detection()
    srv = serve(); base = 'http://127.0.0.1:%d' % srv.server_address[1]
    with sync_playwright() as pw:
        kw = dict(headless=True, args=['--autoplay-policy=no-user-gesture-required'])
        try:
            b = pw.chromium.launch(channel='chrome', **kw)
        except Exception:
            b = pw.chromium.launch(**kw)
        only = sys.argv[1:] or ['v30', 'v27', 'mic', 'namesake']
        if 'v30' in only: v30(b, base)
        if 'v27' in only: v27(b, base)
        if 'mic' in only: mic_only(b, base)
        if 'namesake' in only: namesake(b, base)
        b.close()
    srv.shutdown()
    print('ALL PASS' if ok else 'SOME FAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
