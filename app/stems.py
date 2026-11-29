"""Stem separation jobs for the decks.

When a track is loaded:
  1. instant approximate stems (audio_engine.compute_eq_stems, ~1-3 s in the background)
  2. then, if the Demucs model is available, the real AI stems: from the disk cache when the
     track was separated before, otherwise separated in the background (deck.stem_progress
     shows the progress) and cached as FLAC in %APPDATA%\\AITOMIX\\stems.
The deck keeps playing normally the whole time; stems switch over seamlessly.
"""
import hashlib
import os
import sys
import threading
import time

import numpy as np
from PySide6.QtCore import QObject, Signal

from audio_engine import SAMPLE_RATE, compute_eq_stems, decode_audio_file, is_stream_path
from paths import user_data_dir

CACHE_LIMIT_BYTES = 3 * 1024 ** 3      # stems cache size kept on disk (oldest dropped first)
_CACHE_STEMS = ("drums", "bass", "vocals")
MODEL_TAG = "htdemucs-v1"


def _below_normal_priority():
    if os.name == "nt":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.SetThreadPriority(k32.GetCurrentThread(), -1)  # THREAD_PRIORITY_BELOW_NORMAL
        except (OSError, AttributeError):
            pass


def _chunked_copy(dst: np.ndarray, src: np.ndarray, step: int = 1 << 18):
    """Copies a large array in pieces, letting the audio thread take the GIL in between."""
    n = len(src) if src.ndim == 2 else src.shape[1]
    for i in range(0, n, step):
        if src.ndim == 2:
            dst[i:i + step] = src[i:i + step]
        else:
            dst[:, i:i + step] = src[:, i:i + step]
        time.sleep(0)


def demucs_available() -> bool:
    """Model file present and onnxruntime installed, WITHOUT importing onnxruntime here
    (loading its DLLs holds the GIL ~50 ms; only the worker process loads it)."""
    import importlib.util
    try:
        import stems_demucs
        if getattr(stems_demucs, "__file__", None) is None:  # stand-in module (tests)
            return stems_demucs.is_available()
        return importlib.util.find_spec("onnxruntime") is not None and os.path.isfile(stems_demucs.model_path())
    except Exception:
        return False


class StemCache:
    def __init__(self, root: str | None = None):
        self.root = root or os.path.join(user_data_dir(), "stems")

    def key(self, path: str) -> str:
        try:
            st = os.stat(path)
            ident = f"{os.path.normcase(os.path.abspath(path))}|{st.st_size}|{int(st.st_mtime)}|{MODEL_TAG}"
        except OSError:
            ident = f"{path}|{MODEL_TAG}"
        return hashlib.sha1(ident.encode("utf-8")).hexdigest()

    def _dir(self, path: str) -> str:
        return os.path.join(self.root, self.key(path))

    def load(self, path: str, n: int) -> np.ndarray | None:
        d = self._dir(path)
        files = [os.path.join(d, f"{s}.flac") for s in _CACHE_STEMS]
        if not all(os.path.isfile(f) for f in files):
            return None
        out = np.zeros((3, n, 2), dtype=np.float16)
        try:
            for k, f in enumerate(files):
                x, _ = decode_audio_file(f)
                m = min(n, len(x))
                out[k, :m] = x[:m]
            os.utime(d)  # LRU: mark as recently used
        except (RuntimeError, OSError):
            return None
        return out

    def save(self, path: str, stems: np.ndarray):
        import av

        d = self._dir(path)
        tmp = d + ".tmp"
        os.makedirs(tmp, exist_ok=True)
        try:
            for k, name in enumerate(_CACHE_STEMS):
                pcm = np.clip(stems[k].astype(np.float32), -1.0, 1.0)
                pcm = (pcm * 32767.0).astype(np.int16)
                with av.open(os.path.join(tmp, f"{name}.flac"), "w", format="flac") as c:
                    st = c.add_stream("flac", rate=SAMPLE_RATE, layout="stereo")
                    st.format = "s16"
                    step = SAMPLE_RATE
                    for i in range(0, len(pcm), step):
                        block = np.ascontiguousarray(pcm[i:i + step]).reshape(1, -1)
                        fr = av.AudioFrame.from_ndarray(block, format="s16", layout="stereo")
                        fr.sample_rate = SAMPLE_RATE
                        for pkt in st.encode(fr):
                            c.mux(pkt)
                    for pkt in st.encode(None):
                        c.mux(pkt)
            if os.path.isdir(d):
                import shutil
                shutil.rmtree(d, ignore_errors=True)
            os.replace(tmp, d)
        except Exception:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
            return
        self.trim()

    def trim(self, limit: int = CACHE_LIMIT_BYTES):
        if not os.path.isdir(self.root):
            return
        entries = []
        for name in os.listdir(self.root):
            p = os.path.join(self.root, name)
            if os.path.isdir(p):
                size = sum(os.path.getsize(os.path.join(p, f)) for f in os.listdir(p))
                entries.append((os.path.getmtime(p), size, p))
        total = sum(e[1] for e in entries)
        import shutil
        for _, size, p in sorted(entries):
            if total <= limit:
                break
            shutil.rmtree(p, ignore_errors=True)
            total -= size


