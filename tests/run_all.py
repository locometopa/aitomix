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


ARGS = sys.argv[1:]
SOLO_RAPIDAS = "--rapidas" in ARGS   # python tests/run_all.py --rapidas  -> salta las lentas
SOLO_LENTAS = "--lentas" in ARGS     # python tests/run_all.py --lentas   -> solo las lentas
ONLY = [a for a in ARGS if not a.startswith("--")]   # tambien filtra por nombre: run_all.py test_youtube
# Suites lentas o sensibles al reloj/red: el vigilante las pasa aparte y se reintentan una vez,
# porque suelen fallar por tiempos o por internet, no por un bug de verdad.
LENTAS = {"test_async_load.py", "test_youtube.py", "test_model_download.py", "test_stems_wave_skins.py"}
def correr(path):
    """Pasa una suite en su propio proceso y devuelve (PASS, [FAIL...], crashed, resultado)."""
    _clear_test_settings()
    env = dict(os.environ, AITOMIX_TEST_APPDATA=tempfile.mkdtemp(prefix="aitomix_test_"), SP=tempfile.gettempdir(),
               PYTHONIOENCODING="utf-8", PYTHONUTF8="1")   # tests print "\u2605" etc.; a pipe defaults to cp1252
    r = subprocess.run([sys.executable, "-u", path], cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    lines = r.stdout.splitlines()
    p = sum(1 for ln in lines if ln.startswith("PASS"))
    f = [ln for ln in lines if ln.startswith("FAIL")]
    return p, f, r.returncode != 0, r


for path in sorted(glob.glob(os.path.join(ROOT, "tests", "test_*.py"))):
    name = os.path.basename(path)
    if ONLY and not any(o in name for o in ONLY):
        continue
    if SOLO_RAPIDAS and name in LENTAS:
        continue
    if SOLO_LENTAS and name not in LENTAS:
        continue
    t_suite = time.time()
    p, f, crashed, r = correr(path)
    if (f or crashed) and name in LENTAS:
        p, f, crashed, r = correr(path)   # reintento unico: puede ser una falsa alarma por tiempos o red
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
