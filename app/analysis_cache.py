"""Analysis index of the library, in SQLite.

Loading a song means decoding it (needed: it is what gets played) and then analysing it:
BPM / first beat, auto-gain, rhythm envelope, 3-band waveform and musical key. The analysis is
the slow part and only depends on the file, so it is kept here. "Analizar todo" fills the index
for the whole library in the background; a song loaded on a deck that is not in it yet is added
on the spot. Next time the same file (same path, size and modification time) is loaded, only
the decode runs.

One index PER DISK (estilo VirtualDJ): songs on the system disk use the central index at
%APPDATA%/AITOMIX/analysis.db; songs on any other disk use an index stored on that disk itself
(<raiz del disco>/.aitomix/index.db), so if you plug the disk into another PC its songs are
already analysed. A read-only disk (CD, etc.) falls back to the central index.

Bump VERSION whenever analyze_track / compute_wave_bands / detect_key change what they return.
"""
import os
import sqlite3
import threading
import time
import zlib

import numpy as np

from paths import user_data_dir

VERSION = 1
LIMIT_BYTES = 500 * 1024 * 1024        # least-recently-used songs are dropped past this (por disco)
_TRIM_EVERY = 50                       # saves between size checks

_SCHEMA = """
CREATE TABLE IF NOT EXISTS songs (
    path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, version INTEGER,
    bpm REAL, first_beat REAL, auto_gain REAL, key TEXT, key_name TEXT,
    env BLOB, wave BLOB, used REAL
)"""


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _stamp(path: str):
    try:
        st = os.stat(path)
        return st.st_size, int(st.st_mtime)
    except OSError:
        return None


def _drive_root(path: str) -> str:
    """Raiz del disco de un path: 'D:\\' en Windows, '\\\\servidor\\recurso\\' en red, '' si no hay (POSIX)."""
    drive, _ = os.path.splitdrive(os.path.abspath(path))
    return drive + os.sep if drive else ""


