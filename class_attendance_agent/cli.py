"""caa: the command line for Class Attendance Agent, made for personal agents (Claude Code, Codex, ...) and people.

Every command prints human text by default and one JSON object with --json (`events` prints JSON lines). Exit codes:
0 ok, 1 failed (the JSON has "error" and a "fix" line), 2 the command line itself was wrong (with --json still one JSON
object with "error" and "fix"). Run `caa --help`, `caa <command> -h`, or read AGENTS.md."""
import argparse, json, os, signal, subprocess, sys, time, shutil, glob, socket, urllib.parse

from . import __version__
from .llm import net_problem

HOME = os.path.join(os.path.expanduser('~'), '.class-attendance-agent')
SESS = os.path.join(HOME, 'sessions')
PKG = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(PKG, '..'))
EXAMPLE = os.path.join(ROOT, 'config.example.yaml')
LEVELS = ('auto', 'tell', 'off')
BROWSERS = ('launch', 'attach', 'auto')
OLD_ROLES = ('listener', 'transcriber', 'room', 'decider', 'decider_fallback')     # the models of 0.4, no longer used


# ---------------------------------------------------------------- output helpers
class Fail(Exception):
    def __init__(self, error, fix=None, **extra):
        super().__init__(error); self.error, self.fix, self.extra = error, fix, extra


class UsageError(Exception):
    def __init__(self, prog, message):
        super().__init__(message); self.prog, self.message = prog, message


class Parser(argparse.ArgumentParser):
    """argparse that raises instead of printing usage and exiting, so --json can answer with JSON."""
    def error(self, message):
        raise UsageError(self.prog, message)


def out(args, data, text=None):
    if getattr(args, 'json', False):
        print(json.dumps(data, ensure_ascii=False, default=str))
    else:
        print(text if text is not None else json.dumps(data, ensure_ascii=False, indent=1, default=str))


def key_env(cfg):
    return (cfg.get('llm') or {}).get('api_key_env') or 'CLASS_ATTENDANCE_API_KEY'


def check_url(url):
    """A class link must be http(s) with a host."""
    u = urllib.parse.urlparse((url or '').strip())
    if u.scheme not in ('http', 'https') or not u.netloc:
        raise Fail('not a class link: %r (needs http:// or https:// and a host)' % url, 'pass the full link, e.g. https://vc.example.edu/ch/my-class')
    return url.strip()


def same_link(a, b):
    def n(x):
        u = urllib.parse.urlparse((x or '').strip())
        return (u.netloc.lower(), u.path.rstrip('/'), u.query)
    return bool(a and b) and n(a) == n(b)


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
        raise Fail('no config at %s' % path, 'run: caa setup --name "..." --display-name "..." --student-id "..."')
    try:
        cfg = yaml.safe_load(open(path, encoding='utf-8')) or {}
    except Exception as e:
        raise Fail('config.yaml is not valid YAML: %s' % e, 'fix the file or run caa setup again')
    if not isinstance(cfg, dict):
        raise Fail('config.yaml is not a mapping', 'run caa setup again')
    c = cfg.setdefault('class', {}) or {}
    cfg['class'] = c
    base = os.path.dirname(path)
    a = c.get('adapter') or 'auto'; c['adapter'] = a
    if a != 'auto' and not os.path.isabs(a) and a.endswith('.js'):
        for cand in (os.path.join(base, a), os.path.join(ROOT, a)):
            if os.path.exists(cand):
                c['adapter'] = os.path.abspath(cand); break
    lg = cfg.setdefault('log', {}) or {}
    cfg['log'] = lg
    if not os.path.isabs(lg.get('dir', 'logs')):
        lg['dir'] = os.path.join(base, lg.get('dir', 'logs'))
    return cfg


def problems(cfg):
    """Config mistakes that would make a class run fail or behave oddly, as (problem, fix)."""
    from . import platforms
    out_ = []
    c = cfg.get('class') or {}
    if (c.get('browser') or 'launch') not in BROWSERS:
        out_.append(('class.browser must be launch or attach, not %r' % c.get('browser'), 'caa setup --browser launch'))
    for k, v in (cfg.get('permissions') or {}).items():
        if v not in LEVELS:
            out_.append(('permission %s: %r is not auto, tell or off' % (k, v), 'caa allow %s tell' % k))
    known = set(platforms.known_actions()) | {'default'}
    for k in (cfg.get('permissions') or {}):
        if k not in known:
            out_.append(('permission %r names no action any adapter has (known: %s)' % (k, ', '.join(sorted(known))), 'caa allow %s --remove' % k))
    a = c.get('adapter') or 'auto'
    if a != 'auto' and not platforms.find(a):
        out_.append(('class.adapter %r not found (installed: %s)' % (a, ', '.join(p['name'] for p in platforms.available())),
                     'caa setup --adapter auto, or a name from caa adapter list, or a path to a .js file'))
    return out_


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
    if getattr(args, 'class_name', None):
        c['name'] = args.class_name
    if getattr(args, 'adapter', None):
        c['adapter'] = os.path.abspath(args.adapter) if os.path.isfile(args.adapter) else args.adapter
    return cfg


def until_format(v):
    """Checks that an end time is understood without caring whether a clock time already passed today (setup saves it
    for later classes)."""
    from .agent import parse_until, ConfigError
    import datetime
    midnight = datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp() - 1
    try:
        parse_until(v, now=midnight)
    except ConfigError as e:
        raise Fail(str(e), 'use 14:30, 2:30pm, 90m (a bare number is minutes) or 1.5h')


def check_allow(action, level):
    from . import platforms
    if level not in LEVELS:
        raise Fail('permission must be auto, tell or off, not %r' % level, 'example: caa allow send_chat auto')
    known = set(platforms.known_actions()) | {'default'}
    if action not in known:
        raise Fail('no adapter has an action %r' % action, 'valid: %s (an action your own adapter adds becomes valid once the adapter is in caa adapter list)' % ', '.join(sorted(known)),
                   valid=sorted(known))


