"""caa: the command line for Class Attendance Agent, made for personal agents (Claude Code, Codex, ...) and people.

Every command prints human text by default and one JSON object with --json. Exit codes: 0 ok, 1 failed (the JSON has
"error" and a "fix" line), 2 usage error. Run `caa --help` or read AGENTS.md."""
import argparse, json, os, signal, subprocess, sys, time, shutil, glob

HOME = os.path.join(os.path.expanduser('~'), '.class-attendance-agent')
SESS = os.path.join(HOME, 'sessions')
PKG = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(PKG, '..'))
EXAMPLE = os.path.join(ROOT, 'config.example.yaml')


# ---------------------------------------------------------------- output helpers
class Fail(Exception):
    def __init__(self, error, fix=None, **extra):
        super().__init__(error); self.error, self.fix, self.extra = error, fix, extra


def out(args, data, text=None):
    if getattr(args, 'json', False):
        print(json.dumps(data, ensure_ascii=False, default=str))
    else:
        print(text if text is not None else json.dumps(data, ensure_ascii=False, indent=1, default=str))


# ---------------------------------------------------------------- config
def config_path(args):
    if getattr(args, 'config', None):
        return os.path.abspath(args.config)
    for p in ('config.yaml', os.path.join(HOME, 'config.yaml')):
        if os.path.exists(p):
            return os.path.abspath(p)
    return os.path.join(HOME, 'config.yaml')


def load(path, need=True):
    import yaml
    if not os.path.exists(path):
        if not need:
            return {}
        raise Fail('no config at %s' % path, 'run: caa setup --name "..." --student-id "..."')
    try:
        cfg = yaml.safe_load(open(path, encoding='utf-8')) or {}
    except Exception as e:
        raise Fail('config.yaml is not valid YAML: %s' % e, 'fix the file or run caa setup again')
    c = cfg.setdefault('class', {})
    base = os.path.dirname(path)
    a = c.get('adapter') or 'auto'; c['adapter'] = a
    if a != 'auto':
        for cand in (a, os.path.join(base, a), os.path.join(ROOT, a), os.path.join(ROOT, 'adapters', a + '.js')):
            if os.path.exists(cand):
                c['adapter'] = os.path.abspath(cand); break
    lg = cfg.setdefault('log', {})
    if not os.path.isabs(lg.get('dir', 'logs')):
        lg['dir'] = os.path.join(base, lg.get('dir', 'logs'))
    return cfg


def save(path, cfg):
    import yaml
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)


def apply_overrides(cfg, args):
    c = cfg.setdefault('class', {})
    if getattr(args, 'url', None):
        c['url'] = args.url; c.pop('url_contains', None)
    if getattr(args, 'until', None):
        c['until'] = args.until
    if getattr(args, 'name_of_class', None):
        c['name'] = args.name_of_class
    return cfg


