"""Every AI call goes to one OpenAI-compatible endpoint (config "llm").

Three jobs, each with a named fallback: `asr` writes down what is said, `gate` reads the class log and says whether the
moment needs a look, `actor` hears the last seconds and decides. Each call has a wall-clock deadline; a failed or
unreadable answer is retried once on the same model and then goes to the fallback. A model that failed twice in a row
is skipped for a while, so a slow provider does not slow every call."""
import os, re, json, time, base64, collections, concurrent.futures as cf, requests
from . import localasr

DEFAULTS = {
    'asr': {'model': 'tinyasr', 'api': 'local', 'timeout': 10},       # on this machine, free
    'gate': {'model': 'deepseek/deepseek-v4.1-flash-1214', 'extra': {'reasoning': {'effort': 'none'},
             'provider': {'order': ['modelrun'], 'allow_fallbacks': True, 'max_price': {'prompt': 0.1, 'completion': 0.5}}}, 'timeout': 4},
    'gate_fallback': {'model': 'qwen/qwen3.7-flash', 'extra': {'reasoning': {'effort': 'none'}}, 'timeout': 6, 'log_chars': 8000},
    'actor': {'model': 'meta/muse-ember-1.1', 'extra': {'reasoning': {'effort': 'minimal'}}, 'timeout': 7},
    'actor_fallback': {'model': 'deepseek/deepseek-v4.1-flash-1214', 'audio': False, 'extra': {'reasoning': {'effort': 'none'},
                       'provider': {'order': ['modelrun'], 'allow_fallbacks': True, 'max_price': {'prompt': 0.1, 'completion': 0.5}}}, 'timeout': 7},
    'summary': {'model': 'deepseek/deepseek-v4.1-flash-1214', 'extra': {'reasoning': {'effort': 'none'}}, 'timeout': 90},
}
ROLES = ('asr', 'gate', 'actor')
BENCH_S = 90          # a model that failed twice in a row is tried after its fallback for this long
LANGUAGES = {'persian': 'fa', 'farsi': 'fa', 'english': 'en', 'arabic': 'ar', 'turkish': 'tr', 'french': 'fr', 'german': 'de'}


class Failed(Exception):
    """No model of the role gave a usable answer."""

    def __init__(self, role, why, account=False):
        Exception.__init__(self, '%s: %s' % (role, why))
        self.role, self.why, self.account = role, why, account      # account: the key was refused or has no credit


class Malformed(RuntimeError):
    pass


def net_problem(e):
    """A fix line when an exception is a network or proxy problem on this machine (not a model setting), else None.
    E.g. a SOCKS proxy in ALL_PROXY / HTTPS_PROXY without SOCKS support in requests, a proxy that refuses, no route
    (VPN), a TLS failure, a timeout."""
    s = '%s: %s' % (type(e).__name__, e)
    proxy = ', '.join(k for k in ('ALL_PROXY', 'all_proxy', 'HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy') if os.environ.get(k))
    if 'SOCKS' in s or ('InvalidSchema' in s and 'socks' in s.lower()):
        return ('a SOCKS proxy is set (%s) but SOCKS support is missing: pip install -e . again in the repo (installs PySocks), '
                'or pip install "requests[socks]"; or unset the proxy variable for caa' % (proxy or 'proxy environment variables'))
    if isinstance(e, requests.exceptions.InvalidSchema):
        return 'the proxy setting (%s) has a scheme requests cannot use: use http://, https:// or socks5://' % (proxy or 'proxy environment variables')
    if isinstance(e, requests.exceptions.ProxyError):
        return 'the proxy (%s) refused or is down: start it or unset the variable for caa' % (proxy or 'proxy environment variables')
    if isinstance(e, requests.exceptions.SSLError):
        return 'TLS failed (a proxy or firewall in the way?): check the network or proxy on this machine'
    if isinstance(e, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)):
        return 'no connection to the endpoint from this machine: check the network or VPN%s' % ((' and the proxy (%s)' % proxy) if proxy else '')
    return None