# ---------------------------------------------------------------- setup
def cmd_setup(args):
    import yaml
    path = config_path(args)
    cfg = load(path, need=False)
    if not cfg:   # fresh config: only the example's machinery (models, notify, agent, log), never its sample person or class
        ex = yaml.safe_load(open(EXAMPLE, encoding='utf-8'))
        cfg = {'profile': {}, 'class': {'adapter': 'auto', 'browser': 'launch'}, 'permissions': {'default': 'tell'}, 'rules': '',
               'llm': ex['llm'], 'notify': {'urls': [], 'report': True}, 'agent': ex.get('agent', {}), 'log': ex.get('log', {})}
    else:
        llm_ = cfg.get('llm') or {}
        if any(k in (llm_.get('models') or {}) for k in OLD_ROLES):   # a 0.4 config: its model roles are gone
            llm_['models'] = {k: v for k, v in llm_['models'].items() if k not in OLD_ROLES}
            llm_.pop('audio_format', None)
        cfg['log'] = {k: v for k, v in cfg.get('log', {}).items()}
        if os.path.isabs(cfg['log'].get('dir', '')) and cfg['log']['dir'] == os.path.join(os.path.dirname(path), 'logs'):
            cfg['log']['dir'] = 'logs'
        c0 = cfg.get('class') or {}
        if isinstance(c0.get('adapter'), str) and c0['adapter'].startswith(os.path.join(ROOT, 'adapters') + os.sep):
            c0['adapter'] = os.path.basename(c0['adapter'])[:-3]   # load() made a built-in name absolute; keep the name
    # validate everything before writing anything
    if args.url:
        args.url = check_url(args.url)
    if args.until:
        until_format(args.until)
    perms = []
    for kv in args.allow or []:
        k, _, v = kv.partition('=')
        if not v:
            raise Fail('--allow needs action=level, got %r' % kv, 'example: --allow send_chat=auto')
        check_allow(k.strip(), v.strip()); perms.append((k.strip(), v.strip()))
    if args.adapter and args.adapter != 'auto':
        from . import platforms
        if not platforms.find(args.adapter):
            raise Fail('adapter %r not found' % args.adapter, 'a name from caa adapter list, or a path to a .js file')
    p = cfg.get('profile')
    if args.profile_text:
        p = {'about': args.profile_text}
    if not isinstance(p, dict):
        p = {'about': p} if p else {}
    from . import identity
    for k in ('first_name', 'last_name', 'first_name_en', 'last_name_en'):
        v = getattr(args, k, None)
        if v is not None:
            p[k] = identity.none_or(v)
    if args.show and not args.display_name:   # the display name from the student's choice of script
        parts = (p.get('first_name'), p.get('last_name')) if args.show == 'native' else (p.get('first_name_en'), p.get('last_name_en'))
        built = identity.full(*parts)
        if not built:
            raise Fail('--show %s needs the %s first and family name' % (args.show, 'class-script' if args.show == 'native' else 'English'),
                       'add --first-name/--last-name' if args.show == 'native' else 'add --first-name-en/--last-name-en')
        args.display_name = built
    for k, v in (('name', args.name), ('display_name', args.display_name or args.name if args.name or args.display_name else None)):
        if v:
            p[k] = v
    if args.student_id is not None:
        p['student_id'] = identity.none_or(args.student_id)
    called = list(args.called_by or []) + list(args.name_variant or [])
    if called:
        p['called_by'] = [x.strip() for x in called if identity.none_or(x)]
        p.pop('name_variants', None)
    if args.may_share is not None:
        p['may_share'] = [x.strip() for x in args.may_share.split(',') if x.strip()]
    for kv in args.fact or []:
        k, _, v = kv.partition('=')
        p.setdefault('facts', {})[k.strip()] = v.strip()
    if 'display_name' not in p and p.get('name'):
        p['display_name'] = p['name']
    if p.get('name') == 'Alex Morgan' and not args.name:
        raise Fail('the profile still has the example name', 'pass --name "<as the teacher says it>" --display-name "<as in the participant list>"')
    if p.get('display_name') and not 2 < len(p['display_name'].strip()) < 30:
        raise Fail('display name %r: rooms accept 3 to 29 characters (Skyroom refuses others)' % p['display_name'],
                   'pick a shorter or longer form: caa setup --display-name "..."')
    cfg['profile'] = p
    c = cfg.setdefault('class', {})
    for k, v in (('platform', args.platform), ('language', args.language), ('url', args.url), ('until', args.until),
                 ('browser', args.browser), ('cdp_url', args.cdp_url), ('name', args.class_name), ('adapter', args.adapter)):
        if v:
            c[k] = v
    if c.get('browser') == 'auto':
        c['browser'] = 'launch'   # auto used to attach to anything on port 9222; now it means launch
    if args.url:
        c.pop('url_contains', None)
    if args.headless:
        c['headless'] = args.headless == 'true'
    c.setdefault('adapter', 'auto')
    if args.rules:
        cfg['rules'] = args.rules
    if args.notify:
        cfg.setdefault('notify', {})['urls'] = args.notify
    for k, v in perms:
        cfg.setdefault('permissions', {})[k] = v
    for k, v in (('base_url', args.base_url), ('api_key_env', args.api_key_env)):
        if v:
            cfg.setdefault('llm', {})[k] = v
    save(path, cfg)
    shown = {k: v for k, v in c.items() if not ((c.get('browser') == 'attach' and k == 'headless') or (c.get('browser') != 'attach' and k == 'cdp_url'))}
    miss = identity.missing(p)
    nxt = ('ask the student, then caa setup %s' % ' '.join('%s "..."' % m['flag'] for m in miss)) if miss else 'caa doctor'
    out(args, {'ok': True, 'config': path, 'profile': p, 'class': shown, 'permissions': cfg.get('permissions'),
               'logs': os.path.join(os.path.dirname(path), cfg['log'].get('dir', 'logs')) if not os.path.isabs(cfg['log'].get('dir', 'logs')) else cfg['log']['dir'],
               'identity_missing': miss, 'next': nxt},
        'Saved %s\n%sNext: %s' % (path, ''.join('Still to ask: %s  (%s)\n' % (m['ask'], m['flag']) for m in miss), nxt))