# ---------------------------------------------------------------- setup
def cmd_setup(args):
    import yaml
    path = config_path(args)
    cfg = load(path, need=False)
    if not cfg:   # fresh config: only the example's machinery (models, notify, agent, log), never its sample person or class
        ex = yaml.safe_load(open(EXAMPLE, encoding='utf-8'))
        cfg = {'profile': {}, 'class': {'adapter': 'auto', 'browser': 'auto'}, 'permissions': {'default': 'tell'}, 'rules': '',
               'llm': ex['llm'], 'notify': {'urls': [], 'report': True}, 'agent': ex.get('agent', {}), 'log': ex.get('log', {})}
    else:
        cfg['log'] = {k: v for k, v in cfg.get('log', {}).items()}
        if os.path.isabs(cfg['log'].get('dir', '')) and cfg['log']['dir'] == os.path.join(os.path.dirname(path), 'logs'):
            cfg['log']['dir'] = 'logs'
    p = cfg.get('profile')
    if args.profile_text:
        p = {'about': args.profile_text}
    if not isinstance(p, dict):
        p = {'about': p} if p else {}
    for k, v in (('name', args.name), ('display_name', args.display_name or args.name if args.name or args.display_name else None),
                 ('student_id', args.student_id)):
        if v:
            p[k] = v
    if args.name_variant:
        p['name_variants'] = args.name_variant
    if args.may_share is not None:
        p['may_share'] = [x for x in args.may_share.split(',') if x]
    for kv in args.fact or []:
        k, _, v = kv.partition('=')
        p.setdefault('facts', {})[k.strip()] = v.strip()
    if 'display_name' not in p and p.get('name'):
        p['display_name'] = p['name']
    # drop example placeholders the user did not set
    if p.get('name') == 'Alex Morgan' and not args.name:
        raise Fail('the profile still has the example name', 'pass --name "<as the teacher says it>" --display-name "<as in the participant list>"')
    cfg['profile'] = p
    c = cfg.setdefault('class', {})
    for k, v in (('platform', args.platform), ('language', args.language), ('url', args.url), ('until', args.until),
                 ('browser', args.browser), ('cdp_url', args.cdp_url), ('name', args.class_name)):
        if v:
            c[k] = v
    if args.url:
        c.pop('url_contains', None)
    if args.headless:
        c['headless'] = args.headless == 'true'
    c.setdefault('adapter', 'auto')
    if args.rules:
        cfg['rules'] = args.rules
    if args.notify:
        cfg.setdefault('notify', {})['urls'] = args.notify
    for kv in args.allow or []:
        k, _, v = kv.partition('=')
        if v not in ('auto', 'tell', 'off'):
            raise Fail('permission must be auto, tell or off: %s' % kv, 'example: --allow send_chat=auto')
        cfg.setdefault('permissions', {})[k] = v
    for k, v in (('base_url', args.base_url), ('api_key_env', args.api_key_env)):
        if v:
            cfg.setdefault('llm', {})[k] = v
    save(path, cfg)
    out(args, {'ok': True, 'config': path, 'profile': p, 'class': c, 'permissions': cfg.get('permissions')},
        'Saved %s\nNext: caa doctor' % path)


