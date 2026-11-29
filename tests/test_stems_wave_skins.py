"""Stems (quick EQ + AI switch-over, cache), the mixing waveform view and the new skins."""
import os, sys, tempfile, threading, time, types
os.environ["APPDATA"] = os.environ.get("AITOMIX_TEST_APPDATA") or tempfile.mkdtemp(prefix="aitomix_test_")
sys.path.insert(0, os.path.join(os.getcwd(), "app")); os.environ["QT_QPA_PLATFORM"] = "offscreen"
import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QSettings, Qt, QPointF, QEvent
from PySide6.QtGui import QColor, QImage, QPainter, QMouseEvent
app = QApplication(sys.argv)
import main
main.SETTINGS_ORG = "AtomixMP3ReplicaTest"
main.INSTANCE_SERVER = "AITOMIX-test-instance"
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).clear()
import audio_engine as ae
import stems as stems_mod
from audio_engine import Deck, SAMPLE_RATE as SR, compute_eq_stems, compute_wave_bands, WAVE_RATE, STEM_KEYS
from waveview import WaveformView
from skin_parser import parse_atomix_skin
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m, flush=True)

ASSETS = os.path.abspath("assets")
SONGS = sorted(os.path.join(ASSETS, "Sample Songs", f) for f in os.listdir(os.path.join(ASSETS, "Sample Songs")))

def pump(sec):
    t = time.time()
    while time.time() - t < sec:
        app.processEvents(); time.sleep(0.01)

