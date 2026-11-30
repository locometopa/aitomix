"""Quantize, beatgrid editing, key shift; party sounds; filter knob; visuals; requests; backup; manual."""
import os, sys, tempfile, time, wave
os.environ["APPDATA"] = os.environ.get("AITOMIX_TEST_APPDATA") or tempfile.mkdtemp(prefix="aitomix_test_")
sys.path.insert(0, os.path.join(os.getcwd(), "app")); os.environ["QT_QPA_PLATFORM"] = "offscreen"
import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QSettings, Qt, QPointF, QEvent
from PySide6.QtGui import QMouseEvent
app = QApplication(sys.argv)
import main
main.SETTINGS_ORG = "AtomixMP3ReplicaTest"
main.INSTANCE_SERVER = "AITOMIX-test-instance"
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).clear()
from audio_engine import Deck, SAMPLE_RATE as SR
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m, flush=True)

ASSETS = os.path.abspath("assets")
SONGS = sorted(os.path.join(ASSETS, "Sample Songs", f) for f in os.listdir(os.path.join(ASSETS, "Sample Songs")))

def pump(sec, until=None):
    t = time.time()
    while time.time() - t < sec:
        app.processEvents(); time.sleep(0.01)
        if until and until():
            return True
    return bool(until and until())

def f0(x, lo=40, hi=4000):
    sp = np.abs(np.fft.rfft(x[:, 0] * np.hanning(len(x)))); fr = np.fft.rfftfreq(len(x), 1 / SR)
    band = (fr > lo) & (fr < hi)
    return fr[band][np.argmax(sp[band])]

win = main.AtomixMP3Window(ASSETS); win.show()
win.panels.opt_ai_stems = "off"; win._apply_stem_options()
e = win.engine; d1, d2 = e.decks[1], e.decks[2]
win.load_track_to_deck(SONGS[0], 1); win.load_track_to_deck(SONGS[1], 2)
P = win.panels

# ---------- quantize ----------
ok(P.opt_quantize and d1.quantize, "Quantize on by default")
bl = d1.beat_frames(); fb = d1.first_beat_sec * SR
on_beat = lambda p: abs(((p - fb) / bl) - round((p - fb) / bl)) < 1e-6
d1.hotcues = [None] * 4; d1.playing = False
d1.pos = fb + bl * 10 + bl * 0.3; d1.hotcue(0)
ok(on_beat(d1.hotcues[0]) and abs(d1.hotcues[0] - (fb + bl * 10)) < 1, "hot cue set off-beat lands on the nearest beat")
d1.playing = True; d1.pos = fb + bl * 30 + bl * 0.4
d1.hotcue(0)
ok(abs(d1.pos - (fb + bl * 10 + bl * 0.4)) < 1, "jumping to a hot cue while playing keeps the beat phase")
d1.playing = False
d1.pos = fb + bl * 20 + bl * 0.7; d1.set_loop(4)
ok(on_beat(d1.loop_start) and d1.loop_start <= d1.pos, "a loop starts on the last beat")
d1.loop_beats = 0
d1.pos = fb + bl * 5 + bl * 0.2; win.execute_action("set_cue", "left")
ok(on_beat(d1.cue_pos), "the cue point snaps to the beat")
P._cyc_quantize(); win._apply_stem_options()
d1.pos = fb + bl * 5 + bl * 0.2; d1.set_cue_here()
ok(not d1.quantize and not on_beat(d1.cue_pos), "Quantize off: exact position")
P._cyc_quantize(); win._apply_stem_options()

