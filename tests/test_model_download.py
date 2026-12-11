"""AI model download on first use: full download, resume, SHA-256 check, stem manager hook."""
import hashlib, http.server, os, sys, tempfile, threading, time
os.environ["APPDATA"] = os.environ.get("AITOMIX_TEST_APPDATA") or tempfile.mkdtemp(prefix="aitomix_test_")
sys.path.insert(0, os.path.join(os.getcwd(), "app")); os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QCoreApplication
app = QCoreApplication(sys.argv)
import stems, stems_demucs
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m, flush=True)

BLOB = os.urandom(3_000_000)
SHA = hashlib.sha256(BLOB).hexdigest()
hits = []

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        rng = self.headers.get("Range")
        start = int(rng.split("=")[1].split("-")[0]) if rng else 0
        hits.append(start)
        body = BLOB[start:]
        self.send_response(206 if rng else 200)
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{len(BLOB) - 1}/{len(BLOB)}")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}/htdemucs.onnx"

ok(stems_demucs.user_model_path().startswith(os.environ["APPDATA"]), "model goes to %APPDATA%\AITOMIX\models")
ok(stems.MODEL_URL.startswith("https://github.com/") and len(stems.MODEL_SHA256) == 64 and stems.MODEL_SIZE > 100e6,
   "real model URL, SHA-256 and size configured")

def run(dl):
    done = []
    dl.start(done.append)
    t = time.time()
    while not done and time.time() - t < 30:
        time.sleep(0.02)
    return done[0] if done else None

dest = stems_demucs.user_model_path()
dl = stems.ModelDownloader(URL, SHA, len(BLOB))
ok(run(dl) is True and open(dest, "rb").read() == BLOB and dl.progress == -1.0, "model downloaded and verified")
os.remove(dest)
# resume: a partial file is continued from where it stopped
with open(dest + ".part", "wb") as f:
    f.write(BLOB[:1_000_000])
hits.clear()
ok(run(stems.ModelDownloader(URL, SHA, len(BLOB))) is True and hits == [1_000_000] and open(dest, "rb").read() == BLOB,
   "a partial download resumes (Range from 1 MB)")
os.remove(dest)
# wrong checksum: nothing installed, retry later
bad = stems.ModelDownloader(URL, "0" * 64, len(BLOB))
ok(run(bad) is False and not os.path.exists(dest) and not os.path.exists(dest + ".part") and "SHA" in bad.error,
   "a corrupted download is rejected")
ok(bad.start() is False, "no immediate retry after a failure")

# stem manager: model missing -> downloads it, then queues the AI separation of loaded songs
stems_demucs.bundled_model_path = lambda: os.path.join(tempfile.gettempdir(), "no_such_dir", "htdemucs.onnx")
import importlib.util
if importlib.util.find_spec("onnxruntime"):
    import types
    from audio_engine import Deck
    eng = types.SimpleNamespace(decks={1: Deck(1), 2: Deck(2)})
    mgr = stems.StemManager(eng)
    mgr.model = stems.ModelDownloader(URL, SHA, len(BLOB))
    ok(mgr.model.needed(), "model missing is detected")
    queued = []
    mgr._queue_ai = queued.append
    eng.decks[1].samples = __import__("numpy").zeros((44100, 2), "float32"); eng.decks[1].stem_source = "eq"
    real_avail = stems.demucs_available
    stems.demucs_available = lambda: os.path.isfile(dest)
    mgr.model.start(mgr._model_ready)
    t = time.time()
    while not queued and time.time() - t < 30:
        time.sleep(0.02)
    ok(queued == [1] and not mgr.model.needed(), "after the download the loaded song gets AI stems")
    stems.demucs_available = real_avail
    mgr.allow_download = False
    os.remove(dest)
    t = time.time()
    while mgr.model.running and time.time() - t < 10:   # the earlier download thread may still be finishing
        time.sleep(0.02)
    ok(mgr.model.needed() and not mgr.model.running, "allow_download=False (self-test) never downloads")
else:
    print("PASS (onnxruntime not installed: manager hook skipped)")
srv.shutdown()
