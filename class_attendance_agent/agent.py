"""Main loop. Everything that happens in the room goes into one class log: what is said (speech-to-text, once), the chat,
hands, statuses, what is on screen and what the agent did. A cheap model reads the log after new speech and says whether
the moment needs a look; chat, hand and screen changes need none. Then the deciding model hears the last seconds of sound,
reads the whole log and picks actions, which run through the adapter within the student's permissions. Model calls run in
the background, so a slow one never stops the agent from looking at the room. Everything goes to the event log."""
import re, time, json, datetime, traceback, urllib.parse, collections, concurrent.futures as cf
from . import prompts, timeline as TL, report, identity
from .chattime import sent_times, DIGITS
from .platforms import same_name
from .browser import Browser
from .llm import LLM
from .hearing import Hearing
from .classlog import ClassLog, clock
from .notify import Notifier
from .events import EventLog

# statuses that are a role or a connection state, not something a participant does
ROLE_STATUSES = {'host', 'moderator', 'presenter', 'guest', 'disconnected'}
MERGE_S = {'chat': 0.45, 'status': 0.45, 'screen': 0.45}     # a burst of these is looked at once
WHY_CALLED = {'chat': 'new chat lines', 'status': 'a hand or status changed', 'screen': 'what is on screen changed',
              'speech': 'the latest speech may need a response', 'name': "the student's name may have been said",
              'joined': 'you just joined', 'continue': 'the request was cut off last time',
              'recheck': 'a late answer is being checked again', 'retry': 'the last attempt failed',
              'degraded': 'speech-to-text is not working: rely on the sound'}