# ---------- synthetic track: kick (low), chord (mid, wide stereo), vocal-like tone (centre) ----------
n = SR * 6
t = np.arange(n) / SR
kick = np.zeros(n, np.float32)
for b in range(0, n, SR // 2):
    seg = np.arange(min(4000, n - b)) / SR
    kick[b:b + len(seg)] = np.sin(2 * np.pi * 55 * seg) * np.exp(-seg * 30)
voc = 0.3 * np.sin(2 * np.pi * 440 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
x = np.stack([kick + voc + 0.1 * np.sin(2 * np.pi * 700 * t), kick + voc - 0.1 * np.sin(2 * np.pi * 700 * t)], 1).astype(np.float32)

w = compute_wave_bands(x)
ok(w.shape == (n // (SR // WAVE_RATE), 3) and w.min() >= 0 and w.max() <= 1.0, f"waveform bands {w.shape}")
beat_cols = np.arange(0, len(w), WAVE_RATE // 2)
ok(w[beat_cols + 1, 0].mean() > 3 * w[beat_cols + WAVE_RATE // 4, 0].mean(), "low band peaks on the kicks")

t0 = time.time(); st = compute_eq_stems(x); dt = time.time() - t0
ok(st.shape == (3, n, 2) and st.dtype == np.float16, f"quick stems shape/dtype ({dt:.2f} s for 6 s)")
rms = lambda a: float(np.sqrt(np.mean(np.asarray(a, np.float32) ** 2)))
ok(rms(st[1]) > 0.5 * rms(kick) * 0.5, "bass stem carries the low end")
ok(rms(st[2]) > 0.3 * rms(voc), "vocal stem catches the centred tone")
ev = threading.Event(); ev.set()
ok(compute_eq_stems(x, ev) is None, "quick stems can be cancelled")

# ---------- deck mixing ----------
d = Deck(1)
d.samples = x; d.wave = w; d.load_id = 7
ok(not d.set_stems(st, "eq", 6), "stale stems (older load) are ignored")
ok(d.set_stems(st, "eq", 7) and d.stem_source == "eq", "stems installed for the current load")
d.playing = True; d.gain = 0.5; d.level = 1.0
gm = 2.0 ** ((d.gain - 0.5) * 4.0)
out = np.concatenate([d.render(512, 0.08, False) for _ in range(8)]) / gm
ok(np.abs(out - x[:4096]).max() < 1e-6, "all stems on = the untouched original")
d.pos = 0.0
d.set_stem("vocals", False)
out = np.concatenate([d.render(512, 0.08, False) for _ in range(8)]) / gm
ref = x[:4096] - st[2, :4096].astype(np.float32)
ok(np.abs(out[2048:] - ref[2048:]).max() < 1e-4, "vocals off: original minus the vocal stem (after a 20 ms ramp)")
ok(np.abs(np.diff(out[:1200, 0])).max() < 0.2, "no click when the stem switches")
for k in STEM_KEYS:
    d.set_stem(k, k == "vocals")
d._stem_cur[:] = d.stem_targets()
d.pos = 0.0
out = d.render(512, 0.08, False) / gm
ok(np.abs(out - st[2, :512].astype(np.float32)).max() < 1e-3, "acapella: only the vocal stem")
for k in STEM_KEYS:
    d.set_stem(k, True)

# ---------- cache ----------
cache = stems_mod.StemCache(tempfile.mkdtemp(prefix="aitomix_stemcache_"))
cache.save(SONGS[0], st)
back = cache.load(SONGS[0], n)
ok(back is not None and np.abs(back.astype(np.float32) - st.astype(np.float32)).max() < 1e-3, "FLAC stem cache round trip")
ok(cache.load(SONGS[1], n) is None, "cache miss for another track")
cache.trim(limit=0)
ok(cache.load(SONGS[0], n) is None, "cache trimmed to its size limit")

# ---------- stem manager: quick stems, then AI stems (fake separator), then cache ----------
calls = []
class FakeSep:
    def __init__(self, prefer_gpu=True, num_threads=None, path=None):
        self.provider = "CPUExecutionProvider"
    def separate(self, samples, progress=None, cancel=None):
        calls.append(len(samples))
        for f in (0.25, 0.5, 1.0):
            if progress: progress(f)
            time.sleep(0.05)
        z = np.zeros((4,) + samples.shape, np.float32)
        z[3] = samples * 0.5     # "vocals" = half the mix
        z[0] = samples * 0.25
        return z
import stems_demucs as real_demucs
REAL_AI = real_demucs.is_available()
fake = types.ModuleType("stems_demucs")
fake.is_available = lambda: True
fake.DemucsSeparator = FakeSep
sys.modules["stems_demucs"] = fake
stems_mod.StemManager.DEFAULT_USE_PROCESS = False   # the fake lives in this process

win = main.AtomixMP3Window(ASSETS); win.show()
win.stems.cache = stems_mod.StemCache(tempfile.mkdtemp(prefix="aitomix_stemcache_"))
d1 = win.engine.decks[1]
win.load_track_to_deck(SONGS[0], 1)
for _ in range(600):
    pump(0.05)
    if d1.stem_source == "ai":
        break
ok(d1.stem_source == "ai" and calls, f"quick stems first, then AI stems replace them ({d1.stem_source})")
ok(np.allclose(d1.stems[2].astype(np.float32), d1.samples * 0.5, atol=2e-3), "AI vocal stem installed")
ok(d1.stem_progress == -1.0, "progress cleared when done")
for _ in range(100):
    pump(0.05)
    if os.listdir(win.stems.cache.root):
        break
pump(0.3)
calls.clear()
win.load_track_to_deck(SONGS[0], 1)
for _ in range(200):
    pump(0.05)
    if d1.stem_source == "ai":
        break
ok(d1.stem_source == "ai" and not calls, "a track separated before loads its AI stems from the cache")

win.panels.opt_ai_stems = "off"; win._apply_stem_options()
calls.clear()
win.load_track_to_deck(SONGS[1], 2)
d2 = win.engine.decks[2]
for _ in range(200):
    pump(0.05)
    if d2.stem_source:
        break
pump(0.5)
ok(d2.stem_source == "eq" and not calls, "'Stems IA: Inactivo' keeps the quick stems only")
win.panels.opt_ai_stems = "gpu"; win._apply_stem_options()

# ---------- real Demucs in the worker process: must never block the audio thread ----------
if REAL_AI:
    sys.modules["stems_demucs"] = real_demucs
    mgr = stems_mod.StemManager(win.engine)
    mgr.use_process = True
    mgr.cache = stems_mod.StemCache(tempfile.mkdtemp(prefix="aitomix_stemcache_"))
    dd = Deck(1)
    clip = ae.decode_audio_file(SONGS[0])[0][: SR * 10]
    dd.samples, dd.load_id = clip, 1
    mgr.engine = types.SimpleNamespace(decks={1: dd, 2: Deck(2)})
    gaps = []
    stop = threading.Event()
    def audio_like():  # stands in for the audio callback: needs the GIL every ~1 ms
        last = time.perf_counter()
        while not stop.is_set():
            time.sleep(0.001)
            now = time.perf_counter(); gaps.append(now - last); last = now
    th = threading.Thread(target=audio_like, daemon=True); th.start()
    t0 = time.time()
    res = mgr._separate_in_process(clip, 1, threading.Event())
    stop.set(); th.join()
    ok(res is not None and res.shape == (3, len(clip), 2), f"Demucs in the worker process: {time.time() - t0:.1f} s ({mgr.provider})")
    worst = max(gaps) * 1000
    ok(worst < 25.0, f"the audio thread is never blocked meanwhile (worst gap {worst:.1f} ms)")
    parts = [rms(res[k]) for k in range(3)]; mix_rms = rms(clip)
    other = rms(clip - res.astype(np.float32).sum(0))
    ok(parts[0] > 0.02 and parts[1] > 0.02 and other < mix_rms,
       f"real stems: drums {parts[0]:.3f}, bass {parts[1]:.3f}, vocals {parts[2]:.3f}, other {other:.3f} (mix {mix_rms:.3f})")
    ok(mgr.device and (mgr.device == "CPU") == (mgr.provider == "CPUExecutionProvider"),
       f"worker reports the device in use: {mgr.device}")
    if mgr.provider == "DmlExecutionProvider":
        ok(real_demucs.DemucsSeparator(prefer_gpu=True)._verified,
           "the GPU check is remembered (no CPU cross-check on the next start)")
        win.panels.opt_ai_stems = "gpu"
        win.panels.ai_device = lambda: mgr.device
        win.panels._refresh_option_row("ai_stems")
        row = win.panels._opt_rows["ai_stems"]
        ok("GPU" in row.lbl_val.text() and mgr.device in row.toolTip(),
           f"Opciones shows it: {row.lbl_val.text()!r} / {row.toolTip()!r}")
        win.panels.ai_device = lambda: win.stems.device
    gpus = real_demucs.list_gpus()
    ok(isinstance(gpus, list) and all(g["vram"] > 0 and g["name"] for g in gpus),
       f"GPUs from the registry, fastest first: {[g['name'] for g in gpus]}")
    ev = threading.Event(); ev.set()
    ok(mgr._separate_in_process(clip, 1, ev) is None, "a cancelled AI separation returns nothing")
    mgr.stop()
    ok(mgr._worker is None, "worker process stopped")
    sys.modules["stems_demucs"] = fake
else:
    print("PASS (AI model not present: real Demucs check skipped)")

# ---------- waveform view ----------
r = win.skin.rhythm
wv = win.wave_view
lanes = wv.lanes(r)
row = wv.row(r)
ok(lanes[1].bottom() + 1 == lanes[2].top() and lanes[1].top() == row.top() and lanes[2].bottom() == row.bottom(),
   "one waveform row: deck A marks on the upper half, deck B on the lower half")
img = QImage(800, 600, QImage.Format.Format_ARGB32); img.fill(0)
p = QPainter(img); wv.paint(p, r); p.end()
c = img.pixelColor(row.center().x() + 40, row.center().y())
ok(c.alpha() > 0 and (c.blue() > 100 or c.red() > 100), f"waveform drawn ({c.name()})")
# A and B overlap additively: the same audio on both decks turns white-ish where both are drawn
ta = wv._build_tile(d1.wave, 0, 60, 1); tb = wv._build_tile(d1.wave, 0, 60, 2)
both = QImage(ta.size(), QImage.Format.Format_ARGB32_Premultiplied); both.fill(QColor(0, 0, 0))
p = QPainter(both); p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
p.drawImage(0, 0, ta); p.drawImage(0, 0, tb); p.end()
xa = int(np.argmax(d1.wave[:ta.width(), 0]))
ca, cb, cab = ta.pixelColor(xa, 30), tb.pixelColor(xa, 30), both.pixelColor(xa, 30)
ok(ca.blue() > ca.red() and cb.red() > cb.blue() and min(cab.red(), cab.green(), cab.blue()) > 120,
   f"deck colours A {ca.name()} + B {cb.name()} overlap to {cab.name()}")
z0 = wv.sec_window; wv.zoom(3); wv.zoom(-100)
ok(wv.sec_window == 24.0 and z0 == 8.0, "wheel zoom, clamped")
wv.sec_window = 8.0

# stems = one more effect in the Effects panel slots
P = win.panels
P.setCurrentIndex(3); app.processEvents()
units = {chan: next(u for u in P.fx_cols if u.chan == chan and u.effect == "stems") for chan in (1, 2)}
ok(all(u.isVisible() and u.is_stems for u in units.values()) and not hasattr(P, "stem_pad"),
   "stems are an effect in a slot of each deck (no centre column)")
def stem_mouse(chan, key, kind, button=Qt.MouseButton.LeftButton):
    u = units[chan]
    pt = QPointF(u.stem_rects()[key].center())
    ev = QMouseEvent(kind, pt, u.mapToGlobal(pt), button, button, Qt.KeyboardModifier.NoModifier)
    {QEvent.Type.MouseButtonPress: u.mousePressEvent, QEvent.Type.MouseButtonRelease: u.mouseReleaseEvent,
     QEvent.Type.MouseButtonDblClick: u.mouseDoubleClickEvent}[kind](ev)
press, release = QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease
ok(all(r_.bottom() < units[1].height() for r_ in units[1].stem_rects().values()), "all stem buttons inside the unit")
stem_mouse(1, "drums", press); stem_mouse(1, "drums", release)
ok(not d1.stem_on["drums"] and units[1].is_on(), "click on BAT mutes the drums of deck A (unit lit)")
stem_mouse(1, "drums", press); stem_mouse(1, "drums", release)
ok(d1.stem_on["drums"], "click again: drums back")
d2.set_stem("bass", False)
stem_mouse(2, "vocals", press, Qt.MouseButton.RightButton)
ok([d2.stem_on[k] for k in STEM_KEYS] == [False, False, False, True], "right button held on VOZ: vocals only")
stem_mouse(2, "vocals", release, Qt.MouseButton.RightButton)
ok([d2.stem_on[k] for k in STEM_KEYS] == [True, False, True, True], "right button let go: parts as they were")
d2.set_stem("bass", True)
win.execute_action("effect3", "right")
ok(not d2.stem_on["vocals"] and all(d2.stem_on[k] for k in ("drums", "bass", "other")),
   "shortcut 'Efecto 3' on the stems slot: instrumental")
units[2].set_effect("echo")
ok(all(d2.stem_on.values()) and not units[2].is_stems, "replacing the stems by another effect gives the whole song back")
units[2].set_effect("stems")
units[1].tick(); units[1].grab()
win.execute_action("stem_acapella", "left")
ok([d1.stem_on[k] for k in STEM_KEYS] == [False, False, False, True], "shortcut action: acapella")
win.execute_action("stem_instrumental", "left")
ok([d1.stem_on[k] for k in STEM_KEYS] == [True, True, True, False], "shortcut action: instrumental")
win.execute_action("stem_reset", "left")
ok(all(d1.stem_on.values()), "shortcut action: all stems")
win.panels._cyc_waveform()
ok(win.waveform_style == "classic", "option 'Ondas' switches to the classic curves")
win.grab()
win.panels._cyc_waveform()

# ---------- skins ----------
default = parse_atomix_skin(os.path.join(ASSETS, "Skins", "Default.xml"))
for name in ("Moderna", "Negro", "Party"):
    sk = parse_atomix_skin(os.path.join(ASSETS, "Skins", name + ".xml"))
    ok(not sk.image.isNull() and sk.image.height() == default.image.height()
       and [b.action for b in sk.buttons] == [b.action for b in default.buttons], f"{name}: every control of the original")
mod = parse_atomix_skin(os.path.join(ASSETS, "Skins", "Moderna.xml"))
play = next(b for b in mod.buttons if b.action == "play_pause" and b.chan == 1)
ok(mod.is_mask_opaque(play.clipmask, play.w // 2, play.h // 2) and not mod.is_mask_opaque(play.clipmask, 0, 0),
   "Moderna: round buttons have round masks")
song = next(s for s in mod.sliders if s.action == "song_pos" and s.chan == 1)
ok(mod.is_mask_opaque(song.clipmask, 87 + 81, 87) and not mod.is_mask_opaque(song.clipmask, 87, 87),
   "Moderna: the position ring is lit only on the ring")
bg = mod.image.pixelColor(400, 450)
ok(bg.value() < 40, f"Moderna: dark panels ({bg.name()})")
party = parse_atomix_skin(os.path.join(ASSETS, "Skins", "Party.xml"))
sync = next(b for b in party.buttons if b.action == "magic" and b.chan == 1)
ok(party.is_mask_opaque(sync.clipmask, sync.w // 2, sync.h // 2) and not party.is_mask_opaque(sync.clipmask, 1, 1),
   "Party: SYNC is a framed rectangle (its own mask)")
px = party.image.pixelColor(sync.x + sync.w // 2, sync.y + 12)
ok(px.blue() > px.red(), f"Party: SYNC drawn in blue ({px.name()})")
win.load_skin(os.path.join(ASSETS, "Skins", "Party.xml")); pump(0.1)
ok(win.skin.name == "AITOMIX Party", "Party skin loads in the window")
win.engine.decks[1].hotcues[0] = win.engine.decks[1].pos + 44100
win.grab()
win.load_skin(os.path.join(ASSETS, "Skins", "Moderna.xml")); pump(0.1)
ok(win.skin.name == "AITOMIX Moderna", "Moderna skin loads in the window")
shot = win.grab().toImage()
ok(shot.pixelColor(play.x + play.w // 2, play.y + 3).value() > 30, "Moderna renders")
win.close()
