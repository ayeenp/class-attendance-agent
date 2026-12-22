"""Built-in platforms. Each adapter file in adapters/ declares, in its header comments:
  // @match <regex>        (any number; tested against the class URL)
  // @detect <JS expression that is true on this platform's pages>   (optional, used when no @match fits)
  // @detect-html <regex>   (optional, tested against the class page's HTML by `caa doctor` when no @match fits)
  // @init <file under adapters/>   (optional, JS that must run before the page's own scripts, e.g. an audio tap)
  // @rejoin-after-silence <seconds>   (optional: rejoin when the class tab has heard nothing from its server over a
                                        websocket for this long; for platforms whose socket pings every few seconds)
Dropping a new <name>.js with these lines into adapters/ (built in) or ~/.class-attendance-agent/adapters/ (your own,
kept out of the git checkout; `caa adapter new` writes there) makes it a supported platform; no Python change needed.
A user adapter with the same name as a built-in one replaces it.
Platforms with a join helper below can also enter the room by themselves (Skyroom, Adobe Connect, BigBlueButton)."""
import os, re, time

ADAPTERS = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'adapters'))


def user_dir():
    return os.path.join(os.path.expanduser('~'), '.class-attendance-agent', 'adapters')


class AdapterNotFound(Exception):
    pass


def _info(path, origin='built-in'):
    head = open(path, encoding='utf-8').read(3000)
    base = os.path.dirname(path)
    return {'name': os.path.basename(path)[:-3], 'path': os.path.abspath(path), 'origin': origin,
            'match': re.findall(r'^//\s*@match\s+(\S+)', head, re.M),
            'detect': (re.findall(r'^//\s*@detect\s+(.+)$', head, re.M) or [None])[0],
            'detect_html': (re.findall(r'^//\s*@detect-html\s+(.+)$', head, re.M) or [None])[0],
            'init': [os.path.abspath(os.path.join(base, x)) for x in re.findall(r'^//\s*@init\s+(\S+)', head, re.M)],
            'rejoin_silence': float((re.findall(r'^//\s*@rejoin-after-silence\s+(\d+(?:\.\d+)?)', head, re.M) or [0])[0])}


def available():
    """Built-in adapters, then the user's own (~/.class-attendance-agent/adapters/); a user file replaces a built-in one
    of the same name."""
    found = {}
    for d, origin in ((ADAPTERS, 'built-in'), (user_dir(), 'yours')):
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if f.endswith('.js'):
                try:
                    found[f[:-3]] = _info(os.path.join(d, f), origin)
                except OSError:
                    pass
    return list(found.values())


def action_names(path):
    """Action names an adapter file defines (the keys of its `actions: {...}` object), read without running it."""
    try:
        src = open(path, encoding='utf-8').read()
    except OSError:
        return []
    m = re.search(r'\bactions\s*:\s*\{', src)
    if not m:
        return []
    names, depth = [], 1
    for line in src[m.end():].split('\n'):
        km = re.match(r'^(\s*)([A-Za-z_]\w*)\s*:\s*\{', line)
        if km and depth == 1 and not line.strip().startswith('//'):
            names.append(km.group(2))
        depth += line.count('{') - line.count('}')
        if depth <= 0:
            break
    return names


def known_actions():
    """Every action name any installed adapter offers, plus 'default'."""
    out = []
    for p in available():
        out += action_names(p['path'])
    return sorted(set(out))


def init_scripts():
    """Sources of every adapter's @init file. They are added to the class tab before it loads (the platform may not be
    known yet for self-hosted servers); each one must be harmless on other sites."""
    out = []
    for p in available():
        for f in p.get('init') or []:
            try:
                out.append(open(f, encoding='utf-8').read())
            except OSError:
                pass
    return out


def by_url(url):
    for p in available():
        if any(re.search(m, url or '', re.I) for m in p['match']):
            return p
    return None


def by_html(html):
    for p in available():
        if p.get('detect_html') and re.search(p['detect_html'], html or '', re.I):
            return p
    return None


def by_page(page):
    for p in available():
        if p['detect']:
            try:
                if page.evaluate('() => !!(' + p['detect'] + ')'):
                    return p
            except Exception:
                pass
    return None