class _Store:
    """Un unico archivo de indice SQLite. Toda la logica de una base vive aqui."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._lock = threading.Lock()
        self._saves = 0
        self._db: sqlite3.Connection | None = None
        self._touched: dict[str, float] = {}      # 'last used' marks, written with the next save

    # ---- connection (lazy; a damaged file is set aside and started again) ----
    def _conn(self) -> sqlite3.Connection:
        if self._db is None:
            os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
            for attempt in (0, 1):
                try:
                    db = sqlite3.connect(self.db_path, timeout=10, check_same_thread=False)
                    try:                      # no waiting for the disk on every write (a hard disk made each load slow)
                        db.execute("PRAGMA synchronous=OFF")      # a cache: if it ever breaks it is rebuilt
                    except sqlite3.Error:
                        pass
                    db.execute(_SCHEMA)
                    db.execute("SELECT COUNT(*) FROM songs").fetchone()
                    self._db = db
                    break
                except sqlite3.DatabaseError:
                    try:
                        db.close()
                    except Exception:
                        pass
                    if attempt:
                        raise
                    try:
                        os.replace(self.db_path, self.db_path + ".corrupt")
                    except OSError:
                        os.remove(self.db_path)
        return self._db

    def _row(self, path: str, cols: str):
        st = _stamp(path)
        if st is None:
            return None
        row = self._conn().execute(
            f"SELECT {cols} FROM songs WHERE path=? AND size=? AND mtime=? AND version=?",
            (_norm(path), st[0], st[1], VERSION)).fetchone()
        return row

    def has(self, path: str) -> bool:
        try:
            with self._lock:
                return self._row(path, "1") is not None
        except sqlite3.Error:
            return False

    def info(self, path: str):
        try:
            with self._lock:
                row = self._row(path, "bpm, key")
            return (float(row[0]), row[1] or "") if row else None
        except sqlite3.Error:
            return None

    def load(self, path: str):
        try:
            with self._lock:
                row = self._row(path, "bpm, first_beat, auto_gain, key, key_name, env, wave")
                if row is None:
                    return None
                self._touched[_norm(path)] = time.time()      # no disk write on a load
            bpm, fb, ag, key, key_name, env, wave = row
            return {
                "bpm": float(bpm), "first_beat": float(fb), "auto_gain": float(ag),
                "env": np.frombuffer(zlib.decompress(env), dtype=np.float32).copy(),
                "wave": np.frombuffer(zlib.decompress(wave), dtype=np.float16).astype(np.float32).reshape(-1, 3),
                "key": key or "", "key_name": key_name or "",
            }
        except Exception:                    # damaged row / old format: just re-analyse
            return None

    def save(self, path: str, a: dict):
        st = _stamp(path)
        if st is None:
            return
        try:
            env = zlib.compress(np.asarray(a["env"], dtype=np.float32).tobytes(), 3)
            wave = zlib.compress(np.asarray(a["wave"], dtype=np.float16).tobytes(), 3)
            with self._lock:
                db = self._conn()
                self._flush_touched_locked(db)
                db.execute(
                    "INSERT OR REPLACE INTO songs (path, size, mtime, version, bpm, first_beat, auto_gain,"
                    " key, key_name, env, wave, used) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (_norm(path), st[0], st[1], VERSION, float(a["bpm"]), float(a["first_beat"]),
                     float(a["auto_gain"]), a["key"] or "", a["key_name"] or "", env, wave, time.time()))
                db.commit()
                self._saves += 1
                if self._saves % _TRIM_EVERY == 1:
                    self._trim_locked(LIMIT_BYTES)
        except Exception:
            pass

    def _flush_touched_locked(self, db):
        if self._touched:
            db.executemany("UPDATE songs SET used=? WHERE path=?", [(t, p) for p, t in self._touched.items()])
            self._touched.clear()

    def _trim_locked(self, limit: int):
        db = self._conn()
        self._flush_touched_locked(db)
        total = db.execute("SELECT COALESCE(SUM(LENGTH(env) + LENGTH(wave)), 0) FROM songs").fetchone()[0]
        if total <= limit:
            return
        for path, size in db.execute(
                "SELECT path, LENGTH(env) + LENGTH(wave) FROM songs ORDER BY used ASC").fetchall():
            if total <= limit:
                break
            db.execute("DELETE FROM songs WHERE path=?", (path,))
            total -= size
        db.commit()

    def trim(self, limit: int = LIMIT_BYTES):
        try:
            with self._lock:
                self._trim_locked(limit)
        except sqlite3.Error:
            pass

    def count(self) -> int:
        try:
            with self._lock:
                return self._conn().execute("SELECT COUNT(*) FROM songs").fetchone()[0]
        except sqlite3.Error:
            return 0

    def close(self):
        with self._lock:
            if self._db is not None:
                try:
                    self._flush_touched_locked(self._db)
                    self._db.commit()
                    self._db.close()
                finally:
                    self._db = None


class AnalysisCache:
    """Enruta cada cancion al indice de su disco; el disco del sistema usa el indice central."""

    def __init__(self, db_path: str | None = None):
        self.db_path = db_path or os.path.join(user_data_dir(), "analysis.db")
        self._central = _Store(self.db_path)
        self._central_drive = os.path.normcase(_drive_root(self.db_path))
        self._disks: dict[str, _Store] = {}
        self._dlock = threading.Lock()

    def _store_for(self, path: str) -> _Store:
        root = _drive_root(path)
        if not root or os.path.normcase(root) == self._central_drive:
            return self._central
        key = os.path.normcase(root)
        with self._dlock:
            st = self._disks.get(key)
            if st is None:
                folder = os.path.join(root, ".aitomix")
                try:
                    os.makedirs(folder, exist_ok=True)
                    st = _Store(os.path.join(folder, "index.db"))
                except OSError:
                    st = self._central        # disco de solo lectura (CD, etc.): usa el central
                self._disks[key] = st
            return st

    def _stores(self):
        """Todos los indices abiertos, sin duplicar el central si algun disco cayo en el."""
        seen = {id(self._central): self._central}
        with self._dlock:
            for st in self._disks.values():
                seen[id(st)] = st
        return list(seen.values())

    def has(self, path: str) -> bool:
        st = self._store_for(path)
        if st.has(path):
            return True
        return st is not self._central and self._central.has(path)

    def info(self, path: str):
        st = self._store_for(path)
        r = st.info(path)
        if r is None and st is not self._central:
            r = self._central.info(path)
        return r

    def load(self, path: str):
        st = self._store_for(path)
        r = st.load(path)
        if r is None and st is not self._central:
            r = self._central.load(path)        # por si se analizo antes con el indice central
        return r

    def save(self, path: str, a: dict):
        self._store_for(path).save(path, a)

    def trim(self, limit: int = LIMIT_BYTES):
        for st in self._stores():
            st.trim(limit)

    def count(self) -> int:
        return sum(st.count() for st in self._stores())

    def close(self):
        for st in self._stores():
            st.close()


_cache: AnalysisCache | None = None
_cache_lock = threading.Lock()


def get() -> AnalysisCache:
    global _cache
    with _cache_lock:
        if _cache is None:
            _cache = AnalysisCache()
        return _cache
