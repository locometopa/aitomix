"""Progressive loading: a song from the analysis index starts after its first seconds
(app/audio_engine.py decode_progressive / analyse_progressive, app/deckload.py).
Run from the repo root: python tests/test_progressive_load.py"""
import os
import sys
import tempfile
import threading
import time

os.environ["APPDATA"] = tempfile.mkdtemp(prefix="aitomix_test_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.getcwd(), "app"))
import av  # noqa: E402
import numpy as np  # noqa: E402
import audio_engine as ae  # noqa: E402
from audio_engine import SAMPLE_RATE as SR  # noqa: E402
import deckload  # noqa: E402

ok = lambda c, m: print(("PASS " if c else "FAIL ") + m, flush=True)
base = os.environ["APPDATA"]


def make(name, codec, fmt, layout, rate, seconds, mono=False):
    """A song with a beat: 0.2 s kicks every 0.5 s over a tone."""
    t = np.arange(int(rate * seconds)) / rate
    x = 0.3 * np.sin(2 * np.pi * 220 * t) + 0.6 * ((t % 0.5) < 0.05) * np.sin(2 * np.pi * 60 * t)
    x = x.astype(np.float32)
    path = os.path.join(base, name)
    out = av.open(path, "w")
    s = out.add_stream(codec, rate=rate)
    s.layout = layout
    chans = 1 if layout == "mono" else 2
    data = np.stack([x] * chans)
    if fmt == "s16":
        data = (data * 32767).astype(np.int16).T.reshape(1, -1)
    for i in range(0, data.shape[1], 1152 * 20):
        blk = np.ascontiguousarray(data[:, i:i + 1152 * 20])
        f = av.AudioFrame.from_ndarray(blk, format=fmt, layout=layout)
        f.sample_rate = rate
        for p in s.encode(f):
            out.mux(p)
    for p in s.encode(None):
        out.mux(p)
    out.close()
    return path


mp3 = make("Artist - Long song.mp3", "mp3", "fltp", "stereo", 44100, 40)
wav = make("Artist - Pcm song.wav", "pcm_s16le", "s16", "stereo", 48000, 20)
short = make("Short.mp3", "mp3", "fltp", "stereo", 44100, 3)

# ---- decode_progressive: same audio as decode_audio_file, but it can start early ----
full, fmeta = ae.decode_audio_file(mp3)
seen = []


def ready(view, meta):
    seen.append((len(view), float(np.abs(view[: 5 * SR]).max()), float(np.abs(view[-3 * SR:]).max()), dict(meta)))


samples, meta, called = ae.decode_progressive(mp3, len(full), ready)
ok(called and len(seen) == 1, "early callback fires once")
ok(seen[0][0] == len(full), "the early view already has the song's final length")
ok(seen[0][1] > 0.05, "…with the first seconds really in it")
ok(seen[0][2] == 0.0, "…and the end still silent (it was called before the decode finished)")
ok(len(samples) == len(full) and samples.dtype == np.float32 and samples.flags["C_CONTIGUOUS"],
   "final: exact length, float32, contiguous")
ok(np.array_equal(samples, full), "final audio identical to decode_audio_file")
ok(meta["title"] == fmeta["title"] and meta["author"] == fmeta["author"] == "Artist", "title and artist from the file name")

wfull, _ = ae.decode_audio_file(wav)
ws, _, wc = ae.decode_progressive(wav, len(wfull), lambda v, m: None)
ok(wc and np.array_equal(ws, wfull), "WAV 48 kHz (resampled): identical too")

seen.clear()
ss, _, sc = ae.decode_progressive(short, 3 * SR, ready)
ok(not sc and not seen and len(ss) > 2 * SR, "a song shorter than the first chunk: no early call, still decoded")

try:
    ae.decode_progressive(mp3, 3 * SR, lambda v, m: None)
    ok(False, "a song longer than announced (after starting) raises")
except ae._Overflow:
    ok(True, "a song longer than announced (after starting) raises")

grown, _, gc = ae.decode_progressive(short, SR // 2, lambda v, m: None, first_sec=60.0)
ok(not gc and np.array_equal(grown, ae.decode_audio_file(short)[0]), "a short estimate before starting just grows the buffer")

try:
    ae.decode_progressive(mp3, len(full), lambda v, m: None, cancelled=lambda: True)
    ok(False, "cancel stops the decode")
except ae.LoadCancelled:
    ok(True, "cancel stops the decode")
try:
    ae.decode_progressive(os.path.join(base, "nope.mp3"), SR, lambda v, m: None)
    ok(False, "missing file raises")
except RuntimeError:
    ok(True, "missing file raises")

# ---- analyse_progressive ----
got = []
a1 = ae.analyse_progressive(mp3, got.append)
ok(not got and a1["bpm"] > 0, "unknown song: analysed normally (no early call) and saved to the index")
got.clear()
a2 = ae.analyse_progressive(mp3, got.append)
ok(len(got) == 1 and got[0]["bpm"] == a1["bpm"] and len(got[0]["wave"]) == len(a1["wave"]), "indexed song: early call with its stored analysis")
ok(np.array_equal(a2["samples"], a1["samples"]), "indexed song: final audio identical to a normal load")
ok(np.allclose(a2["wave"], a1["wave"], atol=2e-3) and np.array_equal(a2["env"], a1["env"]) and a2["key"] == a1["key"],
   "indexed song: waveform, envelope and key come from the index")
ok(got[0]["path"] == mp3 and got[0]["meta"]["title"] == "Long song", "early dict has path and meta")

# ---- DeckLoader ----
events, lock, evt = [], threading.Lock(), threading.Event()


def deliver(kind, chan, seq, payload):
    with lock:
        events.append((kind, chan, seq))
    if kind in ("done", "failed"):
        evt.set()


L = deckload.DeckLoader(deliver)
seq = L.start(1, mp3)
ok(evt.wait(60), "indexed song: loader finishes")
kinds = [k for k, c, s in events]
ok(kinds == ["partial", "done"] and all(s == seq and c == 1 for k, c, s in events), f"order partial -> done, same request ({kinds})")

events.clear(); evt.clear()
L.start(2, os.path.join(base, "missing.mp3"))
ok(evt.wait(30) and events[0][0] == "failed", "missing file: reported as failed")

events.clear(); evt.clear()
s1 = L.start(1, mp3)
s2 = L.start(1, wav)
ok(s2 == s1 + 1 and evt.wait(60), "second load for the same deck")
time.sleep(0.5)
with lock:
    ok(all(s == s2 for k, c, s in events) and [k for k, c, s in events].count("done") == 1,
       f"the older load delivers nothing once a newer one started ({[(k, s) for k, c, s in events]})")

events.clear(); evt.clear()
s3 = L.start(1, mp3)
L.cancel(1)
time.sleep(1.5)
with lock:
    ok(not events, "cancel(): nothing delivered")
