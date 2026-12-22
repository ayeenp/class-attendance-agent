"""Turns successive room snapshots into a short text timeline for the room check and the decider."""
import re, collections


def fmt_age(now, t):
    """Relative time from now: '-0s', '-12s', '-95s', '-28m42s', '-1h05m'."""
    if t is None:
        return 'before join'
    dt = max(0, int(round(now - t)))
    if dt < 120:
        return '-%ds' % dt
    if dt < 3600:
        return '-%dm%02ds' % (dt // 60, dt % 60)
    return '-%dh%02dm' % (dt // 3600, (dt % 3600) // 60)


def short(x, n=40):
    x = re.sub(r'\s+', ' ', x or '').strip()
    return x if len(x) <= n else x[:n - 1] + '…'


def is_number(x):
    return re.fullmatch(r'[0-9۰-۹٠-٩]{5,12}', re.sub(r'\s+', '', x or '')) is not None


def first(name):
    return (name or '?').split()[0]


def fmt_msgs(msgs):
    nums = [s for s, x in msgs if is_number(x)]
    head = []
    if len(nums) >= 2:
        head.append('%d different students posted a number that looks like a student ID (%s%s)' % (len(nums), ', '.join(first(n) for n in nums[:4]), '…' if len(nums) > 4 else ''))
    rest = [(s, x) for s, x in msgs if not is_number(x)] if len(nums) >= 2 else list(msgs)
    c = collections.Counter(x for _, x in rest)
    if len(rest) >= 3 and c and c.most_common(1)[0][1] >= 3:
        txt, k = c.most_common(1)[0]
        who = [s for s, x in rest if x == txt]
        head.append('%d× "%s" (%s%s)' % (k, short(txt, 25), ', '.join(first(w) for w in who[:4]), '…' if len(who) > 4 else ''))
        rest = [(s, x) for s, x in rest if x != txt]
    return ' | '.join(head + ['%s: %s' % (s, short(x)) for s, x in rest[-4:]])


def new_msgs(old, cur):
    for k in range(min(len(old), len(cur)), 0, -1):
        if old[-k:] == cur[:k]:
            return cur[k:]
    return cur[-3:] if old else cur


def render(snaps, now, n_ppl, my_status, done):
    out = ['participants %d; my status: %s' % (n_ppl, ', '.join(my_status) or 'none')]
    if snaps:
        cur = snaps[-1][1]
        out.append('status now: ' + (', '.join('%s %d' % (k, len(v)) for k, v in cur.items() if v) or 'nobody has a status'))
        if snaps[-1][3]:
            out.append('on screen now: ' + short(snaps[-1][3], 200))
        out.append('old chat: ' + (fmt_msgs(snaps[0][2][-4:]) or '(none)'))
        for (t0, s0, c0, n0), (t1, s1, c1, n1) in zip(snaps, snaps[1:]):
            parts = []
            new = new_msgs(c0, c1)
            if new:
                parts.append('chat +%d [%s]' % (len(new), fmt_msgs(new)))
            for k in sorted(set(s0) | set(s1)):
                up = s1.get(k, set()) - s0.get(k, set()); dn = s0.get(k, set()) - s1.get(k, set())
                if up:
                    parts.append('"%s" +%d (%s%s) → %d' % (k, len(up), ', '.join(first(x) for x in list(up)[:4]), '…' if len(up) > 4 else '', len(s1.get(k, ()))))
                if dn:
                    parts.append('"%s" -%d → %d' % (k, len(dn), len(s1.get(k, ()))))
            if n1 and n1 != n0:
                parts.append('screen: ' + short(n1, 160))
            if parts:
                out.append('-%ds: %s' % (int(now - t1), '; '.join(parts)))
    if done:
        items = []
        for d in done[-4:]:
            if isinstance(d, dict):
                age = fmt_age(now, d.get('t')) if d.get('t') is not None else d.get('age', '')
                items.append('%s (%s) %s' % (d.get('time', ''), age, d.get('action', '')))
            else:
                items.append(str(d))
        out.append('already done by me: ' + '; '.join(items))
    return '\n'.join(out)


def changed(tl):
    return re.search(r'^-\d+s:', tl, re.M) is not None


def for_room(tl):
    return '\n'.join(l for l in tl.split('\n') if not l.startswith(('old chat:', 'already done by me:')))
