"""Connects to the class tab and runs the recorder and the platform adapter inside it.

Two ways to get a browser (config class.browser):
  launch  (default; also what `auto` means) open a separate Chrome/Edge (or Playwright's Chromium) with its own profile
          (~/.class-attendance-agent/browser, kept between runs; class.headless: true hides the window)
  attach  use the student's own Chromium-based browser started with --remote-debugging-port (class.cdp_url). Only when
          set explicitly: the agent then works in a browser it did not start, so it touches only the class tab and closes
          that tab at the end if it opened it.
With class.url set, the tab is opened if it is not already open, and the platform's join helper (if any) enters the room."""
import json, os, re, time, urllib.parse, urllib.request
from playwright.sync_api import sync_playwright
from . import platforms

HERE = os.path.dirname(os.path.abspath(__file__))
RECORDER = open(os.path.join(HERE, '..', 'js', 'recorder.js'), encoding='utf-8').read()
TICK = r"""() => { const R = window.__caRec, A = window.__caAdapter; const c = R ? R.chunks.splice(0) : [];
  let s = null, err = null; try { s = A ? A.state() : null; } catch (e) { err = String(e); }
  return JSON.stringify({ rec: !!R, adapter: !!A, sources: R ? R.sources : 0, ctxState: R ? R.ctxState : '', c: c.slice(-3), state: s, err }); }"""
ACTIONS = r"""() => JSON.stringify(Object.entries((window.__caAdapter || {}).actions || {}).map(([k, v]) =>
  ({ name: k, description: v.description || k, params: v.params || {}, required: v.required || Object.keys(v.params || {}) })))"""
RUN = r"""async ([n, a, ctx]) => { const act = window.__caAdapter.actions[n]; if (!act) return JSON.stringify({ error: 'no such action' });
  const r = await act.run(a || {}, ctx || {}); return JSON.stringify(r === undefined ? null : r); }"""
TAPPED = r"""() => { if (window.__caTap) return true; for (const f of document.querySelectorAll('iframe')) {
  try { if (f.contentWindow.__caTap) return true; } catch (e) {} } return false; }"""
PROFILE = os.path.join(os.path.expanduser('~'), '.class-attendance-agent', 'browser')


def _cdp_up(url):
    try:
        urllib.request.urlopen(url.rstrip('/') + '/json/version', timeout=2).read(); return True
    except Exception:
        return False