def find(adapter):
    """A platform name or a path to a .js file -> adapter info, or None."""
    if not adapter or adapter == 'auto':
        return None
    if os.path.isfile(adapter):
        return _info(adapter, 'path')
    return next((x for x in available() if x['name'] == adapter), None)


def resolve(adapter, url, page=None):
    """adapter: 'auto', a platform name, or a path to a .js file."""
    if adapter and adapter != 'auto':
        p = find(adapter)
        if p:
            return p
        raise AdapterNotFound('adapter %r not found. Installed: %s' % (adapter, ', '.join(x['name'] for x in available())))
    return by_url(url) or (by_page(page) if page else None)


# ---------- join helpers: enter the room without the student ----------

SKY_IN_ROOM = """() => { const r = document.getElementById('page_room');
  return r ? !!r.offsetParent : document.querySelectorAll('row.user-row').length > 0; }"""
SKY_ME = """() => { const n = document.querySelector('row.user-row.my-user .user-nickname');
  return n ? (n.title || n.innerText || '').trim() : null; }"""
SKY_QUEUE = re.compile(r'اپراتور|operator|\bصف\b|\bqueue\b', re.I)   # not صفحه (page)


def join_skyroom(page, name, log, timeout_s=1800, state=None, url=None, queue_recheck_s=300):
    """Guest entry on Skyroom rooms (vc.<university>/ch/<room>, skyroom.online/ch/...). Waits in the queue until the
    teacher (operator) opens the room. Never enables mic or camera. If the room only allows signed-in users, the student
    signs in once in the opened window; the session is kept in the browser profile.
    Guest name: Skyroom keeps its nickname field (#nickname) hidden and fills it with the name of the last visit; a plain
    click on Guest enters under that name, or one Skyroom makes up. A shift-click on Guest shows the field, so the name is
    typed there first. The name the room shows for the student is logged once in.
    Queue: Skyroom does not always let guests who are already waiting in when the teacher arrives, so after
    queue_recheck_s seconds in the queue the room is opened again (url, else the tab's own address; 0 = never)."""
    t0 = time.time(); said = set(); queued_since = None
    def say(k, m):
        if k not in said:
            said.add(k); log(m)
    while time.time() - t0 < timeout_s:
        try:
            if page.evaluate(SKY_IN_ROOM):
                shown = None
                for _ in range(5):   # the participant list fills in a moment after the room opens
                    shown = page.evaluate(SKY_ME)
                    if shown:
                        break
                    time.sleep(1)
                if shown and name and shown.lower() != name.strip().lower():
                    log('Skyroom: in the room as "%s", not "%s": the guest name could not be set' % (shown, name))
                elif shown:
                    log('Skyroom: in the room as "%s"' % shown)
                return 'joined'
            guest = page.locator('#btn_guest')
            if guest.count() and guest.first.is_visible():
                queued_since = None
                user = page.locator('#username')
                if user.count() and user.first.input_value():
                    say('acct', 'Skyroom: a username is filled in; waiting for you to sign in (or clear it for guest entry)')
                    if state:
                        state('needs_sign_in')
                    time.sleep(2); continue
                nick = page.locator('#nickname')
                if name and nick.count():
                    if not nick.first.is_visible():
                        guest.first.click(modifiers=['Shift'])   # only shows the nickname field, does not enter
                        time.sleep(0.5)
                    if nick.first.is_visible():
                        if nick.first.input_value().strip() != name.strip():
                            nick.first.fill(name)
                        say('name', 'Skyroom: typed guest name ' + name)
                    else:
                        say('nonick', 'Skyroom: the guest name field did not appear; entering under the name Skyroom picks')
                guest.first.click(); say('guest', 'Skyroom: entering as guest')
                time.sleep(2); continue
            # a name box shown to guests (any visible empty text input that is not the login form)
            box = page.locator('input[type=text]:visible, input:not([type]):visible')
            for i in range(box.count()):
                b = box.nth(i)
                if b.get_attribute('id') in ('username', 'password') or b.input_value():
                    continue
                if name:
                    b.fill(name); b.press('Enter'); say('name', 'Skyroom: typed guest name ' + name)
                break
            msg = page.locator('#error_message')
            text = (msg.first.inner_text() if msg.count() else '') + ' ' + page.inner_text('body')[:400]
            if SKY_QUEUE.search(text):
                queued_since = queued_since or time.time()
                say('queue', 'Skyroom: waiting in the queue until the teacher opens the room')
                if state:
                    state('queued')
                if queue_recheck_s and time.time() - queued_since >= queue_recheck_s:
                    log('Skyroom: still in the queue after %d s; opening the room again (Skyroom does not always let '
                        'waiting guests in when the teacher arrives)' % queue_recheck_s)
                    page.goto(url or page.url, wait_until='domcontentloaded', timeout=60000)
                    queued_since = None; time.sleep(2); continue
            else:
                queued_since = None
        except Exception as e:
            say('err' + type(e).__name__, 'Skyroom join: %r' % e)
        time.sleep(3)
    return 'timeout'


