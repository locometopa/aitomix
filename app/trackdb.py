"""Per-song memory: hot cues, cue point, last loop, beat grid (BPM + first beat) and key,
kept in %APPDATA%\\AITOMIX\\tracks.json and restored the next time the song is loaded.

Files are keyed by their normalised path and only restored if size + date still match
(a different file with the same name doesn't inherit someone else's cues). Online songs
(youtube:..., soundcloud:...) are keyed by that path.
"""
import json
import os
import threading
import time

from paths import user_data_dir

SR = 44100


def _stamp(path: str):
    try:
        st = os.stat(path)
        return [st.st_size, int(st.st_mtime)]
    except OSError:
        return None


def _key(path: str) -> str:
    return path if ":" in path[2:] or not os.path.isabs(path) else os.path.normcase(os.path.abspath(path))


class TrackDB:
    def __init__(self, file: str | None = None):
        self.file = file or os.path.join(user_data_dir(), "tracks.json")
        self._lock = threading.Lock()
        self._dirty = False
        self._last: dict = {}                # deck -> (path, snapshot) it last wrote or was loaded with
        try:
            with open(self.file, encoding="utf-8") as f:
                self.data: dict = json.load(f)
        except (OSError, ValueError):
            self.data = {}

    def get(self, path: str) -> dict | None:
        if not path:
            return None
        with self._lock:
            e = self.data.get(_key(path))
        if not e:
            return None
        if e.get("stamp") is not None and e.get("stamp") != _stamp(path):
            return None                       # the file changed: its old cues don't apply
        return e

    def snapshot(self, d) -> dict | None:
        if d.samples is None or not getattr(d, "path", ""):
            return None
        snap = {
            "hotcues": [None if h is None else round(h / SR, 4) for h in d.hotcues],
            "cue": round(d.cue_pos / SR, 4),
            "bpm": round(float(d.bpm), 3),
            "first_beat": round(float(d.first_beat_sec), 4),
            "key": getattr(d, "key", ""),
        }
        loop = getattr(d, "saved_loop", None)
        if d.loop_beats and d.loop_end > d.loop_start:
            loop = [round(d.loop_start / SR, 4), int(d.loop_beats)]
        if loop:
            snap["loop"] = list(loop)
        return snap

    def remember(self, d) -> bool:
        """Stores the deck's song state; True if anything changed. A deck only writes when
        its own state changed since it last wrote (or loaded the song): with the same song
        on both decks, the idle one never overwrites the other's cues."""
        snap = self.snapshot(d)
        if snap is None:
            return False
        k = _key(d.path)
        deck_id = getattr(d, "chan", id(d))
        if self._last.get(deck_id) == (k, snap):
            return False
        self._last[deck_id] = (k, dict(snap))
        snap["stamp"] = _stamp(d.path)
        with self._lock:
            if self.data.get(k) == snap:
                return False
            snap["seen"] = int(time.time())
            self.data[k] = snap
            self._dirty = True
        return True

    def apply(self, d) -> bool:
        """Restores a song's saved state on the deck that just loaded it."""
        e = self.get(getattr(d, "path", ""))
        if not e or d.samples is None:
            return False
        n = len(d.samples)
        with d.lock:
            hc = e.get("hotcues") or []
            d.hotcues = [None if (i >= len(hc) or hc[i] is None or hc[i] * SR >= n) else hc[i] * SR
                         for i in range(len(d.hotcues))]
            if e.get("cue") is not None and e["cue"] * SR < n:
                d.cue_pos = e["cue"] * SR
            if e.get("bpm", 0) > 0:
                d.bpm = float(e["bpm"])
                d.first_beat_sec = float(e.get("first_beat", d.first_beat_sec))
            if e.get("key"):
                d.key = e["key"]
            d.saved_loop = tuple(e["loop"]) if e.get("loop") else None
        snap = self.snapshot(d)
        if snap is not None:
            self._last[getattr(d, "chan", id(d))] = (_key(d.path), snap)   # just loaded: nothing to write yet
        return True

    def save(self, force: bool = False):
        with self._lock:
            if not (self._dirty or force):
                return
            data = dict(self.data)
            self._dirty = False
        try:
            os.makedirs(os.path.dirname(self.file), exist_ok=True)
            tmp = self.file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, self.file)
        except OSError:
            pass