class Browser:
    def __init__(self, c, log=print, on_state=None, profile=None):
        self.c, self.log, self.on_state = c, log, on_state
        self.profile = profile or PROFILE
        self.url = c.get('url') or ''
        self.url_contains = c.get('url_contains') or self._key(self.url)
        self.pw = sync_playwright().start()
        mode = c.get('browser') or 'launch'
        cdp = c.get('cdp_url', 'http://127.0.0.1:9222')
        self.opened_tab = False      # True when this run opened the class tab itself (closed again at the end)
        self.found_open = False      # attach: the class tab was already open
        self.reloaded = False
        self.title = ''
        self.ws_at = None            # last websocket frame from the class server (see silent_s)
        try:
            if mode == 'attach':
                if not _cdp_up(cdp):
                    raise RuntimeError('no browser answers at %s (start it with --remote-debugging-port, see SETUP.md, '
                                       'or use class.browser: launch)' % cdp)
                self.browser = self.pw.chromium.connect_over_cdp(cdp); self.ctx = self.browser.contexts[0]; self.mode = 'attach'
                self.desc = 'attached to your browser at %s' % cdp
            else:
                self.browser = None; self.ctx = self._launch(); self.mode = 'launch'
                for s in platforms.init_scripts():   # before any page loads (e.g. Adobe Connect's audio tap)
                    self.ctx.add_init_script(s)
        except Exception:
            self.pw.stop(); raise
        self.log('browser: ' + self.desc)
        self.page = None
        self.platform = None
        self.adapter_src = None

    @staticmethod
    def _key(url):
        if not url:
            return ''
        u = urllib.parse.urlparse(url)
        return u.netloc + u.path.rstrip('/')

    def _launch(self):
        os.makedirs(self.profile, exist_ok=True)
        kw = dict(user_data_dir=self.profile, headless=bool(self.c.get('headless', False)), viewport=None, permissions=[],
                  args=['--autoplay-policy=no-user-gesture-required'],
                  ignore_default_args=[] if self.c.get('mute', False) else ['--mute-audio'])
        errs = []
        for ch in ([self.c['channel']] if self.c.get('channel') else ['chrome', 'msedge', None]):
            try:
                ctx = self.pw.chromium.launch_persistent_context(channel=ch, **kw) if ch else self.pw.chromium.launch_persistent_context(**kw)
                self.desc = 'launched its own %s%s, profile %s' % (ch or 'Playwright Chromium', ' (headless)' if kw['headless'] else ' window', self.profile)
                return ctx
            except Exception as e:
                errs.append((ch or 'chromium', str(e)))
        # report the first real failure: the later fallbacks usually only say "not installed", which hides it
        real = [x for x in errs if "Executable doesn't exist" not in x[1] and 'is not found' not in x[1] and 'not installed' not in x[1].lower()]
        ch, last = (real or errs)[0]
        msg = '%s: %s' % (ch, last.split('\n')[0][:300])
        if any(k in last for k in ('ProcessSingleton', 'SingletonLock', 'user data directory is already in use')) or \
                ('profile' in last.lower() and 'in use' in last.lower()):
            msg = 'the browser profile %s is in use by another run (one launched browser at a time)' % self.profile
        raise RuntimeError('could not start a browser: %s. Install Chrome or Edge, or run: python -m playwright install chromium' % msg)

    def _init_page(self, p):
        """Attach mode: add the adapters' @init scripts to this tab only (never to the student's other tabs)."""
        if self.mode != 'attach' or getattr(p, '_ca_init', False):
            return
        try:
            cdp = self.ctx.new_cdp_session(p)
            cdp.send('Page.enable')   # without it Chrome does not run the scripts
            for s in platforms.init_scripts():
                cdp.send('Page.addScriptToEvaluateOnNewDocument', {'source': s})
            self._cdp = getattr(self, '_cdp', []) + [cdp]   # keep the session: closing it drops the scripts
            p._ca_init = True
        except Exception as e:
            self.log('could not add init scripts to the class tab: %r' % e)


    def find(self):
        if self.page and not self.page.is_closed():
            return self.page
        key = self.url_contains
        self.page = next((p for p in self.ctx.pages if key and key in p.url), None)
        return self.page

    def open(self, timeout_s=None):
        """Find or open the class tab, pick the adapter, join if the platform can (waiting up to timeout_s, default
        class.join_timeout_min). Returns a short status."""
        p = self.find()
        if not p:
            if not self.url:
                return 'class tab not found (set class.url, or class.url_contains to match an open tab)'
            blank = next((x for x in self.ctx.pages if x.url in ('about:blank', 'chrome://newtab/')), None) if self.mode == 'launch' else None
            p = self.page = blank or self.ctx.new_page()
            self.opened_tab = self.opened_tab or not blank
            self._init_page(p); self._watch(p)
            p.goto(self.url, wait_until='domcontentloaded', timeout=60000)
        elif self.mode == 'attach':
            self._init_page(p)   # an already open tab: the scripts apply from its next load
            self.found_open = True
        try:
            self.title = (p.title() or '').strip()
        except Exception:
            pass
        plat = platforms.resolve(self.c.get('adapter', 'auto'), p.url or self.url, p)
        if not plat:
            return ('no adapter for %s. Installed: %s. Write one (caa adapter new <platform>, SETUP.md step 6) or pass '
                    '--adapter <name or path>' % (p.url, ', '.join(x['name'] for x in platforms.available())))
        self.platform = plat
        self.adapter_src = open(plat['path'], encoding='utf-8').read()
        if getattr(self, 'found_open', False) and plat.get('init') and not self.reloaded and self.c.get('reload_for_audio', True):
            # a tab that was open before the agent started has no audio tap (it must be there before the page loads):
            # reload it once; the join helper then enters the room again if the reload left it
            try:
                if not p.evaluate(TAPPED):
                    self.reloaded = True
                    self.log('reloading the class tab once so its audio can be captured (it was open before the agent started)')
                    p.reload(wait_until='domcontentloaded', timeout=60000)
            except Exception as e:
                self.log('could not reload the class tab: %r' % e)
        return self._join(p, timeout_s)

    def _join(self, p, timeout_s=None):
        """Enter the room through the platform's join helper, if it has one."""
        plat = self.platform
        self._watch(p)
        j = platforms.JOIN.get(plat['name'])
        if j and self.c.get('join', True):
            name = self.c.get('_join_name')
            if self.on_state:
                self.on_state('joining')
            if timeout_s is None:
                timeout_s = float(self.c.get('join_timeout_min', 30)) * 60
            r = j(p, name, self.log, int(timeout_s), state=self.on_state, url=self.url or None,
                  queue_recheck_s=float(self.c.get('queue_recheck_s', 300) or 0))
            try:
                self.title = (p.title() or '').strip() or self.title
            except Exception:
                pass
            self.ws_at = time.time() if self.ws_at else None   # silence counts from here, not from before the join
            return 'platform %s, %s' % (plat['name'], r)
        return 'platform %s (sign in and enter the room in that tab yourself if needed)' % plat['name']

    def rejoin(self, timeout_s=None):
        """The student dropped out of the room: open the class link again in the same tab (a new one if that tab is
        gone or crashed) and enter through the join helper. Returns a short status like open()."""
        p = self.find()
        if p and self.url:
            try:
                p.goto(self.url, wait_until='domcontentloaded', timeout=60000)
                return self._join(p, timeout_s)
            except Exception as e:
                self.log('could not reload the class tab (%s); opening a new one' % str(e).split('\n')[0][:200])
                try:
                    p.close()
                except Exception:
                    pass
                self.page = None
        return self.open(timeout_s)

    def fix_name(self, name, rename=False):
        """Fill a name prompt the room shows, or (rename=True) change the student's name where the platform lets a
        guest do that (platforms.NAME_FIX). Returns a short status; 'cannot: ...' when it is not possible here."""
        plat = (self.platform or {}).get('name')
        f = platforms.NAME_FIX.get(plat)
        if not f:
            return 'cannot: %s does not let a guest change the name after entering' % (plat or 'this platform')
        p = self.find()
        if not p:
            return 'cannot: class tab not found'
        try:
            return f(p, name, self.log, rename=rename)
        except Exception as e:
            return 'cannot: %s' % str(e).split('\n')[0][:160]

    def _watch(self, p):
        """Remember when the page last heard from its server over a websocket (for platforms that rejoin after a
        silence: @rejoin-after-silence)."""
        if getattr(p, '_ca_ws', False):
            return
        p._ca_ws = True
        def on_ws(ws):
            self.ws_at = time.time()
            ws.on('framereceived', lambda _: setattr(self, 'ws_at', time.time()))
        p.on('websocket', on_ws)

    def silent_s(self):
        """Seconds since the class tab last heard from its server over a websocket (0 when it never opened one)."""
        return time.time() - self.ws_at if self.ws_at else 0

    def inject(self):
        p = self.find()
        if not p:
            return 'class tab not found'
        if not self.adapter_src:
            return self.open()
        a = p.evaluate('() => { ' + self.adapter_src + '\n return !!window.__caAdapter; }')
        r = p.evaluate(RECORDER)
        note = ''
        if (self.platform or {}).get('init') and not p.evaluate(TAPPED):
            note = ' (audio tap missing: the tab was open before the agent started; reload the class tab once so audio can be captured)'
        return 'recorder %s, adapter %s%s' % (r, 'ok' if a else 'missing', note)

    def tick(self):
        p = self.find()
        if not p:
            return None
        return json.loads(p.evaluate(TICK))

    def actions(self):
        p = self.find()
        return json.loads(p.evaluate(ACTIONS)) if p and self.adapter_src else []

    def act(self, name, args, ctx):
        p = self.find()
        if not p:
            return 'class tab not found'
        r = json.loads(p.evaluate(RUN, [name, args, ctx]))
        if isinstance(r, dict) and r.get('keyboard'):
            k = r['keyboard']
            if k.get('text'):
                p.keyboard.insert_text(k['text'])
            if k.get('press'):
                p.keyboard.press(k['press'])
            return 'typed'
        return r

    def teardown(self):
        """Stop the recorder and remove the adapter from the class tab."""
        try:
            p = self.find()
            if p:
                p.evaluate("() => window.__caRecStop ? window.__caRecStop() : 'none'")
        except Exception:
            pass

    def stop(self):
        """Launch mode: closes the browser it started. Attach mode: closes only the class tab if this run opened it, then
        disconnects; the student's browser and their other tabs stay as they were."""
        self.teardown()
        try:
            if self.mode == 'launch':
                self.ctx.close()
            elif self.opened_tab and self.page and not self.page.is_closed():
                self.page.close()
        except Exception:
            pass
        finally:
            self.pw.stop()
