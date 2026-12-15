"""Every AI call goes to one OpenAI-compatible endpoint (config "llm")."""
import os, re, json, base64, subprocess, collections, requests

NUM = re.compile(r'(?<![\d.])(0(?:\.\d+)?|1(?:\.0+)?|\.\d+)(?![\d.])')


class LLM:
    def __init__(self, cfg, log):
        self.base = cfg.get('base_url', 'https://openrouter.ai/api/v1').rstrip('/')
        self.key = os.environ.get(cfg.get('api_key_env', 'CLASS_ATTENDANCE_API_KEY'), '')
        self.models = cfg.get('models', {})
        self.audio_format = cfg.get('audio_format', 'webm')
        self.log = log
        self.cost = 0.0
        self.cost_by_role = collections.Counter()
        self.calls = collections.Counter()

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
            raise RuntimeError('%s %s' % (r.status_code, r.text[:200]))
        j = r.json()
        c = float((j.get('usage') or {}).get('cost') or 0)
        self.cost += c; self.cost_by_role[_role or role] += c
        self.calls[_role or role] += 1
        return j['choices'][0]['message']

    def _audio(self, b64):
        if self.audio_format == 'webm':
            return {'data': b64, 'format': 'webm'}
        out = subprocess.run(['ffmpeg', '-loglevel', 'error', '-i', 'pipe:0', '-ac', '1', '-ar', '16000', '-f', self.audio_format, 'pipe:1'],
                             input=base64.b64decode(b64), capture_output=True, timeout=20).stdout
        return {'data': base64.b64encode(out).decode(), 'format': self.audio_format}

    def _prob(self, role, messages, timeout=8):
        for _ in (1, 2):
            try:
                x = NUM.search(self.chat(role, messages, timeout=timeout, max_tokens=8).get('content') or '')
                if x:
                    return float(x.group(1))
            except Exception as e:
                self.log('%s error %r' % (role, e))
        return 0.0

    def listen(self, prompt, b64):
        return self._prob('listener', [{'role': 'user', 'content': [{'type': 'text', 'text': prompt}, {'type': 'input_audio', 'input_audio': self._audio(b64)}]}])

    def room(self, prompt):
        return self._prob('room', [{'role': 'user', 'content': prompt}])

    def transcribe(self, b64, language):
        try:
            m = self.chat('transcriber', [{'role': 'user', 'content': [
                {'type': 'text', 'text': 'Transcribe this %s classroom audio exactly, in its own script. Output only the transcript.' % language},
                {'type': 'input_audio', 'input_audio': self._audio(b64)}]}], timeout=20, max_tokens=500)
            return (m.get('content') or '').strip()
        except Exception as e:
            self.log('transcriber error %r' % e)
            return ''

    def decide(self, system, ctx, tools):
        fn = [{'type': 'function', 'function': {'name': t['name'], 'description': t['description'],
               'parameters': {'type': 'object', 'properties': t['params'], 'required': t['required']}}} for t in tools]
        msgs = [{'role': 'system', 'content': system}, {'role': 'user', 'content': json.dumps(ctx, ensure_ascii=False)}]
        roles = ['decider'] + (['decider_fallback'] if 'decider_fallback' in self.models else [])
        for role in roles:
            try:
                m = self.chat(role, msgs, timeout=20, max_tokens=600, tools=fn, tool_choice='required')
                calls = []
                for c in m.get('tool_calls') or []:
                    try:
                        calls.append((c['function']['name'], json.loads(c['function']['arguments'] or '{}')))
                    except Exception:
                        calls.append((c['function']['name'], {}))
                if calls:
                    return calls
                self.log('%s returned no tool call' % role)
            except Exception as e:
                self.log('%s error %r' % (role, e))
        return [('no_action', {'reason': 'decider failed'})]
