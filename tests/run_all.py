"""Run every test file in this folder, one after another, and print one line per file.
Run: python tests/run_all.py   (test_decider.py calls the real models only when CLASS_ATTENDANCE_API_KEY is set; it
costs a cent or two then, and is skipped otherwise). Exit 0 only when every file passes."""
import glob, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
failed = []
for f in sorted(glob.glob(os.path.join(HERE, 'test_*.py'))):
    t0 = time.time()
    r = subprocess.run([sys.executable, f], capture_output=True, text=True, timeout=900)
    last = (r.stdout.strip().split('\n') or [''])[-1]
    ok = r.returncode == 0
    print('%-4s %-24s %5.0fs  %s' % ('ok' if ok else 'FAIL', os.path.basename(f), time.time() - t0, last[:100]), flush=True)
    if not ok:
        failed.append(f)
        print('\n'.join(l for l in (r.stdout + r.stderr).split('\n') if l.startswith('FAIL') or 'Error' in l)[-3000:])
print('ALL PASS' if not failed else '%d file(s) failed' % len(failed))
sys.exit(1 if failed else 0)
