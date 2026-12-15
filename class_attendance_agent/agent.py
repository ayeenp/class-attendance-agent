"""Main loop: listen and look at the room every ~4 s with cheap models; when something may need the student, wake the
decider, which acts through the adapter's actions within the student's permissions. Everything goes to the event log."""
import re, time, json, datetime, collections, concurrent.futures as cf
from . import prompts, timeline as TL, report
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
    """'14:30', '2:30pm', '14:30:00' (today), '90', '90m', '90 min', '1.5h', '2 hours' (from now). Empty = until the tab
    closes. A clock time that has already passed today is an error, not 'run forever'."""
    if v in (None, ''):
        return None
    now = now or time.time()
    s = str(v).strip().lower().replace(' ', '')
    m = re.fullmatch(r'(\d+(?:\.\d+)?)(m|min|mins|minute|minutes)?', s)
    if m:
        return now + 60 * float(m.group(1))
    m = re.fullmatch(r'(\d+(?:\.\d+)?)(h|hr|hrs|hour|hours)', s)
    if m:
        return now + 3600 * float(m.group(1))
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


def my_names(cfg):
    """Every name the student appears under in the room (display_name, class.my_name, name_variants)."""
    p = cfg.get('profile') or {}
    names = [(cfg.get('class') or {}).get('my_name')]
    if isinstance(p, dict):
        names += [p.get('display_name'), p.get('name')] + list(p.get('name_variants') or [])
    return [n for n in dict.fromkeys(x.strip() for x in names if x and str(x).strip())]


