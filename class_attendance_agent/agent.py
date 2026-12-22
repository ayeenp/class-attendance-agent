"""Main loop: listen and look at the room every ~4 s with cheap models; when something may need the student, wake the
decider, which acts through the adapter's actions within the student's permissions. Everything goes to the event log."""
import re, time, json, datetime, traceback, urllib.parse, collections, concurrent.futures as cf
from . import prompts, timeline as TL, report, identity
from .platforms import same_name
from .browser import Browser
from .llm import LLM
from .notify import Notifier
from .events import EventLog

BUILTIN = [
    {'name': 'notify_student', 'description': 'Tell the student on their phone/desktop. Use when they must know or act themselves (asked a question by name, a quiz, something you cannot or may not do).',
     'params': {'message': {'type': 'string'}}, 'required': ['message']},
    {'name': 'no_action', 'description': 'Nothing needs doing now (or it was already done).', 'params': {'reason': {'type': 'string'}}, 'required': ['reason']},
]


class ConfigError(Exception):
    pass


def parse_until(v, now=None):
    """'14:30', '2:30pm', '14:30:00' (today), '90m', '90 min', '1.5h', '2 hours' (from now); a bare number ('90') is
    minutes. Empty = until the tab closes. A duration of 0 and a clock time that has already passed today are errors,
    not 'end at once' or 'run forever'."""
    if v in (None, ''):
        return None
    now = now or time.time()
    s = str(v).strip().lower().replace(' ', '')
    m = re.fullmatch(r'(\d+(?:\.\d+)?)(m|min|mins|minute|minutes)?', s) or re.fullmatch(r'(\d+(?:\.\d+)?)(h|hr|hrs|hour|hours)', s)
    if m:
        n = float(m.group(1)) * (3600 if (m.group(2) or 'm').startswith('h') else 60)
        if n <= 0:
            raise ConfigError('until: %r is zero. Give a duration like 90m or a time like 14:30.' % v)
        return now + n
    m = re.fullmatch(r'(\d{1,2})(?::(\d{2}))?(?::\d{2})?(am|pm)?', s)
    if m and (m.group(2) or m.group(3)):
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3) == 'pm' and h < 12:
            h += 12
        if m.group(3) == 'am' and h == 12:
            h = 0
        if h > 23 or mi > 59:
            raise ConfigError('until: %r is not a time of day' % v)
        t = datetime.datetime.fromtimestamp(now).replace(hour=h, minute=mi, second=0, microsecond=0).timestamp()
        if t <= now:
            raise ConfigError('until: %s has already passed today. Give a later time or a duration like 90m.' % v)
        return t
    raise ConfigError('until: %r not understood. Use a time like 14:30 or 2:30pm, or a duration like 90m or 1.5h.' % v)


YOU = re.compile(r'\s*\((you|me|شما|من)\)\s*$', re.I)


def bare(name):
    """A participant name without a trailing "(You)" / "(me)" marker."""
    return YOU.sub('', name or '').strip()


def mask(v):
    """'40112345' -> '******45': facts stay out of the logs (they are still given to the decider)."""
    v = str(v)
    return '*' * max(0, len(v) - 2) + v[-2:] if len(v) > 3 else '***'


def masked_profile(p):
    """The profile as written to events.jsonl: names kept (needed to read the log), every other fact masked."""
    if isinstance(p, str):
        return re.sub(r'[0-9۰-۹]{4,}', lambda m: mask(m.group(0)), p)
    out = {}
    for k, v in (p or {}).items():
        if k in ('name', 'display_name', 'name_variants', 'may_share', 'first_name', 'last_name', 'first_name_en',
                 'last_name_en', 'called_by'):
            out[k] = v
        elif isinstance(v, dict):
            out[k] = {kk: mask(vv) for kk, vv in v.items()}
        elif v not in (None, ''):
            out[k] = re.sub(r'[0-9۰-۹]{4,}', lambda m: mask(m.group(0)), v) if k in ('about', 'other') and isinstance(v, str) else mask(v)
    return out


def default_class_name(url):
    """'https://vc.sharif.edu/ch/andisheh1' -> 'vc.sharif.edu andisheh1' (used until the page title is known)."""
    u = urllib.parse.urlparse(url or '')
    last = [x for x in u.path.split('/') if x][-1:] or ['']
    return (u.hostname or '') + (' ' + last[0] if last[0] else '') or 'class'


def grams(text):
    """Character trigrams of the text without punctuation: robust to the transcriber spelling a name differently."""
    t = re.sub(r'[\W_]+', ' ', (text or '').lower()).strip()
    return {t[i:i + 3] for i in range(len(t) - 2)}


def contained(a, b):
    """Share of trigram set a that is also in b, 0-1. Nothing (a empty) is fully contained: hearing nothing is not news."""
    if not a:
        return 1.0
    return len(a & b) / len(a) if b else 0.0


def my_names(cfg):
    """Every name the student may be called by, the display name (the one the agent types) first: class.my_name,
    display_name, the full names in both scripts, called_by / name_variants, then first and family names alone
    (identity.py)."""
    return identity.names(cfg)['all']


def similar(a, b):
    """Two names a person could mix up: the same once case, spacing and letter forms are ignored, or (for names of 5+
    letters) almost the same letters both ways."""
    if same_name(a, b):
        return True
    a, b = bare(a), bare(b)
    if min(len(a), len(b)) < 5:
        return False
    ga, gb = grams(a), grams(b)
    return contained(ga, gb) >= 0.8 and contained(gb, ga) >= 0.8