AC_ROOM = """() => { const f = document.querySelector('#html-meeting-frame'); let d = document;
  try { if (f && f.contentDocument && f.contentDocument.body) d = f.contentDocument; } catch (e) {}
  const pods = [...d.querySelectorAll('[id^="connectPod"], [id^="attendeeItemDiv-"], #chatPod')].filter(e => e.getClientRects().length).length;
  const t = ((d.body && d.body.innerText) || '') + ' ' + ((document.body && document.body.innerText) || '');
  return { pods, frame: !!f, recording: !!d.querySelector('#play-recording-shim-button'), text: t.slice(0, 3000) }; }"""
AC_LOBBY = re.compile(r'waiting for host|has not yet started|once the host arrives|request to enter has been sent|'
                      r'placed on hold|منتظر (میزبان|استاد|ورود)|هنوز شروع نشده|درخواست ورود', re.I)
AC_BROWSER = re.compile(r'continue in (this )?browser|open in (the )?browser|join (in|from) (the |this )?browser|'
                        r'ورود با مرورگر|ادامه (در|با) مرورگر|باز کردن در مرورگر', re.I)
AC_NOT = re.compile(r'app|application|download|install|برنامه|نرم ?افزار|دانلود|نصب', re.I)


def join_adobeconnect(page, name, log, timeout_s=1800, state=None, **_):
    """Guest entry on Adobe Connect rooms (<account>.adobeconnect.com/<room>, vc.<university>/<room>/). Picks "Enter as a
    Guest", types the name, enters, then chooses the HTML client ("Continue in this browser" / "Open in browser" /
    "ورود با مرورگر", or launcher=false), never the desktop app, and waits while the host has not started the room or
    has to accept guests. Never touches mic or camera. A room that only admits registered users: the student signs in
    once in the opened window; the session is kept in the browser profile."""
    t0 = time.time(); said = set(); launcher_since = None; relaunched = False
    def say(k, m):
        if k not in said:
            said.add(k); log(m)
    def first_visible(sel):
        loc = page.locator(sel)
        for i in range(loc.count()):
            if loc.nth(i).is_visible():
                return loc.nth(i)
        return None
    while time.time() - t0 < timeout_s:
        try:
            st = page.evaluate(AC_ROOM)
            if st['pods'] and not st['recording']:
                return 'joined'
            if st['recording']:
                return 'joined (this link is a recording)'
            # 1. launch page: pick the browser, never the app
            card = page.locator('#launchMeetingConnectInBrowserLogo')
            if card.count() and card.first.is_visible():
                card.first.click(); say('browser', 'Adobe Connect: chose "Continue in this browser"'); time.sleep(3); continue
            btn = None
            for el in page.locator('button, a, input[type=button], input[type=submit], [role=button], [onclick]').all()[:200]:
                try:
                    if not el.is_visible():
                        continue
                    t = (el.inner_text() or el.get_attribute('value') or '').strip()
                except Exception:
                    continue
                if t and len(t) < 60 and AC_BROWSER.search(t) and not AC_NOT.search(t):
                    btn = el; break
            if btn:
                btn.click(); say('browser', 'Adobe Connect: chose the browser (HTML client)'); time.sleep(3); continue
            launcher = page.locator('#launchMeetingOptionsPage, #launchMeetingPage')
            if launcher.count() and any(launcher.nth(i).is_visible() for i in range(launcher.count())):
                launcher_since = launcher_since or time.time()
                if time.time() - launcher_since > 8 and not relaunched:
                    relaunched = True
                    u = page.url + ('&' if '?' in page.url else '?') + 'launcher=false'
                    say('nolauncher', 'Adobe Connect: reopening with launcher=false (HTML client)')
                    page.goto(u, wait_until='domcontentloaded', timeout=60000); continue
            # 2. login page: guest entry
            guest_name = first_visible('#guestName, form[name=contentForm] [name=guestName], input[name=guestName]')
            if not guest_name:
                radio = first_visible('#guestEntry, input[type=radio][value*=guest i], input[type=radio][id*=guest i]')
                tab = radio or first_visible('[role=tab]:has-text("Guest"), [id*=guestTab i], label:has-text("Enter as a Guest"), '
                                             'label:has-text("مهمان"), [role=tab]:has-text("مهمان")')
                if tab:
                    tab.click(); say('guest', 'Adobe Connect: entering as guest'); time.sleep(1); continue
                if first_visible('#login, #name, input[name=login], #password, #pwd'):
                    say('acct', 'Adobe Connect: this room asks for a registered account (no guest entry). Sign in yourself in '
                                'the opened window once; the session is kept in the browser profile')
                    if state:
                        state('needs_sign_in')
            else:
                radio = first_visible('#guestEntry')
                if radio and not radio.is_checked():
                    radio.click(); say('guest', 'Adobe Connect: entering as guest'); time.sleep(1)
                if not guest_name.input_value():
                    if not name:
                        say('noname', 'Adobe Connect: no name to enter as guest (caa setup --display-name ...)')
                        time.sleep(3); continue
                    guest_name.fill(name); say('name', 'Adobe Connect: typed guest name ' + name)
                enter = first_visible('#btnEnter, [name=btnEnter], form[name=contentForm] [type=submit], '
                                      'form[name=contentForm] button:not([type=button])')
                if enter:
                    enter.click(); say('enter', 'Adobe Connect: pressed Enter Room'); time.sleep(4); continue
                guest_name.press('Enter'); time.sleep(4); continue
            # 3. entry screen of newer versions: just join (mic and camera stay as they are: off for guests)
            join = first_visible('button:text-matches("^\\\\s*(join( room| meeting| now)?|enter( room)?|ورود به (کلاس|جلسه|اتاق))\\\\s*$", "i")')
            if join and st['frame']:
                join.click(); say('entry', 'Adobe Connect: pressed Join on the entry screen'); time.sleep(3); continue
            if AC_LOBBY.search(st['text']):
                say('lobby', 'Adobe Connect: waiting for the host to start the room or let guests in')
                if state:
                    state('queued')
        except Exception as e:
            say('err' + type(e).__name__, 'Adobe Connect join: %r' % e)
        time.sleep(3)
    return 'timeout'


