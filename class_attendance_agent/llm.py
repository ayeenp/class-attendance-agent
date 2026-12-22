"""Every AI call goes to one OpenAI-compatible endpoint (config "llm")."""
import os, re, json, time, base64, subprocess, collections, requests

NUM = re.compile(r'(?<![\d.])(0(?:\.\d+)?|1(?:\.0+)?|\.\d+)(?![\d.])')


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


class LLM:
    def __init__(self, cfg, log, note=None):
        self.base = cfg.get('base_url', 'https://openrouter.ai/api/v1').rstrip('/')
        self.key = os.environ.get(cfg.get('api_key_env', 'CLASS_ATTENDANCE_API_KEY'), '')
        self.models = cfg.get('models', {})
        self.audio_format = cfg.get('audio_format', 'webm')
        self.log = log                          # a failure the user should see (an `error` event)
        self.note = note or (lambda m: None)    # a retried blip (a `note` event)
        self.cost = 0.0
        self.cost_by_role = collections.Counter()
        self.calls = collections.Counter()
        self.last_decision = None

    def _spec(self, role):
        s = self.models[role]
        return (s, {}) if isinstance(s, str) else (s['model'], s.get('extra') or {})

    def chat(self, role, messages, timeout=15, model=None, _role=None, **kw):
        m, extra = self._spec(role)
        body = {'model': model or m, 'temperature': 0, 'messages': messages}
        body.update(extra); body.update(kw)   # call-site settings win over config extras
        if 'openrouter.ai' in self.base:
            body.setdefault('usage', {'include': True})
        r = requests.post(self.base + '/chat/completions', headers={'Authorization': 'Bearer ' + self.key}, json=body, timeout=timeout)
        if not r.ok:
            e = RuntimeError('%s %s' % (r.status_code, r.text[:200]))
            e.status = r.status_code
            try:
                e.retry_after = float(r.headers.get('Retry-After') or 0)
            except ValueError:
                e.retry_after = 0
            raise e
        j = r.json()
        c = float((j.get('usage') or {}).get('cost') or 0)
        self.cost += c; self.cost_by_role[_role or role] += c
        self.calls[_role or role] += 1
        return j['choices'][0]['message']

    def _audio(self, b64, fmt=None):
        fmt = fmt or self.audio_format
        if fmt == 'webm':
            return {'data': b64, 'format': 'webm'}
        cmd = ['ffmpeg', '-loglevel', 'error', '-i', 'pipe:0', '-ac', '1', '-ar', '16000']
        if fmt == 'ogg':
            cmd += ['-c:a', 'libopus', '-b:a', '24k', '-f', 'ogg', 'pipe:1']
        else:
            cmd += ['-f', fmt, 'pipe:1']
        try:
            r = subprocess.run(cmd, input=base64.b64decode(b64), capture_output=True, timeout=20)
        except FileNotFoundError:
            raise RuntimeError('ffmpeg not found (needed to convert audio to %s)' % fmt)
        if r.returncode != 0 or not r.stdout:
            err = (r.stderr or b'').decode('utf-8', 'replace').strip()[:160]
            raise RuntimeError('ffmpeg -> %s failed: %s' % (fmt, err or ('exit %d' % r.returncode)))
        return {'data': base64.b64encode(r.stdout).decode(), 'format': fmt}

    @staticmethod
    def transient(e):
        """Worth one retry: rate limit (429), a 5xx, a timeout or a dropped connection."""
        st = getattr(e, 'status', None)
        return st == 429 or (st or 0) >= 500 or isinstance(e, (requests.Timeout, requests.ConnectionError))

    @staticmethod
    def format_refused(e):
        """True when the endpoint refused the audio format (e.g. 400 'only mp3/flac/m4a/wav/ogg')."""
        if getattr(e, 'status', None) != 400:
            return False
        s = str(e).lower()
        return 'audio' in s and any(w in s for w in ('format', 'codec', 'mime', 'unsupported', 'invalid', 'only mp3', 'webm', 'ogg'))

    def _prob(self, role, messages, timeout=8, on_format_refused=None):
        """One 0-1 number. Retries once (converting refused audio to ogg/opus when on_format_refused is given, or
        after a short pause on a rate limit or timeout); logs an error only when the retry fails too."""
        last = None
        for attempt in (1, 2):
            try:
                x = NUM.search(self.chat(role, messages, timeout=timeout, max_tokens=8).get('content') or '')
                if x:
                    return float(x.group(1))
                last = 'no number in the answer'
            except Exception as e:
                last = e
                if attempt == 1:
                    if on_format_refused and self.format_refused(e):
                        self.note('%s refused %s audio, retrying as ogg/opus' % (role, self.audio_format))
                        try:
                            messages = on_format_refused()
                            continue
                        except Exception as ce:
                            last = ce
                            break
                    self.note('%s error %r, retrying' % (role, e))
                if attempt == 1 and self.transient(e):
                    time.sleep(min(2.0, max(0.5, getattr(e, 'retry_after', 0) or 0.5)))
        self.log('%s error %r (after a retry)' % (role, last))
        return 0.0

    def listen(self, prompt, b64):
        make = lambda fmt=None: [{'role': 'user', 'content': [{'type': 'text', 'text': prompt}, {'type': 'input_audio', 'input_audio': self._audio(b64, fmt)}]}]
        fallback = (lambda: make('ogg')) if self.audio_format != 'ogg' else None
        return self._prob('listener', make(), on_format_refused=fallback)

    def room(self, prompt):
        return self._prob('room', [{'role': 'user', 'content': prompt}])

    def transcribe(self, b64, language):
        prompt = 'Transcribe this %s classroom audio exactly, in its own script. Output only the transcript.' % language
        make = lambda fmt=None: [{'role': 'user', 'content': [{'type': 'text', 'text': prompt}, {'type': 'input_audio', 'input_audio': self._audio(b64, fmt)}]}]
        msgs = make()
        for attempt in (1, 2):
            try:
                m = self.chat('transcriber', msgs, timeout=25, max_tokens=500)
                return (m.get('content') or '').strip()
            except Exception as e:
                if attempt == 1 and self.format_refused(e) and self.audio_format != 'ogg':
                    self.note('transcriber refused %s audio, retrying as ogg/opus' % self.audio_format)
                    try:
                        msgs = make('ogg')
                        continue
                    except Exception as ce:
                        self.log('transcriber error %r' % ce)
                        return ''
                if attempt == 1 and self.transient(e):
                    self.note('transcriber error %r, retrying' % e)
                    time.sleep(min(2.0, max(0.5, getattr(e, 'retry_after', 0) or 0.5)))
                    continue
                self.log('transcriber error %r' % e)
                return ''
        return ''

    def check_key(self, timeout=15):
        """One cheap call that only checks the key. Returns (ok, detail, network_fix). OpenRouter: GET /key; others:
        GET /models. ok None = reached but the key could not be verified there; network_fix is set when the endpoint
        could not be reached at all (then ok is None and the key is unchecked, which is not a pass)."""
        url = self.base + ('/key' if 'openrouter.ai' in self.base else '/models')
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

    @staticmethod
    def _reasoning(m):
        """Extract reasoning text from OpenRouter/OpenAI-compatible message fields."""
        if not isinstance(m, dict):
            return ''
        r = m.get('reasoning') or m.get('reasoning_content')
        if isinstance(r, str) and r.strip():
            return r.strip()
        details = m.get('reasoning_details')
        if isinstance(details, list):
            parts = [d.get('text') or d.get('summary') or '' for d in details if isinstance(d, dict)]
            joined = ' '.join(p.strip() for p in parts if p and p.strip())
            if joined:
                return joined
        return ''

    def decide(self, system, ctx, tools, raise_errors=False):
        self.last_decision = None
        fn = [{'type': 'function', 'function': {'name': t['name'], 'description': t['description'],
               'parameters': {'type': 'object', 'properties': t['params'], 'required': t['required']}}} for t in tools]
        msgs = [{'role': 'system', 'content': system}, {'role': 'user', 'content': json.dumps(ctx, ensure_ascii=False)}]
        # the decider twice (a missing tool call or a rate limit is often a one-off), then the fallback model
        roles = ['decider', 'decider'] + (['decider_fallback'] if 'decider_fallback' in self.models else [])
        for i, role in enumerate(roles):
            if role is None:
                continue
            try:
                m = self.chat(role, msgs, timeout=20, max_tokens=600, tools=fn, tool_choice='required')
                calls = []
                for c in m.get('tool_calls') or []:
                    try:
                        calls.append((c['function']['name'], json.loads(c['function']['arguments'] or '{}')))
                    except Exception:
                        calls.append((c['function']['name'], {}))
                if calls:
                    self.last_decision = {
                        'role': role,
                        'model': self._spec(role)[0],
                        'reasoning': self._reasoning(m) or None,
                        'content': (m.get('content') or '').strip() or None,
                        'calls': [{'tool': n, 'args': a} for n, a in calls],
                    }
                    return calls
                self.note('%s returned no tool call, retrying' % role)
            except Exception as e:
                if raise_errors:
                    raise
                self.note('%s error %r, retrying' % (role, e))
                if i == 0 and not self.transient(e):
                    roles[1] = None   # a hard error (bad model, 400): go straight to the fallback
                elif self.transient(e):
                    time.sleep(min(2.0, max(0.5, getattr(e, 'retry_after', 0) or 0.5)))
        self.log('decider failed after %d attempts (no tool call or errors); nothing was done for this wake' % len([r for r in roles if r]))
        fail_calls = [('no_action', {'reason': 'decider failed'})]
        self.last_decision = {'role': None, 'model': None, 'reasoning': None, 'content': None,
                              'calls': [{'tool': 'no_action', 'args': {'reason': 'decider failed'}}]}
        return fail_calls
