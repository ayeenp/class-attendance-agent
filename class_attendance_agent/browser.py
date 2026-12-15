"""Connects to the class tab and runs the recorder and the platform adapter inside it.

Two ways to get a browser (config class.browser):
  attach  use the student's own Chromium-based browser started with --remote-debugging-port (class.cdp_url)
  launch  open a separate window of Chrome/Edge (or Playwright's Chromium) with its own profile, kept between runs
  auto    (default) attach if that port answers, otherwise launch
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
    def __init__(self, c, log=print):
        self.c, self.log = c, log
        self.url = c.get('url') or ''
        self.url_contains = c.get('url_contains') or self._key(self.url)
        self.pw = sync_playwright().start()
        mode = c.get('browser', 'auto')
        cdp = c.get('cdp_url', 'http://127.0.0.1:9222')
        if mode == 'attach' or (mode == 'auto' and _cdp_up(cdp)):
            self.browser = self.pw.chromium.connect_over_cdp(cdp); self.ctx = self.browser.contexts[0]; self.mode = 'attach'
        else:
            self.browser = None; self.ctx = self._launch(); self.mode = 'launch'
            for s in platforms.init_scripts():   # before any page loads (e.g. Adobe Connect's audio tap)
                self.ctx.add_init_script(s)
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
        os.makedirs(PROFILE, exist_ok=True)
        kw = dict(user_data_dir=PROFILE, headless=bool(self.c.get('headless', False)), viewport=None, permissions=[],
                  args=['--autoplay-policy=no-user-gesture-required'],
                  ignore_default_args=[] if self.c.get('mute', False) else ['--mute-audio'])
        for ch in ([self.c['channel']] if self.c.get('channel') else ['chrome', 'msedge', None]):
            try:
                ctx = self.pw.chromium.launch_persistent_context(channel=ch, **kw) if ch else self.pw.chromium.launch_persistent_context(**kw)
                self.log('opened a separate browser window (%s), profile %s' % (ch or 'chromium', PROFILE)); return ctx
            except Exception as e:
                last = e
        raise SystemExit('Could not start a browser: %s\nInstall Chrome or Edge, or run: python -m playwright install chromium' % last)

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

    def tabs(self):
        return [p.url for p in self.ctx.pages]

    def find(self):
        if self.page and not self.page.is_closed():
            return self.page
        key = self.url_contains
        self.page = next((p for p in self.ctx.pages if key and key in p.url), None)
        return self.page

    def open(self):
        """Find or open the class tab, pick the adapter, join if the platform can. Returns a short status."""
        p = self.find()
        if not p:
            if not self.url:
                return 'class tab not found (set class.url, or class.url_contains to match an open tab)'
            blank = next((x for x in self.ctx.pages if x.url in ('about:blank', 'chrome://newtab/')), None) if self.mode == 'launch' else None
            p = self.page = blank or self.ctx.new_page()
            self._init_page(p)
            p.goto(self.url, wait_until='domcontentloaded', timeout=60000)
        elif self.mode == 'attach':
            self._init_page(p)   # an already open tab: the scripts apply from its next load
        plat = platforms.resolve(self.c.get('adapter', 'auto'), p.url or self.url, p)
        if not plat:
            return ('no built-in adapter for %s. Built in: %s. Ask your coding agent to write one (SETUP.md, step 5).'
                    % (p.url, ', '.join(x['name'] for x in platforms.available())))
        self.platform = plat
        self.adapter_src = open(plat['path'], encoding='utf-8').read()
        j = platforms.JOIN.get(plat['name'])
        if j and self.c.get('join', True):
            name = self.c.get('_join_name')
            r = j(p, name, self.log, int(self.c.get('join_timeout_min', 30)) * 60)
            return 'platform %s, %s' % (plat['name'], r)
        return 'platform %s (sign in and enter the room in that tab yourself if needed)' % plat['name']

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
            note = ' (audio tap missing: the tab was open before the agent started; reload it once so audio can be captured)'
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

    def stop(self, close_window=False):
        self.teardown()
        try:
            if self.mode == 'launch' and close_window:
                self.ctx.close()
        finally:
            self.pw.stop()   # attach mode: disconnects only, the student's browser stays open