BBB_CLIENT = """() => { const v = e => !!(e && (e.offsetParent || e.getClientRects().length));
  const q = s => [...document.querySelectorAll(s)]; const one = s => q(s).find(v) || null;
  const t = ((document.body && document.body.innerText) || '').slice(0, 4000);
  const modal = one('[data-test="audioModal"], [data-test="audioModalOptions"]');
  const remote = document.querySelector('#remote-media');
  return { users: q('[data-test="userListItem"], [data-test="userListItemCurrent"]').filter(v).length,
    chat: !!one('#message-input'), modal: !!modal,
    listen: !!one('[data-test="listenOnlyBtn"]'), mic: !!one('[data-test="microphoneBtn"]'),
    audio: !!one('[data-test="leaveListenOnly"], [data-test="leaveAudio"]') || !!(remote && remote.srcObject),
    joinAudio: !!one('[data-test="joinAudio"]'),
    guest: !!one('[data-test="guestMessage"]'), ended: !!one('[data-test="meetingEndedModal"]'),
    error: (one('[data-test="errorScreenMessage"]') || {}).innerText || '',
    password: !!one('input[type=password]'), text: t }; }"""
BBB_LOBBY = re.compile(r'wait for a moderator|waiting queue|waiting for approval|guest lobby|has not started yet|'
                       r"hasn't started yet|automatically join|منتظر بمانید تا مدیر|صف انتظار|اتاق انتظار|هنوز شروع نشده|"
                       r'به طور خودکار به آن خواهید پیوست|منتظر (شروع|تایید|تأیید)', re.I)