# ---------------------------------------------------------------- doctor
def _silence_wav():
    import io, wave, base64
    b = io.BytesIO(); w = wave.open(b, 'wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b'\0\0' * 16000); w.close()
    return base64.b64encode(b.getvalue()).decode()


def _browser_check(c):
    """(ok, detail, fix) for the browser the next join would use."""
    from .browser import _cdp_up, PROFILE
    mode = c.get('browser') or 'launch'
    cdp = c.get('cdp_url', 'http://127.0.0.1:9222')
    if mode == 'attach':
        up = _cdp_up(cdp)
        return up, 'attach to your browser at %s (%s)' % (cdp, 'answers' if up else 'nothing answers there'), \
            'start your browser with --remote-debugging-port=<port> --user-data-dir=<separate folder> (SETUP.md), or: caa setup --browser launch'
    have = [n for n in ('google-chrome', 'chrome', 'chromium', 'chromium-browser', 'msedge', 'microsoft-edge') if shutil.which(n)]
    mac = [p_ for p_ in ('/Applications/Google Chrome.app', '/Applications/Microsoft Edge.app') if os.path.exists(p_)]
    win = [p_ for p_ in (r'C:\Program Files\Google\Chrome\Application\chrome.exe', r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe') if os.path.exists(p_)]
    pw_chromium = bool(glob.glob(os.path.join(os.path.expanduser('~'), '.cache', 'ms-playwright', 'chromium-*'))) or \
        bool(glob.glob(os.path.join(os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '/nonexistent'), 'chromium-*')))
    which = (have or mac or win or (['Playwright Chromium'] if pw_chromium else []))
    headless = bool(c.get('headless'))
    no_display = os.name == 'posix' and sys.platform != 'darwin' and not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY')
    if which and no_display and not headless:
        return False, 'will launch %s in a window, but this machine has no display' % which[0], 'caa setup --headless true'
    return bool(which), ('will launch its own %s%s, profile %s' % (which[0], ' (headless)' if headless else ' window', PROFILE)) if which else 'no Chrome, Edge or Playwright Chromium found', \
        'install Chrome or Edge, or run: python -m playwright install chromium'


def _platform_for(c, url, offline=False):
    """(platform name or None, how) from the adapter setting, a unique URL hint, or the page's HTML signature."""
    from . import platforms
    a = c.get('adapter') or 'auto'
    if a != 'auto':
        p = platforms.find(a)
        return (p['name'], 'set: %s' % p['path']) if p else (None, 'adapter %r not found' % a)
    p, trace = platforms.resolve_with_trace('auto', url)
    if p:
        return p['name'], 'from the link'
    if not offline:
        try:
            import requests
            r = requests.get(url, timeout=10, allow_redirects=True)
            p, trace = platforms.resolve_with_trace('auto', r.url or url, html=r.text[:400000])
            if p:
                return p['name'], 'from the page' if trace.get('by') == 'html' else 'from the link'
        except Exception:
            pass
    return None, platforms.format_no_adapter(trace)


def _model_checks(cfg, llm, add):
    """Each job's model and its fallback, called once the way a class calls them."""
    from .llm import LLM, parse_gate, parse_act, net_problem, ROLES
    from . import prompts
    models = llm.get('models') or {}
    old = [k for k in OLD_ROLES if k in models]
    if old:
        add('old_models', True, 'llm.models.%s are not used since 1.0.0 (caa setup removes them)' % ', '.join(old))
    L = LLM(llm, lambda m: None)
    wav = _silence_wav()
    send = {'name': 'send_chat', 'description': 'Type in the class chat.', 'params': {'text': {'type': 'string'}}, 'required': ['text']}
    ag = cfg.get('agent') or {}
    for role in ROLES:
        if role == 'gate' and not ag.get('gate'):
            continue
        for slot in (role, role + '_fallback'):
            if slot != role and not L.spec(slot).get('model') or slot in models and not models[slot]:
                continue
            try:
                s = L.spec(slot)
                if role == 'asr':
                    one = LLM(dict(llm, models={'asr': dict(s), 'asr_fallback': False}), lambda m: None)
                    import array
                    one.transcribe(wav, 'wav', (cfg.get('class') or {}).get('language', ''), pcm=array.array('h', bytes(32000)))
                    L.cost += one.cost
                    detail = 'writes down speech' + (' on this machine, free' if s.get('api') == 'local' else '')
                elif role == 'gate':
                    m = L.chat(slot, [{'role': 'system', 'content': prompts.gate(cfg)},
                                      {'role': 'user', 'content': 'CLASS LOG:\nheard: everyone type present in the chat'}], max_tokens=40)
                    detail = 'answered %s' % parse_gate(m.get('content'))
                else:
                    hears = s.get('audio') is not False      # it listens by itself when speech-to-text is down
                    m = L.chat(slot, [{'role': 'system', 'content': prompts.actor(cfg, [send], {'send_chat': 'auto'}, sound=hears)},
                                      {'role': 'user', 'content': [
                                          {'type': 'text', 'text': 'CLASS LOG:\nheard: everyone type present in the chat'}] + (
                                          [{'type': 'input_audio', 'input_audio': {'data': wav, 'format': 'wav'}}] if hears else []) + [
                                          {'type': 'text', 'text': 'NOW. You are asked because: the latest speech may need a response.'}]}],
                               max_tokens=1200)
                    detail = ('hears audio and decides' if hears else 'decides') + ' (%d action(s) in the test)' % len(parse_act(m.get('content'))['acts'])
                add('model_' + slot, True, '%s %s' % (s['model'], detail))
            except Exception as e:
                if L.spec(slot).get('api') == 'local':
                    add('model_' + slot, False, str(e)[:200], 'caa asr install')
                    continue
                add('model_' + slot, False, '%s: %s' % (L.spec(slot)['model'], str(e)[:200]), net_problem(e) or
                    'check llm.models.%s: %s' % (slot, {'asr': 'a speech-to-text model on your endpoint (or api: chat with an audio model)',
                                                       'gate': 'a cheap text model', 'actor': 'a model that accepts input_audio'}[role]))
    add('test_cost', True, '$%.5f' % L.cost)
    from .hearing import find_ffmpeg
    add('ffmpeg', bool(find_ffmpeg()), 'found' if find_ffmpeg() else 'not found: speech cannot be cut at pauses, so it costs more '
        'and the deciding model hears less', 'pip install imageio-ffmpeg in caa\'s environment, or install ffmpeg')


def cmd_doctor(args):
    checks = []
    def add(name, ok, detail='', fix=None, **kw):
        checks.append({'check': name, 'ok': bool(ok), 'detail': detail, **({'fix': fix} if fix and not ok else {}), **kw})
    path = config_path(args)
    try:
        cfg = apply_overrides(load(path), args)
        bad = problems(cfg)
        add('config', not bad, path if not bad else '; '.join(b[0] for b in bad), bad[0][1] if bad else None)
    except Fail as e:
        add('config', False, e.error, e.fix); return _doctor_out(args, checks)
    p = cfg.get('profile') or {}
    names = [x for x in ([p.get('display_name'), p.get('name')] if isinstance(p, dict) else []) if x]
    sid = (p or {}).get('student_id') if isinstance(p, dict) else None
    add('profile', bool(names) and names[0] != 'Alex Morgan', 'name in the room: %s; student number: %s' % (names[0] if names else None, 'set' if sid else 'not set'),
        'caa setup --name "<as the teacher says it>" --display-name "<exactly as in the participant list>"')
    from . import identity
    miss = identity.missing(p)
    idn = identity.names(cfg)
    add('identity', not miss, ('types "%s"; may be called: %s' % (idn['display'], ' / '.join(idn['all']))) if not miss else
        'not asked yet: ' + ', '.join(m['field'] for m in miss),
        'ask the student: ' + ' '.join('%s (%s)' % (m['ask'], m['flag']) for m in miss) + '; then caa setup with those flags',
        **({'missing': miss} if miss else {}))
    c = cfg.get('class') or {}
    if c.get('until'):
        from .agent import parse_until, ConfigError
        try:
            u = parse_until(c.get('until'))
            add('until', True, time.strftime('%H:%M', time.localtime(u)))
        except ConfigError as e:
            add('until', False, str(e), 'caa setup --until 14:30   (or pass --until 90m to join)')
    else:
        add('until', True, 'not set: until the tab closes (or pass --until to join)')
    llm = cfg.get('llm') or {}
    env = key_env(cfg)
    has_key = bool(os.environ.get(env))
    key_ok = has_key
    if not has_key:
        add('api_key', False, 'env %s is empty' % env, 'export %s=<your key> in the environment that runs caa (OpenRouter: https://openrouter.ai/keys)' % env)
    elif args.offline:
        add('api_key', True, 'env %s is set (not checked: --offline)' % env)
    else:
        from .llm import LLM
        ok, detail, net_fix = LLM(llm, lambda m: None).check_key()
        reach = net_fix is None
        key_ok = ok is not False and reach   # None = reached, key not verifiable there
        add('api_key', key_ok, 'env %s: %s' % (env, detail), net_fix or 'put a valid key in %s (OpenRouter: https://openrouter.ai/keys) or check llm.base_url' % env)
    if has_key and not args.offline and not key_ok and not reach:
        add('models', False, 'not tested: the model endpoint cannot be reached from here', net_fix)
    elif key_ok and has_key and not args.offline:
        _model_checks(cfg, llm, add)
    elif has_key and not args.offline:
        add('models', False, 'skipped: the key was refused', 'fix the key first')
    try:
        import playwright  # noqa
        add('playwright', True, 'installed')
    except Exception:
        add('playwright', False, 'not installed', 'pip install -e .   (in the repo, with the venv active)')
    ok, detail, fix = _browser_check(c)
    add('browser', ok, detail, fix)
    url = c.get('url')
    had_url = bool(url)
    if url:
        try:
            check_url(url)
        except Fail as e:
            add('class_link', False, e.error, e.fix); url = None
    if url:
        if not args.offline:
            try:
                import requests
                r = requests.get(url, timeout=10, allow_redirects=True)
                bad_ = r.status_code >= 500 or r.status_code in (404, 410)
                add('class_link', not bad_, 'HTTP %d from %s%s' % (r.status_code, urllib.parse.urlparse(url).netloc,
                    ' (page not found)' if r.status_code in (404, 410) else ' (server error)' if r.status_code >= 500 else
                    ' (may need a sign-in; the agent opens it in its own browser)' if r.status_code >= 400 else ''),
                    'check the link (typo? the class page moved?) and that it opens in a browser on this machine')
                if bad_:
                    url = None
            except Exception as e:
                add('class_link', False, 'could not reach %s: %s' % (urllib.parse.urlparse(url).netloc, type(e).__name__),
                    net_problem(e) or 'check the link and the network (VPN?) on this machine')
    if url:
        from . import platforms
        name, how = _platform_for(c, url, args.offline)
        add('platform', bool(name), ('%s (%s; joins by itself: %s)' % (name, how, 'yes' if name in platforms.JOIN else 'no: be in the room in that tab')) if name else how,
            'caa adapter new <platform> --match "<regex>", then caa adapter test --url <link>; or --adapter <name or path>')
    elif had_url:
        add('platform', False, 'not checked: the class link did not work', 'fix the link first')
    else:
        add('platform', True, 'no class link given; check one with: caa doctor --url <link>')
    from .notify import load as nload, Notifier
    urls = (cfg.get('notify') or {}).get('urls') or []
    a, bad = nload(urls) if urls else (None, [])
    add('notifications', not bad, ('%d channel(s) loaded' % len(a)) if a else 'none set (only the log)' if not urls else '; '.join(bad),
        'use a channel that works here, e.g. ntfy://<long-random-topic> with the free ntfy app: caa setup --notify ntfy://...')
    if args.send_test:
        if not a:
            add('notification_test', False, 'no notification channel to test', 'caa setup --notify ntfy://<long-random-topic>')
        else:
            errs = []
            n = Notifier(cfg.get('notify'), lambda m: None, errs.append)
            sent = n.send('Class Attendance Agent', 'Test notification from caa doctor. If you see this, notifications work.')
            add('notification_test', sent, 'sent to %d channel(s); check it arrived' % len(a) if sent else 'not delivered: %s' % '; '.join(errs),
                'check the URL (topic, token) and the network: caa setup --notify ...')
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
        os.kill(pid, 0)
        try:   # a finished child we started ourselves (caa join --foreground in one process) is a zombie: reap it
            r = os.waitpid(pid, os.WNOHANG)
            return r == (0, 0)
        except ChildProcessError:
            return True
    except Exception:
        return False


def _session(ident=None):
    """A session by id or id prefix. Without one: the newest running session, else the newest session."""
    ss = _sessions()
    if not ss:
        raise Fail('no sessions yet', 'caa join <class link>')
    if ident in (None, '', 'latest'):
        running = [s for s in ss if _alive(s.get('pid'))]
        return running[-1] if running else ss[-1]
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


def _tail(sid, n=800):
    try:
        return open(os.path.join(SESS, sid + '.out'), encoding='utf-8', errors='replace').read()[-n:]
    except OSError:
        return ''


def _summary(s):
    """One session as JSON. state: starting (opening the tab) | queued (waiting for the teacher / host) |
    needs_sign_in (no guest entry: the student must sign in once) | in_room | rejoining (dropped out of the room, entering
    again) | ended | error (could not join, or crashed)."""
    from .events import read
    d = _log_dir(s)
    ev = read(d) if d else []
    k = {}
    for e in ev:
        k[e['kind']] = k.get(e['kind'], 0) + 1
    last_check = next((e for e in reversed(ev) if e['kind'] == 'check'), {})
    end = next((e for e in reversed(ev) if e['kind'] == 'session_end'), None)
    joins = [e for e in ev if e['kind'] == 'join']
    jstate = joins[-1]['state'] if joins else None
    alive = _alive(s.get('pid'))
    err = next((e for e in reversed(joins) if e['state'] == 'error'), None)
    crashed = not alive and not end and time.time() - s.get('started', 0) > 3
    in_room = any(e['state'] == 'in_room' for e in joins)
    if err or crashed:
        state = 'error'
    elif end:
        state = 'ended'
    elif jstate in ('queued', 'needs_sign_in', 'in_room', 'rejoining'):
        state = jstate
    elif jstate == 'joining' and in_room:
        state = 'rejoining'   # the join helper is entering again after a drop
    else:
        state = 'starting'
    mes = [e for e in ev if e['kind'] == 'note' and e.get('me')]
    me = mes[-1]['me'] if mes else None          # the latest: a rename changes it
    idn = [e for e in ev if e['kind'] == 'identity']
    shown_state = next((e['change'] for e in reversed(idn) if e.get('change') in ('name_mismatch', 'name_ok')), None)
    plat = next((e.get('platform') for e in reversed(joins) if e.get('platform')), None) or \
        next((e.get('platform') for e in ev if e['kind'] == 'note' and e.get('platform')), None)
    name = next((e.get('class_name') for e in reversed(joins) if e.get('class_name')), None) or s.get('name')
    if not name:
        from .agent import default_class_name
        name = default_class_name(s.get('url'))
    r = {'ok': state != 'error', 'session': s['id'], 'state': state, 'pid': s.get('pid'), 'alive': alive, 'url': s.get('url'),
         'class': name, 'platform': plat,
         'started': time.strftime('%H:%M:%S', time.localtime(s.get('started', 0))), 'log_dir': d,
         'joined': {'ok': in_room, 'state': jstate, 'platform': plat, 'me': me, 'me_found': bool(me),
                    'me_by': mes[-1].get('by') if mes else None, 'name_ok': None if not me else shown_state != 'name_mismatch',
                    'namesakes': sorted({e.get('name') for e in idn if e.get('change') == 'same_name'}),
                    'detail': next((e.get('detail') or e.get('error') for e in reversed(joins) if e.get('detail') or e.get('error')), None)},
         'checks': k.get('check', 0), 'wakes': k.get('wake', 0),
         'actions': sum(1 for e in ev if e['kind'] == 'action' and e.get('outcome', 'done') == 'done'),
         'actions_noop': sum(1 for e in ev if e['kind'] == 'action' and e.get('outcome') == 'noop'),
         'actions_failed': sum(1 for e in ev if e['kind'] == 'action' and e.get('outcome') == 'failed'),
         'suggestions': k.get('suggestion', 0), 'notifications': sum(1 for e in ev if e['kind'] == 'notify' and e.get('delivered')),
         'errors': k.get('error', 0), 'rejoins': sum(1 for e in joins if e['state'] == 'rejoining'),
         'cost_usd': (end or last_check).get('cost_usd', 0), 'last_event_seq': ev[-1]['seq'] if ev else 0,
         'last_errors': [e.get('message') for e in ev if e['kind'] == 'error'][-3:],
         'ended_by': (end or {}).get('ended_by'),
         'report': os.path.join(d, 'report.md') if d and os.path.exists(os.path.join(d, 'report.md')) else None}
    if err:
        r['error'] = err.get('error'); r['fix'] = err.get('fix') or 'caa events --kinds error,join,note'
    elif crashed:
        r['error'] = 'the agent process stopped without finishing (crash)'; r['fix'] = 'read output below and caa events --kinds error'
        r['output'] = _tail(s['id'])
    return r


def cmd_join(args):
    path = config_path(args)
    cfg = apply_overrides(load(path), args)
    c = cfg['class']
    if not c.get('url') and not c.get('url_contains'):
        raise Fail('no class link', 'caa join <class link>')
    if c.get('url'):
        c['url'] = check_url(c['url'])
    from .agent import parse_until, ConfigError
    try:
        parse_until(c.get('until'))
    except ConfigError as e:
        raise Fail(str(e), 'pass --until 14:30 or --until 90m (a bare number is minutes)')
    bad = problems(cfg)
    if bad:
        raise Fail('config: ' + bad[0][0], bad[0][1], problems=[b[0] for b in bad])
    env = key_env(cfg)
    if not os.environ.get(env):
        raise Fail('no API key: env %s is empty' % env, 'export %s=<your key> in the environment that runs caa join (the background session inherits it)' % env)
    for s in _sessions():
        if _alive(s.get('pid')) and (same_link(s.get('url'), c.get('url')) or (not c.get('url') and s.get('url_contains') == c.get('url_contains'))):
            if not args.force:
                raise Fail('already attending this class (session %s)' % s['id'], 'caa status %s, or caa stop %s first (or join --force for a second one)' % (s['id'], s['id']),
                           session=s['id'])
    if (c.get('browser') or 'launch') != 'attach':
        for s in _sessions():
            if _alive(s.get('pid')) and s.get('browser', 'launch') != 'attach':
                raise Fail('another class (session %s) is using the launched browser profile' % s['id'],
                           'caa stop %s first, or use your own browser for one of them: caa join ... with class.browser attach' % s['id'], session=s['id'])
    os.makedirs(SESS, exist_ok=True)
    sid = time.strftime('%Y%m%d-%H%M%S')
    while os.path.exists(os.path.join(SESS, sid + '.json')):
        time.sleep(1); sid = time.strftime('%Y%m%d-%H%M%S')
    sf = os.path.join(SESS, sid + '.json')
    cmd = [sys.executable, '-m', 'class_attendance_agent', '-c', path, 'run', '--session-file', sf, '--session-id', sid]
    for k, v in (('url', c.get('url')), ('until', args.until), ('class-name', args.class_name), ('adapter', args.adapter and c['adapter'])):
        if v and (k != 'url' or args.url):
            cmd += ['--' + k, v]
    if args.foreground:
        json.dump({'id': sid, 'pid': os.getpid(), 'url': c.get('url'), 'url_contains': c.get('url_contains'), 'name': c.get('name'),
                   'browser': c.get('browser') or 'launch', 'config': path, 'started': time.time()}, open(sf, 'w'))
        return subprocess.call(cmd, cwd=os.path.dirname(path))
    logf = open(os.path.join(SESS, sid + '.out'), 'w')
    kw = dict(cwd=os.path.dirname(path), stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=dict(os.environ, PYTHONPATH=ROOT + os.pathsep + os.environ.get('PYTHONPATH', '')))
    if os.name == 'nt':
        kw['creationflags'] = 0x00000200 | 0x00000008   # new process group, detached
    else:
        kw['start_new_session'] = True
    p = subprocess.Popen(cmd, **kw)
    json.dump({'id': sid, 'pid': p.pid, 'url': c.get('url'), 'url_contains': c.get('url_contains'), 'name': c.get('name'),
               'browser': c.get('browser') or 'launch', 'config': path, 'started': time.time()}, open(sf, 'w'))
    targets = ('in_room', 'needs_sign_in', 'error', 'ended') if args.until_joined else ('queued', 'needs_sign_in', 'in_room', 'error', 'ended')
    wait = args.wait if args.wait is not None else ((int(c.get('join_timeout_min', 30)) * 60 + 60) if args.until_joined else 30)
    t0 = time.time()
    while True:
        s = _summary(json.load(open(sf)))
        if s['state'] in targets or time.time() - t0 >= wait:
            break
        if p.poll() is not None:
            time.sleep(0.5); s = _summary(json.load(open(sf))); break
        time.sleep(0.5)
    if s['state'] == 'error' or (s['state'] == 'ended' and not s['joined']['ok']):
        s.pop('ok', None)
        err, fix = s.pop('error', None) or 'the session ended before it got into the class', s.pop('fix', None) or 'caa events --kinds join,note,error'
        raise Fail(err, fix, **s)
    s['next'] = {'starting': 'still opening the class; check again with caa --json status',
                 'queued': 'waiting for the teacher to open the room; caa --json status shows when it is in',
                 'needs_sign_in': 'the room has no guest entry: the student must sign in once in the agent\'s browser (it keeps waiting; they were notified)',
                 'in_room': 'in the class; follow with caa events --follow',
                 'ended': 'already ended; caa report'}.get(s['state'])
    out(args, s, 'Attending (session %s, pid %s): %s%s. Logs: %s\nFollow: caa status · caa events --follow · stop: caa stop' % (
        sid, p.pid, s['state'], (' on ' + s['platform']) if s['platform'] else '', s['log_dir']))


def cmd_status(args):
    if args.all:
        rows = [_summary(s) for s in _sessions()]
        out(args, {'ok': True, 'sessions': rows}, '\n'.join('%s  %-8s %s  wakes %d actions %d  $%.4f' % (r['session'], r['state'], r['url'] or '', r['wakes'], r['actions'], r['cost_usd'] or 0) for r in rows) or 'no sessions')
        return
    s = _summary(_session(args.session))
    others = [x['id'] for x in _sessions() if x['id'] != s['session'] and _alive(x.get('pid'))]
    if others:
        s['other_running_sessions'] = others
    if not args.session:
        newer = [x['id'] for x in _sessions() if x['id'] > s['session']]
        if newer:
            s['newer_sessions'] = newer   # shown: the running one was picked over these newer, finished ones
    out(args, s, '\n'.join('%s: %s' % (k, v) for k, v in s.items() if v not in (None, [], '')))
    return 0 if s['ok'] else 1


def cmd_stop(args):
    s = _session(args.session)
    if not _alive(s.get('pid')):
        sm = _summary(s); sm['ok'] = True; sm['note'] = 'was not running'
        out(args, sm, 'Not running (%s). Report: %s' % (sm['state'], sm['report'] or 'none')); return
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
    sm = _summary(s); sm['ok'] = True
    sm['note'] = 'stopped' if not sm['alive'] else 'still writing the report; caa report in a moment'
    out(args, sm, 'Stopped. Report: %s' % (sm['report'] or '(still being written, try caa report in a moment)'))


def cmd_events(args):
    from .events import read, KINDS
    s = _session(args.session)
    d = _log_dir(s)
    if not d:
        for _ in range(10):   # a session that just started may not have its folder yet
            time.sleep(1); d = _log_dir(s)
            if d:
                break
    if not d:
        raise Fail('session has no log yet', 'wait a few seconds and retry')
    kinds = set(x.strip() for x in args.kinds.split(',') if x.strip()) if args.kinds else None
    if kinds and kinds - set(KINDS):
        raise Fail('unknown event kind(s): %s' % ', '.join(sorted(kinds - set(KINDS))), 'valid kinds: ' + ', '.join(KINDS), valid=list(KINDS))
    after = args.since
    ended = False
    def keep(e):
        if kinds:
            return e['kind'] in kinds
        return e['kind'] not in ('check', 'gate') or args.checks
    def emit(batch):
        nonlocal after, ended
        for e in batch:
            after = max(after, e['seq'])
            ended = ended or e['kind'] == 'session_end'
            if keep(e):
                print(json.dumps(e, ensure_ascii=False))
        sys.stdout.flush()
    first = read(d, after)
    sel = [e for e in first if keep(e)]
    if args.limit:
        sel = sel[-args.limit:]
    for e in first:
        after = max(after, e['seq']); ended = ended or e['kind'] == 'session_end'
    for e in sel:
        print(json.dumps(e, ensure_ascii=False))
    sys.stdout.flush()
    if not args.follow:
        return
    t0 = last_out = time.time(); dead_since = None
    while not ended:
        if args.timeout and time.time() - t0 >= args.timeout:
            print(json.dumps({'kind': 'follow_end', 'reason': 'timeout', 'session': s['id']})); return
        time.sleep(1)
        n0 = after
        emit(read(d, after))
        if after != n0:
            last_out = time.time()
        if not _alive(s.get('pid')):
            dead_since = dead_since or time.time()
            if time.time() - dead_since > 5:
                emit(read(d, after))
                if not ended:
                    print(json.dumps({'kind': 'follow_end', 'reason': 'the agent process is gone', 'session': s['id']}))
                return
        if args.heartbeat and time.time() - last_out >= args.heartbeat:
            sm = _summary(s)
            print(json.dumps({'kind': 'heartbeat', 't': round(time.time(), 3), 'time': time.strftime('%H:%M:%S'), 'session': s['id'],
                              'state': sm['state'], 'checks': sm['checks'], 'last_event_seq': sm['last_event_seq']}), flush=True)
            last_out = time.time()


def cmd_report(args):
    s = _session(args.session)
    d = _log_dir(s)
    md, js = os.path.join(d or '', 'report.md'), os.path.join(d or '', 'report.json')
    if not d or not os.path.exists(md):
        st = _summary(s)['state']
        raise Fail('no report yet (session is %s)' % st, 'the report is written when the class ends or after caa stop' if st != 'error' else 'the session failed; caa status shows why')
    rep = json.load(open(js, encoding='utf-8'))
    out(args, {'ok': True, 'session': s['id'], 'report_md': md, **rep}, open(md, encoding='utf-8').read())


def cmd_allow(args):
    import yaml
    from . import platforms
    path = config_path(args)
    cfg = yaml.safe_load(open(path, encoding='utf-8')) if os.path.exists(path) else None
    if cfg is None:
        raise Fail('no config at %s' % path, 'caa setup first')
    perms = cfg.setdefault('permissions', {}) or {}
    cfg['permissions'] = perms
    valid = sorted(set(platforms.known_actions()) | {'default'})
    if not args.action:
        out(args, {'ok': True, 'permissions': perms, 'actions': valid, 'levels': list(LEVELS)},
            'Permissions: %s\nActions: %s\nLevels: auto (do it), tell (notify you), off (never)' % (perms, ', '.join(valid))); return
    if args.remove:
        perms.pop(args.action, None)
    else:
        if not args.level:
            raise Fail('give a level: auto, tell or off', 'caa allow %s tell' % args.action)
        check_allow(args.action, args.level)
        perms[args.action] = args.level
    save(path, cfg)
    out(args, {'ok': True, 'permissions': perms, 'note': 'applies to the next join'}, 'Permissions: %s (next join)' % perms)


TEMPLATE_MARK = '// caa-template: delete this line once state() and the actions are filled in'
ADAPTER_TEMPLATE = r"""// %(name)s adapter. Contract: adapters/INTERFACE.md (in the class-attendance-agent repo).
// Check with: caa adapter test --url <class link>   (read-only: shows state, actions, audio, me_found, hints)
%(mark)s
// @match %(match)s
%(detect)s%(detect_html)swindow.__caAdapter = {
  name: '%(name)s',
  state() {
    // READ ONLY. Never click here. Return empty lists while the page loads.
    const participants = [];   // [{ name: 'Sara K', status: ['hand raised'] }]  (names without a "(You)" suffix)
    const chat = [];           // [{ from: 'Sara K', text: 'present', time: '13:38' }], oldest first; time if shown
    return { me: null /* your own name as shown, if the page marks it */, participants, chat, notes: '',
             clock: new Date().toTimeString().slice(0, 8) };   // to read chat times against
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
        rows = [{'name': p['name'], 'origin': p['origin'], 'path': p['path'], 'match': p['match'], 'has_signature': bool(p.get('detect') or p.get('detect_html')), 'actions': platforms.action_names(p['path']),
                 'joins_by_itself': p['name'] in platforms.JOIN} for p in platforms.available()]
        out(args, {'ok': True, 'adapters': rows, 'your_adapters_dir': platforms.user_dir()},
            '\n'.join('%-13s %-8s %s  actions: %s%s' % (r['name'], r['origin'], ', '.join(r['match']) or '(by page)', ', '.join(r['actions']),
                                                     '  (joins by itself)' if r['joins_by_itself'] else '') for r in rows))
    elif args.sub == 'new':
        import re
        name = re.sub(r'[^a-z0-9-]+', '-', args.name.lower()).strip('-')
        if not name:
            raise Fail('adapter name must have letters or digits', 'caa adapter new campuslive --match "campuslive\\.example\\.edu"')
        if args.match:
            try:
                re.compile(args.match)
            except re.error as e:
                raise Fail('--match is not a valid regex: %s' % e, 'example: --match "meet\\.example\\.edu/room/"')
        d = platforms.user_dir(); os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name + '.js')
        if os.path.exists(p):
            raise Fail('%s already exists' % p, 'edit it, then caa adapter test --url <class link>', path=p)
        builtin = next((x for x in platforms.available() if x['name'] == name and x['origin'] == 'built-in'), None)
        open(p, 'w', encoding='utf-8').write(ADAPTER_TEMPLATE % {
            'name': name, 'mark': TEMPLATE_MARK, 'match': args.match or (name + r'\.example\.com'),
            'detect': ('// @detect %s\n' % args.detect) if args.detect else '// Optional page signature (DOM/script markers when URL alone is ambiguous; see adapters/INTERFACE.md):\n// // @detect document.querySelector(\'#my-room-marker\')\n',
            'detect_html': ('// @detect-html %s\n' % args.detect_html) if getattr(args, 'detect_html', None) else ''})
        out(args, {'ok': True, 'path': p, 'replaces_builtin': bool(builtin), 'match': args.match or None,
                   'next': 'fill state() and the actions (adapters/INTERFACE.md), set @match, delete the caa-template line, then: caa adapter test --url <class link>'},
            'Created %s%s\nFill it in (adapters/INTERFACE.md), then: caa adapter test --url <class link>' % (p, ' (replaces the built-in %s)' % name if builtin else ''))
    elif args.sub == 'test':
        return cmd_check(args)


def cmd_asr(args):
    """Free speech-to-text on this machine: put TinyASR in place for the class language."""
    from . import localasr
    from .llm import LANGUAGES
    lang = args.language or (load(config_path(args)).get('class') or {}).get('language', '')
    try:
        out = localasr.install(LANGUAGES.get(str(lang).strip().lower()), say=lambda m: print(m, file=sys.stderr, flush=True))
    except Exception as e:
        print('failed: %s' % str(e)[:300])
        return 1
    print(out)
    return 0


def cmd_check(args):
    """Look at the class tab: opens or finds it, loads the adapter and the recorder into the page's JavaScript, prints
    state, actions and whether audio is captured. Never clicks or runs an action. With --join it first enters the room
    the way `caa join` does (as a guest, with the display name), so the in-room state is visible."""
    from .browser import Browser
    from . import platforms
    from .agent import my_names, bare, YOU
    cfg = apply_overrides(load(config_path(args)), args)
    c = cfg['class']
    c['join'] = bool(getattr(args, 'join', False))
    names_cfg = my_names(cfg)
    c['_join_name'] = names_cfg[0] if names_cfg else None
    c['join_timeout_min'] = (getattr(args, 'join_timeout', None) or 120) / 60.0
    if not c.get('url') and not c.get('url_contains'):
        raise Fail('no class link', 'caa adapter test --url <class link>   (the class open in the browser caa uses)')
    if c.get('url'):
        c['url'] = check_url(c['url'])
    tmp = None
    if (c.get('browser') or 'launch') != 'attach' and any(_alive(s.get('pid')) and s.get('browser', 'launch') != 'attach' for s in _sessions()):
        import tempfile   # a class is using the launched browser profile: look with a throwaway one (no saved sign-ins)
        tmp = tempfile.mkdtemp(prefix='caa-check-')
    join_log = []
    try:
        b = Browser(c, join_log.append, profile=tmp)
    except Exception as e:
        raise Fail('browser: %s' % e, 'caa doctor shows the browser check')
    res = {'ok': False, 'adapter_ok': False, 'audio_ok': False, 'browser': b.mode, 'browser_detail': b.desc}
    hints, audio_hints, warnings = [], [], []
    try:
        res['open'] = b.open()
        if c['join']:
            res['join_log'] = [m for m in join_log if not m.startswith('browser: ')]
        p = b.find()
        res['tab'] = p.url if p else None
        if b.detect_trace:
            res['detected_by'] = b.detect_trace.get('by')
            res['detection'] = b.detect_trace
        if not b.platform:
            raise Fail(res['open'], 'caa adapter new <platform> --match "<regex for the link>", or --adapter <name or path>', **res)
        res['platform'] = b.platform['name']; res['adapter_path'] = b.platform['path']; res['inject'] = b.inject()
        d = b.tick() or {}
        res['state'] = d.get('state'); res['state_error'] = d.get('err'); res['actions'] = b.actions()
        time.sleep(args.seconds)
        d = b.tick() or {}
        if d.get('state'):
            res['state'] = d['state']
        if d.get('err'):
            res['state_error'] = d['err']
        res['audio'] = {'sources': d.get('sources'), 'context': d.get('ctxState'), 'levels': [x['level'] for x in d.get('c') or []]}
        res['audio_ok'] = bool(d.get('sources')) and d.get('ctxState') == 'running'
        from .agent import similar
        from .platforms import same_name
        from . import identity
        idn = identity.names(cfg)
        names = [bare(n).lower() for n in idn['full']]
        st = res['state'] or {}
        rows = st.get('participants') or []
        ppl = [x.get('name', '') for x in rows]
        marked = st.get('me') is not None or any('self' in x for x in rows)
        if marked:   # the platform's own "this is me" marker; never a name
            shown = bare(st.get('me')) or next((bare(x.get('name')) for x in rows if x.get('self')), None)
        else:
            shown = next((n for n in ppl if bare(n).lower() in names), None) or next((n for n in ppl if YOU.search(n)), None)
        res['me_found'] = bool(shown)
        res['me_by'] = ('marker' if marked else 'name') if rows else None   # unknown until the room lists people
        res['me_as_shown'] = shown   # how the room shows the student's own participant
        res['display_name'] = idn['display']
        res['name_ok'] = bool(shown) and same_name(shown, idn['display'] or '')
        res['namesakes'] = sorted({bare(x.get('name')) for x in rows if not (x.get('self') if marked else bare(x.get('name')) == shown)
                                   and any(similar(x.get('name'), n) for n in idn['full'] + ([shown] if shown else []))})
        if shown and not res['name_ok']:
            warnings.append('the room shows you as "%s", not "%s"' % (shown, idn['display']))
        if res['namesakes']:
            warnings.append('someone else has the same or a similar name: %s (the agent tells you apart by %s)' % (
                ', '.join(res['namesakes']), 'the room\'s own marker' if marked else 'name only: it may confuse you'))
        if st.get('name_prompt'):
            warnings.append('the room is asking for a name (its name dialog is open); caa join fills it with the display name')
        if not marked and rows:
            warnings.append('this adapter does not mark your own participant (self / me in state()): the agent finds you by name')
        if TEMPLATE_MARK.split(':')[0] in (b.adapter_src or ''):
            hints.append('the adapter is still the untouched template: fill state() and the actions, then delete the "caa-template" line (%s)' % b.platform['path'])
        if res.get('state_error'):
            hints.append('the adapter state() threw: fix it (%s)' % res['state_error'][:160])
        if not ppl:
            if b.platform['name'] in platforms.JOIN and not c['join']:
                hints.append('state() returned no participants: this tab is not in the room. Run again with --join to enter as a guest '
                             '(the room then shows the display name, like a real join), or test on a tab already in the room (attach mode)')
            elif c['join'] and not res['open'].endswith('joined'):
                hints.append('could not enter the room within %ds (%s): is the class open? the join log says what it saw' % (
                    int(c['join_timeout_min'] * 60), res['open']))
            else:
                hints.append('state() returned no participants: enter the room in that tab first, or fix the participant selector')
        elif not res['me_found']:
            hints.append('your name was not found in the participant list %s: caa setup --display-name "<exactly as shown>", or return me from state()' % ppl[:8])
        if 'audio tap missing' in res['inject']:
            audio_hints.append('reload the class tab once: it was open before caa attached, and audio capture must be in place before the page loads')
        elif d.get('ctxState') and d.get('ctxState') != 'running':
            audio_hints.append('the browser has not allowed sound in that tab yet: click once in the tab')
        elif not res['audio_ok']:
            audio_hints.append('no sound is playing in that tab right now (fine before anyone speaks); if sound is playing, reload the tab once')
        if not st.get('chat'):
            warnings.append('chat is empty: fine if nobody wrote yet, otherwise check the chat selector')
        if not res['actions']:
            warnings.append('the adapter offers no actions: the agent can then only notify you')
        res['adapter_ok'] = not hints
        res['ok'] = res['adapter_ok']   # silent audio alone does not fail a good adapter; see audio_ok and audio_hints
        res['hints'] = hints; res['audio_hints'] = audio_hints; res['warnings'] = warnings
    finally:
        b.stop()
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    if not res['ok']:
        res['error'] = hints[0] if hints else 'check failed'
        res['fix'] = 'fix the adapter or the room, then run caa adapter test again'
    out(args, res)
    return 0 if res.get('ok') else 1


VIEWER_STATE = os.path.join(HOME, 'viewer.json')


def _free(port):
    s = socket.socket()
    if os.name != 'nt':
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # a just-stopped viewer leaves the port in TIME_WAIT
    try:
        s.bind(('127.0.0.1', port)); return True
    except OSError:
        return False
    finally:
        s.close()


def cmd_view(args):
    from .viewer import serve
    cfg = load(config_path(args), need=False)
    root = ((cfg.get('log') or {}).get('dir')) or os.path.join(HOME, 'logs')
    if args.stop:
        try:
            v = json.load(open(VIEWER_STATE))
        except Exception:
            raise Fail('no viewer running', 'caa view')
        if _alive(v.get('pid')):
            os.kill(v['pid'], signal.SIGTERM if os.name != 'nt' else signal.CTRL_BREAK_EVENT)
        os.remove(VIEWER_STATE)
        out(args, {'ok': True, 'stopped': v.get('pid'), 'url': v.get('url')}, 'Viewer stopped.'); return
    if args.serve:
        return serve(root, args.port)
    try:
        v = json.load(open(VIEWER_STATE))
        if _alive(v.get('pid')) and v.get('root') == root:
            out(args, {'ok': True, 'url': v['url'], 'pid': v['pid'], 'logs': root, 'note': 'already running'}, 'Viewer: %s' % v['url']); return
    except Exception:
        pass
    port = next((p for p in range(args.port, args.port + 30) if _free(p)), None)
    if not port:
        raise Fail('no free port from %d' % args.port, 'caa view --port <another>')
    url = 'http://127.0.0.1:%d' % port
    if not (args.json or args.background):
        print('Viewer: %s  (logs in %s; Ctrl+C stops it)' % (url, root), flush=True)
        return serve(root, port, quiet=True)
    kw = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, env=dict(os.environ, PYTHONPATH=ROOT + os.pathsep + os.environ.get('PYTHONPATH', '')))
    if os.name == 'nt':
        kw['creationflags'] = 0x00000200 | 0x00000008
    else:
        kw['start_new_session'] = True
    cmd = [sys.executable, '-m', 'class_attendance_agent'] + (['-c', args.config] if args.config else []) + ['view', '--serve', '--port', str(port)]
    p = subprocess.Popen(cmd, **kw)
    for _ in range(40):
        if not _free(port):
            break
        time.sleep(0.15)
    os.makedirs(HOME, exist_ok=True)
    json.dump({'pid': p.pid, 'url': url, 'root': root}, open(VIEWER_STATE, 'w'))
    out(args, {'ok': True, 'url': url, 'pid': p.pid, 'logs': root, 'stop': 'caa view --stop'}, 'Viewer: %s (in the background; caa view --stop)' % url)


def cmd_run(args):
    from .agent import Agent
    cfg = apply_overrides(load(config_path(args)), args)
    a = Agent(cfg, session_id=args.session_id)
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
    ap = Parser(prog='caa', description='Class Attendance Agent: stays in your online class while you are away. Made for personal agents: see AGENTS.md.',
                epilog='Exit codes: 0 ok, 1 failed (JSON has error and fix), 2 wrong command line. caa <command> -h for its options.')
    ap.add_argument('--version', action='version', version='caa ' + __version__)
    ap.add_argument('--json', action='store_true', help='one JSON object per command (events: one per line)')
    ap.add_argument('-c', '--config', help='config file (default ./config.yaml, else ~/.class-attendance-agent/config.yaml)')
    sp = ap.add_subparsers(dest='cmd', required=True, metavar='<command>')
    def common(p):
        p.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help='one JSON object')
        p.add_argument('-c', '--config', default=argparse.SUPPRESS, help='config file')
    def session(p):
        p.add_argument('session', nargs='?', help='session id or a prefix of it (default: the latest)')
        p.add_argument('--session', dest='session_opt', metavar='ID', help='same as the positional session id')
    s = sp.add_parser('setup', help='write the config without questions (every field is a flag)'); common(s)
    s.add_argument('--name', help='your name as the teacher says it'); s.add_argument('--display-name', help='exactly as in the participant list')
    s.add_argument('--first-name', help="first name in the class's own script (e.g. Persian)"); s.add_argument('--last-name', help="family name in the class's own script")
    s.add_argument('--first-name-en', help='first name in English (Latin) letters'); s.add_argument('--last-name-en', help='family name in English (Latin) letters')
    s.add_argument('--show', choices=['native', 'latin'], help='which full name the class sees (builds --display-name from the names above)')
    s.add_argument('--called-by', action='append', help='another name the teacher calls you by: nickname, "Ms. X", family name, a mispronunciation (repeatable; "none" = none)')
    s.add_argument('--name-variant', action='append', help='same as --called-by (older name)')
    s.add_argument('--student-id', help='student number ("none" = none)'); s.add_argument('--may-share', help='comma list of facts it may post when the teacher asks everyone, e.g. student_id ("" = none)')
    s.add_argument('--fact', action='append', help='extra fact key=value (repeatable)'); s.add_argument('--profile-text', help='the profile in plain words instead')
    s.add_argument('--platform', help='platform name, for the prompts (e.g. Skyroom)'); s.add_argument('--language', help='class language, e.g. Persian')
    s.add_argument('--url', help='default class link'); s.add_argument('--until', help='default end: 14:30, 2:30pm, 90m, 1.5h (a bare number is minutes)')
    s.add_argument('--class-name', help='name for logs and the report (default: the page title, else the link)')
    s.add_argument('--adapter', help='auto (pick by link/page), an adapter name (caa adapter list) or a path to a .js')
    s.add_argument('--browser', choices=['launch', 'attach', 'auto'], help='launch (default; auto = launch): its own browser; attach: your browser at --cdp-url')
    s.add_argument('--cdp-url', help='attach mode: e.g. http://127.0.0.1:9222')
    s.add_argument('--headless', choices=['true', 'false'], help='launch mode: hide the browser window (servers, no display)')
    s.add_argument('--rules', help='your rules in plain words'); s.add_argument('--notify', action='append', help='Apprise URL (repeatable), e.g. ntfy://my-topic')
    s.add_argument('--allow', action='append', metavar='ACTION=LEVEL', help='permission, level auto|tell|off (repeatable); actions: caa allow')
    s.add_argument('--base-url', help='OpenAI-compatible endpoint'); s.add_argument('--api-key-env', help='env var holding the key (default CLASS_ATTENDANCE_API_KEY)')
    s = sp.add_parser('doctor', help='check everything; each failure has a fix line'); common(s)
    s.add_argument('--offline', action='store_true', help='skip the model and network calls'); s.add_argument('--url', help='also check this class link (reachable, which adapter)')
    s.add_argument('--until'); s.add_argument('--adapter'); s.add_argument('--send-test', action='store_true', help='send a test notification')
    s = sp.add_parser('join', help='attend a class in the background; returns once it is queued or in the room (--wait)'); common(s)
    s.add_argument('url', nargs='?', help='class link (default: class.url from the config)')
    s.add_argument('--until', help='14:30, 2:30pm, 90m, 1.5h (a bare number is minutes); default: config, else until the tab closes')
    s.add_argument('--class-name', help='name for logs and the report (default: the page title, else the link)')
    s.add_argument('--adapter', help='adapter name or path to a .js (default: picked by link/page)')
    s.add_argument('--wait', type=float, help='max seconds to wait for the session to be queued, in the room or failed (default 30; 0 = return at once)')
    s.add_argument('--until-joined', action='store_true', help='wait through the queue until it is in the room (or failed)')
    s.add_argument('--force', action='store_true', help='start even if a session for this link is running')
    s.add_argument('--foreground', action='store_true', help='run in this terminal instead of the background')
    s = sp.add_parser('status', help='state of the latest (or a given) session'); common(s); session(s); s.add_argument('--all', action='store_true', help='every session')
    s = sp.add_parser('stop', help='stop a session; the report is still written'); common(s); session(s)
    s.add_argument('--wait', type=float, default=60, help='seconds to wait for it to finish the report (default 60)')
    s = sp.add_parser('events', help='events as JSON lines (kinds and fields: docs/LOGS.md)'); common(s); session(s)
    s.add_argument('--since', type=int, default=0, help='only events after this seq')
    s.add_argument('--kinds', help='comma list, e.g. action,suggestion,notify,error (default: every kind except check)')
    s.add_argument('--checks', action='store_true', help='include the every-4-s check events (left out by default)')
    s.add_argument('--limit', type=int, default=0, help='only the last N matching events')
    s.add_argument('--follow', action='store_true', help='keep printing until the session ends')
    s.add_argument('--timeout', type=float, default=0, help='with --follow: stop after this many seconds')
    s.add_argument('--heartbeat', type=float, default=30, help='with --follow: print a heartbeat line after this many quiet seconds (0 = off)')
    s = sp.add_parser('report', help='end-of-class report'); common(s); session(s)
    s = sp.add_parser('allow', help='set a permission: caa allow send_chat auto|tell|off (no arguments: list)'); common(s)
    s.add_argument('action', nargs='?', help='an action name (caa allow lists them) or default'); s.add_argument('level', nargs='?', choices=LEVELS)
    s.add_argument('--remove', action='store_true', help='drop this permission (falls back to default)')
    a = sp.add_parser('adapter', help='platform adapters: list, new, test'); common(a)
    asp = a.add_subparsers(dest='sub', required=True, metavar='<list|new|test>')
    x = asp.add_parser('list', help='installed adapters (built in and yours)'); common(x)
    x = asp.add_parser('new', help='write a template to ~/.class-attendance-agent/adapters/<platform>.js'); common(x)
    x.add_argument('name', help='platform name, e.g. campuslive'); x.add_argument('--match', help='regex for the class links of this platform')
    x.add_argument('--detect', help='optional JS expression true on this platform\'s pages (used when no @match fits)')
    x.add_argument('--detect-html', help='optional regex matched against page HTML (used by caa doctor and as a fallback)')
    def test_args(x):
        x.add_argument('--url', help='class link'); x.add_argument('--adapter', help='adapter name or path (default: picked by link/page)')
        x.add_argument('--seconds', type=float, default=10, help='seconds to listen for audio (default 10)')
        x.add_argument('--join', action='store_true', help='enter the room first, as caa join does (guest with the display name; '
                       'visible in the participant list), to see the in-room state and how your name appears')
        x.add_argument('--join-timeout', type=float, default=120, help='with --join: seconds to wait to get in (default 120)')
    x = asp.add_parser('test', help='check an adapter on the class tab (never clicks or acts; --join enters the room first)'); common(x); test_args(x)
    a = sp.add_parser('asr', help='free speech-to-text on this machine: caa asr install'); common(a)
    a.add_argument('what', choices=['install']); a.add_argument('--language', help='class language (default: from the config)')
    s = sp.add_parser('check', help='same as adapter test'); common(s); test_args(s)
    s = sp.add_parser('view', help='timeline page for people (with --json or --background: starts it in the background)'); common(s)
    s.add_argument('--port', type=int, default=8787, help='first port to try (default 8787; the next free one is used)')
    s.add_argument('--background', action='store_true', help='start it in the background and return the URL')
    s.add_argument('--stop', action='store_true', help='stop the background viewer'); s.add_argument('--serve', action='store_true', help=argparse.SUPPRESS)
    s = sp.add_parser('run', help='attend in the foreground (join runs this in the background)'); common(s)
    s.add_argument('--url'); s.add_argument('--until'); s.add_argument('--class-name'); s.add_argument('--adapter')
    s.add_argument('--session-file'); s.add_argument('--session-id')
    s = sp.add_parser('test-llm', help='same as doctor'); common(s); s.add_argument('--url'); s.add_argument('--until'); s.add_argument('--send-test', action='store_true')
    return ap


CMDS = {'setup': cmd_setup, 'doctor': cmd_doctor, 'join': cmd_join, 'status': cmd_status, 'stop': cmd_stop, 'events': cmd_events,
        'report': cmd_report, 'allow': cmd_allow, 'adapter': cmd_adapter, 'asr': cmd_asr, 'check': cmd_check, 'view': cmd_view, 'run': cmd_run, 'test-llm': cmd_test_llm}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    want_json = '--json' in argv
    try:
        args = parser().parse_args(argv)
    except UsageError as e:
        prog = e.prog
        if prog == 'caa':
            cmd = next((a for a in argv if a in CMDS), None)
            prog = 'caa ' + cmd if cmd else prog
        d = {'ok': False, 'error': '%s: %s' % (e.prog, e.message), 'fix': '%s -h shows the options' % prog}
        if want_json:
            print(json.dumps(d, ensure_ascii=False))
        else:
            print('error: %s\nfix: %s' % (d['error'], d['fix']), file=sys.stderr)
        return 2
    for k in ('json', 'config'):
        if not hasattr(args, k):
            setattr(args, k, None if k == 'config' else False)
    if getattr(args, 'session_opt', None):
        args.session = args.session_opt
    for k in ('offline', 'send_test', 'adapter', 'class_name'):
        if not hasattr(args, k):
            setattr(args, k, None)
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
