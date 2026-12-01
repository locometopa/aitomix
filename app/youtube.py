"""Online track sources (YouTube, SoundCloud): search, and load a song's audio into
memory, with a disk cache so the same song reloads instantly next time (no yt-dlp, no
re-download) — see CACHE_MAX_BYTES / clear_cache(). Disabled by default (Opciones -> Música online).
SoundCloud songs come as HLS (an init block + ~10 s segments), fetched in parallel and
joined in memory; 30-second previews (paid Go+ songs) are left out.

  search(query)        -> [YtResult]                (blocking: call from a thread)
  fetch(video_id, ...) -> stores the audio in STORE (blocking: call from a thread)
  path_for(id)         -> "youtube:<id>", which audio_engine.decode_audio_file decodes
                          from STORE, so the decks, BPM, waveform and stems work as usual

yt-dlp does the YouTube part. YouTube changes often and yt-dlp follows with new
releases, so when a search/load fails the app fetches the latest yt-dlp wheel from
PyPI (checked against PyPI's SHA-256) into %APPDATA%\\AITOMIX\\yt-dlp and uses it from
then on, before the one bundled with the app.
"""
import collections
import hashlib
import importlib
import importlib.util
import io
import json
import os
import re
import sys
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass

from audio_engine import register_stream_source
from paths import user_data_dir

SCHEME = "youtube"
SC_SCHEME = "soundcloud"
SOURCES = (SCHEME, SC_SCHEME)
HLS_WORKERS = 8
CHUNK = 1 << 20                  # ranged requests: YouTube throttles single long downloads
MAX_DURATION = 30 * 60           # longer videos (mixes, live) are not offered
STORE_MAX_BYTES = 250 << 20      # songs kept in memory (reloads, AutoMix) before the oldest goes
UPDATE_EVERY = 3 * 24 * 3600     # background "is there a newer yt-dlp?" check
PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"

_lock = threading.RLock()        # yt-dlp module swap vs. its use


@dataclass
class YtResult:
    id: str
    title: str
    author: str
    duration: float
    source: str = SCHEME
    url: str = ""                 # web page (context menu "Abrir en ...")

    @property
    def path(self) -> str:
        return path_for(self.id, self.source)


def path_for(video_id: str, source: str = SCHEME) -> str:
    return f"{source}:{video_id}"


def video_id(path: str) -> str:
    """Id of a 'youtube:...' or 'soundcloud:...' path."""
    scheme, sep, rest = (path or "").partition(":")
    return rest if sep and scheme in SOURCES else ""


def source_of(path: str) -> str:
    scheme = (path or "").partition(":")[0]
    return scheme if scheme in SOURCES else ""


def store_key(path: str) -> str:
    """Memory-store key: YouTube ids alone (as before), other sources prefixed."""
    src, vid = source_of(path), video_id(path)
    return vid if src == SCHEME else f"{src}:{vid}"


def in_memory(path: str) -> bool:
    return store_key(path) in STORE


def split_title(title: str, channel: str) -> tuple[str, str]:
    """'Artist - Song (Official Video)' -> ('Song', 'Artist'); else (title, channel)."""
    t = re.sub(r"\s*[\(\[](official|oficial|lyric|video|audio|visuali[sz]er|hd|4k|videoclip)[^\)\]]*[\)\]]",
               "", title or "", flags=re.I).strip()
    if " - " in t:
        a, s = t.split(" - ", 1)
        return s.strip(), a.strip()
    ch = re.sub(r"\s*-\s*Topic$", "", channel or "").strip()
    return t, ch


def fmt_duration(sec: float) -> str:
    sec = int(sec or 0)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


# ---------- songs in memory ----------
class MemoryStore:
    """LRU of encoded audio (a few MB per song) + metadata, by video id."""

    def __init__(self, max_bytes: int = STORE_MAX_BYTES):
        self.max_bytes = max_bytes
        self._items: "collections.OrderedDict[str, tuple[bytes, dict]]" = collections.OrderedDict()
        self._lock = threading.Lock()

    def put(self, vid: str, data: bytes, meta: dict):
        with self._lock:
            self._items[vid] = (data, meta)
            self._items.move_to_end(vid)
            while len(self._items) > 1 and sum(len(d) for d, _ in self._items.values()) > self.max_bytes:
                self._items.popitem(last=False)

    def get(self, vid: str):
        with self._lock:
            item = self._items.get(vid)
            if item is not None:
                self._items.move_to_end(vid)
            return item

    def __contains__(self, vid: str) -> bool:
        with self._lock:
            return vid in self._items

    def clear(self):
        with self._lock:
            self._items.clear()


