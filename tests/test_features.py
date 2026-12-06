"""New features: beat-synced effects, per-song memory, key detection / harmonic list, MP3 recording."""
import os, sys, tempfile, time
os.environ["APPDATA"] = os.environ.get("AITOMIX_TEST_APPDATA") or tempfile.mkdtemp(prefix="aitomix_test_")
sys.path.insert(0, os.path.join(os.getcwd(), "app")); os.environ["QT_QPA_PLATFORM"] = "offscreen"
import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QSettings, Qt
app = QApplication(sys.argv)
import main
main.SETTINGS_ORG = "AtomixMP3ReplicaTest"
main.INSTANCE_SERVER = "AITOMIX-test-instance"
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).clear()
from audio_engine import Deck, SAMPLE_RATE as SR, decode_audio_file, wav_to_mp3
from effects import EFFECTS
import keydetect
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

# ---------- effects ----------
d = Deck(1); d.load(SONGS[0]); d.playing = True
def render(n=40):
    return np.concatenate([d.render(512, 0.08, True, False) for _ in range(n)])
d.pos = SR * 20; ref = render()
for fx in ("gate", "roll", "crush", "phaser", "reverb"):
    ok(fx in EFFECTS and all(hasattr(d, prm.attr) for prm in EFFECTS[fx].params), f"{fx}: in the effects menu with its knobs")
d.pos = SR * 20; d.set_effect("gate", True); d.fx_gate_depth = 1.0; g = render(); d.set_effect("gate", False)
env = np.sqrt(np.convolve(g[:, 0] ** 2, np.ones(256) / 256, "valid"))
ok(env.min() < 0.05 * env.max(), "Gate chops the sound to silence on the beat")
d.pos = SR * 20; d.fx_roll_len = 0.3; d.set_effect("roll", True); r = render(30); d.set_effect("roll", False)
L = int((60.0 / d.bpm) * SR * (1 / 8))
ok(np.allclose(r[200:200 + 512], r[200 + L:200 + L + 512], atol=1e-3), "Roll repeats a 1/8 beat slice")
ok(d.pos > SR * 20 + 30 * 512 * 0.9, "Roll: the song kept running underneath")
d.pos = SR * 20; d.set_effect("crush", True); d.fx_crush_bits = 1.0; c = render(10); d.set_effect("crush", False)
ok(len(np.unique(c[:, 0])) < 20, f"Bitcrusher: 4-bit sound ({len(np.unique(c[:, 0]))} levels)")
d.pos = SR * 20; d.set_effect("phaser", True); ph = render(); d.set_effect("phaser", False)
ok(np.isfinite(ph).all() and not np.allclose(ph, ref, atol=1e-3), "Phaser changes the sound")
d.pos = SR * 20; d.set_effect("reverb", True); render(40); d.set_effect("reverb", False)
p0 = d.pos; tail = render(20)
d2_ = Deck(2); d2_.load(SONGS[0]); d2_.playing = True; d2_.pos = p0
dry = np.concatenate([d2_.render(512, 0.08, True, False) for _ in range(20)])
ok(np.abs(tail - dry).max() > 1e-3, "Reverb rings out after switching off")
render(300)
p1 = d.pos; d2_.pos = p1
ok(np.allclose(render(4), np.concatenate([d2_.render(512, 0.08, True, False) for _ in range(4)]), atol=1e-5),
   "…and ends (dry sound again)")
d.playing = False

# ---------- brake length, filter resonance, pre-roll ----------
from audio_engine import brake_seconds
for v_ in (0.0, 1.0):
    d.playing = True; d.pos = SR * 20; d.fx_brake_speed = 1.0; d.fx_brake_rate = v_; d.set_effect("brake", True)
    n_ = 0
    while d.fx_brake_speed > 0 and n_ < 3000:
        d.render(512, 0.08, True, False); n_ += 1
    d.set_effect("brake", False); d.fx_brake_speed = 1.0
    ok(abs(n_ * 512 / SR - brake_seconds(v_)) < 0.05, f"Brake knob {v_}: stops in {n_ * 512 / SR:.1f} s")
ok(EFFECTS["brake"].params[0].fmt(1.0) == "6.0 s", "Brake knob reads as a duration (up to 6 s)")
from scipy.signal import freqz
d.fx_filter_cutoff = 0.25; d.set_effect("filter", True)
def peak_rel(r_):
    d.fx_filter_reso = r_; d._filter_key = None; d._fx_filter(np.zeros((8, 2), np.float32))
    (b1, a1), (b2, a2), _c = d._filter_coeffs
    _, h1 = freqz(b1, a1, 4096, fs=SR); _, h2 = freqz(b2, a2, 4096, fs=SR)
    h = np.abs(h1 * h2)
    return 20 * np.log10(h.max() / h[1])
