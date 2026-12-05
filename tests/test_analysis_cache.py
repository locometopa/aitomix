"""Analysis index: one SQLite file for the whole library (app/analysis_cache.py).
Run from the repo root: python tests/test_analysis_cache.py"""
import os
import sys
import tempfile
import threading
import time

os.environ["APPDATA"] = tempfile.mkdtemp(prefix="aitomix_test_")
sys.path.insert(0, os.path.join(os.getcwd(), "app"))
import numpy as np  # noqa: E402
import analysis_cache as ac  # noqa: E402

ok = lambda c, m: print(("PASS " if c else "FAIL ") + m, flush=True)

base = os.environ["APPDATA"]
db_path = os.path.join(base, "analysis.db")
songs = []
for i in range(3):
    p = os.path.join(base, f"song{i}.mp3")
    with open(p, "wb") as f:
        f.write(b"x" * (2000 + i))
    songs.append(p)
a = {"bpm": 126.9, "first_beat": 0.21, "auto_gain": 1.1, "env": np.random.rand(24000).astype(np.float32),
     "wave": np.random.rand(36000, 3).astype(np.float32), "key": "8A", "key_name": "Am"}

c = ac.AnalysisCache(db_path)
ok(c.load(songs[0]) is None and not c.has(songs[0]), "unknown song: miss")
for p in songs:
    c.save(p, a)
ok(os.listdir(base).count("analysis.db") == 1 and not any(n.endswith(".npz") for n in os.listdir(base)),
   "one single index file, no per-song files")
ok(c.count() == 3 and c.has(songs[1]), "three songs in the one index")
h = c.load(songs[0])
ok(h is not None and h["bpm"] == 126.9 and h["key"] == "8A" and h["key_name"] == "Am", "saved values come back")
ok(h["env"].dtype == np.float32 and np.array_equal(h["env"], a["env"]), "envelope identical")
ok(h["wave"].shape == (36000, 3) and float(np.abs(h["wave"] - a["wave"]).max()) < 1e-3, "waveform kept (float16 precision)")
ok(c.info(songs[0]) == (126.9, "8A"), "info(): BPM + key without reading the waveform")
c.close()
c = ac.AnalysisCache(db_path)
ok(c.count() == 3 and c.load(songs[2]) is not None, "survives closing and reopening the app")
c.save(songs[0], dict(a, key="", key_name=""))
ok(c.load(songs[0])["key"] == "", "silent song: empty key round-trips")
t = time.time()
for _ in range(20):
    c.load(songs[1])
ok((time.time() - t) / 20 < 0.05, "a hit loads in well under 50 ms")
os.utime(songs[0], (1, 1))
ok(c.load(songs[0]) is None and not c.has(songs[0]), "file modified: entry no longer applies")
with open(songs[1], "wb") as f:
    f.write(b"y" * 3000)
ok(c.load(songs[1]) is None, "file replaced: miss")
errs = []
def worker(n):
    try:
        for _ in range(15):
            c.save(songs[2], a)
            c.load(songs[2])
            c.has(songs[2])
    except Exception as e:
        errs.append(e)
ts = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
[t.start() for t in ts]
[t.join() for t in ts]
ok(not errs and c.load(songs[2]) is not None, "safe from several threads at once")
c.trim(limit=1)
ok(c.count() == 0, "trim removes the least used songs past the size limit")
c.close()
with open(db_path, "wb") as f:
    f.write(b"this is not a database" * 50)
c = ac.AnalysisCache(db_path)
c.save(songs[2], a)
ok(c.load(songs[2]) is not None and os.path.isfile(db_path + ".corrupt"), "damaged index: set aside and started again")
c.close()