# ---------------------------------------------------------------- doctor
def _silence_wav():
    import io, wave, base64
    b = io.BytesIO(); w = wave.open(b, 'wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b'\0\0' * 16000); w.close()
    return base64.b64encode(b.getvalue()).decode()


def cmd_doctor(args):
    checks = []
    def add(name, ok, detail='', fix=None):
        checks.append({'check': name, 'ok': bool(ok), 'detail': detail, **({'fix': fix} if fix and not ok else {})})
    path = config_path(args)
    try:
        cfg = apply_overrides(load(path), args); add('config', True, path)
    except Fail as e:
        add('config', False, e.error, e.fix); return _doctor_out(args, checks)
    p = cfg.get('profile') or {}
    names = [x for x in ([p.get('display_name'), p.get('name')] if isinstance(p, dict) else []) if x]
    add('profile', bool(names) and names[0] != 'Alex Morgan', 'name in the room: %s; student number: %s' % (names[0] if names else None, (p or {}).get('student_id') if isinstance(p, dict) else None),
        'caa setup --name "<as the teacher says it>" --display-name "<exactly as in the participant list>"')
    from .agent import parse_until, ConfigError
    try:
        u = parse_until((cfg.get('class') or {}).get('until'))
        add('until', True, time.strftime('%H:%M', time.localtime(u)) if u else 'until the tab closes')
    except ConfigError as e:
        add('until', False, str(e), 'caa setup --until 14:30   (or pass --until 90m to join)')
    llm = cfg.get('llm') or {}
    env = llm.get('api_key_env', 'CLASS_ATTENDANCE_API_KEY')
    add('api_key', bool(os.environ.get(env)), 'env %s %s' % (env, 'is set' if os.environ.get(env) else 'is empty'),
        'export %s=<your key>  (OpenRouter: https://openrouter.ai/keys)' % env)
    if os.environ.get(env) and not args.offline:
        from .llm import LLM
        from . import prompts
        L = LLM(llm, lambda m: None)
        try:
            s = L.chat('room', [{'role': 'user', 'content': prompts.room(cfg, 'participants 20\n-3s: chat +4 [4× "present" (Ali, Sara, Reza, Nima)]')}], timeout=20, max_tokens=8)
            add('model_room', True, '%s answered %r' % (L._spec('room')[0], (s.get('content') or '').strip()[:20]))
        except Exception as e:
            add('model_room', False, str(e)[:200], 'check llm.base_url, the key and llm.models.room')
        try:
            m = L.chat('listener', [{'role': 'user', 'content': [{'type': 'text', 'text': 'Answer with one number 0-1: is anyone speaking?'},
                                                                  {'type': 'input_audio', 'input_audio': {'data': _silence_wav(), 'format': 'wav'}}]}], timeout=25, max_tokens=8)
            add('model_listener_audio', True, '%s accepts audio' % L._spec('listener')[0])
        except Exception as e:
            add('model_listener_audio', False, str(e)[:200], 'llm.models.listener must accept input_audio (default xiaomi/mimo-v2.6-flash on OpenRouter)')
        try:
            calls = L.decide('Call the tool.', {'q': 'teacher: everyone type present'}, [{'name': 'send_chat', 'description': 'Type in chat.', 'params': {'text': {'type': 'string'}}, 'required': ['text']}])
            add('model_decider_tools', calls and calls[0][0] == 'send_chat', 'decider called %s' % [c[0] for c in calls], 'llm.models.decider must support tool calling')
        except Exception as e:
            add('model_decider_tools', False, str(e)[:200], 'llm.models.decider must support tool calling')
        add('test_cost', True, '$%.5f' % L.cost)
    try:
        import playwright  # noqa
        add('playwright', True, 'installed')
    except Exception:
        add('playwright', False, 'not installed', 'pip install -r requirements.txt')
    c = cfg.get('class') or {}
    from .browser import _cdp_up
    cdp = c.get('cdp_url', 'http://127.0.0.1:9222')
    mode = c.get('browser', 'auto')
    have = [n for n in ('google-chrome', 'chrome', 'chromium', 'chromium-browser', 'msedge', 'microsoft-edge', 'brave-browser') if shutil.which(n)]
    mac = [p_ for p_ in ('/Applications/Google Chrome.app', '/Applications/Microsoft Edge.app') if os.path.exists(p_)]
    win = [p_ for p_ in (r'C:\Program Files\Google\Chrome\Application\chrome.exe', r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe') if os.path.exists(p_)]
    if mode == 'attach':
        add('browser', _cdp_up(cdp), 'attach to %s' % cdp, 'start your browser with --remote-debugging-port=9222 --user-data-dir=<separate folder> (see SETUP.md)')
    else:
        up = mode == 'auto' and _cdp_up(cdp)
        ok = up or bool(have or mac or win)
        add('browser', ok, ('attach to %s' % cdp) if up else 'will open its own window with %s' % ((have or mac or win or ['Playwright Chromium'])[0]),
            'install Chrome or Edge, or run: python -m playwright install chromium')
    from . import platforms
    url = c.get('url')
    if url:
        pl = platforms.by_url(url)
        if not pl and not args.offline:   # self-hosted servers (vc.<university>/<room>/): look at the page's HTML
            try:
                import requests
                pl = platforms.by_html(requests.get(url, timeout=10).text[:400000])
            except Exception:
                pass
        add('platform', bool(pl or c.get('adapter') not in (None, 'auto')), (pl or {}).get('name') and 'built in: %s (joins by itself: %s)' % (pl['name'], pl['name'] in platforms.JOIN) or 'no built-in adapter for this link',
            'write one: caa adapter new <platform>   (then caa adapter test)')
    else:
        add('platform', True, 'no class link yet; give it to: caa join <link>')
    from .notify import load as nload
    urls = (cfg.get('notify') or {}).get('urls') or []
    a, bad = nload(urls) if urls else (None, [])
    add('notifications', not bad, ('%d channel(s) ready' % len(a)) if a else 'none set (only the log)' if not urls else '; '.join(bad),
        'use a channel that works here, e.g. ntfy://<long-random-topic> with the free ntfy app: caa setup --notify ntfy://...')
    return _doctor_out(args, checks)


def _doctor_out(args, checks):
    ok = all(c['ok'] for c in checks)
    txt = '\n'.join(('ok   ' if c['ok'] else 'FAIL ') + c['check'] + ': ' + c['detail'] + ('' if c['ok'] or not c.get('fix') else '\n     fix: ' + c['fix']) for c in checks)
    out(args, {'ok': ok, 'checks': checks}, txt + ('\nAll good.' if ok else ''))
    return 0 if ok else 1


# ---------------------------------------------------------------- sessions
def _sessions():
    out_ = []
    for f in sorted(glob.glob(os.path.join(SESS, '*.json'))):
        try:
            s = json.load(open(f)); out_.append(s)
        except Exception:
            pass
    return out_


def _alive(pid):
    if not pid:
        return False
    try:
        if os.name == 'nt':
            r = subprocess.run(['tasklist', '/FI', 'PID eq %d' % pid], capture_output=True, text=True); return str(pid) in r.stdout
        os.kill(pid, 0); return True
    except Exception:
        return False


def _session(ident=None):
    ss = _sessions()
    if not ss:
        raise Fail('no sessions yet', 'caa join <class link>')
    if ident in (None, '', 'latest'):
        return ss[-1]
    for s in ss:
        if s['id'] == ident or s['id'].startswith(ident):
            return s
    raise Fail('no session %s' % ident, 'caa status --all lists them')


def _log_dir(s):
    if s.get('log_dir') and os.path.isdir(s['log_dir']):
        return s['log_dir']
    f = os.path.join(SESS, s['id'] + '.json')
    try:
        s2 = json.load(open(f)); s.update(s2)
    except Exception:
        pass
    return s.get('log_dir')


def _summary(s):
    from .events import read
    d = _log_dir(s)
    ev = read(d) if d else []
    k = {}
    for e in ev:
        k[e['kind']] = k.get(e['kind'], 0) + 1
    last_check = next((e for e in reversed(ev) if e['kind'] == 'check'), {})
    end = next((e for e in reversed(ev) if e['kind'] == 'session_end'), None)
    alive = _alive(s.get('pid'))
    state = 'ended' if end else ('running' if alive else ('starting' if time.time() - s.get('started', 0) < 20 else 'stopped'))
    joined = next((e.get('text') for e in ev if e['kind'] == 'note' and str(e.get('text', '')).startswith('class tab: ')), None)
    return {'session': s['id'], 'state': state, 'pid': s.get('pid'), 'url': s.get('url'), 'class': s.get('name'),
            'started': time.strftime('%H:%M:%S', time.localtime(s.get('started', 0))), 'log_dir': d,
            'joined': joined, 'me': next((e.get('me') for e in ev if e.get('me')), None),
            'checks': k.get('check', 0), 'wakes': k.get('wake', 0), 'actions': k.get('action', 0), 'suggestions': k.get('suggestion', 0),
            'notifications': k.get('notify', 0), 'errors': k.get('error', 0),
            'cost_usd': (end or last_check).get('cost_usd', 0), 'last_event_seq': ev[-1]['seq'] if ev else 0,
            'last_errors': [e.get('message') for e in ev if e['kind'] == 'error'][-3:],
            'report': os.path.join(d, 'report.md') if d and os.path.exists(os.path.join(d, 'report.md')) else None}


def cmd_join(args):
    path = config_path(args)
    cfg = apply_overrides(load(path), args)
    c = cfg['class']
    if not c.get('url') and not c.get('url_contains'):
        raise Fail('no class link', 'caa join <class link>')
    from .agent import parse_until, ConfigError
    try:
        parse_until(c.get('until'))
    except ConfigError as e:
        raise Fail(str(e), 'pass --until 14:30 or --until 90m')
    for s in _sessions():
        if _alive(s.get('pid')) and s.get('url') == c.get('url'):
            raise Fail('already attending this class (session %s)' % s['id'], 'caa status, or caa stop %s first' % s['id'])
    os.makedirs(SESS, exist_ok=True)
    sid = time.strftime('%Y%m%d-%H%M%S')
    sf = os.path.join(SESS, sid + '.json')
    cmd = [sys.executable, '-m', 'class_attendance_agent', 'run', '-c', path, '--session-file', sf]
    for k in ('url', 'until'):
        if getattr(args, k, None):
            cmd += ['--' + k, getattr(args, k)]
    if args.class_name:
        cmd += ['--class-name', args.class_name]
    if args.foreground:
        return subprocess.call(cmd, cwd=os.path.dirname(path))
    logf = open(os.path.join(SESS, sid + '.out'), 'w')
    kw = dict(cwd=os.path.dirname(path), stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=dict(os.environ, PYTHONPATH=ROOT + os.pathsep + os.environ.get('PYTHONPATH', '')))
    if os.name == 'nt':
        kw['creationflags'] = 0x00000200 | 0x00000008   # new process group, detached
    else:
        kw['start_new_session'] = True
    p = subprocess.Popen(cmd, **kw)
    json.dump({'id': sid, 'pid': p.pid, 'url': c.get('url'), 'name': c.get('name'), 'config': path, 'started': time.time()}, open(sf, 'w'))
    time.sleep(args.wait)
    s = _summary(json.load(open(sf)))
    if s['state'] == 'stopped':
        tail = open(os.path.join(SESS, sid + '.out'), encoding='utf-8', errors='replace').read()[-800:]
        raise Fail('the agent exited right away', 'read the output below, fix, then join again', output=tail, session=sid)
    out(args, {'ok': True, **s}, 'Attending (session %s, pid %s). Logs: %s\nFollow: caa status · caa events --follow · stop: caa stop' % (sid, p.pid, s['log_dir']))


def cmd_status(args):
    if args.all:
        rows = [_summary(s) for s in _sessions()]
        out(args, {'ok': True, 'sessions': rows}, '\n'.join('%s  %-8s %s  wakes %d actions %d  $%.4f' % (r['session'], r['state'], r['url'] or '', r['wakes'], r['actions'], r['cost_usd'] or 0) for r in rows) or 'no sessions')
        return
    s = _summary(_session(args.session))
    out(args, {'ok': True, **s}, '\n'.join('%s: %s' % (k, v) for k, v in s.items() if v not in (None, [], '')))


def cmd_stop(args):
    s = _session(args.session)
    if not _alive(s.get('pid')):
        out(args, {'ok': True, 'session': s['id'], 'state': 'not running'}, 'Not running.'); return
    try:
        if os.name == 'nt':
            os.kill(s['pid'], signal.CTRL_BREAK_EVENT)
        else:
            os.kill(s['pid'], signal.SIGINT)
    except Exception as e:
        raise Fail('could not stop pid %s: %s' % (s['pid'], e))
    for _ in range(int(args.wait * 2)):
        if not _alive(s['pid']):
            break
        time.sleep(0.5)
    sm = _summary(s)
    out(args, {'ok': True, **sm}, 'Stopped. Report: %s' % (sm['report'] or '(still being written, try caa report in a moment)'))


def cmd_events(args):
    from .events import read
    s = _session(args.session)
    d = _log_dir(s)
    if not d:
        raise Fail('session has no log yet', 'wait a few seconds and retry')
    kinds = set(args.kinds.split(',')) if args.kinds else None
    after = args.since
    def emit(batch):
        nonlocal after
        for e in batch:
            after = max(after, e['seq'])
            if (kinds and e['kind'] not in kinds) or (not kinds and e['kind'] == 'check' and not args.checks):
                continue
            print(json.dumps(e, ensure_ascii=False) if args.json or True else e)
        sys.stdout.flush()
    emit(read(d, after)[-args.limit:] if args.limit else read(d, after))
    while args.follow:
        if not _alive(s.get('pid')) and any(e['kind'] == 'session_end' for e in read(d, 0)[-3:]):
            emit(read(d, after)); break
        time.sleep(2); emit(read(d, after))


def cmd_report(args):
    s = _session(args.session)
    d = _log_dir(s)
    md, js = os.path.join(d or '', 'report.md'), os.path.join(d or '', 'report.json')
    if not d or not os.path.exists(md):
        st = _summary(s)['state']
        raise Fail('no report yet (session is %s)' % st, 'the report is written when the class ends or after caa stop')
    rep = json.load(open(js, encoding='utf-8'))
    out(args, {'ok': True, 'session': s['id'], 'report_md': md, **rep}, open(md, encoding='utf-8').read())


def cmd_allow(args):
    if args.level not in ('auto', 'tell', 'off'):
        raise Fail('level must be auto, tell or off', 'caa allow send_chat auto')
    path = config_path(args)
    import yaml
    cfg = yaml.safe_load(open(path, encoding='utf-8')) if os.path.exists(path) else None
    if cfg is None:
        raise Fail('no config', 'caa setup first')
    cfg.setdefault('permissions', {})[args.action] = args.level
    save(path, cfg)
    out(args, {'ok': True, 'permissions': cfg['permissions'], 'note': 'applies to the next join'}, 'Permissions: %s (next join)' % cfg['permissions'])


ADAPTER_TEMPLATE = r"""// %(name)s adapter. Contract: adapters/INTERFACE.md. Check with: caa adapter test --url <class link>
// @match %(match)s
// @detect false
window.__caAdapter = {
  name: '%(name)s',
  state() {
    // READ ONLY. Never click here. Return empty lists while the page loads.
    const participants = [];   // [{ name: 'Sara K', status: ['hand raised'] }]
    const chat = [];           // [{ from: 'Sara K', text: 'present' }], oldest first
    return { me: null /* your own name as shown, if the page marks it */, participants, chat, notes: '' };
  },
  actions: {
    send_chat: {
      description: 'Type a message in the public class chat as me.',
      params: { text: { type: 'string' } }, required: ['text'],
      run({ text }) {
        const box = null; // document.querySelector('...')
        if (!box) return 'chat box not found';
        box.focus();
        return { keyboard: { text, press: 'Enter' } };
      },
    },
  },
};
"""


def cmd_adapter(args):
    from . import platforms
    if args.sub == 'list':
        rows = [{'name': p['name'], 'path': p['path'], 'match': p['match'], 'joins_by_itself': p['name'] in platforms.JOIN} for p in platforms.available()]
        out(args, {'ok': True, 'adapters': rows}, '\n'.join('%-12s %s%s' % (r['name'], ', '.join(r['match']), '  (joins by itself)' if r['joins_by_itself'] else '') for r in rows))
    elif args.sub == 'new':
        name = args.name.lower().replace(' ', '-')
        p = os.path.join(ROOT, 'adapters', name + '.js')
        if os.path.exists(p):
            raise Fail('%s already exists' % p, 'edit it, then caa adapter test')
        open(p, 'w', encoding='utf-8').write(ADAPTER_TEMPLATE % {'name': name, 'match': args.match or (name + r'\.example\.com')})
        out(args, {'ok': True, 'path': p, 'next': 'fill state() and actions, set @match, then: caa adapter test --url <class link>'},
            'Created %s\nFill it in (adapters/INTERFACE.md), then: caa adapter test --url <class link>' % p)
    elif args.sub == 'test':
        return cmd_check(args)


def cmd_check(args):
    """Read-only: open/find the tab, load the adapter, print state, actions and whether audio is captured. Never joins or clicks."""
    from .browser import Browser
    cfg = apply_overrides(load(config_path(args)), args)
    c = cfg['class']; c['join'] = False
    if getattr(args, 'adapter', None):
        c['adapter'] = args.adapter
    b = Browser(c, lambda m: None)
    res = {'browser': b.mode, 'tabs': b.tabs()}
    try:
        res['open'] = b.open()
        if not b.platform:
            raise Fail(res['open'], 'caa adapter new <platform>', **res)
        res['platform'] = b.platform['name']; res['inject'] = b.inject()
        d = b.tick() or {}
        res['state'] = d.get('state'); res['state_error'] = d.get('err'); res['actions'] = b.actions()
        time.sleep(args.seconds)
        d = b.tick() or {}
        res['audio'] = {'sources': d.get('sources'), 'context': d.get('ctxState'), 'levels': [x['level'] for x in d.get('c') or []]}
        res['audio_ok'] = bool(d.get('sources')) and d.get('ctxState') == 'running'
        prof = cfg.get('profile') or {}
        names = [n.lower() for n in ([prof.get('display_name'), prof.get('name')] + list(prof.get('name_variants') or []) if isinstance(prof, dict) else []) if n]
        ppl = [p.get('name', '') for p in (res['state'] or {}).get('participants') or []]
        res['me_found'] = bool((res['state'] or {}).get('me')) or any(n.lower() in names for n in ppl) or any(n.rstrip().lower().endswith(('(you)', '(me)')) for n in ppl)
        hints = []
        if not res['audio_ok']:
            hints.append('no audio yet: the class must be playing sound in that tab (click once in it)')
        if ppl and not res['me_found']:
            hints.append('your name was not found in the participant list: caa setup --display-name "<exactly as shown>"')
        if res.get('state_error'):
            hints.append('the adapter state() threw: fix it')
        res['ok'] = not hints; res['hints'] = hints
    finally:
        b.stop()
    out(args, res)
    return 0 if res.get('ok') else 1


def cmd_view(args):
    from .viewer import serve
    cfg = load(config_path(args), need=False)
    serve(((cfg.get('log') or {}).get('dir')) or os.path.join(HOME, 'logs'), args.port)


def cmd_run(args):
    from .agent import Agent
    cfg = apply_overrides(load(config_path(args)), args)
    a = Agent(cfg)
    if args.session_file:
        try:
            s = json.load(open(args.session_file)) if os.path.exists(args.session_file) else {}
            s.update(log_dir=a.ev.dir, pid=os.getpid()); json.dump(s, open(args.session_file, 'w'))
        except Exception:
            pass
    if os.name != 'nt':
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    a.run()


def cmd_test_llm(args):
    args.offline = False
    return cmd_doctor(args)


# ---------------------------------------------------------------- parser
def parser():
    ap = argparse.ArgumentParser(prog='caa', description='Class Attendance Agent: stays in your online class while you are away. Made for personal agents: see AGENTS.md.')
    ap.add_argument('--json', action='store_true', help='one JSON object per command (events: one per line)')
    ap.add_argument('-c', '--config', help='config file (default ./config.yaml, else ~/.class-attendance-agent/config.yaml)')
    sp = ap.add_subparsers(dest='cmd', required=True)
    def common(p):
        p.add_argument('--json', action='store_true', default=argparse.SUPPRESS); p.add_argument('-c', '--config', default=argparse.SUPPRESS)
    s = sp.add_parser('setup', help='write the config without questions (every field is a flag)'); common(s)
    s.add_argument('--name', help='your name as the teacher says it'); s.add_argument('--display-name', help='exactly as in the participant list')
    s.add_argument('--name-variant', action='append', help='other ways your name is said (repeatable)')
    s.add_argument('--student-id'); s.add_argument('--may-share', help='comma list of facts it may post when the teacher asks everyone, e.g. student_id ("" = none)')
    s.add_argument('--fact', action='append', help='extra fact key=value (repeatable)'); s.add_argument('--profile-text', help='the profile in plain words instead')
    s.add_argument('--platform'); s.add_argument('--language'); s.add_argument('--url'); s.add_argument('--until'); s.add_argument('--class-name')
    s.add_argument('--browser', choices=['auto', 'attach', 'launch']); s.add_argument('--cdp-url')
    s.add_argument('--headless', choices=['true', 'false'], help='launch mode: hide the browser window (servers, no display)')
    s.add_argument('--rules', help='your rules in plain words'); s.add_argument('--notify', action='append', help='Apprise URL (repeatable), e.g. ntfy://my-topic')
    s.add_argument('--allow', action='append', help='permission action=auto|tell|off (repeatable)')
    s.add_argument('--base-url', help='OpenAI-compatible endpoint'); s.add_argument('--api-key-env', help='env var holding the key')
    s = sp.add_parser('doctor', help='check everything; each failure has a fix line'); common(s)
    s.add_argument('--offline', action='store_true', help='skip the model calls'); s.add_argument('--url'); s.add_argument('--until')
    s = sp.add_parser('join', help='attend a class in the background; returns at once'); common(s)
    s.add_argument('url', nargs='?'); s.add_argument('--until'); s.add_argument('--class-name', dest='class_name')
    s.add_argument('--foreground', action='store_true'); s.add_argument('--wait', type=float, default=4, help='seconds to wait before reporting')
    s = sp.add_parser('status', help='state of the latest (or a given) session'); common(s); s.add_argument('session', nargs='?'); s.add_argument('--all', action='store_true')
    s = sp.add_parser('stop', help='stop a session; the report is written'); common(s); s.add_argument('session', nargs='?'); s.add_argument('--wait', type=float, default=60)
    s = sp.add_parser('events', help='events as JSON lines (docs/LOGS.md)'); common(s); s.add_argument('session', nargs='?')
    s.add_argument('--since', type=int, default=0, help='only events after this seq'); s.add_argument('--kinds', help='comma list, e.g. action,notify,wake')
    s.add_argument('--checks', action='store_true', help='include the every-4-s check events'); s.add_argument('--limit', type=int, default=0)
    s.add_argument('--follow', action='store_true', help='keep printing until the session ends')
    s = sp.add_parser('report', help='end-of-class report'); common(s); s.add_argument('session', nargs='?')
    s = sp.add_parser('allow', help='set a permission: caa allow send_chat auto|tell|off'); common(s); s.add_argument('action'); s.add_argument('level')
    s = sp.add_parser('adapter', help='platform adapters: list, new, test'); common(s)
    s.add_argument('sub', choices=['list', 'new', 'test']); s.add_argument('name', nargs='?'); s.add_argument('--match', help='regex for the class URL')
    s.add_argument('--url'); s.add_argument('--until'); s.add_argument('--adapter'); s.add_argument('--seconds', type=float, default=10)
    s = sp.add_parser('check', help='read-only look at the class tab (same as adapter test)'); common(s)
    s.add_argument('--url'); s.add_argument('--until'); s.add_argument('--adapter'); s.add_argument('--seconds', type=float, default=10)
    s = sp.add_parser('view', help='timeline page for people'); common(s); s.add_argument('--port', type=int, default=8787)
    s = sp.add_parser('run', help='attend in the foreground (join runs this in the background)'); common(s)
    s.add_argument('--url'); s.add_argument('--until'); s.add_argument('--class-name', dest='name_of_class'); s.add_argument('--session-file')
    s = sp.add_parser('test-llm', help='same as doctor'); common(s); s.add_argument('--url'); s.add_argument('--until')
    return ap


CMDS = {'setup': cmd_setup, 'doctor': cmd_doctor, 'join': cmd_join, 'status': cmd_status, 'stop': cmd_stop, 'events': cmd_events,
        'report': cmd_report, 'allow': cmd_allow, 'adapter': cmd_adapter, 'check': cmd_check, 'view': cmd_view, 'run': cmd_run, 'test-llm': cmd_test_llm}


def main(argv=None):
    args = parser().parse_args(argv)
    for k in ('json', 'config'):
        if not hasattr(args, k):
            setattr(args, k, None if k == 'config' else False)
    if args.cmd == 'adapter' and args.sub == 'new' and not args.name:
        print('usage: caa adapter new <platform> [--match REGEX]', file=sys.stderr); return 2
    try:
        r = CMDS[args.cmd](args)
        return r if isinstance(r, int) else 0
    except Fail as e:
        d = {'ok': False, 'error': e.error, **({'fix': e.fix} if e.fix else {}), **e.extra}
        if args.json:
            print(json.dumps(d, ensure_ascii=False, default=str))
        else:
            print('error: ' + e.error + ('\nfix: ' + e.fix if e.fix else '') + ('\n' + e.extra['output'] if e.extra.get('output') else ''), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    sys.exit(main())
