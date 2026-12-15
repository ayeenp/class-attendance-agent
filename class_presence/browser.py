"""Connects to the user's own Chromium-based browser over the DevTools protocol (Playwright), finds the class tab,
injects the recorder and the platform adapter, reads state and runs actions."""
import json, os
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
RECORDER = open(os.path.join(HERE, '..', 'js', 'recorder.js'), encoding='utf-8').read()
TICK = r"""() => { const R = window.__cpRec, A = window.__cpAdapter; const c = R ? R.chunks.splice(0) : [];
  let s = null, err = null; try { s = A ? A.state() : null; } catch (e) { err = String(e); }
  return JSON.stringify({ rec: !!R, adapter: !!A, sources: R ? R.sources : 0, ctxState: R ? R.ctxState : '', c: c.slice(-3), state: s, err }); }"""
ACTIONS = r"""() => JSON.stringify(Object.entries((window.__cpAdapter || {}).actions || {}).map(([k, v]) =>
  ({ name: k, description: v.description || k, params: v.params || {}, required: v.required || Object.keys(v.params || {}) })))"""
RUN = r"""async ([n, a, ctx]) => { const act = window.__cpAdapter.actions[n]; if (!act) return JSON.stringify({ error: 'no such action' });
  const r = await act.run(a || {}, ctx || {}); return JSON.stringify(r === undefined ? null : r); }"""


class Browser:
    def __init__(self, cdp_url, url_contains, adapter_path):
        self.url_contains = url_contains
        self.adapter_src = open(adapter_path, encoding='utf-8').read()
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.connect_over_cdp(cdp_url)
        self.page = None

    def tabs(self):
        return [p.url for c in self.browser.contexts for p in c.pages]

    def find(self):
        if self.page and not self.page.is_closed():
            return self.page
        self.page = next((p for c in self.browser.contexts for p in c.pages if self.url_contains in p.url), None)
        return self.page

    def inject(self):
        p = self.find()
        if not p:
            return 'class tab not found (url must contain %r)' % self.url_contains
        a = p.evaluate('() => { ' + self.adapter_src + '\n return !!window.__cpAdapter; }')
        r = p.evaluate(RECORDER)
        return 'recorder %s, adapter %s' % (r, 'ok' if a else 'missing')

    def tick(self):
        p = self.find()
        if not p:
            return None
        return json.loads(p.evaluate(TICK))

    def actions(self):
        p = self.find()
        return json.loads(p.evaluate(ACTIONS)) if p else []

    def act(self, name, args, ctx):
        p = self.find()
        if not p:
            return 'class tab not found'
        r = json.loads(p.evaluate(RUN, [name, args, ctx]))
        if isinstance(r, dict) and r.get('keyboard'):   # adapters that need real typing focus the box and return this
            k = r['keyboard']
            if k.get('text'):
                p.keyboard.insert_text(k['text'])
            if k.get('press'):
                p.keyboard.press(k['press'])
            return 'typed'
        return r

    def stop(self):
        self.pw.stop()   # disconnects only; the user's browser stays open