def align_chat(old_tuples, old_meta, cur_tuples, now, is_baseline=False):
    """Align the current visible chat slice against the previous tick so existing messages keep their
    timestamps and history flags. On a (re)join baseline tick, any message already on screen that was
    not already seen live in this session is marked history=True (t=None)."""
    overlap = 0
    for k in range(min(len(old_tuples), len(cur_tuples)), 0, -1):
        if old_tuples[-k:] == cur_tuples[:k]:
            overlap = k
            break
    meta = list(old_meta[-overlap:]) if overlap else []
    added = []
    for f, tx, m in cur_tuples[overlap:]:
        entry = {'from': f, 'text': tx, 'mine': bool(m),
                 't': None if is_baseline else now, 'history': bool(is_baseline)}
        meta.append(entry)
        added.append(entry)
    return meta, added


def fmt_chat_item(e, now):
    """Format one tracked chat entry for listener/decider context with clock + relative time (or history marker)."""
    d = {'from': e['from'], 'text': e['text']}
    if e.get('mine'):
        d['mine'] = True
    if e.get('history'):
        d['history'] = True
        d['time'] = 'before join'
    elif e.get('t') is not None:
        d['time'] = time.strftime('%H:%M:%S', time.localtime(e['t']))
        d['age'] = TL.fmt_age(now, e['t'])
    return d


def fmt_done_list(done, now, limit=6):
    """Format own session actions with clock time, relative age, action summary and the cue answered."""
    out = []
    for d in done[-limit:]:
        if isinstance(d, dict):
            item = {'time': d.get('time', ''), 'age': TL.fmt_age(now, d.get('t')), 'action': d.get('action', '')}
            if d.get('cue'):
                item['cue'] = d['cue']
            out.append(item)
        else:
            out.append(d)
    return out


def fmt_heard_clips(clips, texts, now):
    """Stamp each transcribed 8 s audio clip with relative (-Ns) and clock (HH:MM:SS) time."""
    lines = []
    for c, txt in zip(clips, texts):
        if not txt:
            continue
        raw_t = c.get('t')
        if raw_t:
            ts = raw_t / 1000.0 if raw_t > 1e11 else float(raw_t)
        else:
            ts = now
        lines.append('[%s %s] %s' % (TL.fmt_age(now, ts), time.strftime('%H:%M:%S', time.localtime(ts)), txt))
    return '\n'.join(lines)


def one_line(text, n=220):
    t = re.sub(r'\s+', ' ', text or '').strip()
    return t if len(t) <= n else t[:n - 1].rstrip() + '…'


def why_line(heard, reason):
    """One-line explanation for student notifications: what the teacher just said + the decider's reason."""
    parts = []
    h = TL.short(heard, 140) if heard else ''
    r = one_line(reason, 200) if reason else ''
    if h:
        parts.append('teacher said "%s"' % h)
    if r:
        parts.append(r)
    return 'Why: ' + ' | '.join(parts) if parts else ''