ok(peak_rel(1.0) > 18 and peak_rel(0.0) < 1, f"Filter resonance: +{peak_rel(1.0):.0f} dB peak at the cutoff (24 dB/oct)")
d.set_effect("filter", False)
d.playing = True; d.pos = -SR * 0.5
pre = np.concatenate([d.render(512, 0.08, True, False) for _ in range(60)])
first = int(np.argmax(np.abs(pre[:, 0]) > 1e-4))
lead = int(np.argmax(np.abs(d.samples[:, 0]) * d.level > 1e-4)) / SR      # the song's own quiet start
ok(0.49 <= first / SR <= 0.5 + lead + 0.02,
   f"before the start the deck plays silence, then the song ({first / SR:.2f} s; song's own lead-in {lead:.2f} s)")
d.playing = False

# ---------- key ----------
ok(d.key == "8A" and d.key_name == "Am", f"key detected on load: {d.key} ({d.key_name})")
ok(keydetect.compatible("8A", "9A") == 1 and keydetect.compatible("8A", "8B") == 1 and keydetect.compatible("8A", "2B") == 0,
   "Camelot rules: neighbours and relative major/minor")

# ---------- window: per-song memory ----------
win = main.AtomixMP3Window(ASSETS); win.show()
win.panels.opt_quantize = False; win._apply_stem_options()  # exact positions here; quantize has its own tests
win.panels.opt_ai_stems = "off"; win._apply_stem_options()
e = win.engine; d1 = e.decks[1]
win.load_track_to_deck(SONGS[0], 1)
d1.pos = SR * 3.0; d1.hotcue(0); d1.pos = SR * 12.5; d1.hotcue(2)
d1.cue_pos = SR * 1.5; d1.pos = SR * 8.0; d1.set_loop(4)
win.load_track_to_deck(SONGS[1], 1)
ok(d1.hotcues == [None] * 4 and d1.path == SONGS[1], "another song: clean hot cues")
win.load_track_to_deck(SONGS[0], 1)
ok(d1.hotcues[0] == SR * 3.0 and d1.hotcues[2] == SR * 12.5 and d1.cue_pos == SR * 1.5,
   "the song comes back with its hot cues and cue point")
ok(d1.loop_beats == 0 and d1.saved_loop and d1.saved_loop[1] == 4, "its last loop is remembered (not active)")
d1.pos = 0.0; win.execute_action("reloop", "left")
ok(d1.loop_beats == 4 and abs(d1.loop_start - SR * 8.0) < 2, "Reloop brings that loop back")
win.execute_action("hotcue_clear3", "left"); ok(d1.hotcues[2] is None, "delete hot cue action")
win._remember_tracks()
ok(os.path.isfile(win.trackdb.file), "song memory saved to tracks.json")
import trackdb
again = trackdb.TrackDB(win.trackdb.file)
ok(again.get(SONGS[0])["hotcues"][0] == 3.0, "…and read back on the next start")

# ---------- harmonic list ----------
P = win.panels
P.setCurrentIndex(0)
P._fill_table_with_paths(P.files_table, SONGS)
kc = P.files_table.cols.index("key")
P.bpm.request(list(SONGS))      # what "Analizar biblioteca" does first
ok(pump(30, lambda: all(P.files_table.item(r_, kc) and P.files_table.item(r_, kc).text() for r_ in range(len(SONGS)))),
   "Tono column filled once analysis is requested")
P.set_reference_key("9A")
it = P.files_table.item(0, kc)
ok(it.foreground().color().name().lower() == "#38d39f" and not it.font().bold(), "8A next to 9A on air: green")
P.set_reference_key("8A")
ok(P.files_table.item(0, kc).font().bold(), "same key: bold green")
P.set_reference_key("2B")
ok(P.files_table.item(0, kc).foreground().color().name().lower() != "#38d39f", "clashing key: normal colour")
bc = P.files_table.cols.index("bpm")
P.files_table.sortItems(bc, Qt.SortOrder.DescendingOrder)
vals = [float(P.files_table.item(r_, bc).text()) for r_ in range(P.files_table.rowCount())]
ok(vals == sorted(vals, reverse=True), f"click on Bpm sorts numerically ({vals})")

# ---------- MP3 recording ----------
outdir = tempfile.mkdtemp(prefix="aitomix_rec_")
target = os.path.join(outdir, "mix.mp3")
e.rec_format = "mp3"; e.rec_autostart = False
e.start_recording(target)
ok(e.rec_path.endswith("mix.wav"), "records to a WAV while going")
silence = np.zeros((SR * 2, 2), np.float32)
d1.playing = True
pump(1.5)
d1.playing = False
e.stop_recording()
ok(pump(30, lambda: e.rec_converting == 0 and os.path.isfile(target)), "stopping makes mix.mp3")
ok(not os.path.exists(os.path.join(outdir, "mix.wav")), "…and removes the WAV")
s_, _ = decode_audio_file(target)
ok(len(s_) > SR * 0.5, f"the MP3 plays ({len(s_) / SR:.1f} s)")
e.rec_format = "wav"
win.close()