STORE = MemoryStore()
for _src in SOURCES:
    register_stream_source(_src, lambda path: STORE.get(store_key(path)))


# ---------- Disk cache: keep downloaded audio across sessions (instant reload, no re-download) ----------
CACHE_MAX_BYTES = 2 << 30            # 2 GB of cached online audio before the oldest is dropped
cache_enabled = True                # Opciones can turn this off


def _cache_dir() -> str:
    d = os.path.join(user_data_dir(), "online-cache")
    os.makedirs(d, exist_ok=True)
    return d


def _cache_name(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", key)


def _cache_paths(key: str) -> tuple[str, str]:
    base = os.path.join(_cache_dir(), _cache_name(key))
    return base + ".aud", base + ".json"


def _cache_load(key: str):
    """(data, meta) from disk, or None. Touches the file so the LRU keeps the ones we use."""
    if not cache_enabled:
        return None
    aud, js = _cache_paths(key)
    try:
        if not (os.path.isfile(aud) and os.path.isfile(js)):
            return None
        with open(js, encoding="utf-8") as f:
            meta = json.load(f)
        with open(aud, "rb") as f:
            data = f.read()
        now = time.time()
        os.utime(aud, (now, now))
        return data, meta
    except (OSError, ValueError):
        return None


def _cache_store(key: str, data: bytes, meta: dict):
    if not cache_enabled or not data:
        return
    aud, js = _cache_paths(key)
    try:
        with open(aud + ".tmp", "wb") as f:
            f.write(data)
        os.replace(aud + ".tmp", aud)
        with open(js + ".tmp", "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)
        os.replace(js + ".tmp", js)
        _cache_prune()
    except OSError:
        pass


def _cache_prune():
    try:
        paths = [os.path.join(_cache_dir(), n) for n in os.listdir(_cache_dir()) if n.endswith(".aud")]
        entries = [(os.path.getmtime(p), os.path.getsize(p), p) for p in paths]
    except OSError:
        return
    total = sum(e[1] for e in entries)
    for mtime, size, p in sorted(entries):              # oldest first
        if total <= CACHE_MAX_BYTES:
            break
        for q in (p, p[:-4] + ".json"):
            try:
                os.remove(q)
            except OSError:
                pass
        total -= size


def cache_size_bytes() -> int:
    try:
        return sum(os.path.getsize(os.path.join(_cache_dir(), n))
                   for n in os.listdir(_cache_dir()) if n.endswith(".aud"))
    except OSError:
        return 0


def clear_cache():
    try:
        for n in os.listdir(_cache_dir()):
            if n.endswith((".aud", ".json")):
                try:
                    os.remove(os.path.join(_cache_dir(), n))
                except OSError:
                    pass
    except OSError:
        pass


# ---------- yt-dlp (bundled, or a newer copy in the user folder) ----------
def _ver_tuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4])


def _update_root() -> str:
    return os.path.join(user_data_dir(), "yt-dlp")


_bundled_cache = None


def _bundled_version() -> str:
    """Version of the yt-dlp shipped with the app (read once, before any swap)."""
    global _bundled_cache
    if _bundled_cache is None:
        _bundled_cache = _read_bundled_version()
    return _bundled_cache


def _read_bundled_version() -> str:
    spec = None
    try:
        spec = importlib.util.find_spec("yt_dlp")
    except (ImportError, ValueError):
        pass
    if spec is None or not spec.origin:
        return ""
    try:
        with open(os.path.join(os.path.dirname(spec.origin), "version.py"), encoding="utf-8") as f:
            m = re.search(r"__version__\s*=\s*['\"]([^'\"]+)", f.read())
        return m.group(1) if m else ""
    except OSError:
        return ""