def trim(log, limit):
    """The newest `limit` characters of the class log, whole lines, after what the agent itself did before that."""
    if not limit or len(log) <= limit:
        return log
    cut = log.find('\n', len(log) - limit)
    old, new = log[:cut], log[cut + 1:]
    mine = [line for line in old.split('\n') if ' ME ' in line[:16]][-20:]
    return '\n'.join(['(earlier lines left out)'] + mine + [new])


def parse_gate(text):
    m = re.search(r'"?check"?\s*[:=]\s*"?(true|false)', text or '', re.I) or re.fullmatch(r'\s*"?(true|false)"?[.\s]*', text or '', re.I)
    if not m:
        raise Malformed('no true or false in %r' % (text or '')[:80])
    return m.group(1).lower() == 'true'


def parse_act(text):
    """The first JSON object in the answer that has `acts` (a list) or `wait`."""
    s, dec, i = text or '', json.JSONDecoder(), 0
    while True:
        i = s.find('{', i)
        if i < 0:
            raise Malformed('no decision object in %r' % s[:120])
        try:
            d, _ = dec.raw_decode(s, i)
        except ValueError:
            i += 1
            continue
        if isinstance(d, dict) and (isinstance(d.get('acts'), list) or d.get('wait')):
            d['acts'] = [a for a in d.get('acts') or [] if isinstance(a, dict)]
            return d
        i += 1