BBB_DENIED = re.compile(r'guest denied|denied of joining|removed from the session|session has ended|session ended|'
                        r'session does not exist|meeting not found|has already been forcibly ended|maximum number of participants|'
                        r'مهمان از پیوستن به جلسه خودداری|از جلسه حذف شده|جلسه پایان یافت|جلسه وجود ندارد|جلسه پیدا نشد|'
                        r'به حداکثر تعداد مجاز', re.I)
BBB_SIGNIN = re.compile(r'must be signed in|sign in to join|برای پیوستن به این اتاق باید وارد|باید وارد حساب', re.I)
BBB_JOIN_BTN = re.compile(r'^\s*(join( meeting| session| room| now)?|enter( room| class)?|start|ورود( به (کلاس|جلسه|اتاق))?|'
                          r'پیوستن( به (جلسه|کلاس|اتاق))?|شرکت در (کلاس|جلسه)|ورود به عنوان مهمان)\s*$', re.I)
BBB_NOT_BTN = re.compile(r'sign ?in|log ?in|sign ?up|register|ثبت ?نام|حساب|رمز|microphone|camera|webcam|share|'
                         r'میکروفون|دوربین|وبکم|اشتراک', re.I)


def join_bigbluebutton(page, name, log, timeout_s=1800, state=None):
    """Guest entry on BigBlueButton: Greenlight v3 rooms (/rooms/<id>/join), Greenlight v2 rooms (/b/<id>), an
    Iranian provider's or university's own join page (a name box and a "ورود"/"پیوستن"/"Join" button) and direct
    client links (/html5client/..., /bigbluebutton/api/join?...). Types the guest name, ticks the recording notice when
    the room requires it, waits while the meeting has not started or a moderator has to let guests in, then picks
    "Listen only" in the audio dialog. Never the microphone, the camera or screen sharing: a room that offers only the
    microphone is entered without audio (logged). Login-only rooms: the student signs in once in the opened window.
    Returns 'joined', 'joined (no audio: ...)', 'failed: <reason>' (denied, ended, removed) or 'timeout'."""
    t0 = time.time(); said = set(); in_room_since = None; asked_audio = False
    def say(k, m):
        if k not in said:
            said.add(k); log(m)
    def first_visible(sel):
        loc = page.locator(sel)
        for i in range(min(loc.count(), 20)):
            if loc.nth(i).is_visible():
                return loc.nth(i)
        return None
    def fill_name(box):
        if box.is_disabled() or box.input_value():
            return False
        if not name:
            say('noname', 'BigBlueButton: no name to enter as guest (caa setup --display-name ...)'); return False
        box.fill(name); say('name', 'BigBlueButton: typed guest name ' + name); return True
    while time.time() - t0 < timeout_s:
        try:
            st = page.evaluate(BBB_CLIENT)
            # 1. inside the client
            client = 'html5client' in page.url or st['guest']
            if st['ended'] or st['error'] or (client and BBB_DENIED.search(st['text']) and not st['users']):
                why = (st['error'] or next((m.group(0) for m in [BBB_DENIED.search(st['text'])] if m), 'the session ended')).strip()[:160]
                log('BigBlueButton: cannot enter: ' + why)
                return 'failed: ' + why
            if st['modal']:
                if st['listen']:
                    first_visible('[data-test="listenOnlyBtn"]').click(); say('listen', 'BigBlueButton: chose "Listen only" (never the microphone)')
                    time.sleep(2); continue
                if st['mic']:   # only the microphone is offered: close the dialog, stay without audio
                    close = first_visible('[data-test="audioModal"] [data-test="closeModal"], [data-test="closeModal"], '
                                          '[data-test="audioModal"] button[aria-label="Close"], [data-test="audioModal"] button[aria-label="بستن"]')
                    if close:
                        close.click()
                    else:
                        page.keyboard.press('Escape')
                    log('BigBlueButton: this room offers only the microphone for audio, which the agent never uses; '
                        'entered without class audio (chat and participants only)')
                    return 'joined (no audio: the room offers only the microphone)'
                time.sleep(1); continue
            if st['guest'] or (not (st['users'] or st['chat']) and BBB_LOBBY.search(st['text'])
                               and not page.locator('#joinFormName, input[name$="[join_name]"]').count()):
                say('lobby', 'BigBlueButton: waiting for the meeting to start or a moderator to let guests in')
                if state:
                    state('queued')
                time.sleep(3); continue
            if st['users'] or st['chat']:
                in_room_since = in_room_since or time.time()
                if st['audio']:
                    return 'joined'
                if st['joinAudio'] and not asked_audio and time.time() - in_room_since > 6:
                    asked_audio = True   # the dialog was closed or never shown: open it once to pick Listen only
                    first_visible('[data-test="joinAudio"]').click(); say('joinaudio', 'BigBlueButton: opened the audio dialog')
                    time.sleep(2); continue
                if time.time() - in_room_since > 25:
                    log('BigBlueButton: in the room, but no audio connected (no listen-only option appeared)')
                    return 'joined (no audio connected)'
                time.sleep(1); continue
            if client:   # the client is still loading: never type into or press anything else there
                time.sleep(2); continue
            # 2. Greenlight v3: /rooms/<id>/join
            gl = first_visible('#joinFormName')
            if gl:
                if page.locator('#joinFormAccessCode:visible, input[name=access_code]:visible').count() and \
                        not page.locator('#joinFormAccessCode, input[name=access_code]').first.input_value():
                    say('code', 'BigBlueButton: this room asks for an access code. Type it once in the opened window; '
                                'the agent then joins by itself')
                    if state:
                        state('needs_sign_in')
                    time.sleep(3); continue
                fill_name(gl)
                consent = first_visible('#consentCheck, input[type=checkbox][id*=consent i], input[type=checkbox][name=consent]')
                if consent and not consent.is_checked():
                    consent.check(); say('consent', 'BigBlueButton: ticked the room\'s recording notice (required to join)')
                btn = first_visible('.join-meeting-btn, form button[type=submit]')
                if btn and btn.is_enabled():
                    btn.click(); say('join', 'BigBlueButton: pressed Join Meeting'); time.sleep(4); continue
                time.sleep(2); continue
            # 3. Greenlight v2: /b/<id>
            g2 = first_visible('input[name$="[join_name]"]')
            if g2:
                fill_name(g2)
                btn = first_visible('#room-join, button.join-form, form button[type=submit], form input[type=submit]')
                if btn:
                    btn.click(); say('join', 'BigBlueButton: pressed Join'); time.sleep(4); continue
                g2.press('Enter'); time.sleep(4); continue
            # 4. a sign-in page (Greenlight, Moodle, a provider's panel): the student signs in once
            if st['password'] or BBB_SIGNIN.search(st['text']):
                say('acct', 'BigBlueButton: this room asks for an account (no guest entry). Sign in yourself in the opened '
                            'window once; the session is kept in the browser profile')
                if state:
                    state('needs_sign_in')
                time.sleep(3); continue
            # 5. a provider's or university's own join page: an empty name box and a Join / ورود / پیوستن button
            box = first_visible('input[type=text]:not([readonly]), input:not([type]):not([readonly])')
            if box and fill_name(box):
                time.sleep(0.5)
            btn, label, best = None, '', 0
            for el in page.locator('button, input[type=submit], input[type=button], a[role=button], [role=button]').all()[:80]:
                try:
                    if not el.is_visible():
                        continue
                    t = (el.inner_text() or el.get_attribute('value') or '').strip()
                except Exception:
                    continue
                if t and len(t) < 40 and BBB_JOIN_BTN.search(t) and not BBB_NOT_BTN.search(t):
                    score = 2 if re.search(r'کلاس|جلسه|اتاق|مهمان|meeting|session|room|class', t, re.I) else 1   # "ورود" alone may be a login
                    if score > best:
                        btn, label, best = el, t, score
            if btn and (not box or box.input_value()):
                btn.click(); say('generic', 'BigBlueButton: pressed "%s" on the join page' % label)
                time.sleep(4); continue
        except Exception as e:
            say('err' + type(e).__name__, 'BigBlueButton join: %r' % e)
        time.sleep(3)
    return 'timeout'


JOIN = {'skyroom': join_skyroom, 'adobeconnect': join_adobeconnect, 'bigbluebutton': join_bigbluebutton}
