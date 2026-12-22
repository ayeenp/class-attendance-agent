"""Platform detection (URL hints + page signatures) on all three fake rooms plus ambiguous/unknown pages.
No network beyond 127.0.0.1, no models.
Run: python tests/test_platform_detection.py"""
import functools, http.server, json, os, subprocess, sys, tempfile, threading
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from playwright.sync_api import sync_playwright
from class_attendance_agent import platforms

ok = True
def check(name, cond, got=None):
    global ok
    ok &= bool(cond); print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  got: %r' % (got,)))


def serve_routes(routes):
    """Serve exact path -> (body_bytes, content_type) on 127.0.0.1:0."""
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass
        def do_GET(self):
            path = self.path.split('?', 1)[0]
            body = routes.get(path) or routes.get(path.rstrip('/')) or b'<html><head><title>Plain Blog</title></head><body>Hello world</body></html>'
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def main():
    sky_html = open(os.path.join(HERE, 'fixtures', 'skyroom', 'sharif-login-12.6.3.html'), 'rb').read()
    sky_fake = open(os.path.join(HERE, 'fixtures', 'skyroom', 'index.html'), 'rb').read()
    ac_html = open(os.path.join(HERE, 'fixtures', 'adobeconnect', 'myclass', 'index.html'), 'rb').read()
    bbb_html = open(os.path.join(HERE, 'fixtures', 'bigbluebutton', 'rooms', 'abc-xyz-123', 'join', 'index.html'), 'rb').read()
    plain_html = b'<!doctype html><html><head><title>Course Syllabus</title></head><body><p>Welcome</p></body></html>'

    srv = serve_routes({
        '/farrokhy': sky_html,
        '/fake-sky': sky_fake,
        '/vc-room': ac_html,
        '/bbb-room': bbb_html,
        '/unknown': plain_html,
    })
    base = 'http://127.0.0.1:%d' % srv.server_address[1]

    # 1. URL ambiguity checks (no browser)
    check('bare vc.sharif.edu/farrokhy is not claimed by URL alone', platforms.by_url('https://vc.sharif.edu/farrokhy') is None)
    check('vc.sharif.edu/ch/room is uniquely Skyroom by URL', (platforms.by_url('https://vc.sharif.edu/ch/farrokhy') or {}).get('name') == 'skyroom')
    check('vc.sharif.edu/14051-374891 is uniquely Skyroom by URL', (platforms.by_url('https://vc.sharif.edu/14051-374891') or {}).get('name') == 'skyroom')
    check('bare vc.uni.edu/calculus/ is not claimed by URL alone', platforms.by_url('https://vc.uni.edu/calculus/') is None)

    # Synthetic ambiguous URL: two adapters both match the same URL -> by_url returns None, HTML signature disambiguates
    fake_ads = [
        {'name': 'alpha', 'path': '/tmp/a.js', 'match': [r'vc\.uni\.edu/'], 'detect': '!!document.querySelector("#alpha")', 'detect_html': 'id="alpha"'},
        {'name': 'beta', 'path': '/tmp/b.js', 'match': [r'vc\.uni\.edu/'], 'detect': '!!document.querySelector("#beta")', 'detect_html': 'id="beta"'},
    ]
    check('ambiguous URL match does not pick blindly', platforms.by_url('https://vc.uni.edu/r1', adapters=fake_ads) is None)
    p_amb, tr_amb = platforms.resolve_with_trace('auto', 'https://vc.uni.edu/r1', html='<div id="beta"></div>', adapters=fake_ads)
    check('ambiguous URL disambiguated by signature', p_amb and p_amb['name'] == 'beta' and tr_amb['by'] == 'html' and tr_amb['url_matches'] == ['alpha', 'beta'], (p_amb, tr_amb))
    p_still_amb, tr_still_amb = platforms.resolve_with_trace('auto', 'https://vc.uni.edu/r1', html='<div>neither</div>', adapters=fake_ads)
    err_amb = platforms.format_no_adapter(tr_still_amb)
    check('unresolved ambiguous URL lists conflicting adapters', p_still_amb is None and 'alpha' in err_amb and 'beta' in err_amb, err_amb)

    # 2. All three fake rooms on bare URLs via real Playwright page signatures
    with sync_playwright() as pw:
        kw = dict(headless=True)
        try:
            b = pw.chromium.launch(channel='chrome', **kw)
        except Exception:
            b = pw.chromium.launch(**kw)
        ctx = b.new_context()
        page = ctx.new_page()

        for path, want in [('/farrokhy', 'skyroom'), ('/fake-sky', 'skyroom'), ('/vc-room', 'adobeconnect'), ('/bbb-room', 'bigbluebutton')]:
            page.goto(base + path, wait_until='domcontentloaded')
            plat, trace = platforms.resolve_with_trace('auto', page.url, page)
            check('%s detected by page signature as %s' % (path, want),
                  plat and plat['name'] == want and trace['by'] == 'page' and trace['url_matches'] == [], (plat and plat['name'], trace))

        # --adapter override wins even on a Skyroom page
        page.goto(base + '/farrokhy', wait_until='domcontentloaded')
        ov, ov_tr = platforms.resolve_with_trace('adobeconnect', page.url, page)
        check('--adapter override wins over auto-detection', ov and ov['name'] == 'adobeconnect' and ov_tr['by'] == 'override', (ov and ov['name'], ov_tr))

        # Unknown page: returns None and clear error listing everything probed
        page.goto(base + '/unknown', wait_until='domcontentloaded')
        unk, unk_tr = platforms.resolve_with_trace('auto', page.url, page)
        err = platforms.format_no_adapter(unk_tr)
        check('unknown page returns None', unk is None, unk)
        check('clear error lists probed URL hints, page signatures, HTML signatures and title',
              'Course Syllabus' in err and 'URL hints' in err and 'page signatures' in err and 'HTML signatures' in err
              and all(n in err for n in ('skyroom', 'adobeconnect', 'bigbluebutton')), err)

        ctx.close()
        b.close()

    # 3. CLI `caa --json adapter test --url` on bare Skyroom URL (read-only, no --join)
    home = tempfile.mkdtemp(prefix='caa-det-')
    env = dict(os.environ, HOME=home)
    env.pop('CLASS_ATTENDANCE_API_KEY', None)
    subprocess.run([sys.executable, '-m', 'class_attendance_agent', '--json', 'setup',
                    '--first-name', 'سارا', '--last-name', 'کریمی',
                    '--first-name-en', 'Sara', '--last-name-en', 'Karimi',
                    '--show', 'native', '--student-id', 'none', '--called-by', 'none', '--headless', 'true'],
                   env=env, capture_output=True, text=True, check=True)
    r = subprocess.run([sys.executable, '-m', 'class_attendance_agent', '--json', 'adapter', 'test',
                        '--url', base + '/farrokhy', '--seconds', '1'],
                       env=env, capture_output=True, text=True, timeout=60)
    res = json.loads(r.stdout.strip().splitlines()[-1])
    check('adapter test detects bare /farrokhy as skyroom by page signature (no --join)',
          res.get('platform') == 'skyroom' and res.get('detected_by') == 'page' and 'send_chat' in [a['name'] for a in res.get('actions') or []], res)

    r_unk = subprocess.run([sys.executable, '-m', 'class_attendance_agent', '--json', 'adapter', 'test',
                            '--url', base + '/unknown', '--seconds', '1'],
                           env=env, capture_output=True, text=True, timeout=60)
    res_unk = json.loads(r_unk.stdout.strip().splitlines()[-1])
    check('adapter test on unknown page fails with probed list',
          res_unk.get('ok') is False and 'Probed:' in (res_unk.get('error') or '') and isinstance(res_unk.get('detection'), dict), res_unk)

    srv.shutdown()
    print('ALL PASS' if ok else 'SOME FAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