# ---------- beatgrid ----------
b0, f0_ = d1.bpm, d1.first_beat_sec
win.execute_action("bpm_double", "left"); ok(abs(d1.bpm - 2 * b0) < 1e-6, "BPM ×2")
win.execute_action("bpm_half", "left"); ok(abs(d1.bpm - b0) < 1e-6, "BPM ÷2")
win.execute_action("bpm_up", "left"); ok(abs(d1.bpm - (b0 + 0.05)) < 1e-6, "BPM +0.05")
win.execute_action("grid_reset", "left"); ok(d1.bpm == d1.detected_bpm and d1.first_beat_sec == d1.detected_first_beat, "back to the detected grid")
g_ = d1.first_beat_sec
win.execute_action("grid_right", "left")
ok(abs(d1.first_beat_sec - g_ - 0.005) < 1e-9, f"grid moved 5 ms ({(d1.first_beat_sec - g_) * 1000:.2f} ms; start {f0_:.4f} vs detected {d1.detected_first_beat:.4f})")
d1.pos = SR * 12.345; win.execute_action("grid_here", "left")
k = (12.345 - d1.first_beat_sec) / (60 / d1.bpm)
ok(abs(k - round(k)) < 1e-6, "'Fijar un beat aquí': a beat line right at the playhead")
ok(abs(P.bpm.get(SONGS[0]) - d1.bpm) < 0.01 and P.bpm.is_manual(SONGS[0]), "edited BPM shown in the list (kept as manual)")
win.load_track_to_deck(SONGS[1], 1); win.load_track_to_deck(SONGS[0], 1)
ok(abs(d1.first_beat_sec - (12.345 - round(k) * 60 / d1.bpm)) < 1e-4, "the edited grid comes back with the song")
win.execute_action("grid_reset", "left")
# Ctrl + drag on the waveform moves the grid, not the song
r = win.skin.rhythm; y_a = r.y + 10; x0 = r.x + r.w // 2
def wm(kind, x, mods=Qt.KeyboardModifier.NoModifier, btn=Qt.MouseButton.LeftButton):
    ev = QMouseEvent(kind, QPointF(x, y_a), QPointF(x, y_a), btn if kind != QEvent.Type.MouseMove else Qt.MouseButton.NoButton,
                     btn, mods)
    {QEvent.Type.MouseButtonPress: win.mousePressEvent, QEvent.Type.MouseMove: win.mouseMoveEvent,
     QEvent.Type.MouseButtonRelease: win.mouseReleaseEvent}[kind](ev)
p0, g0 = d1.pos, d1.first_beat_sec
wm(QEvent.Type.MouseButtonPress, x0, Qt.KeyboardModifier.ControlModifier)
wm(QEvent.Type.MouseMove, x0 + 20, Qt.KeyboardModifier.ControlModifier)
wm(QEvent.Type.MouseButtonRelease, x0 + 20, Qt.KeyboardModifier.ControlModifier)
spp = win.wave_view.sec_per_px(r, d1)
ok(d1.pos == p0 and abs(d1.first_beat_sec - g0 - 20 * spp) < 1e-6, f"Ctrl+drag moves the grid ({20 * spp * 1000:.0f} ms), not the song")
win.execute_action("grid_reset", "left")

# ---------- key shift ----------
tmp = tempfile.mkdtemp(prefix="aitomix_tone_")
tone = os.path.join(tmp, "Test - Tone 440.wav")
t = np.arange(SR * 8) / SR
x = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
with wave.open(tone, "wb") as w_:
    w_.setnchannels(2); w_.setsampwidth(2); w_.setframerate(SR)
    w_.writeframes((np.repeat(x[:, None], 2, 1) * 32767).astype(np.int16).tobytes())