def _user_copies() -> list[tuple[tuple, str]]:
    root = _update_root()
    out = []
    if os.path.isdir(root):
        for name in os.listdir(root):
            d = os.path.join(root, name)
            if os.path.isfile(os.path.join(d, "yt_dlp", "__init__.py")):
                out.append((_ver_tuple(name), d))
    return sorted(out, reverse=True)


_active_dir = None


def _activate_newest():
    """Puts the newest user copy of yt-dlp in front of the bundled one (if newer).
    Only before yt-dlp is first imported: re-importing it in the same process breaks its
    networking (it patches urllib3 at import), so an update is used from the next start."""
    global _active_dir
    if "yt_dlp" in sys.modules:
        return
    _bundled_version()
    copies = _user_copies()
    if not copies or copies[0][0] <= _ver_tuple(_bundled_version()):
        return
    d = copies[0][1]
    if d == _active_dir:
        return
    for old in [p for p in sys.path if p.startswith(_update_root())]:
        sys.path.remove(old)
    sys.path.insert(0, d)
    _active_dir = d


def _ytdlp():
    with _lock:
        _activate_newest()
        return importlib.import_module("yt_dlp")


def available() -> bool:
    try:
        return importlib.util.find_spec("yt_dlp") is not None or bool(_user_copies())
    except (ImportError, ValueError):
        return bool(_user_copies())


def current_version() -> str:
    try:
        return _ytdlp().version.__version__
    except Exception:
        return ""


