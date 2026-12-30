"""When a chat message was sent, from the time the platform shows next to it.

The shown time is a time of day without a date, usually to the minute, in the browser's timezone (which may not be
caa's). So ages are worked out against the browser's own clock (the adapter's `clock`), and only then turned into
Unix seconds: `sent` = the start of the shown minute, so the real message is never older than it says."""
import re

DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
MARKS = re.compile('[\u200e\u200f\u061c\u2066-\u2069]')     # invisible direction marks around localized times
AM = ('am', 'a.m.', 'ق.ظ.', 'ق.ظ', 'قبل\u200cازظهر', 'قبل از ظهر', 'ص')
PM = ('pm', 'p.m.', 'ب.ظ.', 'ب.ظ', 'بعدازظهر', 'بعد از ظهر', 'م')
TIME = re.compile(r'(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(%s)?' % '|'.join(re.escape(x) for x in AM + PM))
DAY = 86400
SKEW = 120     # a time this little ahead of the clock (or out of order) is rounding or clock skew, not another day


def time_of_day(shown):
    """'۱۳:۳۸', '1:38 PM', '13:38:05' -> seconds since midnight; None for anything else ('2 min ago', '')."""
    m = TIME.fullmatch(MARKS.sub('', str(shown or '')).translate(DIGITS).strip().lower())
    if not m:
        return None
    h, mi, s, half = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0), m.group(4)
    if half:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if half in PM else 0)
    if h > 23 or mi > 59 or s > 59:
        return None
    return h * 3600 + mi * 60 + s


def sent_times(shown, clock, now):
    """For chat messages oldest first: when each was sent (Unix seconds), or None where the time cannot be read.
    `clock` is the browser's local time now; without it nothing is read, because the browser's timezone is unknown.
    A message cannot be newer than the one after it, so a time that would be is from a day earlier (past midnight)."""
    at = time_of_day(clock)
    out = [None] * len(shown)
    if at is None:
        return out
    newer = 0
    for i in range(len(shown) - 1, -1, -1):
        s = time_of_day(shown[i])
        if s is None:
            continue
        age = at - s
        if age < -SKEW:
            age += DAY
        age = max(0, age)
        while age < newer - SKEW:
            age += DAY
        newer = age
        out[i] = now - age
    return out
