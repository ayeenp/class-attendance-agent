"""Cutting the recorder's overlapping windows into pieces: speech is handed over once, cut at pauses, nothing is lost and
silence is not sent. Synthetic sound. Needs ffmpeg. Run: python tests/test_hearing.py"""
import array, base64, math, random, subprocess, sys
from helpers import Checks
from class_attendance_agent import hearing as H

check = Checks()
exe = H.find_ffmpeg()
if not exe:
    print('SKIP: no ffmpeg'); sys.exit(0)
random.seed(1)
R = H.RATE


def sound(spans, total):
    """`total` seconds: noise bursts ("speech") in `spans`, near silence elsewhere."""
    pcm = array.array('h', (int(random.gauss(0, 8)) for _ in range(int(total * R))))
    for a, b in spans:
        for i in range(int(a * R), int(b * R)):
            pcm[i] = max(-32000, min(32000, int(random.gauss(0, 2500) * (0.6 + 0.4 * math.sin(i / 900.0)))))
    return pcm


def windows(pcm, t0=1000.0):
    """As the recorder does: 8 s windows starting every 4 s."""
    out = []
    for k in range(0, len(pcm) - 4 * R, 4 * R):
        part = pcm[k:k + 8 * R]
        webm = subprocess.run([exe, '-loglevel', 'error', '-f', 's16le', '-ar', str(R), '-ac', '1', '-i', 'pipe:0', '-c:a', 'libopus',
                               '-b:a', '24k', '-f', 'webm', 'pipe:1'], input=part.tobytes(), capture_output=True, check=True).stdout
        out.append({'t': (t0 + k / R) * 1000, 'level': 0.1, 'b64': base64.b64encode(webm).decode()})
    return out


def run(spans, total):
    h = H.Hearing(exe=exe)
    pieces = []
    for w in windows(sound(spans, total)):
        pieces += [(p['start'] - 1000, p['end'] - 1000) for p in h.add(w)]
    return h, pieces


def covered(spans, pieces):
    """Share of the speech that is inside some piece."""
    step, inside, all_ = 0.05, 0, 0
    for a, b in spans:
        x = a
        while x < b:
            all_ += 1
            inside += any(p - 0.02 <= x <= q + 0.02 for p, q in pieces)
            x += step
    return inside / all_


phrases = [(1, 3.2), (4, 7.1), (8.2, 9), (10, 13.5), (15, 16), (17, 19.6), (30, 33), (34, 39.5)]
h, P = run(phrases, 48)
sent = sum(q - p for p, q in P)
speech = sum(b - a for a, b in phrases)
check('all speech is handed over', covered(phrases, P) > 0.98, (covered(phrases, P), P))
check('once: about as much sound as there is speech (overlapping windows would be twice)', sent < speech * 1.4, (sent, speech))
check('a long silence is not sent', not any(p < 27 and q > 24 for p, q in P), P)
check('pieces are short enough to be fast', max(q - p for p, q in P) <= 10, max(q - p for p, q in P))
audio, fmt = h.last(12)
check('the deciding model gets the last seconds', fmt == 'ogg' and abs(len(H.decode(base64.b64decode(audio), exe)) / R - 12) < 0.3,
      len(H.decode(base64.b64decode(audio), exe)) / R)

h, P = run([(0.5, 27)], 32)      # a teacher who never pauses
check('no pause at all: still handed over, with a little overlap', covered([(0.5, 27)], P) > 0.99 and sum(q - p for p, q in P) < 26.5 * 1.3, P)
h, P = run([], 24)
check('silence: nothing to transcribe, nothing to hear', P == [] and h.last(12) is None, P)

h = H.Hearing(exe=exe)
ws = windows(sound([(1, 3)], 16))
a = h.add(ws[0])
late = dict(windows(sound([(1, 3)], 12), t0=1100.0)[0])
b = h.add(late)
check('after a gap the timeline starts again', b and abs(b[0]['start'] - 1101) < 0.5, (a and a[0]['start'], b and b[0]['start']))
check('a window that brings nothing new gives nothing', h.add(late) == [])
errs = []
b = H.Hearing(exe=exe, on_error=errs.append)
check('a broken window is skipped and reported', b.add({'t': 0, 'level': 1, 'b64': 'AAAA'}) == [] and len(errs) == 1, errs)
check('a silent window is not even decoded', b.add({'t': 4000, 'level': 0, 'b64': 'AAAA'}) == [] and len(errs) == 1, errs)
got = [p for i in range(2, 5) for p in b.add({'t': i * 8000, 'level': 1, 'b64': 'AAAA'})]
check('a decoder that keeps failing is given up on: the recordings go on as they are', b.exe is None and got and got[0]['format'] == 'webm' and len(errs) == 2, (errs, got))

raw = H.Hearing(exe=None)
P = [p for i in range(6) for p in raw.add({'t': (1000 + 4 * i) * 1000, 'level': 0.1, 'b64': 'w%d' % i})]
check('without ffmpeg every other window is passed on as it is', [p['b64'] for p in P] == ['w0', 'w2', 'w4'] and P[0]['format'] == 'webm', [p['b64'] for p in P])
sys.exit(check.done())
