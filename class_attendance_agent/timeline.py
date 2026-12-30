"""Times as text, and lining up one look at the chat with the next."""
import re, difflib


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


def fmt_age_minutes(now, t):
    """Age of a time known only to the minute: '-<1m', '-2m', '-40m', '-1h05m'."""
    m = max(0, int(now - t)) // 60
    if m < 1:
        return '-<1m'
    return '-%dm' % m if m < 60 else '-%dh%02dm' % (m // 60, m % 60)


def short(x, n=40):
    x = re.sub(r'\s+', ' ', x or '').strip()
    return x if len(x) <= n else x[:n - 1] + '…'


def is_number(x):
    return re.fullmatch(r'[0-9۰-۹٠-٩]{5,12}', re.sub(r'\s+', '', x or '')) is not None


def new_msgs(old, cur):
    for k in range(min(len(old), len(cur)), 0, -1):
        if old[-k:] == cur[:k]:
            return cur[k:]
    j = realign(old, cur)
    if j:
        return cur[max(j) + 1:]
    return cur[-3:] if old else cur


def realign(old, cur):
    """For chat lists that no longer overlap end to start because a line was edited or deleted: {index in cur: index in
    old} of the lines that are still there. Empty when they cannot be trusted as the same list: fewer than half match,
    or more than 3 of the old lines from the first match on are gone (then the matches are a new wave repeating old
    words, not the old lines)."""
    sm = difflib.SequenceMatcher(None, old, cur, autojunk=False)
    j = {b.b + i: b.a + i for b in sm.get_matching_blocks() for i in range(b.size)}
    if not j or len(j) * 2 < min(len(old), len(cur)) or len(old) - min(j.values()) - len(j) > 3:
        return {}
    return j
