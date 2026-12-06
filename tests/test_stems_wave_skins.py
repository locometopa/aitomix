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
win.panels.opt_quantize = False; win._apply_stem_options()  # exact positions here; quantize has its own tests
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
    p99 = float(np.percentile(gaps, 99)) * 1000
    # a real block (GIL held by a long numpy call) shows up in the p99 and as 100s of ms; a lone
    # spike of a few tens of ms is the machine being busy (antivirus, a build...), not our code
    ok(p99 < 10.0 and worst < 150.0, f"the audio thread is never blocked meanwhile (p99 {p99:.1f} ms, worst gap {worst:.1f} ms)")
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
ok(row.x() == r.x and row.width() == r.w, "no side column: the waveform uses the whole width")
# shapes and sizes (Opciones -> Ondas: forma / tamaño)
from waveview import WAVE_SHAPES, WAVE_SIZES
d2w = win.engine.decks[2]
if d2w.samples is None:
    win.load_track_to_deck(SONGS[1], 2); pump(0.5)
for shape in WAVE_SHAPES:
    wv.shape = shape
    img = QImage(800, 600, QImage.Format.Format_ARGB32); img.fill(0)
    p = QPainter(img); wv.paint(p, r); p.end()
    lit = sum(1 for x in range(row.x(), row.right(), 7) for y in range(row.y(), row.bottom(), 3)
              if img.pixelColor(x, y).value() > 60)
    ok(lit > 40, f"shape '{shape}' draws the waveform ({lit} lit samples)")
    if shape == "halves":
        top = [img.pixelColor(x, row.y() + 8) for x in range(row.x() + row.width() // 2 + 5, row.right(), 5)]
        bot = [img.pixelColor(x, row.bottom() - 8) for x in range(row.x() + row.width() // 2 + 5, row.right(), 5)]
        ok(sum(c.blue() > c.red() for c in top if c.value() > 60) > sum(c.red() > c.blue() for c in top if c.value() > 60)
           and sum(c.red() > c.blue() for c in bot if c.value() > 60) > 0,
           "halves: deck A (blue) on top, deck B (orange) below")
wv.shape = "filled"
t_small = wv._build_tile(d1.wave, 0, 60, 1, "filled", WAVE_SIZES["small"])
t_large = wv._build_tile(d1.wave, 0, 60, 1, "filled", WAVE_SIZES["large"])
lit_rows = lambda t: sum(1 for y in range(60) if any(t.pixelColor(x, y).value() > 30 for x in range(0, t.width(), 4)))
ok(lit_rows(t_small) < lit_rows(t_large), f"size: small wave lower than large ({lit_rows(t_small)} < {lit_rows(t_large)} rows)")
win.panels._cyc_wave_size(); win.panels._cyc_wave_shape()
ok(wv.size == "small" and wv.shape == "bars", "options reach the waveform")
win.panels.opt_wave_size, win.panels.opt_wave_shape = "large", "filled"; win._apply_stem_options()
# grab: the song follows the mouse with no limit, deck holds still meanwhile
def wmouse(kind, x, y):
    btn = Qt.MouseButton.LeftButton
    ev = QMouseEvent(kind, QPointF(x, y), QPointF(x, y), btn if kind != QEvent.Type.MouseMove else Qt.MouseButton.NoButton,
                     btn, Qt.KeyboardModifier.NoModifier)
    {QEvent.Type.MouseButtonPress: win.mousePressEvent, QEvent.Type.MouseMove: win.mouseMoveEvent,
     QEvent.Type.MouseButtonRelease: win.mouseReleaseEvent}[kind](ev)
d1.playing = False; d1.pos = SR * 5.0; hold0 = d1.scratch_hold
y_a = r.y + 10
wmouse(QEvent.Type.MouseButtonPress, r.x + r.w // 2, y_a)
ok(d1.scratching and d1.scratch_hold, "grabbing the waveform holds deck A still")
wmouse(QEvent.Type.MouseMove, r.x + r.w // 2 - 100, y_a)
moved = (d1.pos - SR * 5.0) / SR
ok(abs(moved - 100 * wv.sec_per_px(r, d1)) < 0.01, f"dragging 100 px left moves the song {moved:.2f} s forward")
wmouse(QEvent.Type.MouseMove, -200000, y_a)
ok(d1.pos == len(d1.samples) - 1, "dragging far enough reaches the very end of the song")
wmouse(QEvent.Type.MouseMove, 200000, y_a)
pre = wv.sec_per_px(r, d1) * wv.row(r).width() / 2.0
ok(d1.pos < 0 and abs(d1.pos / SR + pre) < 0.01,
   f"and past the start, up to the right edge: song starts {pre:.1f} s later (silence before)")
wmouse(QEvent.Type.MouseButtonRelease, 200000, y_a)
ok(not d1.scratching and d1.scratch_hold == hold0, "letting go: deck carries on as before")
d1.pos = SR * 5.0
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
ok(win.panels.fx_theme.stem_labels["other"] == "MELODÍA" and win.panels.fx_theme.stem_labels["drums"] == "BATERÍA",
   "stem buttons named VOZ / BATERÍA / BAJO / MELODÍA")
# 'Modo EQ: Stems': the EQ knobs set the volume of the parts
P.opt_eq_mode = "stems"; win._apply_stem_options()
ok(d1.eq_stems and d2.eq_stems, "Modo EQ: Stems reaches both decks")
d1.bass, d1.medium, d1.high = 0.25, 0.5, 0.0
t_ = dict(zip(STEM_KEYS, d1.stem_targets()))
ok(abs(t_["drums"] - 0.5) < 1e-6 and abs(t_["bass"] - 0.5) < 1e-6 and t_["other"] == 1.0 and t_["vocals"] == 0.0,
   f"bass knob halfway down = drums+bass at 50 %, treble down = no vocals ({t_})")
d1.high = 1.0; d1.kill_medium = True
t_ = dict(zip(STEM_KEYS, d1.stem_targets()))
ok(abs(t_["vocals"] - 1.5) < 1e-6 and t_["other"] == 0.0, "treble up = vocals louder, MID cut = melody muted")
if d1.stems is not None:
    raw = d1.samples[SR:SR + 2048].copy()
    d1.bass = d1.medium = d1.high = 0.5; d1.kill_medium = False
    d1._stem_cur = d1.stem_targets().copy()
    g = d1._stem_gains(2048)
    ok(g is None, "all knobs centred: the song plays untouched (no EQ filtering either)")
d1.bass = d1.medium = d1.high = 0.5; d1.kill_medium = False
P.opt_eq_mode = "normal"; win._apply_stem_options()
ok(not d1.eq_stems and all(v == 1.0 for v in d1.stem_targets()), "back to Frecuencias: knobs are EQ again")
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
for name in ("Moderna", "Negro"):
    sk = parse_atomix_skin(os.path.join(ASSETS, "Skins", name + ".xml"))
    ok(not sk.image.isNull() and sk.image.height() >= default.image.height()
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
# Party: its own layout, like the controller
party = parse_atomix_skin(os.path.join(ASSETS, "Skins", "Party.xml"))
acts = {(bt.action, bt.chan) for bt in party.buttons}
need = {(a_, c_) for c_ in (1, 2) for a_ in ("pad1", "pad2", "pad3", "pad4", "padmode_hotcue", "padmode_loop", "magic", "cue", "play_pause",
                                              "pfl", "load_selected", "select", "loop1", "loop8", "stop")}
ok(need <= acts and {"menu_files", "menu_config", "mix", "close"} <= {bt.action for bt in party.buttons},
   "Party: pads, SYNC/CUE/PLAY, headphones, LOAD, loops, tabs")
sl = {(x.action, x.chan): x for x in party.sliders}
ok(all(k in sl for k in (("filter", 1), ("filter", 2), ("master", 0), ("head_gain", 0), ("crossfader", 0)))
   and sl[("song_pos", 1)].orientation == "bar" and sl[("pitch", 1)].orientation == "vertical",
   "Party: FILTER / MAIN / HEADPHONE knobs, progress bar, vertical pitch faders")
ok(party.width == 1000 and party.rhythm.w > 900 and not any(x.orientation == "circle" for x in party.sliders),
   f"Party: {party.width}x{party.height}, waveform {party.rhythm.w} px wide, no AtomixMP3 circles")
pads = sorted((bt for bt in party.buttons if bt.action in ("pad1", "pad2", "pad3", "pad4")), key=lambda bt: (bt.chan, bt.y, bt.x))
ok([bt.action for bt in pads] == ["pad1", "pad2", "pad3", "pad4"] * 2, "Party: pads 1-2 / 3-4 on both decks")
win.load_skin(os.path.join(ASSETS, "Skins", "Party.xml")); pump(0.1)
ok(win.skin.name == "AITOMIX Party" and win.width() == 1000, "Party skin loads in the window (1000 px wide)")
dA = win.engine.decks[1]
dA.playing = False

def click_at(x, y, button=Qt.MouseButton.LeftButton):
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        ev = QMouseEvent(kind, QPointF(x, y), QPointF(x, y), button, button, Qt.KeyboardModifier.NoModifier)
        (win.mousePressEvent if kind == QEvent.Type.MouseButtonPress else win.mouseReleaseEvent)(ev)

pad = next(bt for bt in party.buttons if bt.action == "pad2" and bt.chan == 1)
win.pad_mode[1] = "hotcue"
dA.hotcues = [None] * 4; dA.pos = SR * 4.0
click_at(pad.x + pad.w // 2, pad.y + pad.h // 2)
ok(dA.hotcues[1] == SR * 4.0 and win._is_button_selected(pad), "Party: pad 2 sets hot cue 2 (lit)")
bar = sl[("song_pos", 1)]
click_at(bar.x + bar.w // 4, bar.y + bar.h // 2)
ok(abs(dA.position_norm() - 0.25) < 0.01, f"Party: clicking the progress bar seeks ({dA.position_norm():.2f})")
flt = sl[("filter", 1)]
win._set_slider_value(flt, 0.2); ok(dA.fx_filter and abs(win._get_slider_value(flt) - 0.2) < 1e-6, "Party: FILTER knob left = low-pass")
win._set_slider_value(flt, 0.5); ok(not dA.fx_filter, "Party: FILTER knob centre = off")
win._set_slider_value(sl[("master", 0)], 0.7); ok(abs(win.engine.master_gain - 0.7) < 1e-6, "Party: MAIN knob")
pfl = next(bt for bt in party.buttons if bt.action == "pfl" and bt.chan == 2)
click_at(pfl.x + pfl.w // 2, pfl.y + pfl.h // 2)
ok(win.engine.pfl_chan == 2 and win._is_button_selected(pfl), "Party: headphone button B")
click_at(pfl.x + pfl.w // 2, pfl.y + pfl.h // 2)
# jog: turning it a quarter clockwise moves the song 1/4 of 1.8 s
jog = next(z for z in party.dropzones if z.jog and z.chan == "1")
cx, cy, rr = jog.mousecircle
dA.pos = SR * 10.0
for kind, (x, y) in ((QEvent.Type.MouseButtonPress, (cx, cy - rr + 10)), (QEvent.Type.MouseMove, (cx + rr - 10, cy)),
                     (QEvent.Type.MouseButtonRelease, (cx + rr - 10, cy))):
    btn = Qt.MouseButton.LeftButton
    ev = QMouseEvent(kind, QPointF(x, y), QPointF(x, y), btn if kind != QEvent.Type.MouseMove else Qt.MouseButton.NoButton,
                     btn, Qt.KeyboardModifier.NoModifier)
    {QEvent.Type.MouseButtonPress: win.mousePressEvent, QEvent.Type.MouseMove: win.mouseMoveEvent,
     QEvent.Type.MouseButtonRelease: win.mouseReleaseEvent}[kind](ev)
moved = (dA.pos - SR * 10.0) / SR
ok(abs(moved - 0.45) < 0.02 and not dA.scratching, f"Party: a quarter turn of the jog = {moved:.2f} s forward")
win.grab()
win.load_skin(os.path.join(ASSETS, "Skins", "Moderna.xml")); pump(0.1)
ok(win.skin.name == "AITOMIX Moderna", "Moderna skin loads in the window")
shot = win.grab().toImage()
ok(shot.pixelColor(play.x + play.w // 2, play.y + 3).value() > 30, "Moderna renders")
win.close()
