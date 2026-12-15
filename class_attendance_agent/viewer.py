"""python -m class_attendance_agent view: a small local web page with the timeline of every logged class (live while it runs)."""
import os, json, http.server, urllib.parse
from .events import read

HERE = os.path.dirname(os.path.abspath(__file__))


def serve(root, port):
    root = os.path.abspath(root)
    page = open(os.path.join(HERE, '..', 'viewer', 'index.html'), encoding='utf-8').read()

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype='application/json'):
            b = body.encode('utf-8') if isinstance(body, str) else body
            self.send_response(code); self.send_header('Content-Type', ctype + '; charset=utf-8'); self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query)
            sid = os.path.basename((q.get('id') or [''])[0])
            if u.path == '/':
                return self.send(200, page, 'text/html')
            if u.path == '/api/sessions':
                out = []
                for d in sorted(os.listdir(root) if os.path.isdir(root) else [], reverse=True):
                    p = os.path.join(root, d)
                    if os.path.isfile(os.path.join(p, 'events.jsonl')):
                        first = (read(p)[:1] or [{}])[0]
                        out.append({'id': d, 'name': ((first.get('class_') or {}).get('name') or (first.get('class_') or {}).get('platform') or d),
                                    'done': os.path.exists(os.path.join(p, 'report.json')), 'start': first.get('t')})
                return self.send(200, json.dumps(out, ensure_ascii=False))
            if u.path == '/api/events' and sid:
                return self.send(200, json.dumps(read(os.path.join(root, sid), int((q.get('after') or ['0'])[0])), ensure_ascii=False))
            if u.path == '/api/report' and sid:
                p = os.path.join(root, sid)
                r = {}
                for n in ('report.json', 'report.md'):
                    if os.path.exists(os.path.join(p, n)):
                        r[n] = open(os.path.join(p, n), encoding='utf-8').read()
                return self.send(200, json.dumps(r, ensure_ascii=False))
            self.send(404, '{}')

    s = http.server.ThreadingHTTPServer(('127.0.0.1', port), H)
    print('class-attendance-agent viewer: http://127.0.0.1:%d  (logs in %s)' % (port, root), flush=True)
    try:
        s.serve_forever()
    except KeyboardInterrupt:
        pass
