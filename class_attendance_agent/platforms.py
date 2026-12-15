"""Built-in platforms. Each adapter file in adapters/ declares, in its header comments:
  // @match <regex>        (any number; tested against the class URL)
  // @detect <JS expression that is true on this platform's pages>   (optional, used when no @match fits)
Dropping a new adapters/<name>.js with these lines makes it a supported platform; no Python change needed.
Platforms with a join helper below can also enter the room by themselves (Skyroom)."""
import os, re, time

ADAPTERS = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'adapters')


def available():
    out = []
    for f in sorted(os.listdir(ADAPTERS)):
        if not f.endswith('.js'):
            continue
        head = open(os.path.join(ADAPTERS, f), encoding='utf-8').read(3000)
        out.append({'name': f[:-3], 'path': os.path.abspath(os.path.join(ADAPTERS, f)),
                    'match': re.findall(r'^//\s*@match\s+(\S+)', head, re.M),
                    'detect': (re.findall(r'^//\s*@detect\s+(.+)$', head, re.M) or [None])[0]})
    return out


def by_url(url):
    for p in available():
        if any(re.search(m, url or '', re.I) for m in p['match']):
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


def resolve(adapter, url, page=None):
    """adapter: 'auto', a platform name, or a path to a .js file."""
    if adapter and adapter != 'auto':
        if os.path.exists(adapter):
            return {'name': os.path.basename(adapter)[:-3], 'path': os.path.abspath(adapter)}
        p = next((x for x in available() if x['name'] == adapter), None)
        if p:
            return p
        raise SystemExit('Adapter %r not found. Built in: %s' % (adapter, ', '.join(x['name'] for x in available())))
    return by_url(url) or (by_page(page) if page else None)


# ---------- join helpers: enter the room without the student ----------

def join_skyroom(page, name, log, timeout_s=1800):
    """Guest entry on Skyroom rooms (vc.<university>/ch/<room>, skyroom.online/ch/...). Waits in the queue until the
    teacher (operator) opens the room, types the guest name when asked. Never enables mic or camera. If the room only
    allows signed-in users, the student signs in once in the opened window; the session is kept in the browser profile."""
    t0 = time.time(); said = set()
    def say(k, m):
        if k not in said:
            said.add(k); log(m)
    while time.time() - t0 < timeout_s:
        try:
            if page.locator('row.user-row').count():
                return 'joined'
            guest = page.locator('#btn_guest')
            if guest.count() and guest.first.is_visible():
                user = page.locator('#username')
                if user.count() and user.first.input_value():
                    say('acct', 'Skyroom: a username is filled in; waiting for you to sign in (or clear it for guest entry)')
                else:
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
            body = page.inner_text('body')[:400]
            if 'اپراتور' in body or 'operator' in body.lower() or 'صف' in body:
                say('queue', 'Skyroom: waiting in the queue until the teacher opens the room')
        except Exception as e:
            say('err' + type(e).__name__, 'Skyroom join: %r' % e)
        time.sleep(3)
    return 'timeout'


JOIN = {'skyroom': join_skyroom}