SENTENCE_END = ('.', '؟', '?', '!', '。')
GATE_WAIT_S = 4.5   # an unfinished sentence waits at most this long for its next piece
MAX_POST = 200      # characters; a longer "answer" is a model gone wrong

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
    """'40112345' -> '******45': facts stay out of the logs (they are still given to the deciding model)."""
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
    not already seen live in this session is marked history=True (t=None). A tuple is (from, text, mine)
    plus, when the platform shows it, the send time (Unix seconds), kept as `sent`; alignment ignores it."""
    old, cur = [x[:3] for x in old_tuples], [x[:3] for x in cur_tuples]

    def entry(i, history, t):
        f, tx, m, *rest = cur_tuples[i]
        e = {'from': f, 'text': tx, 'mine': bool(m), 't': t, 'history': history}
        if rest and rest[0] is not None:
            e['sent'] = rest[0]
        return e

    overlap = 0
    for k in range(min(len(old), len(cur)), 0, -1):
        if old[-k:] == cur[:k]:
            overlap = k
            break
    meta = list(old_meta[-overlap:]) if overlap else []
    added = []
    kept = {} if overlap else TL.realign(old, cur)
    if kept:   # a line was edited or deleted: the others keep what is known about them, and only later lines are new
        gone = [i for i in range(len(old)) if i not in set(kept.values())]
        last = max(kept)
        for i in range(len(cur)):
            if i in kept:
                meta.append(old_meta[kept[i]])
                continue
            o = next((o for o in gone if old[o][0] == cur[i][0] and _same_send(old_tuples[o], cur_tuples[i], i < last)), None)
            if o is not None:   # the same person's line with other words: an edit, as old as it was
                gone.remove(o)
                e = dict(old_meta[o], text=cur[i][1], mine=bool(cur[i][2]))
                added.append(dict(e, edited=True))
            else:   # after the last kept line it is new; before it, an older line scrolled back into view
                e = entry(i, True, None) if i < last or is_baseline else entry(i, False, now)
                added.append(e)
            meta.append(e)
        return meta, added
    for i in range(overlap, len(cur)):
        e = entry(i, bool(is_baseline), None if is_baseline else now)
        if not overlap and not is_baseline:
            e['unanchored'] = True   # nothing says when it arrived: it may be old, so its send time counts
        meta.append(e)
        added.append(e)
    return meta, added


def _same_send(old_line, cur_line, in_the_middle):
    """Could these two lines of one sender be one message, edited? By the send time where the platform shows it, else
    only when lines after it stayed (at the end it may as well be a deletion and a new message)."""
    if len(old_line) > 3 and len(cur_line) > 3 and old_line[3] is not None and cur_line[3] is not None:
        return abs(old_line[3] - cur_line[3]) <= 5
    return in_the_middle


def fmt_chat_item(e, now, recent_s=0):
    """One tracked chat entry for the class log with clock + relative time (or history marker).
    The platform's send time (to the minute) is used for history, and for a line that appeared with no earlier line to
    place it by and was sent long ago; history sent within recent_s is flagged `recent`. A line seen arriving keeps the
    second it was seen, so a browser clock that is wrong does not age it."""
    d = {'from': e['from'], 'text': e['text']}
    if e.get('mine'):
        d['mine'] = True
    sent, t = e.get('sent'), e.get('t')
    if e.get('history'):
        d['history'] = True
        if sent is not None and recent_s and now - sent <= recent_s:
            d['recent'] = True
    if sent is not None and (e.get('history') or t is None or (e.get('unanchored') and t - sent > 150)):
        d['time'] = time.strftime('%H:%M', time.localtime(sent))
        d['age'] = TL.fmt_age_minutes(now, sent)
    elif e.get('history'):
        d['time'] = 'before join'
    elif t is not None:
        d['time'] = time.strftime('%H:%M:%S', time.localtime(t))
        d['age'] = TL.fmt_age(now, t)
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


def one_line(text, n=220):
    t = re.sub(r'\s+', ' ', text or '').strip()
    return t if len(t) <= n else t[:n - 1].rstrip() + '…'


def why_line(heard, reason):
    """One-line explanation for student notifications: what the teacher just said + the deciding model's reason."""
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
        self.names = idn['all']            # every name the student may be called by (the deciding model, name_hit)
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
        self.min_level = a.get('min_audio_level', 0.002)
        self.recent_s = a.get('join_recent_s', 180)     # chat sent this shortly before a (re)join still counts as going on
        self.stale_s = a.get('stale_s', 6)              # an answer older than this is checked again before it is posted
        self.audio_s = a.get('decide_audio_s', 0)      # how much sound the deciding model hears
        self.gate_on = a.get('gate', False)              # false: the deciding model reads every sentence itself
        self.perms = cfg.get('permissions') or {}
        self.lang = c.get('language', 'the class language')
        self.transcript_mode = lg.get('transcript', 'all')   # all | wakes | off
        self.done, self.last = [], {}
        self.told = []                                # (time, on-screen text, message trigrams) of notify_student calls
        self.hearing = Hearing(self.min_level, on_error=lambda m: self.ev.emit('error', 'ERROR ' + m, where='audio', message=m))
        self.clog = ClassLog()
        self.asr_pool = cf.ThreadPoolExecutor(3); self.gate_pool = cf.ThreadPoolExecutor(1); self.act_pool = cf.ThreadPoolExecutor(1)
        self.asr_jobs = {}            # future -> the piece of sound being written down
        self.gate_job = None; self.ungated = []; self.ungated_at = 0
        self.act_job = None           # the decision being made
        self.pending = {}             # why the deciding model should be asked -> when
        self.waiting_since = None     # it said the request was cut off
        self.recheck = None           # what a late answer wanted to do
        self.epoch = 0                # goes up on every rejoin: answers from before it are asked again
        self.act_seen = 0             # the class log up to here has been read by the deciding model
        self.prev_check = None
        self.heard = collections.deque(maxlen=8)     # (end, text)
        self.said = collections.deque(maxlen=600)    # classmates' chat: (when sent or seen, who, text, history)
        self.deaf = set()             # jobs that are failing now: asr, actor, audio
        self.fails = collections.Counter(); self.last_fallback = 0; self.outage = None
        self.last_audio = None; self.last_sound = None
        self.status_now = {'participants': 0, 'mine': [], 'screen': ''}
        self.n = collections.Counter()
        self.adapter_actions = []
        self.prev_chat, self.chat_seen, self.chat_baseline = [], [], True
        self.my_chat = []           # my own messages the platform shows with a time: (text, sent)
        self.joined_at = None       # when the chat was last snapshotted on entering the room
        self.prev_status, self.prev_notes = {}, ''
        self.had_status = False      # the first participant list is not news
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

    def run(self):
        c = self.cfg['class']
        self.ev.emit('session_start', 'START %s until %s' % (self.class_name or c.get('url') or c.get('platform', 'class'), time.strftime('%H:%M', time.localtime(self.end)) if self.end else 'the tab closes'),
                     class_={k: v for k, v in c.items() if k not in ('cdp_url', '_join_name')}, me=self.me, profile=masked_profile(self.cfg.get('profile')),
                     permissions=self.perms, models={k: self.llm.spec(k).get('model') for k in ('asr', 'asr_fallback', 'gate', 'gate_fallback', 'actor', 'actor_fallback')},
                     until=self.end, log_dir=self.ev.dir)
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
                self.step(d, d.get('c') or [])
                self.idle(0.5)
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
        self.chat_baseline = True
        self.epoch += 1; self.pending.clear(); self.waiting_since = None
        self.clog.add('me', 'ME dropped out of the class (%s) and is joining again' % why)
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

    def chat_rows(self, st, me, ppl, marked, now):
        """The visible chat as (from, text, mine, sent) tuples, newest last; also notes my own timed messages
        (the adapter's `my_chat` reaches further back than the visible slice)."""
        msgs = (st.get('chat') or [])[-15:]
        sent = sent_times([m.get('time') for m in msgs], st.get('clock'), now)
        rows = [(m.get('from', ''), m.get('text', ''), self.chat_mine(m, me, ppl, marked), s) for m, s in zip(msgs, sent)]
        older = st.get('my_chat') or []
        mine = [(m.get('text', ''), s) for m, s in zip(older, sent_times([m.get('time') for m in older], st.get('clock'), now)) if s is not None]
        self.my_chat = (mine or [(tx, s) for _, tx, m, s in rows if m and s is not None])[-3:]
        return rows

    def emit_chat(self, e):
        extra = {'history': True} if e['history'] else {}
        tag = ['history'] if e['history'] else []
        if e.get('edited'):
            extra['edited'] = True
            tag.append('edited')
        if e.get('sent') is not None:
            extra['sent'] = round(e['sent'], 3)
            if e['history']:
                tag.append('sent ' + time.strftime('%H:%M', time.localtime(e['sent'])))
        self.ev.emit('chat', 'CHAT %s%s%s: %s' % (e['from'], ' (me)' if e['mine'] else '', ' (%s)' % ', '.join(tag) if tag else '', e['text'][:120]),
                     quiet=True, **{'from': e['from'], 'text': e['text'], 'mine': e['mine'], **extra})
        self.log_chat(e)

    def log_chat(self, e):
        """One chat line into the class log, and a reason to look when a classmate just wrote it."""
        now = time.time()
        # "just before I joined" is measured from the join, so a line cannot stop being recent while it is being logged
        d = fmt_chat_item(e, now, self.recent_s and self.recent_s + max(0, now - (self.joined_at or now)))
        who = '[me]' if e['mine'] else '[%s]' % e['from']
        mark = ''
        if e['history']:
            mark = ' (just before I joined)' if d.get('recent') else ' (before I joined)'
        if e.get('edited'):
            mark += ' (edited)'
        stamp = d.get('time') if d.get('time') and d['time'] != 'before join' else None
        self.clog.add('history' if e['history'] else 'me' if e['mine'] else 'chat', 'chat %s%s: %s' % (who, mark, e['text'][:300]),
                      t=now, stamp=stamp)
        if not e['mine']:
            when = e.get('sent') if e['history'] else e.get('t')
            self.said.append((when, e['from'], e['text'], bool(e['history'])))
            if not e['history'] and not e.get('edited'):
                self.trigger('chat')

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
        now = time.time()
        chat3 = self.chat_rows(st, me, ppl, marked, now)
        self.chat_seen, added = align_chat(self.prev_chat, self.chat_seen, chat3, now, is_baseline=True)
        self.chat_baseline = False
        self.joined_at = now
        self.prev_chat = chat3
        self.clog.add('me', 'ME joined the class')
        for e in added:
            self.emit_chat(e)
        # walked in on something? look once the first sound is there (or after 9 s without any)
        if st.get('notes') or (self.recent_s and any(e['history'] and not e['mine'] and e.get('sent') is not None
                                                     and now - e['sent'] <= self.recent_s for e in added)):
            self.trigger('joined', 9)

    def room_events(self, st, chat3, notes, mine_row, now=None):
        now = time.time() if now is None else now
        self.chat_seen, added = align_chat(self.prev_chat, self.chat_seen, chat3, now, is_baseline=self.chat_baseline)
        self.chat_baseline = False
        self.prev_chat = chat3
        for e in added:
            self.emit_chat(e)
        cur = {}
        for p in st.get('participants') or []:   # keyed by (name, mine): a namesake is another person
            cur[(p.get('name', ''), bool(mine_row(p)))] = set(p.get('status') or [])
        moved = {'joined': [], 'left': []}
        for key in sorted(set(cur) | set(self.prev_status)):
            name, mine = key
            who = '[me]' if mine else '[%s]' % name
            if key not in self.prev_status and self.prev_status:
                self.ev.emit('presence', quiet=True, name=name, change='joined', mine=mine)
                moved['joined'].append(name)
            elif key not in cur:
                self.ev.emit('presence', quiet=True, name=name, change='left', mine=mine)
                moved['left'].append(name)
            a, b = self.prev_status.get(key, set()), cur.get(key, set())
            for change, statuses in (('on', b - a), ('off', a - b)):
                for s in sorted(statuses):
                    self.ev.emit('status', quiet=True, name=name, status=s, change=change, mine=mine)
                    if s in ROLE_STATUSES:
                        continue
                    self.clog.add('me' if mine else 'status', '%s %s %s' % (who, s, change))
                    if change == 'on' and not mine and self.had_status:
                        self.trigger('status')
        self.had_status = True
        for change, names in moved.items():
            if names:
                self.clog.add('presence', '%s: %s%s' % (change, ', '.join(names[:8]), ' and %d more' % (len(names) - 8) if len(names) > 8 else ''))
        self.prev_status = cur
        if notes != self.prev_notes:
            if notes:
                self.ev.emit('screen', 'SCREEN ' + notes[:160], quiet=True, text=notes)
            self.clog.add('screen', 'screen: ' + (notes[:600] or '(cleared)'))
            if notes:
                self.trigger('screen')
            self.prev_notes = notes

    def step(self, d, new):
        """One look at the room: `d` is the adapter's tick, `new` the recorder windows since the last one (often none)."""
        if d.get('err'):
            self.ev.emit('error', where='adapter', message=d['err'][:300])
        st = d.get('state') or {}
        ppl = st.get('participants') or []
        marked = st.get('me') is not None or any('self' in p for p in ppl)
        if self.marked is None or marked != self.marked:
            self.marked = marked
        me = self.resolve_me(st, ppl, marked)
        mine_row = (lambda p: bool(p.get('self'))) if marked else (lambda p: self.is_me(p.get('name'), me))
        chat3 = self.chat_rows(st, me, ppl, marked, time.time())
        notes = st.get('notes') or ''
        try:
            self.identity_check(st, ppl, me, marked)
        except Exception as e:
            self.ev.emit('error', 'ERROR identity check %r' % e, where='identity', message=repr(e))
        now = time.time()
        self.status_now = {'participants': len(ppl), 'mine': [s for p in ppl if mine_row(p) for s in (p.get('status') or [])],
                           'screen': notes, 'me': me, 'chat': [(a, b) for a, b, *_ in chat3]}
        self.room_events(st, chat3, notes, mine_row, now)
        if new:
            self.listen(new)
        self.pump()

    # ---- hearing ----
    def listen(self, new):
        now = time.time()
        self.last_audio = now
        self.deaf.discard('audio')
        if any(w.get('level', 1) >= self.min_level for w in new):
            self.last_sound = now
        pieces = []
        for w in new:
            self.n['chunks'] += 1
            pieces += self.hearing.add(w)
        hint = self.names[0] if self.names else ''
        for piece in pieces:
            self.asr_jobs[self.asr_pool.submit(self.llm.transcribe, piece['b64'], piece['format'], self.lang, hint,
                                                piece.get('pcm'), piece.get('lead', 0.0))] = piece
            if 'asr' in self.deaf:
                self.fallback_look('degraded', now)
        level = max([w.get('level', 0) for w in new] or [0])
        self.n['checks'] += 1
        self.ev.emit('check', 'check level %.3f' % level, quiet=True, silent=level < self.min_level, level=level,
                     cost_usd=round(self.llm.cost, 5), participants=self.status_now['participants'])
        if 'joined' in self.pending:
            self.pending['joined'] = now

    def collect_speech(self):
        for fut in [f for f in self.asr_jobs if f.done()]:
            piece = self.asr_jobs.pop(fut)
            try:
                text = fut.result()
            except Exception as e:
                self.failing('asr', e, 'I cannot write down what is said (speech-to-text keeps failing). I still listen '
                             'with the deciding model every few seconds, but check the class yourself.', after=2)
                continue
            self.recovered('asr')
            if not text:
                continue
            self.heard.append((piece['end'], text))
            self.clog.add('speech', 'heard: ' + text, t=piece['end'])
            if self.transcript_mode == 'all':
                self.ev.emit('speech', 'HEARD ' + text[:160], quiet=True, text=text, start=round(piece['start'], 3),
                             end=round(piece['end'], 3), level=piece.get('level'))
            if not self.ungated:
                self.ungated_at = time.time()
            self.ungated.append(text)
            if self.name_hit(text):
                self.trigger('name')
            if self.waiting_since:
                self.waiting_since = None
                self.trigger('continue')

    def gate(self):
        if self.gate_job and self.gate_job[0].done():
            fut, seq, text = self.gate_job
            self.gate_job = None
            try:
                yes = fut.result()
            except Exception as e:   # no gate: let the deciding model look, but not after every few words
                self.ev.emit('note', 'gate failed, asking the deciding model directly', quiet=True, text='gate failed: %s' % str(e)[:200])
                if getattr(e, 'account', False):
                    self.account_problem(e)
                else:
                    self.fallback_look('speech', time.time())
            else:
                self.n['gates'] += 1
                self.ev.emit('gate', 'gate %s' % ('yes' if yes else 'no'), quiet=True, check=yes,
                             text=text[-200:] if self.transcript_mode == 'all' else '')
                if yes and seq > self.act_seen:     # not when the deciding model has read this speech meanwhile
                    self.trigger('speech')
        # A sentence still going on is judged with its next piece: the rest of the request is in there anyway.
        if not self.gate_on and self.ungated and (len(self.ungated) >= 2 or self.ungated[-1].rstrip().endswith(SENTENCE_END)
                                                  or time.time() - self.ungated_at > GATE_WAIT_S):
            self.ungated = []           # one model: it reads every sentence itself
            self.trigger('speech')
        if self.gate_on and not self.gate_job and self.ungated and (len(self.ungated) >= 2 or self.ungated[-1].rstrip().endswith(SENTENCE_END)
                                                   or time.time() - self.ungated_at > GATE_WAIT_S):
            text = ' '.join(self.ungated[-3:])
            self.ungated = []
            fut = self.gate_pool.submit(self.llm.gate, prompts.gate(self.cfg), self.clog.text(),
                                        'NOW %s. Newest speech: %s' % (clock(time.time()), text))
            self.gate_job = (fut, self.clog.seq, text)

    # ---- deciding ----
    def trigger(self, why, delay=None):
        due = time.time() + (MERGE_S.get(why, 0) if delay is None else delay)
        self.pending[why] = min(due, self.pending.get(why, due))

    def fallback_look(self, why, now):
        """Something upstream is broken: ask the deciding model directly, at most every 8 s."""
        if now - self.last_fallback >= 8:
            self.last_fallback = now
            self.trigger(why)

    def facts(self, now):
        """What code can count in the chat, so the model need not: facts, never verdicts."""
        out, numbers, same = [], {}, collections.defaultdict(set)
        for when, who, text, history in self.said:
            if when is None or now - when > (180 if history else 120):    # history times have no seconds
                continue
            if TL.is_number(text):
                numbers[who] = when
            else:
                same[re.sub(r'\s+', ' ', text).strip().translate(DIGITS)].add(who)
        if numbers:
            out.append('Classmates who posted a number in the chat in the last 2 minutes: %d different %s (%s to %s).' % (
                len(numbers), 'person' if len(numbers) == 1 else 'people', clock(min(numbers.values())),
                clock(max(numbers.values()))))
        else:
            out.append('No classmate has posted a number in the chat in the last 2 minutes.')
        for text, who in sorted(same.items(), key=lambda x: -len(x[1]))[:3]:
            if len(who) >= 3:
                out.append('%d classmates posted "%s" in the last 2 minutes.' % (len(who), TL.short(text, 40)))
        if self.walked_in(now):      # so that an old roll call further up is not taken for the one going on at the join
            late = [(who, text) for when, who, text, history in self.said
                    if history and when is not None and self.joined_at - when <= self.recent_s]
            posted = {who for who, text in late if TL.is_number(text)}
            out.append('In the last minutes before I joined, %d different classmates wrote in the chat; %d of them posted a number.' % (
                len({who for who, _ in late}), len(posted)))
        mine = dict(self.my_chat)
        mine.update(self.sent)
        if mine:
            out.append('My own recent chat messages: ' + '; '.join('"%s" %s ago' % (TL.short(tx, 40), TL.fmt_age(now, t).lstrip('-'))
                                                                 for tx, t in sorted(mine.items(), key=lambda x: x[1])[-3:]))
        return out

    def walked_in(self, now):
        return bool(self.joined_at and now - self.joined_at < 180 and self.recent_s and
                    any(history and when is not None and self.joined_at - when <= self.recent_s for when, _, _, history in self.said))

    def now_block(self, reasons, now):
        s = self.status_now
        lines = ['NOW %s. You are asked because: %s.' % (clock(now), '; '.join(WHY_CALLED.get(r, r) for r in reasons)),
                 'My name in the room: %s. My hand and statuses: %s. On screen: %s' % (
                     self.me, ', '.join(s['mine']) or 'none', TL.short(s['screen'], 600) or 'nothing')]
        if self.namesakes:
            lines.append('Namesakes in the room (other people): %s' % ', '.join(sorted(self.namesakes)[:6]))
        lines += self.facts(now)
        if self.walked_in(now):
            lines.append(prompts.WALKED_IN % {'joined': 'at %s' % clock(self.joined_at)})
        if 'recheck' in reasons and self.recheck:
            at, what, why = self.recheck
            lines.append('At %s you were about to %s (because: %s), but the answer came late and nothing was done. Read what '
                         'happened since and decide again.' % (clock(at), what, why))
        if self.outage:
            lines.append('Since %s no model could be reached, so nothing in that time was judged. If the class was asked for something '
                         'in the last 2 minutes of the log (the teacher asked, or at least three classmates are answering) and there is '
                         'no answer of yours, it still needs one now, even if the teacher has moved on.' % clock(self.outage))
        if self.prev_check:
            lines.append('You were last asked at %s.' % clock(self.prev_check))
        return '\n'.join(lines)

    def start_decision(self):
        now = time.time()
        if self.act_job or not self.pending or min(self.pending.values()) > now or not self.adapter_actions:
            return
        reasons = sorted(r for r, due in self.pending.items() if due <= now or r != 'retry')
        for r in reasons:
            self.pending.pop(r, None)
        tools = self.tools()
        block = self.now_block(reasons, now)
        heard = ' '.join(x for t, x in list(self.heard)[-4:] if now - t <= 25)
        audio = self.hearing.last(self.audio_s or 20) if self.audio_s or 'asr' in self.deaf else None
        fut = self.act_pool.submit(self.llm.act, prompts.actor(self.cfg, tools, self.perms, sound=bool(self.audio_s or 'asr' in self.deaf)), self.clog.text(), audio, block)
        self.act_job = {'fut': fut, 't': now, 'seq': self.clog.seq, 'reasons': reasons, 'epoch': self.epoch, 'heard': heard,
                        'screen': self.status_now['screen'], 'facts': self.facts(now)}
        self.act_seen = self.clog.seq
        self.prev_check = now
        self.n['wakes'] += 1
        named = self.name_hit(heard)
        kw = {'heard': heard} if self.transcript_mode != 'off' else {}
        self.ev.emit('wake', 'WAKE %s%s' % ('+'.join(reasons), (' heard: ' + heard[-120:]) if heard and kw else ''), by='+'.join(reasons),
                     name_heard=named, sound=bool(audio), **kw)

    def calls_of(self, d):
        """The model's actions as (name, args), without anything malformed; at most one chat message."""
        known = {t['name'] for t in self.tools()}
        alias = {'chat': 'send_chat', 'hand': 'set_hand', 'notify': 'notify_student', 'poll': 'answer_poll'}
        out, posted = [], False
        for act in d.get('acts') or []:
            name = act.get('do') or act.get('tool') or act.get('action')
            name = alias.get(name, name) if isinstance(name, str) else None
            args = {k: v for k, v in act.items() if k not in ('do', 'tool', 'action')}
            if isinstance(args.get('args'), dict):
                args = args['args']
            if name == 'notify_student' and not args.get('message'):
                args = {'message': str(args.get('text') or d.get('why') or '')}
            if name == 'no_action':
                continue
            if name not in known:
                self.ev.emit('error', where='decider', message='unknown action %r' % name)
                continue
            if name == 'send_chat':
                if posted or not isinstance(args.get('text'), str):
                    continue
                posted = True
                args = {'text': args['text']}
            out.append((name, args))
        return out[:3]

    def decision(self):
        job = self.act_job
        if not job or not job['fut'].done():
            return
        self.act_job = None
        try:
            d = job['fut'].result()
        except Exception as e:
            self.failing('actor', e, 'I cannot reach any model that decides. I am still in the class but will not answer '
                         'anything until it is back: check the class yourself.')
            if not getattr(e, 'account', False):      # keep trying until one answers: every 10 s, after 2 minutes every 30 s
                self.outage = self.outage or job['t']
                self.trigger('retry', 10 if time.time() - self.outage < 120 else 30)
            return
        self.outage = None
        self.recovered('actor')
        now = time.time()
        why = str(d.get('why') or '')[:200]
        calls = self.calls_of(d)
        ctx = {'time': clock(job['t']), 'by': '+'.join(job['reasons']), 'name_heard': self.name_hit(job['heard']),
               'on_screen': TL.short(job['screen'], 200), 'facts': [re.sub(r'[0-9۰-۹]{5,}', lambda m: mask(m.group(0)), x) for x in job['facts']],
               'already_done': fmt_done_list(self.done, now, limit=4)}
        if self.transcript_mode != 'off':
            ctx['heard'] = job['heard'][-300:]
        shown = calls or [('no_action', {'reason': why or 'nothing needed'})]
        self.ev.emit('decision', 'DECIDE ' + ', '.join(n for n, _ in shown), quiet=True,
                     calls=[{'tool': n, 'args': a} for n, a in shown], reason=None if calls else (why or 'nothing needed'),
                     why=why, wait=bool(d.get('wait')), reasoning=(d.get('reasoning') or '')[:2000] or None, model=d.get('model'),
                     role=d.get('slot'), seconds=round(now - job['t'], 2), ctx=ctx)
        if d.get('wait') and not calls:
            self.waiting_since = now
            return
        if job['epoch'] != self.epoch:        # decided before the drop: look again from inside the room
            if calls:
                self.trigger('retry', 0)
            return
        public = [(n, a) for n, a in calls if n != 'notify_student']
        if public and now - job['t'] > self.stale_s and 'recheck' not in job['reasons'] \
                and self.clog.since(job['seq'], ('speech', 'chat', 'status', 'screen', 'presence', 'me')):
            self.recheck = (job['t'], ' and '.join('%s %s' % (n, json.dumps(a, ensure_ascii=False)) for n, a in public), why)
            self.ev.emit('note', 'late answer, checked again before acting', quiet=True,
                         text='the answer came %.0f s late and the room moved on: checking again' % (now - job['t']))
            self.trigger('recheck')
            calls = [c for c in calls if c not in public]
        s = self.status_now
        for name, args in calls:
            self.execute(name, args, s.get('me') or self.me, s.get('chat') or [], job['heard'], s['screen'],
                         cue=why, why=why, since=job['t'])

    # ---- when something is broken ----
    def failing(self, job, e, text, after=1):
        if getattr(e, 'account', False):
            return self.account_problem(e)
        self.fails[job] += 1
        self.ev.emit('note', '%s failing' % job, quiet=True, text='%s failing: %s' % (job, str(e)[:200]))
        if self.fails[job] >= after and job not in self.deaf:
            self.deaf.add(job)
            self.send('Class needs you', text, 'you')

    def recovered(self, job):
        self.fails[job] = 0
        if job in self.deaf:
            self.deaf.discard(job)
            self.send('Class agent', 'Working again: %s.' % {'asr': 'I can write down what is said', 'actor': 'I can decide'}.get(job, job), 'you')

    def account_problem(self, e):
        if not self.n['told_account']:
            self.n['told_account'] += 1
            self.send('Class needs you', 'The model key was refused or has run out of credit, so I cannot follow the class. '
                      'Join yourself. (%s)' % str(e)[:120], 'you')

    def health(self):
        """Going deaf without an error: no recordings at all, or nothing but silence for a long time."""
        now = time.time()
        if self.join_state != 'in_room' or self.n['told_no_audio']:
            return
        since = self.last_audio or self.joined_at
        if since and now - since > 90 and 'audio' not in self.deaf:
            self.deaf.add('audio')
            self.send('Class needs you', 'No class sound has reached me for 90 seconds. I still follow the chat, but check '
                      'the class yourself.', 'you')
        since = self.last_sound or self.joined_at
        if since and now - since > 600 and self.last_audio and not self.n['told_silence']:
            self.n['told_silence'] += 1
            self.send('Class needs you', 'I have heard only silence for 10 minutes. If the class is talking, I cannot hear it: '
                      'check it yourself.', 'you')

    # ---- moving the background work along ----
    def pump(self):
        if self.waiting_since and time.time() - self.waiting_since > 8:     # no more words came: decide on what there is
            self.waiting_since = None
            self.trigger('continue')
        self.collect_speech()
        self.gate()
        self.decision()
        self.start_decision()
        self.health()

    def running(self):
        out = list(self.asr_jobs)
        if self.gate_job:
            out.append(self.gate_job[0])
        if self.act_job:
            out.append(self.act_job['fut'])
        return out

    def busy(self):
        return bool(self.asr_jobs or self.gate_job or self.act_job
                    or any(due - time.time() <= 1 for due in self.pending.values()))

    def idle(self, seconds):
        """Wait for up to `seconds`, less when an answer arrives or a look is due."""
        now = time.time()
        if self.pending and not self.act_job:
            seconds = min(seconds, max(0.05, min(self.pending.values()) - now))
        running = [f for f in self.running() if not f.done()]
        if running:
            cf.wait(running, timeout=seconds, return_when=cf.FIRST_COMPLETED)
        else:
            time.sleep(seconds)
        self.pump()

    def drain(self, limit=60):
        """Finish the work in hand (tests, and the end of a run)."""
        end = time.time() + limit
        self.pump()
        while self.busy() and time.time() < end:
            self.idle(0.05)

    def name_hit(self, text):
        """True when one of the student's names is (nearly) in the text, robust to transcription spelling."""
        g = grams(text)
        return any(len(n) >= 3 and contained(grams(n), g) >= 0.55 for n in self.names)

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

    def unsafe(self, text, since=None):
        """Why this text must not be posted, or None. Guards against a model gone wrong, not a judgement of the moment."""
        if len(text) > MAX_POST or text.startswith(('{', '[', '```')):
            return 'it does not look like a chat answer'
        p = self.cfg.get('profile')
        if isinstance(p, dict):
            facts = dict(p.get('facts') or {}, **({'student_id': p.get('student_id')} if p.get('student_id') else {}))
            digits = re.sub(r'[\s\-]+', '', text.translate(DIGITS))
            for k, v in facts.items():
                v = re.sub(r'[\s\-]+', '', str(v or '').translate(DIGITS))
                if len(v) >= 5 and v in digits and k not in (p.get('may_share') or []):
                    return 'it contains your %s, which you did not allow me to share' % k.replace('_', ' ')
            own = [re.sub(r'[\s\-]+', '', str(v or '').translate(DIGITS)) for k, v in facts.items() if k in (p.get('may_share') or [])]
            if any(n not in own and not any(n in v for v in own) for n in re.findall(r'\d{7,}', digits)):
                return 'it holds a long number that is not yours'
        if since and any(m['mine'] and m['text'].strip() == text and (m.get('t') or 0) > since for m in self.chat_seen) \
                and self.sent.get(text, 0) < since:
            return 'typed'      # the student typed it meanwhile: nothing to add, nothing to tell
        return None

    def execute(self, name, args, me, chat, heard, on_screen='', cue='', why='', since=None):
        if name == 'send_chat' and isinstance(args.get('text'), str):
            args = dict(args, text=re.sub(r'\s+', ' ', args['text']).strip())
        wl = why_line(heard, why)
        now = time.time()
        hms = time.strftime('%H:%M:%S', time.localtime(now))
        def record_done(action_text):
            self.done.append({'t': now, 'time': hms, 'action': action_text, 'cue': cue or (TL.short(heard, 100) if heard else '')})
            self.clog.add('me', 'ME %s%s' % (action_text, (' (because: %s)' % TL.short(why, 120)) if why else ''), t=now)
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
            for t0, scr, g0 in self.told:     # the same words again within two minutes, whatever is on screen
                if now - t0 < 120 and contained(g, g0) >= 0.85 and contained(g0, g) >= 0.85:
                    self.ev.emit('note', 'skipped notify (said the same a moment ago)', quiet=True, text='skipped notify: said the same %d s ago' % (now - t0))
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
        # Repeat handling across separate teacher requests belongs to the deciding model (using timestamps), not code.
        key = name + json.dumps(args, sort_keys=True, ensure_ascii=False)
        if now - self.last.get(key, 0) < 15:
            self.ev.emit('note', quiet=True, text='skipped double-post within 15s: ' + key); return True
        self.last[key] = now
        p = self.perm(name)
        if p == 'off':
            return False
        bad = self.unsafe(txt, since) if name == 'send_chat' else None
        if bad == 'typed':
            self.ev.emit('note', quiet=True, text='not posted: you typed %s yourself meanwhile' % txt)
            return True
        if bad:
            self.ev.emit('error', 'ERROR did not post: ' + bad, where='decider', message='did not post %r: %s' % (mask(txt) if 'share' in bad else txt[:120], bad))
            record_done('did not post a message: ' + bad)
            self.send('Class needs you', 'I did not post a message the model wrote, because %s.' % bad + ('\n' + wl if wl else ''), 'you')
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
        end = time.time() + 15       # let the last transcripts arrive, for the report
        while self.asr_jobs and time.time() < end:
            cf.wait(list(self.asr_jobs), timeout=1)
            self.collect_speech()
        for pool in (self.asr_pool, self.gate_pool, self.act_pool, self.llm.io):
            pool.shutdown(wait=False, cancel_futures=True)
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
                     **{k: rep[k] for k in ('minutes', 'checks', 'wakes', 'actions', 'actions_noop', 'actions_failed', 'suggestions', 'cost_usd', 'cost_by_role_usd', 'model_calls')})