def update_ytdlp(force: bool = False) -> str | None:
    """Installs the latest yt-dlp from PyPI into the user folder if it is newer than the
    one in use. Returns the new version, or None if nothing changed."""
    root = _update_root()
    stamp = os.path.join(root, "last_check")
    if not force:
        try:
            if time.time() - os.path.getmtime(stamp) < UPDATE_EVERY:
                return None
        except OSError:
            pass
    os.makedirs(root, exist_ok=True)
    with open(stamp, "w") as f:
        f.write(str(time.time()))
    req = urllib.request.Request(PYPI_URL, headers={"User-Agent": "AITOMIX"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    latest = data["info"]["version"]
    newest = max([_ver_tuple(_bundled_version())] + [v for v, _ in _user_copies()])
    if _ver_tuple(latest) <= newest:
        return None
    wheel = next(u for u in data["urls"] if u["packagetype"] == "bdist_wheel" and u["filename"].endswith("py3-none-any.whl"))
    with urllib.request.urlopen(urllib.request.Request(wheel["url"], headers={"User-Agent": "AITOMIX"}), timeout=60) as r:
        blob = r.read()
    if hashlib.sha256(blob).hexdigest() != wheel["digests"]["sha256"]:
        raise RuntimeError("yt-dlp download corrupted (SHA-256 mismatch)")
    dest = os.path.join(root, latest)
    tmp = dest + ".tmp"
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        z.extractall(tmp, [n for n in z.namelist() if n.startswith("yt_dlp/")])
    if os.path.isdir(dest):
        import shutil
        shutil.rmtree(dest, ignore_errors=True)
    os.replace(tmp, dest)
    # keep only the newest copy
    for _, d in _user_copies()[1:]:
        import shutil
        shutil.rmtree(d, ignore_errors=True)
    with _lock:
        _activate_newest()       # used now if yt-dlp was not loaded yet, else from the next start
    return latest


def _with_update_retry(fn):
    """Runs fn(); if yt-dlp fails (YouTube changed), updates yt-dlp once and retries."""
    try:
        return fn()
    except YouTubeError:
        raise
    except Exception as first:
        if isinstance(first, (urllib.error.URLError, TimeoutError)) and not isinstance(first, urllib.error.HTTPError):
            raise YouTubeError("network", str(first)) from first
        try:
            updated = update_ytdlp(force=True)
        except Exception:
            updated = None
        if not updated:
            raise YouTubeError("failed", str(first)) from first
        if os.path.basename(str(_active_dir)) != updated:
            raise YouTubeError("updated", updated) from first   # takes effect after a restart
        return fn()


class YouTubeError(RuntimeError):
    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind          # network / failed / unavailable / updated / cancelled
        self.detail = detail


_BASE_OPTS = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True}


# ---------- search ----------
SC_PREVIEW_SEC = 30.0


def search(query: str, limit: int = 25, source: str = SCHEME) -> list[YtResult]:
    query = (query or "").strip()
    if not query:
        return []
    prefix = "scsearch" if source == SC_SCHEME else "ytsearch"

    def run():
        yt = _ytdlp()
        with yt.YoutubeDL({**_BASE_OPTS, "extract_flat": True}) as y:
            info = y.extract_info(f"{prefix}{int(limit)}:{query}", download=False)
        out = []
        for e in info.get("entries") or []:
            dur = e.get("duration")
            if not e.get("id") or not dur or dur > MAX_DURATION or e.get("live_status") in ("is_live", "is_upcoming"):
                continue
            if source == SC_SCHEME and abs(float(dur) - SC_PREVIEW_SEC) < 0.5:
                continue                      # 30 s preview of a paid (Go+) song
            title, author = split_title(e.get("title", ""), e.get("channel") or e.get("uploader") or "")
            page = e.get("webpage_url") or ""
            if source == SCHEME and not page:
                page = f"https://www.youtube.com/watch?v={e['id']}"
            out.append(YtResult(str(e["id"]), title, author, float(dur), source, page))
        return out

    return _with_update_retry(run)


# ---------- load into memory ----------
def fetch_path(path: str, progress=None, cancel: threading.Event | None = None) -> dict:
    """Loads a 'youtube:...' or 'soundcloud:...' song into memory."""
    if source_of(path) == SC_SCHEME:
        return fetch_soundcloud(video_id(path), progress, cancel)
    return fetch(video_id(path), progress, cancel)


def _get(url: str, headers: dict, timeout: float = 20) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
        return r.read()


def _fetch_hls(url: str, headers: dict, progress=None, cancel=None) -> bytes:
    """Downloads an HLS (VOD) playlist: init segment + media segments, in parallel."""
    from concurrent.futures import ThreadPoolExecutor
    import urllib.parse
    text = _get(url, headers).decode("utf-8", "replace")
    if "#EXT-X-KEY" in text and "METHOD=NONE" not in text:
        raise YouTubeError("unavailable", "encrypted stream")
    init, segs = None, []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-MAP"):
            m = re.search(r'URI="([^"]+)"', line)
            if m:
                init = urllib.parse.urljoin(url, m.group(1))
        elif line and not line.startswith("#"):
            segs.append(urllib.parse.urljoin(url, line))
    if not segs:
        raise YouTubeError("failed", "empty playlist")
    parts: list[bytes | None] = [None] * len(segs)
    done = [0]

    def one(i):
        if cancel is not None and cancel.is_set():
            return
        parts[i] = _get(segs[i], headers)
        done[0] += 1
        if progress:
            progress(done[0] / len(segs))

    with ThreadPoolExecutor(HLS_WORKERS) as ex:
        list(ex.map(one, range(len(segs))))
    if cancel is not None and cancel.is_set():
        raise YouTubeError("cancelled")
    head = _get(init, headers) if init else b""
    return head + b"".join(p for p in parts if p)


def fetch_soundcloud(track_id: str, progress=None, cancel: threading.Event | None = None) -> dict:
    key = f"{SC_SCHEME}:{track_id}"
    item = STORE.get(key)
    if item is not None:
        return item[1]
    cached = _cache_load(key)
    if cached is not None:
        STORE.put(key, cached[0], cached[1])
        if progress:
            progress(1.0)
        return cached[1]

    def info():
        yt = _ytdlp()
        fmt = "hls_aac_160k/hls_aac_96k/http_mp3_1_0/bestaudio[format_id!*=preview]/bestaudio"
        with yt.YoutubeDL({**_BASE_OPTS, "format": fmt}) as y:
            try:
                return y.extract_info(f"https://api.soundcloud.com/tracks/soundcloud%3Atracks%3A{track_id}",
                                      download=False)
            except yt.utils.DownloadError as e:
                raise YouTubeError("unavailable", str(e)) from e

    inf = _with_update_retry(info)
    if "preview" in str(inf.get("format_id", "")):
        raise YouTubeError("preview", "30 s preview only")
    headers = dict(inf.get("http_headers") or {})
    try:
        if str(inf.get("protocol", "")).startswith("m3u8"):
            data = _fetch_hls(inf["url"], headers, progress, cancel)
        else:
            data = _get(inf["url"], headers, 60)
            if progress:
                progress(1.0)
    except urllib.error.HTTPError as e:
        raise YouTubeError("failed", str(e)) from e
    except urllib.error.URLError as e:
        raise YouTubeError("network", str(e)) from e
    title, author = split_title(inf.get("title", ""), inf.get("uploader") or "")
    meta = {"title": title, "author": author, "id": track_id, "duration": inf.get("duration")}
    STORE.put(key, data, meta)
    _cache_store(key, data, meta)                # keep it for next time
    return meta


def fetch(vid: str, progress=None, cancel: threading.Event | None = None) -> dict:
    """Puts the audio of a video in STORE (if not there yet) and returns its metadata.
    progress(fraction) is called as the data arrives."""
    item = STORE.get(vid)
    if item is not None:
        return item[1]

    def info():
        yt = _ytdlp()
        with yt.YoutubeDL({**_BASE_OPTS, "format": "bestaudio[ext=webm]/bestaudio[ext=m4a]/bestaudio"}) as y:
            try:
                return y.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
            except yt.utils.DownloadError as e:
                msg = str(e).lower()
                if any(k in msg for k in ("private", "unavailable", "removed", "age", "sign in", "copyright", "members")):
                    raise YouTubeError("unavailable", str(e)) from e
                raise

    cached = _cache_load(vid)
    if cached is not None:                       # on disk from a previous session: no yt-dlp, no download
        STORE.put(vid, cached[0], cached[1])
        if progress:
            progress(1.0)
        return cached[1]

    inf = _with_update_retry(info)
    url, headers = inf["url"], dict(inf.get("http_headers") or {})
    total = int(inf.get("filesize") or 0)
    buf = bytearray()
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise YouTubeError("cancelled")
            end = len(buf) + CHUNK - 1
            if total:
                if len(buf) >= total:
                    break
                end = min(end, total - 1)
            req = urllib.request.Request(url, headers={**headers, "Range": f"bytes={len(buf)}-{end}"})
            with urllib.request.urlopen(req, timeout=20) as r:
                if not total:
                    m = re.search(r"/(\d+)$", r.headers.get("Content-Range", ""))
                    total = int(m.group(1)) if m else 0
                part = r.read()
            if not part:
                break
            buf += part
            if progress and total:
                progress(min(1.0, len(buf) / total))
            if not total:
                break
    except urllib.error.HTTPError as e:
        if e.code == 416 and buf:
            pass                          # asked past the end: we have it all
        else:
            raise YouTubeError("failed", str(e)) from e
    except urllib.error.URLError as e:
        raise YouTubeError("network", str(e)) from e
    title, author = split_title(inf.get("title", ""), inf.get("channel") or inf.get("uploader") or "")
    if inf.get("track") and inf.get("artist"):
        title, author = inf["track"], inf["artist"]
    meta = {"title": title, "author": author, "id": vid, "duration": inf.get("duration")}
    data = bytes(buf)
    STORE.put(vid, data, meta)
    _cache_store(vid, data, meta)                # keep it for next time
    return meta


def check_for_update_async():
    """Background check for a newer yt-dlp (at most every UPDATE_EVERY)."""
    def run():
        try:
            update_ytdlp()
        except Exception:
            pass
    threading.Thread(target=run, daemon=True, name="ytdlp-update").start()


# ---------- Qt bridge: load in a thread, report to the GUI thread ----------
from PySide6.QtCore import QObject, Signal  # noqa: E402


class Loader(QObject):
    """Fetches songs in background threads, one per deck (a new request cancels the old)."""

    progress = Signal(int, float)        # chan, 0..1
    done = Signal(str, int)              # path, chan
    failed = Signal(str, int, str)       # path, chan, error kind

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancel: dict[int, threading.Event] = {}
        self.pending: dict[int, str] = {}  # chan -> path being loaded

    def load(self, path: str, chan: int):
        old = self._cancel.get(chan)
        if old is not None:
            old.set()
        self._cancel[chan] = cancel = threading.Event()
        self.pending[chan] = path

        def run():
            try:
                fetch_path(path, lambda f: self.progress.emit(chan, f), cancel)
            except YouTubeError as e:
                if e.kind != "cancelled":
                    self.failed.emit(path, chan, e.kind)
                return
            except Exception:
                self.failed.emit(path, chan, "failed")
                return
            if not cancel.is_set():
                self.done.emit(path, chan)

        threading.Thread(target=run, daemon=True, name=f"yt-load-{chan}").start()

    def cancel(self, chan: int):
        ev = self._cancel.pop(chan, None)
        if ev is not None:
            ev.set()
        self.pending.pop(chan, None)


# ---------- Download to a real file (so online favourites are kept on disk) ----------
def guess_ext(data: bytes) -> str:
    """The right extension for the raw audio bytes that STORE holds (so FFmpeg and the
    library recognise the downloaded file)."""
    b = data[:16] if data else b""
    if b[:4] == b"\x1a\x45\xdf\xa3":
        return ".webm"                       # Matroska / WebM (Opus, Vorbis)
    if b[4:8] == b"ftyp":
        return ".m4a"                        # MP4 / M4A (AAC)
    if b[:3] == b"ID3":
        return ".mp3"
    if b[:4] == b"OggS":
        return ".ogg"
    if len(b) >= 2 and b[0] == 0xFF:
        if (b[1] & 0xF6) == 0xF0:            # ADTS AAC (0xFFF1 / 0xFFF9)
            return ".aac"
        if (b[1] & 0xE0) == 0xE0:            # MPEG audio frame sync
            return ".mp3"
    return ".m4a"                            # safe default for YouTube 'bestaudio'


def _safe_name(s: str) -> str:
    s = re.sub(r'[<>:"/\|?*\x00-\x1f]', "_", s or "").strip().strip(". ")
    return s[:120] or "online"


def download_to_file(path: str, dest_dir: str, progress=None, cancel: threading.Event | None = None) -> str:
    """Saves a 'youtube:...' / 'soundcloud:...' song as a real audio file in dest_dir and
    returns its path. Reuses the in-memory / disk cache, so a song already loaded is written
    with no extra network traffic. Blocking: call from a thread."""
    meta = fetch_path(path, progress, cancel)        # ensures the audio is in STORE (and disk cache)
    item = STORE.get(store_key(path))
    if item is None:
        raise YouTubeError("failed", "no audio data")
    data, _m = item
    ext = guess_ext(data)
    author = (meta.get("author") or "").strip()
    title = (meta.get("title") or "online").strip()
    name = _safe_name(f"{author} - {title}" if author else title)
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, name + ext)
    i = 2
    while os.path.exists(dest):
        try:
            if os.path.getsize(dest) == len(data):
                return dest                          # already downloaded
        except OSError:
            pass
        dest = os.path.join(dest_dir, f"{name} ({i}){ext}")
        i += 1
    tmp = dest + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)
    return dest


