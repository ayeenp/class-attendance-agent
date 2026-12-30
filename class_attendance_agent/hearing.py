"""Class audio. The recorder hands over overlapping 8 s windows (one every ~4 s). Here they become one timeline of sound,
cut at pauses so that speech is transcribed once, and the deciding model can be given the last seconds of it.

A piece ends at a pause near the end of what has arrived; the little that follows the pause goes with the next piece.
Where there is no pause the piece ends where the sound ends and the next one starts EDGE_S earlier, so a word cut at
the edge is heard whole once. A sentence that still falls into two pieces is read whole from the class log, and the
deciding model always hears the last seconds uncut.

Needs ffmpeg (on PATH, or the one the imageio-ffmpeg package ships). Without it the windows are passed on as they are,
every other one, so nothing is heard twice; `caa doctor` says so."""
import array, base64, math, operator, shutil, subprocess

RATE = 16000
FRAME = RATE // 50          # 20 ms
EDGE_S = 0.6                # overlap after a piece that had to end mid-speech
TAIL_S = 2.0                # a pause at most this far from the end: cut there, the rest waits for the next window
PAUSE_S = 0.3               # silence this long is a pause
KEEP_S = 30                 # sound kept for the deciding model
MIN_VOICE_S = 0.25          # less voice than this in a stretch: nothing to transcribe
LEAD_S = 4.0                # sound before a piece that a local transcriber also gets, so its first words come out right
GAP_S = 0.5                 # windows further apart than this do not join up


def find_ffmpeg():
    p = shutil.which('ffmpeg')
    if p:
        return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _run(exe, args, data):
    r = subprocess.run([exe, '-loglevel', 'error'] + args, input=data, capture_output=True, timeout=20)
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError('ffmpeg: %s' % (r.stderr or b'').decode('utf-8', 'replace').strip()[:200])
    return r.stdout


