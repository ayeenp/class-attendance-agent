"""The class log: one folder per class session with
  events.jsonl  every event, one JSON object per line (schema in docs/LOGS.md)
  report.json   final numbers, written at the end
  report.md     final report in plain words, written at the end
  run.log       the same events as human-readable lines
Readable by the viewer (python -m class_attendance_agent view) and by any agent (plain files)."""
import os, re, json, time, threading

# every event kind (docs/LOGS.md has the fields of each)
KINDS = ('session_start', 'join', 'speech', 'chat', 'status', 'presence', 'screen', 'check', 'gate', 'wake', 'skip', 'decision',
         'action', 'suggestion', 'notify', 'identity', 'note', 'error', 'session_end')


def slug(s):
    return re.sub(r'[^A-Za-z0-9]+', '-', s or 'class').strip('-').lower()[:40] or 'class'


class EventLog:
    def __init__(self, root, name, session_id=None):
        """session_id 'YYYYMMDD-HHMMSS' (from caa join) names the folder with the same stamp: <YYYY-MM-DD_HHMMSS>_<class>."""
        m = re.fullmatch(r'(\d{4})(\d{2})(\d{2})-(\d{6})', session_id or '')
        stamp = '%s-%s-%s_%s' % m.groups() if m else time.strftime('%Y-%m-%d_%H%M%S')
        self.dir = os.path.join(root, stamp + '_' + slug(name))
        os.makedirs(self.dir, exist_ok=True)
        self.f = open(os.path.join(self.dir, 'events.jsonl'), 'a', encoding='utf-8', buffering=1)
        self.h = open(os.path.join(self.dir, 'run.log'), 'a', encoding='utf-8', buffering=1)
        self.seq = 0
        self.lock = threading.Lock()

    def emit(self, kind, line=None, quiet=False, **data):
        with self.lock:
            self.seq += 1
            t = time.time()
            rec = {'seq': self.seq, 't': round(t, 3), 'time': time.strftime('%H:%M:%S', time.localtime(t)), 'kind': kind}
            rec.update(data)
            self.f.write(json.dumps(rec, ensure_ascii=False) + '\n')
            if line is not None:
                self.h.write(rec['time'] + ' ' + line + '\n')
                if not quiet:
                    print(rec['time'] + ' ' + line, flush=True)
            return rec

    def write(self, name, text):
        with open(os.path.join(self.dir, name), 'w', encoding='utf-8') as f:
            f.write(text)


def read(path, after=0):
    out = []
    try:
        with open(os.path.join(path, 'events.jsonl'), encoding='utf-8') as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if e.get('seq', 0) > after:
                    out.append(e)
    except FileNotFoundError:
        pass
    return out