class Downloader(QObject):
    """Downloads online songs to disk in background threads (one per song)."""

    progress = Signal(str, float)        # online path, 0..1
    done = Signal(str, str)              # online path, saved file
    failed = Signal(str, str)            # online path, error kind

    def __init__(self, dest_dir_fn, parent=None):
        super().__init__(parent)
        self._dest_dir_fn = dest_dir_fn
        self._cancel: dict[str, threading.Event] = {}

    def busy(self, path: str) -> bool:
        ev = self._cancel.get(path)
        return ev is not None and not ev.is_set()

    def download(self, path: str):
        old = self._cancel.get(path)
        if old is not None:
            old.set()
        self._cancel[path] = cancel = threading.Event()
        dest_dir = self._dest_dir_fn()

        def run():
            try:
                f = download_to_file(path, dest_dir, lambda fr: self.progress.emit(path, fr), cancel)
            except YouTubeError as e:
                self._cancel.pop(path, None)
                if e.kind != "cancelled":
                    self.failed.emit(path, e.kind)
                return
            except Exception:
                self._cancel.pop(path, None)
                self.failed.emit(path, "failed")
                return
            self._cancel.pop(path, None)
            if not cancel.is_set():
                self.done.emit(path, f)

        threading.Thread(target=run, daemon=True, name="yt-download").start()