class Agent:
    def __init__(self, cfg, session_id=None):
        self.cfg = cfg
        c = cfg['class']
        lg = cfg.get('log') or {}
        self.end = parse_until(c.get('until'))
        self.class_name = c.get('name') or ''
        self.ev = EventLog(lg.get('dir', 'logs'), self.class_name or default_class_name(c.get('url')) or c.get('platform') or 'class', session_id)
        self.log = lambda msg, quiet=False: self.ev.emit('note', msg, quiet=quiet, text=msg)
        idn = identity.names(cfg)
        self.names = idn['all']            # every name the student may be called by (listener, decider, name_hit)
        self.full_names = idn['full']      # full names: someone else shown like this is a namesake
        self.display = idn['display']      # the one name the agent types and the room should show
        self.me = self.display
        c['_join_name'] = self.me
        self.browser = None
        self.join_state = None; self.reached_room = False; self.ended_by = None
        self.llm = LLM(cfg['llm'], lambda m: self.ev.emit('error', 'ERROR ' + m, where='model', message=m),
                       note=lambda m: self.ev.emit('note', 'retry: ' + m, quiet=True, text='retry: ' + m))
        self.notify = Notifier(cfg.get('notify'), lambda m: None, lambda m: self.ev.emit('error', 'ERROR ' + m, where='notify', message=m))
        a = cfg.get('agent') or {}
        self.thr = a.get('threshold', 0.3); self.cool = self.cool_base = a.get('cooldown_s', 8); self.cool_max = a.get('max_cooldown_s', 60); self.min_level = a.get('min_audio_level', 0.002)
        self.calm_s = a.get('calm_s', 20)               # quiet this long (both scores under the threshold) = the moment passed
        self.repeat_s = a.get('repeat_window_s', 180)   # a cue that sounds like one already handled within this window...
        self.repeat_sim = a.get('repeat_similarity', 0.7)   # ...(share of what is heard now that was heard then) is not asked again
        self.perms = cfg.get('permissions') or {}
        self.lang = c.get('language', 'the class language')
        self.transcript_mode = lg.get('transcript', 'all')   # all | wakes | off
        self.snaps = collections.deque(); self.wins = collections.deque(maxlen=4)
        self.done, self.last, self.last_wake = [], {}, 0
        self.below_since = None
        self.handled = collections.deque(maxlen=12)   # past wakes: {t, grams, changes, asks, nothing, named}
        self.told = []                                # (time, on-screen text, message trigrams) of notify_student calls
        self.pool = cf.ThreadPoolExecutor(4); self.tpool = cf.ThreadPoolExecutor(2)
        self.heard = {}               # chunk start ms -> transcript (shared by the live transcript and wakes)
        self.n = collections.Counter()
        self.adapter_actions = []
        self.prev_chat, self.chat_seen, self.chat_baseline = [], [], True
        self.prev_status, self.prev_notes = {}, ''
        self.last_room = 0          # when the room check last ran
        self.me_seen = False
        self.marked = None          # the adapter marks my own row (self / me); None until the first state
        self.sent = {}              # chat texts the agent typed -> time (own messages when the room cannot say)
        self.name_bad_since = None; self.renames = 0; self.last_rename = 0; self.last_prompt = 0
        self.told_name = False; self.namesakes = {}
        self.dropped_since = None   # when the room last showed the student out of it (rejoin after a short wait)
        self.last_rejoin = 0

    def perm(self, name):
        return self.perms.get(name, self.perms.get('default', 'tell'))

    def tools(self):
        out = []
        for a in self.adapter_actions:
            p = self.perm(a['name'])
            if p == 'off':
                continue
            t = dict(a)
            if p != 'auto':
                t['description'] = a['description'] + ' [Only tells the student; it is not done.]'
            out.append(t)
        return out + BUILTIN

    # ---- join state (caa join / status read these) ----
    def set_state(self, state, **kw):
        if state == self.join_state and not kw:
            return
        self.join_state = state
        if state == 'in_room':
            self.reached_room = True
        plat = (self.browser.platform or {}).get('name') if self.browser else None
        self.ev.emit('join', 'JOIN %s%s' % (state, (' ' + kw['detail']) if kw.get('detail') else ''), state=state, platform=plat,
                     class_name=self.class_name or None, **kw)
        if state == 'needs_sign_in' and not self.n['told_sign_in']:
            self.n['told_sign_in'] += 1
            c = self.cfg['class']
            how = ('the agent\'s browser is headless, so: caa setup --headless false, join again and sign in once in the window '
                   '(or use your own browser: caa setup --browser attach)') if c.get('headless') and (c.get('browser') or 'launch') != 'attach' \
                else 'sign in once in the class tab the agent opened; it keeps waiting and enters after that'
            self.send('Class needs you', 'This class has no guest entry and asks for a sign-in: ' + how, 'you')

    def send(self, title, body, about):
        """Send a notification and log it as a `notify` event (only when a channel is set up, except notify_student)."""
        if not self.notify.ok and about != 'you':
            return False
        ok = self.notify.send(title, body)
        if ok:
            self.n['notified'] += 1
        self.ev.emit('notify', 'NOTIFY %s: %s' % (title, body[:160]), title=title, body=body, about=about, delivered=bool(ok),
                     summary=('told you: ' + body) if about == 'you' else '%s notification' % about)
        return ok

    # ---- transcripts ----
    def transcribe(self, chunk):
        k = chunk['t']
        if k not in self.heard:
            self.heard[k] = self.llm.transcribe(chunk['b64'], self.lang)
        return self.heard[k]

    def live_transcript(self, chunk):
        text = self.transcribe(chunk)
        if text:
            self.ev.emit('speech', 'HEARD ' + text[:160], quiet=True, text=text, start=round(chunk['t'] / 1000, 3), end=round(chunk['t'] / 1000 + 8, 3), level=chunk.get('level'))

    def run(self):
        c = self.cfg['class']
        self.ev.emit('session_start', 'START %s until %s' % (self.class_name or c.get('url') or c.get('platform', 'class'), time.strftime('%H:%M', time.localtime(self.end)) if self.end else 'the tab closes'),
                     class_={k: v for k, v in c.items() if k not in ('cdp_url', '_join_name')}, me=self.me, profile=masked_profile(self.cfg.get('profile')),
                     permissions=self.perms, models={k: (v if isinstance(v, str) else v.get('model')) for k, v in (self.cfg['llm'].get('models') or {}).items()},
                     threshold=self.thr, until=self.end, log_dir=self.ev.dir)
        try:
            self._run()
        except KeyboardInterrupt:
            self.ended_by = self.ended_by or 'user'
            self.ev.emit('note', 'stopped by the user', text='stopped by the user')
        except Exception as e:
            self.ended_by = 'error'
            first = str(e).strip().split('\n')[0][:300]
            self.ev.emit('error', 'ERROR %r' % e, where='run', message='%s: %s' % (type(e).__name__, first), trace=traceback.format_exc()[-1500:])
            self.set_state('error', error='%s: %s' % (type(e).__name__, first),
                           fix='check that the link opens in a browser on this machine (caa doctor --url <link>); details: caa events --kinds error'
                           if 'goto' in first or 'net::' in first else 'caa doctor shows the browser check' if 'browser' in first.lower()
                           else 'caa events --kinds error shows the traceback')
        try:
            self.finish()
        except BaseException as e:
            self.ev.emit('error', 'ERROR in finish %r' % e, where='finish', message=repr(e))

    def _run(self):
        c = self.cfg['class']
        self.set_state('opening')
        self.browser = Browser(c, lambda m: self.ev.emit('note', m, text=m), on_state=self.set_state)
        r = opened = self.browser.open()
        pname = (self.browser.platform or {}).get('name') or ''
        t = self.browser.title
        if not self.class_name and t and not (pname and t.strip().lower() == pname.lower()) and not t.startswith(('http://', 'https://')):
            self.class_name = t[:80]
        self.ev.emit('note', 'class tab: ' + r, text='class tab: ' + r, platform=(self.browser.platform or {}).get('name'), browser=self.browser.mode)
        if not self.browser.platform:
            self.ended_by = 'no_adapter'
            self.set_state('error', error=r, fix='caa adapter new <platform> (SETUP.md step 6), or join with --adapter <name or path>')
            return
        if r.endswith('timeout'):
            self.ended_by = 'join_timeout'
            mins = c.get('join_timeout_min', 30)
            self.set_state('error', error='gave up entering the room after %s min (the host did not open it or let guests in)' % mins,
                           fix='check the link and that the class has started, then join again (class.join_timeout_min sets the wait)')
            self.send('Class needs you', 'I could not get into the class in %s min: the host did not open the room or let me in. '
                      'Join yourself, or ask me to try again.' % mins, 'you')
            return
        res = r.split(', ', 1)[-1]
        if res.startswith('failed'):   # a join helper that knows it cannot get in (denied, removed, session over)
            self.ended_by = 'error'
            why = res[len('failed'):].lstrip(': ').strip() or 'the room refused entry'
            self.set_state('error', error='could not enter the room: ' + why,
                           fix='check the link and that the class is running, then join again (or join yourself)')
            self.send('Class needs you', 'I could not get into the class: %s. Join yourself, or ask me to try again.' % why, 'you')
            return
        if 'no audio' in res and not self.n['told_no_audio']:   # in the room, but the platform gave no audio to listen to
            self.n['told_no_audio'] += 1
            msg = 'no class audio: ' + res.split('no audio', 1)[1].strip(' :)')
            self.ev.emit('error', 'ERROR ' + msg, where='audio', message=msg)
            self.send('Class needs you', 'I am in the class but cannot hear it (%s). Until then I only follow the chat and the '
                      'participant list.' % msg.split(': ', 1)[-1], 'you')
        missing = 0
        while not self.end or time.time() < self.end:
            try:
                try:
                    d = self.browser.tick()
                except Exception as e:
                    if not self.reached_room:
                        raise
                    # the tab crashed or is between pages: a drop if it lasts (rejoin_when_due waits a moment first)
                    d = {'rec': True, 'adapter': True, 'state': {'dropped': 'the class tab does not answer (%s)' % str(e).split(chr(10))[0][:120]}}
                if d is None:
                    missing += 1
                    if self.browser.url and missing in (3, 15):
                        r = self.browser.open(); self.ev.emit('note', 'reopened class tab: ' + r, text='reopened class tab: ' + r)
                    if missing > 30:
                        self.ended_by = 'tab_closed'
                        self.ev.emit('note', 'class tab gone', text='class tab gone'); break
                    time.sleep(2); continue
                missing = 0
                if not d['rec'] or not d['adapter']:
                    r = self.browser.inject(); self.ev.emit('note', 'inject: ' + r, text='inject: ' + r)
                    if 'audio tap missing' in r and not self.n['told_no_audio']:
                        self.n['told_no_audio'] += 1
                        msg = 'no class audio: the class tab was open before the agent started and was not reloaded; reload it once'
                        self.ev.emit('error', 'ERROR ' + msg, where='audio', message=msg)
                        self.send('Class needs you', 'I cannot hear the class: reload the class tab once (it was open before I started). '
                                  'Until then I only follow the chat and the participant list.', 'you')
                    self.adapter_actions = self.browser.actions(); time.sleep(2); continue
                why = self.out_of_room(d)
                if why:
                    if not self.rejoin_when_due(why):
                        break
                    time.sleep(1); continue
                self.dropped_since = None
                if not self.adapter_actions:
                    self.adapter_actions = self.browser.actions()
                if self.join_state != 'in_room':
                    self.set_state('in_room', detail=opened)
                if self.chat_baseline:
                    self.capture_chat_baseline(d)
                new = d.get('c') or []
                if not new:
                    time.sleep(1); continue
                self.step(d, new)
            except KeyboardInterrupt:
                raise
            except Exception as e:
                self.ev.emit('error', 'ERROR %r' % e, where='loop', message=repr(e)); time.sleep(3)
        else:
            self.ended_by = 'until'

    def out_of_room(self, d):
        """Why the student is no longer in the room, or None: the adapter's state() says so (`dropped`), or the platform
        rejoins after a silence (@rejoin-after-silence) and the class tab has heard nothing from its server for that long.
        Only once it has been in the room."""
        if not self.reached_room:
            return None
        why = (d.get('state') or {}).get('dropped')
        limit = (self.browser.platform or {}).get('rejoin_silence') or 0
        if not why and limit and self.browser.silent_s() > limit:
            why = 'no word from the class server for %d s' % self.browser.silent_s()
        return why

    def rejoin_when_due(self, why):
        """Out of the room: wait a few seconds (it may come back by itself; longer right after a rejoin, so a page that
        keeps dropping is not reopened every few seconds), then rejoin. False = give up and end the session."""
        now = time.time()
        if not self.dropped_since:
            self.dropped_since = now
            self.ev.emit('note', 'out of the room: ' + why, text='out of the room: ' + why)
        if now - self.dropped_since < (5 if now - self.last_rejoin > 60 else 30):
            return True
        return self.rejoin(why)

    def rejoin(self, why):
        """Open the class again and re-enter, waiting up to class.join_timeout_min (never past the end time). With an
        end time it keeps trying until then; without one, a rejoin that times out ends the session."""
        self.n['rejoins'] += 1; self.last_rejoin = time.time(); self.dropped_since = None
        self.chat_baseline = True; self.snaps.clear()
        self.set_state('rejoining', detail=why)
        limit = float(self.cfg['class'].get('join_timeout_min', 30)) * 60
        if self.end:
            limit = min(limit, max(1, self.end - time.time()))
        r = self.browser.rejoin(limit)
        self.ev.emit('note', 'rejoin: ' + r, text='rejoin: ' + r)
        if r.endswith('timeout') and not self.end:
            self.ended_by = 'join_timeout'
            self.send('Class needs you', 'I dropped out of the class (%s) and could not get back in within %d min. Join '
                      'yourself, or ask me to try again.' % (why, limit // 60), 'you')
            return False
        return True

    def is_me(self, name, me):
        """Name match, only for adapters that do not mark the student's own row (built-in ones always do)."""
        n = bare(name).lower()
        return bool(n) and (n == bare(me).lower() or n in ('you', 'me', 'شما', 'من') or n in (bare(x).lower() for x in self.full_names))

    def resolve_me(self, st, ppl, marked):
        """The student's own participant. With an adapter that marks it (state `me`, or participants with `self`), only
        that marker counts, never a name: someone else may be shown under the same name. Adapters without markers fall
        back to the old name match (logged once). Returns the name the room shows for the student."""
        names = [p.get('name', '') for p in ppl]
        if marked:
            me = bare(st.get('me')) or next((bare(p.get('name')) for p in ppl if p.get('self')), None)
            how = 'the room marks my own participant'
        else:
            low = {bare(n).lower(): n for n in names}
            me = next((low[bare(x).lower()] for x in self.full_names if bare(x).lower() in low), None) or \
                next((n for n in names if YOU.search(n)), None)
            how = 'found by name: this adapter does not mark the student\'s own participant, so a namesake could be taken for me'
        if me and (not self.me_seen or me != self.me):
            first = not self.me_seen
            self.me_seen = True; self.me = me
            self.ev.emit('note', 'I am "%s" in this room (%s)' % (me, how), text=('identified the student as %s (%s)' if first else
                         'my name in the room is now %s (%s)') % (me, how), me=me, by='marker' if marked else 'name')
        elif not me and ppl and not self.n['me_warned'] and self.n['checks'] > 5:
            self.n['me_warned'] += 1
            self.ev.emit('error', 'ERROR could not find the student in the participant list', where='identity',
                         message=('the room marks no participant as mine yet (list: %s)' % names[:12]) if marked else
                         'none of %s is in the participant list %s; set profile.display_name exactly as shown' % (self.full_names, names[:12]))
        return me or self.me

    def chat_mine(self, m, me, ppl, marked):
        """Is this chat message the student's own? The platform's marker when it has one (Skyroom: my-chat-msg). Else,
        with an adapter that marks my row: my shown name and nobody else in the room has it; with a namesake present, only
        a text the agent itself typed in the last 15 min. Adapters without markers: by name."""
        v = m.get('mine')
        if v is True or v is False:
            return v
        f = m.get('from', '')
        if not marked:
            return self.is_me(f, me)
        if not (me and same_name(f, me)):
            return False
        namesake = any(not p.get('self') and same_name(p.get('name'), me) for p in ppl)
        t = (m.get('text') or '').strip()
        return (time.time() - self.sent.get(t, 0) < 900) if namesake else True

    def identity_check(self, st, ppl, me, marked):
        """After joining: fill a name prompt the room opens, make sure the room shows the chosen display name for my own
        participant (rename where the platform allows, else tell the student), and warn once per person when someone
        else is shown with the same or a similar name."""
        now = time.time()
        disp = self.display
        if st.get('name_prompt') and now - self.last_prompt > 5:
            self.last_prompt = now
            r = self.browser.fix_name(disp)
            self.ev.emit('identity', 'IDENTITY name prompt: %s' % r, change='name_prompt', wanted=disp, result=r)
        shown = me if (marked and self.me_seen) else None
        if shown and disp:
            if same_name(shown, disp):
                if self.name_bad_since:
                    self.ev.emit('identity', 'IDENTITY the room now shows me as "%s"' % shown, change='name_ok', shown=shown, wanted=disp)
                self.name_bad_since = None
            else:
                if not self.name_bad_since:
                    self.name_bad_since = now   # Skyroom shows "user-<id>" for a moment before its name prompt
                elif now - self.name_bad_since >= 8:
                    if not self.n['name_mismatch']:
                        self.n['name_mismatch'] += 1
                        self.ev.emit('identity', 'IDENTITY the room shows me as "%s", not "%s"' % (shown, disp), change='name_mismatch',
                                     shown=shown, wanted=disp)
                    if self.renames < 3 and now - self.last_rename >= 30 and not st.get('name_prompt'):
                        self.renames += 1; self.last_rename = now
                        r = self.browser.fix_name(disp, rename=True)
                        self.ev.emit('identity', 'IDENTITY rename: %s' % r, change='rename', shown=shown, wanted=disp, result=r)
                        if r.startswith('cannot'):
                            self.renames = 3
                    if self.renames >= 3 and not self.told_name:
                        self.told_name = True
                        self.send('Class needs you', 'I am in the class, but it shows me as "%s", not "%s", and I could not change it. '
                                  'Rename me in the class yourself if you can, or tell the teacher.' % (shown, disp), 'you')
        for p in ppl:
            if (p.get('self') if marked else self.is_me(p.get('name'), me)):
                continue
            n = bare(p.get('name'))
            hit = next((x for x in self.full_names + ([me] if me else []) if x and similar(n, x)), None)
            if not n or not hit or n in self.namesakes:
                continue
            self.namesakes[n] = now
            how = ('I tell us apart by the room\'s own marker for me, never by name' if marked else
                   'this platform does not mark me, so I find myself by name and may confuse us')
            self.ev.emit('identity', 'IDENTITY someone else is shown as "%s" (like "%s")' % (n, hit), change='same_name', name=n, like=hit, by='marker' if marked else 'name')
            self.send('Class: same name', 'Someone else in the class is shown as "%s", like your name "%s". %s; the teacher may still '
                      'mix you up.' % (n, hit, how), 'you')

    def capture_chat_baseline(self, d):
        """Snapshot chat already on screen the moment we enter (or re-enter) the room so pre-existing
        messages are marked as history immediately, before waiting ~8 s for the first audio chunk."""
        st = d.get('state') or {}
        ppl = st.get('participants') or []
        marked = st.get('me') is not None or any('self' in p for p in ppl)
        if self.marked is None or marked != self.marked:
            self.marked = marked
        me = self.resolve_me(st, ppl, marked)
        chat3 = [(m.get('from', ''), m.get('text', ''), self.chat_mine(m, me, ppl, marked)) for m in (st.get('chat') or [])][-15:]
        now = time.time()
        self.chat_seen, added = align_chat(self.prev_chat, self.chat_seen, chat3, now, is_baseline=True)
        self.chat_baseline = False
        self.prev_chat = chat3
        for e in added:
            self.ev.emit('chat', 'CHAT %s%s (history): %s' % (e['from'], ' (me)' if e['mine'] else '', e['text'][:120]),
                         quiet=True, **{'from': e['from'], 'text': e['text'], 'mine': e['mine'], 'history': True})

    def room_events(self, st, chat3, notes, mine_row, now=None):
        now = time.time() if now is None else now
        self.chat_seen, added = align_chat(self.prev_chat, self.chat_seen, chat3, now, is_baseline=self.chat_baseline)
        self.chat_baseline = False
        self.prev_chat = chat3
        for e in added:
            extra = {'history': True} if e['history'] else {}
            self.ev.emit('chat', 'CHAT %s%s%s: %s' % (e['from'], ' (me)' if e['mine'] else '', ' (history)' if e['history'] else '', e['text'][:120]),
                         quiet=True, **{'from': e['from'], 'text': e['text'], 'mine': e['mine'], **extra})
        cur = {}
        for p in st.get('participants') or []:   # keyed by (name, mine): a namesake is another person
            cur[(p.get('name', ''), bool(mine_row(p)))] = set(p.get('status') or [])
        for key in set(cur) | set(self.prev_status):
            name, mine = key
            if key not in self.prev_status and self.prev_status:
                self.ev.emit('presence', quiet=True, name=name, change='joined', mine=mine)
            elif key not in cur:
                self.ev.emit('presence', quiet=True, name=name, change='left', mine=mine)
            a, b = self.prev_status.get(key, set()), cur.get(key, set())
            for s in b - a:
                self.ev.emit('status', quiet=True, name=name, status=s, change='on', mine=mine)
            for s in a - b:
                self.ev.emit('status', quiet=True, name=name, status=s, change='off', mine=mine)
        self.prev_status = cur
        if notes != self.prev_notes:
            if notes:
                self.ev.emit('screen', 'SCREEN ' + notes[:160], quiet=True, text=notes)
            self.prev_notes = notes

    def step(self, d, new):
        if d.get('err'):
            self.ev.emit('error', where='adapter', message=d['err'][:300])
        st = d.get('state') or {}
        ppl = st.get('participants') or []
        marked = st.get('me') is not None or any('self' in p for p in ppl)
        if self.marked is None or marked != self.marked:
            self.marked = marked
        me = self.resolve_me(st, ppl, marked)
        mine_row = (lambda p: bool(p.get('self'))) if marked else (lambda p: self.is_me(p.get('name'), me))
        chat3 = [(m.get('from', ''), m.get('text', ''), self.chat_mine(m, me, ppl, marked)) for m in (st.get('chat') or [])][-15:]
        chat = [(a, b) for a, b, _ in chat3]
        notes = st.get('notes') or ''
        try:
            self.identity_check(st, ppl, me, marked)
        except Exception as e:
            self.ev.emit('error', 'ERROR identity check %r' % e, where='identity', message=repr(e))
        now = time.time()
        self.room_events(st, chat3, notes, mine_row, now)
        tags = collections.defaultdict(set)
        for p in ppl:
            if not mine_row(p):
                for s in p.get('status') or []:
                    tags[s].add(p.get('name', ''))
        mine = [s for p in ppl if mine_row(p) for s in (p.get('status') or [])]
        self.snaps.append((now, dict(tags), chat, notes))
        while self.snaps and now - self.snaps[0][0] > 32:
            self.snaps.popleft()
        tl = TL.render(list(self.snaps), now, len(ppl), mine, self.done)
        for c in new:
            self.wins.append(c)
            self.n['chunks'] += 1
            loud_c = c.get('level', 1) >= self.min_level
            if loud_c and self.transcript_mode == 'all' and self.n['chunks'] % 2 == 0:
                self.tpool.submit(self.live_transcript, c)
        loud = [c for c in new if c.get('level', 1) >= self.min_level]
        S = {'participants': len(ppl), 'others_by_status': {k: sorted(v)[:8] for k, v in tags.items() if v}, 'my_status': mine,
             'chat_last': [fmt_chat_item(e, now) for e in self.chat_seen[-8:]],
             'on_screen': notes, 'already_done_by_me': fmt_done_list(self.done, now, limit=6)}
        if self.namesakes:
            S['namesakes_in_room'] = sorted(self.namesakes)[:6]
        fa = self.pool.submit(self.llm.listen, prompts.listener(self.cfg, S), loud[-1]['b64']) if loud else None
        # both cheap models run on every tick, in parallel: MiMo on the newest audio window, Qwen on the room timeline
        # (chat, hands, reactions and other participant statuses over the last ~30 s, plus anything on screen)
        self.last_room = now
        fr = self.pool.submit(self.llm.room, prompts.room(self.cfg, TL.for_room(tl)))
        pa = fa.result() if fa else 0.0
        pr = fr.result() if fr else 0.0
        self.n['checks'] += 1
        self.ev.emit('check', 'check audio %.2f room %.2f%s' % (pa, pr, '' if loud else ' (silent)'), quiet=True,
                     audio=round(pa, 3), room=round(pr, 3), silent=not loud, level=max([c.get('level', 0) for c in new] or [0]),
                     cost_usd=round(self.llm.cost, 5), participants=len(ppl))
        score, by = max(pa, pr), ('audio' if pa >= pr else 'room')
        if score < self.thr:
            self.below_since = self.below_since or now
            if now - self.below_since >= self.calm_s:
                self.cool = self.cool_base      # quiet for a while: the moment passed, back to normal sensitivity
        elif now - self.last_wake >= self.cool:
            self.below_since = None
            self.last_wake = now
            acted = self.wake(S, tl, me, chat3, score, by)
            # acted: the same moment usually goes on (teacher repeating the name), wait longer before asking again.
            # nothing to do: stay at the normal cooldown, so a call that comes right after (the student's own name) is not
            # missed; a cue that only repeats is skipped as already handled (no decider call).
            self.cool = min(self.cool_max, max(self.cool * 2, 30)) if acted is True else self.cool_base
        else:
            self.below_since = None
            self.skip('cooldown', score, by, wait_s=round(self.cool - (now - self.last_wake), 1))

    def skip(self, reason, score, by, **kw):
        """A check reached the threshold but the decider was not asked: logged, so 'handled' and 'missed' differ."""
        self.n['skips'] += 1; self.n['skip_' + reason] += 1
        self.ev.emit('skip', 'SKIP %s %.2f (%s)%s' % (reason, score, by, (' same as ' + kw['same_as']) if kw.get('same_as') else ''),
                     quiet=True, reason=reason, score=round(score, 2), by=by, **kw)

    def name_hit(self, text):
        """True when one of the student's names is (nearly) in the text, robust to transcription spelling."""
        g = grams(text)
        return any(len(n) >= 3 and contained(grams(n), g) >= 0.55 for n in self.names)

    def repeat_of(self, heard, changes, now):
        """The past wake this one repeats (within repeat_window_s): what was heard now was (mostly) already heard then, and
        no new chat or status lines. Hearing the student's name when that cue did not have it is never a repeat. The
        decider is not asked again when it said no_action for that cue, or was asked twice already. Returns (cue, skip)."""
        g = grams(heard)
        named = self.name_hit(heard)
        for cue in reversed(self.handled):
            if now - cue['t'] > self.repeat_s:
                continue
            if named and not cue['named']:
                continue
            if contained(g, cue['grams']) >= self.repeat_sim and set(changes) <= cue['changes']:
                return cue, cue['nothing'] or cue['asks'] >= 2
        return None, False

    def wake(self, S, tl, me, chat, p, by):
        w = list(self.wins)   # windows start every ~4 s and last 8 s: take the newest and the one 8 s before it (no overlap)
        clips = [x for x in ([w[-3]] if len(w) >= 3 else []) + w[-1:] if x.get('level', 1) >= self.min_level]
        texts = list(self.pool.map(self.transcribe, clips))
        heard = ' '.join(x for x in texts if x)
        now = time.time()
        heard_timed = fmt_heard_clips(clips, texts, now)
        changes = [re.sub(r'^-\d+s:', '', l) for l in tl.split('\n') if re.match(r'^-\d+s:', l)]
        cue, skip = self.repeat_of(heard, changes, now)
        if skip:
            self.skip('already_handled', p, by, heard=heard, same_as=time.strftime('%H:%M:%S', time.localtime(cue['t'])))
            return None
        if cue:
            cue['asks'] += 1; cue['grams'] |= grams(heard); cue['changes'] |= set(changes); cue['named'] = cue['named'] or self.name_hit(heard)
        else:
            cue = {'t': now, 'grams': grams(heard), 'changes': set(changes), 'asks': 1, 'nothing': False, 'named': self.name_hit(heard)}
            self.handled.append(cue)
        self.n['wakes'] += 1
        ctx = dict(S)
        ctx['chat_last'] = [fmt_chat_item(e, now) for e in self.chat_seen[-8:]]
        ctx['already_done_by_me'] = fmt_done_list(self.done, now, limit=6)
        ctx.update(student_profile=self.cfg.get('profile'), my_name_in_room=me, names_i_may_be_called=self.names,
                   heard_last_seconds=heard_timed,
                   my_name_heard=cue['named'] and self.name_hit(heard), listener_score=round(p, 2),
                   room_timeline=tl, time=time.strftime('%H:%M:%S', time.localtime(now)))
        self.ev.emit('wake', 'WAKE %.2f (%s) | heard: %s' % (p, by, heard[-200:]), score=round(p, 2), by=by, heard=heard,
                     name_heard=bool(ctx['my_name_heard']), timeline=tl)
        calls = self.llm.decide(prompts.decider(self.cfg), ctx, self.tools())
        meta = getattr(self.llm, 'last_decision', None) or {}
        reasoning = (meta.get('reasoning') or '').strip()
        content = (meta.get('content') or '').strip()
        no_act_reason = next((a.get('reason') for n, a in calls if n == 'no_action' and isinstance(a, dict)), None)
        why_reason = one_line(reasoning or content or no_act_reason or '', 220)
        ctx_summary = {
            'time': ctx.get('time'),
            'score': ctx.get('listener_score'),
            'by': by,
            'name_heard': bool(ctx.get('my_name_heard')),
            'heard': heard[-300:],
            'chat_last': ctx.get('chat_last', [])[-5:],
            'on_screen': (ctx.get('on_screen') or '')[:160],
            'already_done': ctx.get('already_done_by_me', [])[-4:],
        }
        self.ev.emit('decision', 'DECIDED %s%s' % (calls, (' | ' + why_reason[:120]) if why_reason else ''),
                     calls=[{'tool': n, 'args': a} for n, a in calls],
                     reason=no_act_reason,
                     reasoning=reasoning[:2000] if reasoning else None,
                     model=meta.get('model'),
                     role=meta.get('role'),
                     ctx=ctx_summary)
        cue['nothing'] = all(n == 'no_action' for n, _ in calls)
        cue_parts = []
        if heard:
            cue_parts.append('heard: "%s"' % TL.short(heard, 100))
        if changes:
            cue_parts.append('room: %s' % TL.short('; '.join(c.strip() for c in changes[-2:]), 100))
        cue_summary = '; '.join(cue_parts)
        acted = False
        for name, args in calls:
            acted = self.execute(name, args if isinstance(args, dict) else {}, me, chat, heard, S.get('on_screen') or '',
                                 cue=cue_summary, why=why_reason) or acted
        return acted

    @staticmethod
    def outcome(r):
        """An adapter result -> ('done' | 'noop' | 'failed', text). Adapters return a short string, {keyboard: ...}
        (typed by the runner: 'typed'), {noop: '...'} or {ok: false, error: '...'} (adapters/INTERFACE.md)."""
        if isinstance(r, dict):
            if r.get('ok') is False or r.get('error'):
                return 'failed', str(r.get('error') or r.get('result') or 'failed')
            if r.get('noop'):
                return 'noop', str(r['noop'])
            return 'done', json.dumps(r, ensure_ascii=False)[:200]
        t = '' if r is None else str(r)
        low = t.strip().lower()
        if low.startswith(('already', 'no status to clear', 'nothing to')):
            return 'noop', t
        if not low or re.search(r'not found|no such|unknown|no open|is closed|paused|several|cannot|can\'t|failed|error|invalid|missing|empty', low):
            return 'failed', t or 'no result'
        return 'done', t

    def execute(self, name, args, me, chat, heard, on_screen='', cue='', why=''):
        wl = why_line(heard, why)
        now = time.time()
        hms = time.strftime('%H:%M:%S', time.localtime(now))
        def record_done(action_text):
            self.done.append({'t': now, 'time': hms, 'action': action_text, 'cue': cue or (TL.short(heard, 100) if heard else '')})
        if name == 'no_action':
            return False
        if name == 'notify_student':
            body = (args.get('message') or '').strip()[:400]
            if not body:
                self.ev.emit('error', where='decider', message='notify_student without a message'); return False
            # one notification per thing on screen (an open poll): the same poll still open a minute later is not news
            g = grams(body)
            for t0, scr, g0 in self.told:
                if on_screen and scr == on_screen and contained(g, g0) >= 0.5:
                    self.ev.emit('note', 'skipped notify (already told about this, still on screen)', quiet=True,
                                 text='skipped notify: already told the student at %s about what is still on screen' % time.strftime('%H:%M:%S', time.localtime(t0)))
                    return True
            self.told.append((time.time(), on_screen, g))
            full_body = body + ('\n' + wl if wl else '')
            self.send('Class needs you', full_body, 'you'); record_done('told the student: ' + body[:70]); return True
        spec = next((a for a in self.adapter_actions if a['name'] == name), None)
        if not spec:
            self.ev.emit('error', where='decider', message='unknown action ' + name); return False
        missing = [k for k in spec.get('required') or [] if args.get(k) is None or (isinstance(args.get(k), str) and not args[k].strip())]
        txt = (args.get('text') or '').strip() if isinstance(args.get('text'), str) else ''
        desc = name + (' "%s"' % txt if txt else (' ' + json.dumps(args, ensure_ascii=False) if args else ''))
        if missing:
            self.ev.emit('action', 'ACT %s -> failed: missing %s' % (desc, ', '.join(missing)), action=name, args=args, outcome='failed',
                         result='missing or empty: ' + ', '.join(missing), summary='failed: ' + desc, heard=heard)
            self.n['actions_failed'] += 1
            return False
        # Tiny anti-double-post guard only (two wakes racing on the exact same action within 15 s).
        # Repeat handling across separate teacher requests belongs to the decider (using timestamps), not code.
        key = name + json.dumps(args, sort_keys=True, ensure_ascii=False)
        if now - self.last.get(key, 0) < 15:
            self.ev.emit('note', quiet=True, text='skipped double-post within 15s: ' + key); return True
        self.last[key] = now
        p = self.perm(name)
        if p == 'off':
            return False
        if p != 'auto':
            body = ('I would %s.' % desc) + ('\n' + wl if wl else '')
            record_done('suggested ' + desc)
            self.ev.emit('suggestion', 'SUGGEST ' + desc, action=name, args=args, summary='suggested ' + desc, heard=heard,
                         **({'why': wl} if wl else {}))
            self.send('Class: you may want to act', body, 'suggestion'); return True
        try:
            r = self.browser.act(name, args, {'me': me})
        except Exception as e:
            r = {'ok': False, 'error': '%s: %s' % (type(e).__name__, str(e).split(chr(10))[0][:200])}
        oc, text = self.outcome(r)
        if oc == 'done':
            if name == 'send_chat' and txt:
                self.sent[txt] = time.time()
            self.n['actions'] += 1; record_done('did ' + desc); summary = 'did ' + desc
        elif oc == 'noop':
            self.n['actions_noop'] += 1; record_done('%s: %s' % (name, text)); summary = 'no-op: %s (%s)' % (desc, text)
        else:
            self.n['actions_failed'] += 1; record_done('tried %s, failed: %s' % (desc, text)); summary = 'failed: %s (%s)' % (desc, text)
        self.ev.emit('action', 'ACT %s -> %s (%s)' % (desc, text, oc), action=name, args=args, result=r, outcome=oc, summary=summary, heard=heard,
                     **({'why': wl} if wl else {}))
        if oc == 'done':
            self.send('Class agent', ('I did: %s.' % desc) + ('\n' + wl if wl else ''), 'action')
        elif oc == 'failed':
            self.send('Class agent', ('I tried to %s but it failed: %s.' % (desc, text)) + ('\n' + wl if wl else ''), 'action')
        return oc != 'failed'

    def finish(self):
        ended_at = time.time()
        self.tpool.shutdown(wait=True)
        if self.browser:
            try:
                self.browser.stop()   # launch: closes the browser it started; attach: closes only the tab it opened
            except Exception as e:
                self.ev.emit('error', 'ERROR closing the browser %r' % e, where='browser', message=repr(e))
        rep = report.build(self.ev, self.llm, self.cfg, self.lang, self.me, class_name=self.class_name or default_class_name(self.cfg['class'].get('url')) or None,
                           joined=self.reached_room, ended_by=self.ended_by or 'user', ended_at=ended_at)
        # the report goes to the phone only for a class that really ran (it was in the room and listened)
        if (self.cfg.get('notify') or {}).get('report', True) and self.reached_room and rep['checks'] > 0:
            self.send('Class report', (rep.get('summary') or 'No summary.')[:900] + '\nCost $%.4f' % rep['cost_usd'], 'report')
        ended_by = self.ended_by or 'user'
        self.ev.emit('session_end', 'END (%s) %d checks, %d wakes, %d actions, cost $%.4f. Report: %s/report.md' % (ended_by, rep['checks'], rep['wakes'], rep['actions'], rep['cost_usd'], self.ev.dir),
                     ended_by=ended_by, joined=self.reached_room, ended=rep['ended'], notifications=self.n['notified'],
                     **{k: rep[k] for k in ('minutes', 'checks', 'wakes', 'skips', 'actions', 'actions_noop', 'actions_failed', 'suggestions', 'cost_usd', 'cost_by_role_usd', 'model_calls')})
