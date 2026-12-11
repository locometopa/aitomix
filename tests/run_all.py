"""Runs every tests/test_*.py from the repo root and summarises PASS/FAIL.

    python tests/run_all.py

Each suite runs in its own process with a throw-away %APPDATA% and a separate
QSettings key, so your real settings and BPM cache are never touched. The
suites open the real sound card but keep the output muted.
"""
import glob
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
total_pass = total_fail = 0
failed_suites = []
def _clear_test_settings():
    """Each suite starts from clean settings (a suite that switches skin must not leak it)."""
    try:
        from PySide6.QtCore import QSettings
        st = QSettings("AtomixMP3ReplicaTest", "AtomixMP3")
        st.clear()
        st.sync()
    except Exception:
        pass


ONLY = sys.argv[1:]          # e.g. python tests/run_all.py test_youtube  (only suites whose name contains it)
for path in sorted(glob.glob(os.path.join(ROOT, "tests", "test_*.py"))):
    if ONLY and not any(o in os.path.basename(path) for o in ONLY):
        continue
    _clear_test_settings()
    t_suite = time.time()
    env = dict(os.environ, AITOMIX_TEST_APPDATA=tempfile.mkdtemp(prefix="aitomix_test_"), SP=tempfile.gettempdir(),
               PYTHONIOENCODING="utf-8", PYTHONUTF8="1")   # tests print "\u2605" etc.; a pipe defaults to cp1252
    r = subprocess.run([sys.executable, "-u", path], cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    lines = r.stdout.splitlines()
    p = sum(1 for ln in lines if ln.startswith("PASS"))
    f = [ln for ln in lines if ln.startswith("FAIL")]
    crashed = r.returncode != 0
    total_pass += p
    total_fail += len(f) + (1 if crashed else 0)
    status = "OK " if not f and not crashed else "ERR"
    print(f"[{status}] {os.path.basename(path)}: {p} PASS, {len(f)} FAIL ({time.time() - t_suite:.0f} s)" + (f" (exit {r.returncode})" if crashed else ""), flush=True)
    for ln in f:
        print("      " + ln)
    if crashed:
        # nanobind prints a harmless "leaked ..." report at exit: hide it so the real error shows
        err = [ln for ln in r.stderr.strip().splitlines() if "nanobind" not in ln and "leaked" not in ln]
        print("      " + "\n      ".join(err[-15:] or ["(sin mensaje de error; salida del test:)"] + r.stdout.strip().splitlines()[-5:]))
    if f or crashed:
        failed_suites.append(path)
print(f"\nTotal: {total_pass} PASS, {total_fail} FAIL")
sys.exit(1 if failed_suites else 0)