def decode(data, exe):
    pcm = array.array('h')
    out = _run(exe, ['-i', 'pipe:0', '-ac', '1', '-ar', str(RATE), '-f', 's16le', 'pipe:1'], data)
    pcm.frombytes(out[:len(out) // 2 * 2])
    return pcm


def encode(pcm, exe):
    """Ogg/Opus, which every audio model here accepts."""
    return base64.b64encode(_run(exe, ['-f', 's16le', '-ar', str(RATE), '-ac', '1', '-i', 'pipe:0', '-c:a', 'libopus',
                                       '-b:a', '24k', '-f', 'ogg', 'pipe:1'], pcm.tobytes())).decode()


def levels(pcm):
    """Loudness (RMS, 0-1) of each 20 ms frame."""
    out = []
    for i in range(0, len(pcm) - FRAME + 1, FRAME):
        f = pcm[i:i + FRAME]
        out.append(math.sqrt(sum(map(operator.mul, f, f)) / FRAME) / 32768.0)
    return out


class Hearing:
    def __init__(self, min_level=0.002, on_error=None, exe=False):
        self.min_level = min_level
        self.exe = find_ffmpeg() if exe is False else exe
        self.on_error = on_error or (lambda m: None)
        self.buf = array.array('h')
        self.t0 = 0.0            # time of buf[0]
        self.done = 0.0          # sound before this time has been handed out as pieces
        self.raw = []            # without ffmpeg: the windows themselves
        self.raw_done = 0.0
        self.broken = 0          # windows in a row that could not be decoded

    @property
    def end(self):
        return self.t0 + len(self.buf) / RATE

    def add(self, w):
        """Take one recorder window {t (ms), b64, level}. Returns the pieces now ready to transcribe, each
        {start, end, b64, format, level}."""
        start = w['t'] / 1000.0
        if not self.exe:
            return self._add_raw(w, start)
        if w.get('level', 1) < self.min_level:      # silent: nothing to decode (an empty recording may not even be valid)
            pcm = array.array('h', bytes(2 * 8 * RATE))
        else:
            try:
                pcm = decode(base64.b64decode(w['b64']), self.exe)
                self.broken = 0
            except Exception as e:
                self.broken += 1
                if self.broken == 1:
                    self.on_error('could not decode class audio: %s' % e)
                if self.broken < 3:
                    return []
                self.exe = None      # this ffmpeg cannot read the recordings: pass them on as they are
                self.on_error('ffmpeg cannot decode the class audio; sending the recordings as they are')
                return self._add_raw(w, start)
        out = []
        if not self.buf or start > self.end + GAP_S or start < self.t0 - 9:     # first window, a gap, or a new clock
            if self.buf:
                out += self._cut(final=True)
            self.buf, self.t0, self.done = pcm, start, start
        else:
            have = int(round((self.end - start) * RATE))
            if have >= len(pcm):
                return []
            self.buf.extend(pcm[max(0, have):])
        out += self._cut()
        extra = len(self.buf) - KEEP_S * RATE
        if extra > 0:
            del self.buf[:extra]
            self.t0 += extra / RATE
        return out

    def _add_raw(self, w, start):
        self.raw = (self.raw + [w])[-3:]
        if start < self.raw_done - 0.5 or w.get('level', 1) < self.min_level:
            return []
        self.raw_done = start + 8
        return [{'start': start, 'end': start + 8, 'b64': w['b64'], 'format': 'webm', 'level': w.get('level', 1)}]

    def _span(self, a, b):
        i, j = max(0, int((a - self.t0) * RATE)), max(0, int(round((b - self.t0) * RATE)))
        return self.buf[i:j]

    def _threshold(self):
        lv = sorted(levels(self.buf[-12 * RATE:]))
        if not lv:
            return self.min_level
        floor, loud = lv[len(lv) // 10], lv[int(len(lv) * 0.95)]
        return max(self.min_level * 0.75, min(floor * 3, loud * 0.3), loud * 0.06)

    def _cut(self, final=False):
        a, b = max(self.done, self.t0), self.end
        if b - a < (0.3 if final else 0.6):
            return []
        lv = levels(self._span(a, b))
        thr = self._threshold()
        voiced = [x > thr for x in lv]
        step = FRAME / RATE
        if sum(voiced) * step < MIN_VOICE_S:
            self.done = b
            return []
        pauses, i, n = [], 0, int(PAUSE_S / step)
        while i < len(voiced):
            if voiced[i]:
                i += 1
                continue
            j = i
            while j < len(voiced) and not voiced[j]:
                j += 1
            if j - i >= n:
                pauses.append((i * step, j * step))
            i = j
        end, nxt = b, b
        trailing = pauses and pauses[-1][1] >= (b - a) - 2 * step
        if not trailing and not final:
            mid = next((a + (p + q) / 2 for p, q in reversed(pauses)
                        if b - (a + (p + q) / 2) <= TAIL_S and sum(voiced[:int(p / step)]) * step >= 1.0), None)
            end, nxt = (mid, mid) if mid else (b, b - EDGE_S)
        # trim silence at both edges, keeping a little
        k = int((end - a) / step)
        on = [i for i, v in enumerate(voiced[:k]) if v]
        self.done = nxt
        if len(on) * step < MIN_VOICE_S:
            return []
        s, e = max(a, a + on[0] * step - 0.2), min(end, a + (on[-1] + 1) * step + 0.25)
        pcm = self._span(s, e)
        try:
            b64 = encode(pcm, self.exe)
        except Exception as ex:
            self.on_error('could not encode class audio: %s' % ex)
            return []
        lead = max(self.t0, s - LEAD_S)
        return [{'start': s, 'end': e, 'b64': b64, 'format': 'ogg', 'level': max(levels(pcm) or [0]),
                 'pcm': self._span(lead, e), 'lead': s - lead}]

    def flush(self):
        return self._cut(final=True) if self.exe and self.buf else []

    def last(self, seconds=12):
        """The last seconds of sound as (base64, format), or None when there is nothing but silence."""
        if not self.exe:
            ws = [w for w in self.raw[-1:] if w.get('level', 1) >= self.min_level]
            return (ws[0]['b64'], 'webm') if ws else None
        if not self.buf:
            return None
        pcm = self.buf[-int(seconds * RATE):]
        lv = levels(pcm)
        if not lv or max(lv) < self.min_level:
            return None
        try:
            return encode(pcm, self.exe), 'ogg'
        except Exception as ex:
            self.on_error('could not encode class audio: %s' % ex)
            return None