# AI model: not in the installer (174 MB); downloaded once on first use, checked by size + SHA-256
MODEL_URL = "https://github.com/locometopa/aitomix/releases/download/models-v1/htdemucs.onnx"
MODEL_SHA256 = "cc5927868b7fb8a843a9845ff7d2ff43673b452976d0fd8ec7e0ac1052fb4369"
MODEL_SIZE = 174264932
MODEL_RETRY_SEC = 600


class ModelDownloader:
    """Downloads the Demucs model to %APPDATA%/AITOMIX/models in the background
    (resumes a partial download, verifies it, then moves it into place)."""

    def __init__(self, url: str = MODEL_URL, sha256: str = MODEL_SHA256, size: int = MODEL_SIZE):
        self.url, self.sha256, self.size = url, sha256, size
        self.progress = -1.0          # 0..1 while downloading, else -1
        self.error = ""
        self._thread = None
        self._failed_at = 0.0

    def target(self) -> str:
        import stems_demucs
        return stems_demucs.user_model_path()

    def needed(self) -> bool:
        import importlib.util
        try:
            import stems_demucs
            if getattr(stems_demucs, "__file__", None) is None:   # stand-in module (tests)
                return False
            return importlib.util.find_spec("onnxruntime") is not None and not os.path.isfile(stems_demucs.model_path())
        except Exception:
            return False

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, on_done=None) -> bool:
        if self.running or time.time() - self._failed_at < MODEL_RETRY_SEC:
            return False
        self._thread = threading.Thread(target=self._run, args=(on_done,), name="stems-model-download", daemon=True)
        self._thread.start()
        return True

    def _run(self, on_done):
        import urllib.request
        dest = self.target()
        part = dest + ".part"
        ok = False
        try:
            _below_normal_priority()
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            have = os.path.getsize(part) if os.path.isfile(part) else 0
            if have > self.size:
                os.remove(part)
                have = 0
            self.progress = have / self.size
            if have < self.size:
                req = urllib.request.Request(self.url, headers={"User-Agent": "AITOMIX", "Range": f"bytes={have}-"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    if have and r.status != 206:     # server ignored the range: start over
                        have = 0
                    with open(part, "ab" if have else "wb") as f:
                        while True:
                            block = r.read(1 << 20)
                            if not block:
                                break
                            f.write(block)
                            have += len(block)
                            self.progress = min(1.0, have / self.size)
            h = hashlib.sha256()
            with open(part, "rb") as f:
                for block in iter(lambda: f.read(1 << 22), b""):
                    h.update(block)
            if os.path.getsize(part) != self.size or h.hexdigest() != self.sha256:
                os.remove(part)
                raise RuntimeError("model download corrupted (size/SHA-256 mismatch)")
            os.replace(part, dest)
            self.error = ""
            ok = True
            print("[stems] AI model downloaded")
        except Exception as e:
            self.error = str(e)
            self._failed_at = time.time()
            print(f"[stems] model download failed: {e}")
        finally:
            self.progress = -1.0
        if on_done:
            on_done(ok)


class StemManager(QObject):
    """Runs the stem jobs for both decks. One AI separation at a time (newest load first)."""

    changed = Signal(int)   # deck chan: stems source/progress changed (repaint)
    DEFAULT_USE_PROCESS = True

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.cache = StemCache()
        self.ai_enabled = True
        self.use_gpu = True
        self._sep = None
        self._sep_lock = threading.Lock()
        self._cancel = {1: threading.Event(), 2: threading.Event()}
        self._ai_queue: list[int] = []
        self._ai_cv = threading.Condition()
        self._ai_thread = None
        self.last_error = ""
        self.use_process = self.DEFAULT_USE_PROCESS  # Demucs in a child process (False: in a thread)
        self.provider = ""
        self.device = ""                  # "AMD Radeon RX 7800 XT" / "CPU" once the AI ran
        self._worker = None
        self.model = ModelDownloader()
        self.allow_download = True        # off in the self-test

    # ---- public ----
    def track_loaded(self, chan: int):
        """Call after deck.load(): starts the instant stems, then queues the AI stems."""
        deck = self.engine.decks[chan]
        self._cancel[chan].set()
        self._cancel[chan] = cancel = threading.Event()
        load_id, samples, path = deck.load_id, deck.samples, deck.path
        if samples is None:
            return

        def quick():
            _below_normal_priority()
            # in-memory sources (YouTube) never leave anything on disk: no stem cache
            cached = self.cache.load(path, len(samples)) if self.ai_enabled and not is_stream_path(path) else None
            if cached is not None:
                if deck.set_stems(cached, "ai", load_id):
                    self.changed.emit(chan)
                return
            eq = compute_eq_stems(samples, cancel)
            if eq is not None and not cancel.is_set() and deck.set_stems(eq, "eq", load_id):
                self.changed.emit(chan)
            if self.ai_enabled and not cancel.is_set():
                if demucs_available():
                    self._queue_ai(chan)
                elif self.allow_download and self.model.needed():
                    if self.model.start(self._model_ready):
                        self.changed.emit(chan)

        threading.Thread(target=quick, name=f"stems-eq-{chan}", daemon=True).start()

    def _queue_ai(self, chan: int):
        with self._ai_cv:
            if chan in self._ai_queue:
                self._ai_queue.remove(chan)
            self._ai_queue.insert(0, chan)
            self._ai_cv.notify()
        self._ensure_ai_thread()

    def _model_ready(self, ok: bool):
        """Model download finished: separate the songs already on the decks."""
        for chan, d in self.engine.decks.items():
            if ok and self.ai_enabled and d.samples is not None and d.stem_source == "eq" and demucs_available():
                self._queue_ai(chan)
            self.changed.emit(chan)

    @property
    def download_progress(self) -> float:
        return self.model.progress

    def stop(self):
        for ev in self._cancel.values():
            ev.set()
        with self._ai_cv:
            self._ai_queue.clear()
            self._ai_cv.notify_all()
        self._stop_worker()

    # ---- AI worker ----
    def _ensure_ai_thread(self):
        if self._ai_thread is None or not self._ai_thread.is_alive():
            self._ai_thread = threading.Thread(target=self._ai_loop, name="stems-ai", daemon=True)
            self._ai_thread.start()

    def _separator(self):
        """In-process separator (only used when use_process is False, e.g. by the tests)."""
        with self._sep_lock:
            if self._sep is None:
                import stems_demucs
                threads = max(1, (os.cpu_count() or 4) // 2)
                self._sep = stems_demucs.DemucsSeparator(prefer_gpu=self.use_gpu, num_threads=threads)
            return self._sep

    # ---- Demucs in a child process (never blocks the audio thread on the GIL) ----
    def _start_worker(self):
        import multiprocessing as mp
        import stems_worker

        ctx = mp.get_context("spawn")
        parent, child = ctx.Pipe()
        cancel = ctx.Event()
        threads = max(1, (os.cpu_count() or 4) // 2)
        proc = ctx.Process(target=stems_worker.run, name="aitomix-stems", daemon=True,
                           args=(child, cancel, self.use_gpu, threads, stems_worker.app_dir()))
        # Don't let 'spawn' re-import the parent's main script in the child (it would rebuild the
        # whole UI / re-run a test): the worker only needs stems_worker.
        main_mod = sys.modules.get("__main__")
        saved = getattr(main_mod, "__file__", None)
        try:
            if saved is not None:
                del main_mod.__file__
            proc.start()
        finally:
            if saved is not None:
                main_mod.__file__ = saved
        child.close()
        if not parent.poll(120):
            proc.terminate()
            raise RuntimeError("stems worker did not start")
        msg = parent.recv()
        if msg[0] != "ready":
            proc.join(5)
            raise RuntimeError(msg[1] if len(msg) > 1 else "stems worker failed")
        self.provider = msg[1]
        self.device = msg[2] if len(msg) > 2 else ""
        self._worker = (proc, parent, cancel, self.use_gpu)

    def _stop_worker(self):
        w = getattr(self, "_worker", None)
        self._worker = None
        if w is None:
            return
        proc, conn, cancel, _ = w
        cancel.set()
        try:
            conn.send(("quit",))
        except (OSError, ValueError):
            pass
        proc.join(3)
        if proc.is_alive():
            proc.terminate()

    def _separate_in_process(self, samples, chan, cancel) -> np.ndarray | None:
        from multiprocessing import shared_memory

        w = getattr(self, "_worker", None)
        if w is not None and (not w[0].is_alive() or w[3] != self.use_gpu):
            self._stop_worker()
            w = None
        if w is None:
            self._start_worker()
            w = self._worker
        proc, conn, wcancel, _ = w
        wcancel.clear()
        n = len(samples)
        shm_in = shared_memory.SharedMemory(create=True, size=max(1, n * 2 * 4))
        shm_out = shared_memory.SharedMemory(create=True, size=max(1, n * 2 * 2 * 3))
        try:
            dst = np.ndarray((n, 2), dtype=np.float32, buffer=shm_in.buf)
            _chunked_copy(dst, samples)
            del dst
            conn.send(("job", shm_in.name, n, shm_out.name))
            deck = self.engine.decks[chan]
            while True:
                if cancel.is_set():
                    wcancel.set()
                if conn.poll(0.1):
                    msg = conn.recv()
                    if msg[0] == "progress":
                        deck.stem_progress = msg[1]
                        self.changed.emit(chan)
                    elif msg[0] == "done":
                        if not msg[1]:
                            if msg[2] != "cancelled":
                                self.last_error = msg[2]
                            return None
                        if len(msg) > 4:
                            self.provider, self.device = msg[3], msg[4]
                        break
                elif not proc.is_alive():
                    self._worker = None
                    raise RuntimeError("stems worker exited")
            src = np.ndarray((3, n, 2), dtype=np.float16, buffer=shm_out.buf)
            out = np.empty((3, n, 2), dtype=np.float16)
            _chunked_copy(out, src)
            del src
            return out
        finally:
            shm_in.close(); shm_in.unlink()
            shm_out.close(); shm_out.unlink()

    def _ai_loop(self):
        _below_normal_priority()
        while True:
            with self._ai_cv:
                while not self._ai_queue:
                    if not self._ai_cv.wait(timeout=60):
                        return  # idle: let the thread end (the worker process stays warm)
                chan = self._ai_queue.pop(0)
            deck = self.engine.decks[chan]
            cancel = self._cancel[chan]
            load_id, samples, path = deck.load_id, deck.samples, deck.path
            if samples is None or cancel.is_set():
                continue
            deck.stem_progress = 0.0
            self.changed.emit(chan)
            t0 = time.time()
            stems = None
            try:
                if self.use_process:
                    stems = self._separate_in_process(samples, chan, cancel)
                else:
                    sep = self._separator()

                    def prog(f, chan=chan):
                        deck.stem_progress = float(f)
                        self.changed.emit(chan)

                    res = sep.separate(samples, progress=prog, cancel=cancel)
                    if res is not None:
                        # res: (4, N, 2) drums, bass, other, vocals -> keep drums, bass, vocals
                        stems = np.stack([res[0], res[1], res[3]]).astype(np.float16)
            except Exception as e:  # model missing/broken: keep the quick stems
                self.last_error = str(e)
                stems = None
            if deck.load_id == load_id:
                deck.stem_progress = -1.0
            if stems is None or cancel.is_set():
                self.changed.emit(chan)
                continue
            if deck.set_stems(stems, "ai", load_id):
                self.changed.emit(chan)
            print(f"[stems] deck {chan}: AI stems in {time.time() - t0:.1f} s")
            try:
                if not is_stream_path(path):
                    self.cache.save(path, stems)
            except Exception as e:
                self.last_error = str(e)
