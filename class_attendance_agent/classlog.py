"""The class log the models read: one line per thing that happened, only ever appended to (so a provider's prompt cache
keeps working), and cut back in one big step when it grows too long."""
import re, time

MAX_CHARS = 90000      # about 30k tokens of Persian; past this the oldest lines go, down to KEEP_CHARS
KEEP_CHARS = 55000


def clock(t):
    return time.strftime('%H:%M:%S', time.localtime(t))


class ClassLog:
    def __init__(self, max_chars=MAX_CHARS, keep_chars=KEEP_CHARS):
        self.max_chars, self.keep_chars = max_chars, keep_chars
        self.entries = []        # (seq, kind, line)
        self.seq = 0
        self.size = 0
        self.dropped = 0

    def add(self, kind, text, t=None, stamp=None):
        self.seq += 1
        line = '%s %s' % (stamp or clock(t if t is not None else time.time()), re.sub(r'\s+', ' ', text).strip())
        self.entries.append((self.seq, kind, line))
        self.size += len(line) + 1
        if self.size > self.max_chars:
            self._cut()
        return self.seq

    def _cut(self):
        """Drop the oldest lines, but keep what the agent itself did: it must not answer the same thing twice."""
        gone, size = set(), self.size
        for seq, kind, line in self.entries:
            if size <= self.keep_chars:
                break
            if kind != 'me':
                gone.add(seq)
                size -= len(line) + 1
        self.entries = [e for e in self.entries if e[0] not in gone]
        self.dropped += len(gone)
        self.size = size

    def text(self):
        head = '(earlier lines left out)\n' if self.dropped else ''
        return head + '\n'.join(line for _, _, line in self.entries)

    def since(self, seq, kinds=None):
        return [line for s, k, line in self.entries if s > seq and (not kinds or k in kinds)]