dk = Deck(1); dk.load(tone); dk.playing = True; dk.pos = SR * 1
dk.key_shift = 12
o = np.concatenate([dk.render(512, 0.08, True, False) for _ in range(120)])[SR // 2:]
p_before = dk.pos
ok(abs(f0(o) - 880) < 10, f"key +12 semitones: 440 Hz plays at {f0(o):.0f} Hz")
ok(abs(p_before / SR - (1 + 120 * 512 / SR)) < 0.15, "…at the same speed")
dk.key_shift = -5
o = np.concatenate([dk.render(512, 0.08, True, False) for _ in range(120)])[SR // 2:]
ok(abs(f0(o) - 440 * 2 ** (-5 / 12)) < 8, f"key -5: {f0(o):.0f} Hz")
d1.key, d1.key_shift = "8A", 1
ok(d1.effective_key() == "3A", "Camelot follows the shift (+1 semitone = 7 steps)")
d1.key_shift = 0; d2.key, d2.key_shift = "10A", 0
win.execute_action("key_match", "left")
ok(d1.key_shift == 2 and d1.effective_key() == "10A", f"'Igualar tono': {d1.key_shift:+d} semitones -> {d1.effective_key()}")
win.execute_action("key_reset", "left"); ok(d1.key_shift == 0, "original key")

# ---------- party sounds: air horn, laser, riser ----------
from siren import DubSiren, burst_sec, zap_sec, build_sec, pitch_hz
s_ = DubSiren()
s_.mode = "horn"; s_.press()
hx = np.concatenate([s_.render(512) for _ in range(int(3 * SR / 512))])[:, 0]
env = np.sqrt(np.convolve(hx ** 2, np.ones(441) / 441, "valid"))
period = burst_sec(s_.horn_rate)
ok(env.max() > 0.2 and env.min() < 0.02 * env.max(), f"air horn: bursts with gaps (every {period:.2f} s)")
s_.release()
while s_.sounding:
    s_.render(512)
s_.mode = "laser"; s_.press()
lx = np.concatenate([s_.render(512) for _ in range(int(0.2 * SR / 512))])
z = int(zap_sec(s_.laser_depth) * SR)
ok(f0(lx[200:1600], 100, 6000) > 2 * f0(lx[z - 1600:z - 200], 50, 6000), "laser: the zap dives in pitch")
s_.release()
while s_.sounding:
    s_.render(512)
s_.mode = "riser"; s_.press()
early = np.concatenate([s_.render(512) for _ in range(16)])
for _ in range(int(build_sec(s_.riser_rate) * SR / 512)):
    s_.render(512)
late = np.concatenate([s_.render(512) for _ in range(16)])
rms_ = lambda x_: float(np.sqrt(np.mean(x_ ** 2)))
ok(rms_(late) > 2 * rms_(early), f"riser: builds up while held ({rms_(early):.2f} -> {rms_(late):.2f})")
s_.release()
ok(all(getattr(s_, f"{m}_rate") != None for m in ("horn", "laser", "riser")) and s_.to_dict().get("horn_pitch") is not None,
   "each sound keeps its own knob values (saved)")
sir = e.siren
win.execute_action("fxsound_horn", "default", True)
ok(sir.mode == "horn" and sir.on, "shortcut 'Bocina de aire' plays it while held")
win.execute_action("fxsound_horn", "default", False); ok(not sir.on, "…and stops on release")
sir.mode = "rise"

# ---------- filter always at hand ----------
from skin_parser import parse_atomix_skin
mod = parse_atomix_skin(os.path.join(ASSETS, "Skins", "Moderna.xml"))
flt = {x.chan: x for x in mod.sliders if x.action == "filter"}
ok(set(flt) == {1, 2} and all(x.orientation == "round" for x in flt.values()), "Moderna: a FILTER knob per deck")
win.load_skin(os.path.join(ASSETS, "Skins", "Moderna.xml")); pump(0.1)
sl = next(x for x in win.skin.sliders if x.action == "filter" and x.chan == 1)
win._set_slider_value(sl, 0.2)
ok(d1.fx_filter and d1.fx_filter_cutoff == 0.2, "turning it left: low-pass")
win._set_slider_value(sl, 0.5); ok(not d1.fx_filter, "centre: off")
win.execute_action("filter_up", "right"); win.execute_action("filter_up", "right")
ok(d2.fx_filter and abs(d2.fx_filter_cutoff - 0.6) < 1e-9, "keyboard: filter towards high-pass on deck B")
win.execute_action("filter_off", "right"); ok(not d2.fx_filter, "keyboard: filter off")
win.grab()
win.load_skin(os.path.join(ASSETS, "Skins", "Default.xml")); pump(0.1)

# ---------- visuals ----------
from visuals import VisualsWindow, MODES as VMODES
d1.pos = SR * 30; d1.playing = True
P._open_visuals_dialog(); pump(0.8)
vw = P.visuals_window
ok(vw.isVisible() and vw._tap in e.taps, "Visuales: window open, fed by the master output")
ok(vw._bars.max() > 0.1 and np.count_nonzero(vw._bars > 0.01) > 40, f"spectrum follows the music ({np.count_nonzero(vw._bars > 0.01)} of 48 bars moving)")
seen = set()
for _ in range(len(VMODES)):
    seen.add(vw.mode); vw.next_mode(); pump(0.1); vw.grab()
ok(seen == set(VMODES), "four effects: espectro, túnel, osciloscopio, estrellas")
vw.close(); pump(0.1)
ok(vw._tap not in e.taps, "closing releases the audio tap")
d1.playing = False

# ---------- requests from phones ----------
import json as _json, urllib.request as _ur
from requests_server import RequestServer
P.all_indexed_tracks[:] = list(SONGS)
rs = P.requests
rs.port = 0
ok(rs.start() and rs.running, f"requests page running ({rs.url})")
base = f"http://127.0.0.1:{rs.port}"
page = _ur.urlopen(base + "/", timeout=5).read().decode("utf-8")
ok("Pide tu canción" in page, "the phone page loads")
res = _json.loads(_ur.urlopen(base + "/api/search?q=love%20gone", timeout=5).read())
ok(len(res) == 2 and all("path" not in r and ":\\\\" not in _json.dumps(r) for r in res) and res[0]["author"] == "We in Music",
   f"search by words; titles only, no folders ({res[0]['title']!r})")
got = []
rs.requested.connect(got.append)
def ask(i, name=""):
    req = _ur.Request(base + "/api/request", data=_json.dumps({"id": i, "name": name}).encode(), method="POST",
                      headers={"Content-Type": "application/json"})
    return _json.loads(_ur.urlopen(req, timeout=5).read())
ok(ask(res[0]["id"], "Ana")["ok"], "requesting a song")
pump(0.3, lambda: got)
ok(got and got[0] in SONGS, "the request arrives in AITOMIX")
for _ in range(4):
    ask(res[1]["id"])
lim = ask(res[1]["id"])
ok(not lim["ok"] and "muchas" in lim["error"], "at most 5 requests per phone every 10 minutes")
lst = _json.loads(_ur.urlopen(base + "/api/requests", timeout=5).read())
ok(lst[0]["count"] == 4 and lst[1]["count"] == 1, "most requested first, with counts")
P.btn_requests.setVisible(True); P._refresh_requests_button()
ok("(5)" in P.btn_requests.text(), f"Buscar shows {P.btn_requests.text()!r}")
import panels as _panels
dlg = _panels.RequestsDialog(P, win)
ok(dlg.table.rowCount() == 2 and dlg.table.item(1, 3).text() == "Ana", "requests list with who asked")
dlg.table.selectRow(0); dlg._load(2); pump(0.5)
ok(d2.path in SONGS and len(rs.requests) == 1, "load a request on deck B; it leaves the list")
dlg.done(0)
rs.stop(); ok(not rs.running, "page stopped")

# ---------- faster start: demo songs analysed in the background ----------
from audio_engine import Deck as _Deck
r1 = _Deck.analyse(SONGS[0])
dd = _Deck(1); dd.load(SONGS[0])
ok(abs(r1["bpm"] - dd.bpm) < 1e-9 and r1["key"] == dd.key and len(r1["wave"]) == len(dd.wave),
   "parallel analysis gives the same BPM, key and waveform")
for d_ in (d1, d2):
    with d_.lock:
        d_.samples = None; d_.path = ""
win.preload_async(SONGS)
ok(pump(30, lambda: d1.samples is not None and d2.samples is not None) and d1.path == SONGS[0] and d2.path == SONGS[1],
   "start-up songs arrive in the background (window usable meanwhile)")
with d1.lock:
    d1.samples = None; d1.path = ""
win.preload_async([SONGS[0]])
win.load_track_to_deck(SONGS[1], 1)
pump(3)
ok(d1.path == SONGS[1], "a song the user loads meanwhile is not replaced by the preload")
import panels as _p2
t_ = time.perf_counter(); _p2.UISpriteSheet(os.path.join(ASSETS, "UI", "bmp_198.png")); dt_ = time.perf_counter() - t_
ok(dt_ < 0.1, f"button sprites prepared in {dt_ * 1000:.0f} ms (was ~230 ms)")

# ---------- backup ----------
import backup, crates, json as _js2, zipfile as _zf
crates.create("Copia test"); crates.add("Copia test", SONGS[0])
d1.hotcues = [SR * 2.0, None, None, None]
win._remember_tracks(); win.trackdb.save(force=True)
st = QSettings(main.SETTINGS_ORG, main.SETTINGS_APP); st.setValue("options", _js2.dumps({"opt_wave_shape": "bars"}))
st.setValue("geom_test", __import__("PySide6.QtCore", fromlist=["QByteArray"]).QByteArray(b"\x00\x01\xff"))
zp = os.path.join(tempfile.mkdtemp(), "copia.zip")
r_ = backup.export_backup(zp, main.SETTINGS_ORG, main.SETTINGS_APP, "test")
names = _zf.ZipFile(zp).namelist()
ok("tracks.json" in names and "lists/Copia test.m3u8" in names and "settings.json" in names
   and not any(n.startswith(("stems", "models", "yt-dlp")) for n in names), f"export: {r_['files']} files + settings, no caches")
# wipe and restore
crates.delete("Copia test"); os.remove(win.trackdb.file); st.clear(); st.sync()
r2 = backup.import_backup(zp, main.SETTINGS_ORG, main.SETTINGS_APP)
st2 = QSettings(main.SETTINGS_ORG, main.SETTINGS_APP)
ok("Copia test" in crates.names() and os.path.isfile(win.trackdb.file), "import brings back lists and song memory")
ok(_js2.loads(st2.value("options"))["opt_wave_shape"] == "bars" and bytes(st2.value("geom_test")) == b"\x00\x01\xff",
   "import brings back the settings (binary values too)")
P.after_import()
_e = win.trackdb.get(d1.path)
ok(_e is not None and _e["hotcues"][0] == 2.0, "after import the app reloads the song memory")
bad = os.path.join(tempfile.mkdtemp(), "x.zip")
with _zf.ZipFile(bad, "w") as z_:
    z_.writestr("../evil.txt", "x")
try:
    backup.import_backup(bad, main.SETTINGS_ORG, main.SETTINGS_APP); ok(False, "rejects a non-backup zip")
except ValueError:
    ok(True, "rejects a zip that is not an AITOMIX backup")
crates.delete("Copia test")

# same song on both decks: the idle deck must not erase the other's hot cues
win.load_track_to_deck(SONGS[0], 1); win.load_track_to_deck(SONGS[0], 2)
d1.hotcues = [SR * 3.0, None, SR * 7.0, None]
win._remember_tracks(); win._remember_tracks()
ok(win.trackdb.get(SONGS[0])["hotcues"][0] == 3.0, "same song on both decks: the idle deck keeps the other's hot cues")

# ---- manual (Opciones -> Manual...) ----
import panels as _panels
from version import __version__ as _ver
_mp = _panels.manual_path()
ok(os.path.isfile(_mp), "docs/MANUAL.md is where the app looks for it")
_mt = open(_mp, encoding="utf-8").read()
ok(f"### {_ver}" in _mt, f"the manual has a 'novedades' entry for this version ({_ver})")
_missing = [d[1].strip().rstrip(".").strip() for k, d in P._opt_defs.items()
            if k not in ("updates",) and d[1].strip().rstrip(".").strip() not in _mt]
ok(not _missing, f"every option is explained in the manual (missing: {_missing})")
ok("manual" in P._opt_rows, "Opciones has a Manual... row")
P._open_manual(); app.processEvents()
mw = P.manual_window
ok(mw.isVisible() and mw.index.count() >= 20 and "Copia de seguridad" in mw.browser.toPlainText(),
   f"manual window opens with its index ({mw.index.count()} sections)")
_row = [i for i, s in enumerate(mw.sections) if "Peticiones" in s][0]
mw.index.setCurrentRow(_row); app.processEvents()
ok("Peticiones" in mw.browser.textCursor().block().text(), "clicking the index jumps to that section")
mw.search.setText("Ctrl + arrastrar"); mw._find()
ok(mw.browser.textCursor().hasSelection(), "search finds text in the manual")
mw.close()

# ---- suggest next track (harmonic + BPM) ----
win.load_track_to_deck(SONGS[0], 1); app.processEvents()
d1.playing = True; d1.key = "8A"; d1.detected_bpm = d1.bpm = 128.0
d2.samples = None; d2.path = ""                       # free deck B so SONGS[1] can be suggested
P.all_indexed_tracks = list(SONGS)
P.bpm.set(SONGS[1], 127.0, key="9A")                  # harmonic neighbour, close BPM
_rows = P.suggest_tracks()
ok(len(_rows) == 1 and _rows[0][0] == SONGS[1] and _rows[0][3] == 1, "suggest: harmonic + close-BPM track is offered")
P.bpm.set(SONGS[1], 128.0, key="2A")                  # clashing key but identical BPM -> still offered on BPM
_r2 = P.suggest_tracks()
ok(len(_r2) == 1 and _r2[0][3] == 0 and _r2[0][4] < 0.5, "suggest: clashing key but identical BPM is offered on BPM alone")
P.bpm.set(SONGS[1], 200.0, key="2A")                  # clashing key AND far BPM -> dropped
ok(P.suggest_tracks() == [], "suggest: a clashing key and a far BPM is dropped")
P.bpm.set(SONGS[1], 127.0, key="9A")
_sd = _panels.SuggestDialog(P, "8A", 128.0, P.suggest_tracks())
ok(_sd.table.rowCount() == 1, "suggest dialog builds its table")
_sd._load(2); app.processEvents()
ok(win.engine.decks[2].path == SONGS[1] or d2.path == SONGS[1], "suggest dialog loads a track onto a deck")

# ---- beat jump + slip ----
d1.playing = d2.playing = False                        # don't trigger the "stop the playing deck?" prompt
P.opt_security = "None"
win.load_track_to_deck(SONGS[0], 1); app.processEvents()
e.stop()                                               # drive render() single-threaded, no audio callback racing
d1.quantize = False; d1.playing = False; d1.pitch = 0.5
d1.detected_bpm = d1.bpm = 120.0; d1.first_beat_sec = 0.0
_bl = d1.beat_frames()
with d1.lock:
    d1.pos = 100000.0
d1.beat_jump(4)
ok(abs(d1.pos - (100000.0 + 4 * _bl)) < 1.0, "beat jump +4 moves exactly four beats forward")
d1.beat_jump(-1)
ok(abs(d1.pos - (100000.0 + 3 * _bl)) < 1.0, "beat jump -1 moves one beat back")
d1.set_loop(2); _ls = d1.loop_start; _len = d1.loop_end - d1.loop_start
d1.beat_jump(4)
ok(abs((d1.loop_start - _ls) - 4 * _bl) < 1.0 and abs((d1.loop_end - d1.loop_start) - _len) < 1.0,
   "beat jump carries the active loop and keeps its length")
d1.loop_beats = 0
d1.slip = True; d1.playing = True
with d1.lock:
    d1.pos = 100000.0
    d1.slip_pos = 100000.0
d1.set_loop(1)
for _ in range(200):
    d1.render(512, 0.08, True)
_shadow, _real = d1.slip_pos, d1.pos
ok(_shadow > _real + 512, f"slip: the shadow playhead runs ahead while looping (shadow {_shadow:.0f} vs {_real:.0f})")
d1.loop_beats = 0
d1.render(512, 0.08, True)
ok(abs(d1.pos - (_shadow + 512)) < 1200, "slip: leaving the loop snaps playback to where the song would be")
d1.slip = False; d1.playing = False

# ---- microphone / talkover ----
e.mic_enabled = True; e.talkover = True; e.talkover_depth = 0.7; e.mic_gain = 1.0
_loud = np.ones((4096, 2), dtype=np.float32) * 0.3
for _ in range(20):
    e._mic_ring.push(_loud)
for _ in range(25):
    e._apply_mic(np.ones((512, 2), dtype=np.float32), 512)   # warm up the voice envelope
e._mic_ring.push(_loud)
_o = e._apply_mic(np.ones((512, 2), dtype=np.float32), 512)
ok(e._mic_env > 0.5, "talkover: the voice envelope rises while talking")
ok(abs(float(_o[0, 0]) - ((1.0 - 0.7 * e._mic_env) + 0.3)) < 0.02, "talkover: music ducks and the mic is added on top")
e.talkover = False
for _ in range(10):
    e._mic_ring.push(_loud)
_o2 = e._apply_mic(np.ones((512, 2), dtype=np.float32), 512)
ok(abs(float(_o2[0, 0]) - 1.3) < 0.02, "mic 'mix' mode adds the voice without ducking the music")
e.mic_enabled = False
_o3 = e._apply_mic(np.ones((512, 2), dtype=np.float32), 512)
ok(float(_o3[0, 0]) == 1.0, "mic off leaves the master untouched")
e.mic_device = None; e.mic_gain = 1.5; P.opt_mic = "talk"
_mst = P.get_settings()
ok(_mst.get("mic_gain") == 1.5 and _mst.get("opt_mic") == "talk", "mic settings (device, gain, mode) are saved")