class LLM:
    def __init__(self, cfg, log, note=None):
        self.base = cfg.get('base_url', 'https://openrouter.ai/api/v1').rstrip('/')
        self.key = os.environ.get(cfg.get('api_key_env', 'CLASS_ATTENDANCE_API_KEY'), '')
        self.models = cfg.get('models') or {}
        self.log = log                          # a failure the user should see (an `error` event)
        self.note = note or (lambda m: None)    # a retried blip (a `note` event)
        self.cost = 0.0
        self.cost_by_role = collections.Counter()
        self.calls = collections.Counter()
        self.streak = collections.Counter()     # failures in a row of each model slot
        self.bench = {}                         # slot -> until when it goes after its fallback
        self.io = cf.ThreadPoolExecutor(12)

    @property
    def openrouter(self):
        return 'openrouter.ai' in self.base

    def spec(self, slot):
        """The settings of one model slot: the config over the defaults. A string is just the model id. A config that
        names another model does not inherit the default's provider-specific extras."""
        d = dict(DEFAULTS.get(slot) or {})
        s = self.models.get(slot)
        if isinstance(s, str):
            s = {'model': s}
        if s:
            if s.get('model') and s['model'] != d.get('model'):
                d.pop('extra', None)
                d.pop('api', None)
                d.pop('audio', None)
            d.update(s)
        d.setdefault('extra', {})
        d.setdefault('timeout', 10)
        if not self.openrouter:
            d['extra'] = {k: v for k, v in d['extra'].items() if k != 'provider'}
        return d

    # ---- transport ----
    def _post(self, path, timeout, **kw):
        """POST with a wall-clock deadline: a provider that trickles its answer cannot hold the agent."""
        fut = self.io.submit(requests.post, self.base + path, headers={'Authorization': 'Bearer ' + self.key}, timeout=timeout, **kw)
        try:
            r = fut.result(timeout=timeout)
        except cf.TimeoutError:
            raise requests.Timeout('no answer within %s s' % timeout)
        if not r.ok:
            e = RuntimeError('%s %s' % (r.status_code, r.text[:200]))
            e.status = r.status_code
            try:
                e.retry_after = float(r.headers.get('Retry-After') or 0)
            except ValueError:
                e.retry_after = 0
            raise e
        try:
            return r.json()
        except ValueError:
            raise Malformed('the answer is not JSON: %r' % r.text[:120])

    def _count(self, role, j):
        c = float((j.get('usage') or {}).get('cost') or 0)
        self.cost += c
        self.cost_by_role[role] += c
        self.calls[role] += 1

    def chat(self, slot, messages, timeout=None, _role=None, **kw):
        """One chat completion on one slot, no retry. Returns the message."""
        s = self.spec(slot)
        body = {'model': s['model'], 'temperature': 0, 'messages': messages}
        body.update(s['extra'])
        body.update(kw)
        if self.openrouter:
            body.setdefault('usage', {'include': True})
        j = self._post('/chat/completions', timeout or s['timeout'], json=body)
        self._count(_role or slot.split('_')[0], j)
        try:
            return j['choices'][0]['message']
        except (KeyError, IndexError, TypeError):
            raise Malformed('no message in the answer: %r' % json.dumps(j)[:160])

    def _attempts(self, role):
        first, second = role, role + '_fallback'
        if not self.models.get(second) and (second in self.models or second not in DEFAULTS):     # none set, or `false`
            return [first, first]
        if self.bench.get(first, 0) > time.time():
            return [second, second, first]
        return [first, first, second]

    def _run(self, role, do):
        """`do(slot)` on the role's models until one gives a usable answer. Returns (answer, slot)."""
        last, skip = 'no model', set()
        for slot in self._attempts(role):
            if slot in skip:
                continue
            try:
                out = do(slot)
                self.streak[slot] = 0
                return out, slot
            except Exception as e:
                last = e
                status = getattr(e, 'status', None)
                if status in (401, 402, 403):
                    self.log('%s: the model key was refused or has no credit (%s)' % (role, str(e)[:160]))
                    raise Failed(role, str(e)[:200], account=True)
                if self.spec(slot).get('api') == 'local':
                    skip.add(slot)      # this machine is too busy, or it is not installed: the same call would wait again
                self.streak[slot] += 1
                if self.streak[slot] >= 2:
                    self.bench[slot] = time.time() + BENCH_S
                self.note('%s: %s failed (%s: %s)' % (role, self.spec(slot)['model'], type(e).__name__, str(e)[:160]))
                if isinstance(e, localasr.Unavailable) or (status and 400 <= status < 500 and status not in (408, 429)):
                    skip.add(slot)      # a bad model or request: asking again changes nothing
                elif status == 429 or (status or 0) >= 500:
                    time.sleep(min(1.5, max(0.5, getattr(e, 'retry_after', 0) or 0.5)))
        self.log('%s failed on every model: %s' % (role, str(last)[:200]))
        raise Failed(role, str(last)[:200])

    # ---- the three jobs ----
    def transcribe(self, b64, fmt, language='', hint='', pcm=None, lead=0.0):
        """What is said in the clip ('' for no words). `pcm` is the same sound for a local model, with `lead` seconds before
        it. Raises Failed."""
        def do(slot):
            s = self.spec(slot)
            if s.get('api') == 'local':
                if pcm is None:
                    raise localasr.Unavailable('no decoded sound (ffmpeg is missing)')
                text = self.io.submit(localasr.transcribe, pcm, LANGUAGES.get(str(language).strip().lower()), lead).result(timeout=s['timeout'])
                self.calls['asr_local'] += 1
                return text
            if s.get('api') == 'chat':
                prompt = 'Transcribe this %s classroom audio exactly, in its own script. Output only the transcript, or nothing when there are no words.' % language
                m = self.chat(slot, [{'role': 'user', 'content': [{'type': 'text', 'text': prompt},
                                     {'type': 'input_audio', 'input_audio': {'data': b64, 'format': fmt}}]}], max_tokens=500)
                return (m.get('content') or '').strip()
            code = LANGUAGES.get(str(language).strip().lower())
            fields = dict({'model': s['model'], 'response_format': 'json'}, **({'language': code} if code else {}),
                          **({'prompt': hint} if hint else {}), **s['extra'])
            try:
                if self.openrouter:
                    j = self._post('/audio/transcriptions', s['timeout'], json=dict(fields, input_audio={'data': b64, 'format': fmt}))
                else:       # the OpenAI form of the same call
                    j = self._post('/audio/transcriptions', s['timeout'], data=fields,
                                   files={'file': ('clip.' + fmt, base64.b64decode(b64), 'audio/' + fmt)})
            except RuntimeError as e:
                if getattr(e, 'status', None) == 400 and 'NO_WORDS' in str(e):
                    return ''
                raise
            if not isinstance(j.get('text'), str):
                raise Malformed('no text in the answer: %r' % json.dumps(j)[:160])
            self._count('asr', j)
            return j['text'].strip()
        return self._run('asr', do)[0]

    def gate(self, system, log, newest):
        """Should the deciding model look now? Raises Failed."""
        def do(slot):
            m = self.chat(slot, [{'role': 'system', 'content': system}, {'role': 'user', 'content': [
                {'type': 'text', 'text': 'CLASS LOG:\n' + trim(log, self.spec(slot).get('log_chars'))}, {'type': 'text', 'text': newest}]}], max_tokens=40)
            return parse_gate(m.get('content') or '')
        return self._run('gate', do)[0]

    def act(self, system, log, audio, now):
        """The decision: {'acts': [...], 'why', 'tx', 'wait'?, 'model', 'slot', 'reasoning'}. audio = (base64, format)
        or None. Raises Failed."""
        content = []
        if audio:
            content.append({'type': 'input_audio', 'input_audio': {'data': audio[0], 'format': audio[1]}})
        content.append({'type': 'text', 'text': now + ('' if audio else '\n(no sound attached: go by the "heard" lines, an automatic transcript that can have errors)')})

        def do(slot):
            seen = [{'type': 'text', 'text': 'CLASS LOG:\n' + trim(log, self.spec(slot).get('log_chars'))}] + [
                c for c in content if c['type'] != 'input_audio' or self.spec(slot).get('audio') is not False]      # audio: false = text only
            m = self.chat(slot, [{'role': 'system', 'content': system}, {'role': 'user', 'content': seen}], max_tokens=1200)
            d = parse_act(m.get('content') or '')
            r = m.get('reasoning') or m.get('reasoning_content')
            d.update(model=self.spec(slot)['model'], slot=slot, reasoning=r.strip() if isinstance(r, str) and r.strip() else None)
            return d
        return self._run('actor', do)[0]

    def check_key(self, timeout=15):
        """One cheap call that only checks the key. Returns (ok, detail, network_fix). OpenRouter: GET /key; others:
        GET /models. ok None = reached but the key could not be verified there; network_fix is set when the endpoint
        could not be reached at all (then ok is None and the key is unchecked, which is not a pass)."""
        url = self.base + ('/key' if self.openrouter else '/models')
        try:
            r = requests.get(url, headers={'Authorization': 'Bearer ' + self.key}, timeout=timeout)
        except Exception as e:
            return None, 'not checked: could not reach %s (%s: %s)' % (self.base, type(e).__name__, str(e).split(chr(10))[0][:140]), \
                net_problem(e) or 'check the network on this machine and llm.base_url'

        if r.status_code in (401, 403):
            return False, '%d from %s: the key was refused (%s)' % (r.status_code, self.base, r.text[:120].strip()), None
        if not r.ok:
            return None, '%s answered %d to %s (key not verified)' % (self.base, r.status_code, url.rsplit('/', 1)[1]), None
        try:
            d = (r.json() or {}).get('data') or {}
            if isinstance(d, dict) and 'limit_remaining' in d and d['limit_remaining'] is not None and d['limit_remaining'] <= 0:
                return False, 'the key works but has no credit left (limit_remaining %s)' % d['limit_remaining'], None
        except Exception:
            pass
        return True, 'accepted by %s' % self.base, None