class Agent:
    def __init__(self, cfg):
        self.cfg = cfg
        c = cfg['class']
        lg = cfg.get('log') or {}
        self.end = parse_until(c.get('until'))
        self.ev = EventLog(lg.get('dir', 'logs'), c.get('name') or c.get('platform') or 'class')
        self.log = lambda msg, quiet=False: self.ev.emit('note', msg, quiet=quiet, text=msg)
        self.names = my_names(cfg)
        self.me = self.names[0] if self.names else None
        c['_join_name'] = self.me
        self.browser = Browser(c, lambda m: self.ev.emit('note', m, text=m))
        self.llm = LLM(cfg['llm'], lambda m: self.ev.emit('error', 'ERROR ' + m, where='model', message=m))
        self.notify = Notifier(cfg.get('notify'), lambda m: None, lambda m: self.ev.emit('error', 'ERROR ' + m, where='notify', message=m))
        a = cfg.get('agent') or {}
        self.thr = a.get('threshold', 0.3); self.cool = self.cool_base = a.get('cooldown_s', 8); self.cool_max = a.get('max_cooldown_s', 60); self.min_level = a.get('min_audio_level', 0.002)
        self.perms = cfg.get('permissions') or {}
        self.lang = c.get('language', 'the class language')
        self.transcript_mode = lg.get('transcript', 'all')   # all | wakes | off
        self.snaps = collections.deque(); self.wins = collections.deque(maxlen=4)
        self.done, self.last, self.last_wake = [], {}, 0
        self.pool = cf.ThreadPoolExecutor(4); self.tpool = cf.ThreadPoolExecutor(2)
        self.heard = {}               # chunk start ms -> transcript (shared by the live transcript and wakes)
        self.n = collections.Counter()
        self.adapter_actions = []
        self.prev_chat, self.prev_status, self.prev_notes = [], {}, ''
        self.last_room = 0          # when the room check last ran
        self.me_seen = False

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
        prof = self.cfg.get('profile')
        self.ev.emit('session_start', 'START %s until %s' % (c.get('name') or c.get('platform', 'class'), time.strftime('%H:%M', time.localtime(self.end)) if self.end else 'the tab closes'),
                     class_={k: v for k, v in c.items() if k != 'cdp_url'}, me=self.me, profile=prof if isinstance(prof, str) else {k: v for k, v in (prof or {}).items()},
                     permissions=self.perms, models={k: (v if isinstance(v, str) else v.get('model')) for k, v in (self.cfg['llm'].get('models') or {}).items()},
                     threshold=self.thr, until=self.end, log_dir=self.ev.dir)
        r = self.browser.open()
        self.ev.emit('note', 'class tab: ' + r, text='class tab: ' + r, platform=(self.browser.platform or {}).get('name'), browser=self.browser.mode)
        if not self.browser.platform:
            self.finish(); return
        missing = 0
        try:
            while not self.end or time.time() < self.end:
                try:
                    d = self.browser.tick()
                    if d is None:
                        missing += 1
                        if self.browser.url and missing in (3, 15):
                            r = self.browser.open(); self.ev.emit('note', 'reopened class tab: ' + r, text='reopened class tab: ' + r)
                        if missing > 30:
                            self.ev.emit('note', 'class tab gone', text='class tab gone'); break
                        time.sleep(2); continue
                    missing = 0
                    if not d['rec'] or not d['adapter']:
                        r = self.browser.inject(); self.ev.emit('note', 'inject: ' + r, text='inject: ' + r)
                        self.adapter_actions = self.browser.actions(); time.sleep(2); continue
                    if not self.adapter_actions:
                        self.adapter_actions = self.browser.actions()
                    new = d.get('c') or []
                    if not new:
                        time.sleep(1); continue
                    self.step(d, new)
                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    self.ev.emit('error', 'ERROR %r' % e, where='loop', message=repr(e)); time.sleep(3)
        except KeyboardInterrupt:
            self.ev.emit('note', 'stopped by the user', text='stopped by the user')
        self.finish()

    def is_me(self, name, me):
        n = (name or '').strip().lower()
        return bool(n) and (n == (me or '').strip().lower() or n in ('you', 'me', 'شما', 'من') or n in (x.lower() for x in self.names))

    def resolve_me(self, st, ppl):
        """The student's name in this room: the adapter's 'me', else a configured name found in the list, else a
        participant the platform marks as 'You'. Logged once; an error if never found (statuses and dedupe need it)."""
        names = [p.get('name', '') for p in ppl]
        me = st.get('me')
        if not me:
            low = {n.lower(): n for n in names}
            me = next((low[x.lower()] for x in self.names if x.lower() in low), None)
        if not me:
            me = next((n for n in names if re.search(r'\((you|me|شما|من)\)\s*$', n, re.I)), None)
        if me and not self.me_seen:
            self.me_seen = True; self.me = me
            self.ev.emit('note', 'I am "%s" in this room' % me, text='identified the student as ' + me, me=me)
        elif not me and ppl and not self.n['me_warned'] and self.n['checks'] > 5:
            self.n['me_warned'] += 1
            self.ev.emit('error', 'ERROR could not find the student in the participant list', where='identity',
                         message='none of %s is in the participant list %s; set profile.display_name exactly as shown' % (self.names, names[:12]))
        return me or self.me

    def room_events(self, st, me, chat, notes):
        for f, t in TL.new_msgs(self.prev_chat, chat):
            self.ev.emit('chat', 'CHAT %s: %s' % (f, t[:120]), quiet=True, **{'from': f, 'text': t, 'mine': self.is_me(f, me)})
        self.prev_chat = chat
        cur = {}
        for p in st.get('participants') or []:
            cur[p.get('name', '')] = set(p.get('status') or [])
        for name in set(cur) | set(self.prev_status):
            if name not in self.prev_status and self.prev_status:
                self.ev.emit('presence', quiet=True, name=name, change='joined')
            elif name not in cur:
                self.ev.emit('presence', quiet=True, name=name, change='left')
            a, b = self.prev_status.get(name, set()), cur.get(name, set())
            for s in b - a:
                self.ev.emit('status', quiet=True, name=name, status=s, change='on', mine=name == me)
            for s in a - b:
                self.ev.emit('status', quiet=True, name=name, status=s, change='off', mine=name == me)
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
        me = self.resolve_me(st, ppl)
        chat = [(m.get('from', ''), m.get('text', '')) for m in (st.get('chat') or [])][-15:]
        notes = st.get('notes') or ''
        self.room_events(st, me, chat, notes)
        now = time.time()
        tags = collections.defaultdict(set)
        for p in ppl:
            if not self.is_me(p.get('name'), me):
                for s in p.get('status') or []:
                    tags[s].add(p.get('name', ''))
        mine = [s for p in ppl if self.is_me(p.get('name'), me) for s in (p.get('status') or [])]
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
             'chat_last': [{'from': a, 'text': b} for a, b in chat[-8:]], 'on_screen': notes, 'already_done_by_me': self.done[-5:]}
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
        if max(pa, pr) < self.thr:
            self.cool = self.cool_base          # the moment passed: back to normal sensitivity
        elif now - self.last_wake >= self.cool:
            self.last_wake = now
            acted = self.wake(S, tl, me, chat, max(pa, pr), 'audio' if pa >= pr else 'room')
            # same moment still going (teacher repeating the name): wait longer before asking the decider again
            self.cool = min(self.cool_max, max(self.cool * 2, 30 if acted else self.cool * 2))

    def wake(self, S, tl, me, chat, p, by):
        self.n['wakes'] += 1
        w = list(self.wins)   # windows start every ~4 s and last 8 s: take the newest and the one 8 s before it (no overlap)
        clips = [x for x in ([w[-3]] if len(w) >= 3 else []) + w[-1:] if x.get('level', 1) >= self.min_level]
        heard = ' '.join(x for x in self.pool.map(self.transcribe, clips) if x)
        ctx = dict(S)
        ctx.update(student_profile=self.cfg.get('profile'), my_name_in_room=me, heard_last_seconds=heard, listener_score=round(p, 2),
                   room_timeline=tl, time=time.strftime('%H:%M:%S'))
        self.ev.emit('wake', 'WAKE %.2f (%s) | heard: %s' % (p, by, heard[-200:]), score=round(p, 2), by=by, heard=heard, timeline=tl)
        calls = self.llm.decide(prompts.decider(self.cfg), ctx, self.tools())
        self.ev.emit('decision', 'DECIDED %s' % calls, calls=[{'tool': n, 'args': a} for n, a in calls],
                     reason=next((a.get('reason') for n, a in calls if n == 'no_action' and isinstance(a, dict)), None))
        acted = False
        for name, args in calls:
            acted = self.execute(name, args if isinstance(args, dict) else {}, me, chat, heard) or acted
        return acted

    def execute(self, name, args, me, chat, heard):
        hm = time.strftime('%H:%M')
        if name == 'no_action':
            return False
        if name == 'notify_student':
            body = (args.get('message') or '')[:400]
            self.notify.send('Class needs you', body); self.done.append(hm + ' told the student')
            self.ev.emit('notify', 'NOTIFY ' + body, title='Class needs you', body=body, summary='told you: ' + body, delivered=self.notify.ok); return True
        if name not in {a['name'] for a in self.adapter_actions}:
            self.ev.emit('error', where='decider', message='unknown action ' + name); return False
        key = name + json.dumps(args, sort_keys=True, ensure_ascii=False)
        if time.time() - self.last.get(key, 0) < 90:
            self.ev.emit('note', quiet=True, text='skipped repeat of ' + key); return True
        txt = (args.get('text') or '').strip()
        if txt and any(self.is_me(a, me) and b.strip() == txt for a, b in chat):
            self.ev.emit('note', quiet=True, text='skipped, already in chat: ' + txt); return True
        self.last[key] = time.time()
        desc = name + (' "%s"' % txt if txt else (' ' + json.dumps(args, ensure_ascii=False) if args else ''))
        p = self.perm(name)
        if p == 'off':
            return False
        if p != 'auto':
            body = 'I would %s. Heard: "%s"' % (desc, heard[-160:])
            self.notify.send('Class: you may want to act', body); self.done.append(hm + ' suggested ' + desc)
            self.ev.emit('suggestion', 'SUGGEST ' + desc, action=name, args=args, summary='suggested ' + desc, heard=heard); return True
        r = self.browser.act(name, args, {'me': me})
        self.n['actions'] += 1; self.done.append(hm + ' did ' + desc)
        self.ev.emit('action', 'ACT %s -> %s' % (desc, r), action=name, args=args, result=r, summary='did ' + desc, heard=heard)
        self.notify.send('Class agent', 'I did: %s. Heard: "%s"' % (desc, heard[-160:]))
        return True

    def finish(self):
        self.tpool.shutdown(wait=True)
        rep = report.build(self.ev, self.llm, self.cfg, self.lang, self.me)
        self.ev.emit('session_end', 'END %d checks, %d wakes, %d actions, cost $%.4f. Report: %s/report.md' % (rep['checks'], rep['wakes'], rep['actions'], rep['cost_usd'], self.ev.dir),
                     **{k: rep[k] for k in ('minutes', 'checks', 'wakes', 'actions', 'suggestions', 'notifications', 'cost_usd', 'cost_by_role_usd', 'model_calls')})
        if (self.cfg.get('notify') or {}).get('report', True):
            self.notify.send('Class report', (rep.get('summary') or '')[:900] + '\nCost $%.4f' % rep['cost_usd'])
        self.browser.stop()
