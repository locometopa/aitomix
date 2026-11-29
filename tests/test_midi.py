"""MIDI controller support with a simulated Numark Party Mix (no hardware needed)."""
import os, sys, tempfile, time
os.environ["APPDATA"] = os.environ.get("AITOMIX_TEST_APPDATA") or tempfile.mkdtemp(prefix="aitomix_test_")
sys.path.insert(0, os.path.join(os.getcwd(), "app")); os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QSettings
app = QApplication(sys.argv)
import main
main.SETTINGS_ORG = "AtomixMP3ReplicaTest"
main.INSTANCE_SERVER = "AITOMIX-test-instance"
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).clear()
import midi
from audio_engine import SAMPLE_RATE
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m, flush=True)

ASSETS = os.path.abspath("assets")
SONGS = sorted(os.path.join(ASSETS, "Sample Songs", f) for f in os.listdir(os.path.join(ASSETS, "Sample Songs")))


class FakeBackend:
    def __init__(self):
        self.inputs_ = ["Party Mix MIDI"]
        self.sent = []
        self.open_in = None

    def list_inputs(self): return list(self.inputs_)
    def list_outputs(self): return list(self.inputs_)

    def open_input(self, index, cb):
        fake = self

        class In:
            def close(self): fake.open_in = None
        self.open_in = In()
        return self.open_in

    def open_output(self, index):
        fake = self

        class Out:
            def send(self, s, a, b): fake.sent.append((s, a, b))
            def close(self): pass
        return Out()


# real WinMM backend loads and lists ports without a device
try:
    wb = midi.WinMMBackend()
    ok(isinstance(wb.list_inputs(), list) and isinstance(wb.list_outputs(), list), f"WinMM ports listed: {wb.list_inputs()}")
except OSError as e:
    ok(False, f"WinMM backend: {e}")

profiles = midi.load_profiles()
pm = next((p for p in profiles if p.name == "Numark Party Mix"), None)
ok(pm is not None and len(pm.controls) >= 40, f"Party Mix profile loaded ({len(pm.controls) if pm else 0} controls)")
ok(len(pm.by_msg) == len([c for c in pm.controls if c["type"]]), "every mapped control has its own MIDI message")

win = main.AtomixMP3Window(ASSETS); win.show()
win.panels.opt_quantize = False; win._apply_stem_options()  # exact positions here; quantize has its own tests
e = win.engine; d1, d2 = e.decks[1], e.decks[2]
win.load_track_to_deck(SONGS[0], 1); win.load_track_to_deck(SONGS[1], 2)
fb = FakeBackend()
ctrl = midi.MidiController(win, backend=fb, profiles=profiles)
ctrl.scan()
ok(ctrl.connected and ctrl.profile is pm and ctrl.port_name == "Party Mix MIDI", "controller found by name and connected")

note = lambda st, n, v=127: ctrl.feed(st, n, v)
d1.playing = False
note(0x90, 0x00); note(0x80, 0x00, 0)
ok(d1.playing, "PLAY A starts deck A")
ctrl.update_leds()
ok((0x90, 0x00, 127) in fb.sent, "PLAY A LED lit")
note(0x90, 0x00); note(0x80, 0x00, 0)
ctrl.update_leds()
ok(not d1.playing and fb.sent[-1][:2] != (0x90, 0x00) or (0x90, 0x00, 1) in fb.sent, "PLAY again pauses, LED dimmed")
ctrl.feed(0xB1, 0x1C, 100); ok(abs(d2.level - 100 / 127) < 1e-6, "B volume fader")
ctrl.feed(0xB0, 0x09, 64); ok(d1.pitch == 0.5, "pitch fader centre = 0 %")
ctrl.feed(0xB0, 0x18, 0); ok(d1.high == 0.0, "TREBLE A")
ctrl.feed(0xB0, 0x19, 127); ok(d1.bass == 1.0, "BASS A")
ctrl.feed(0xBF, 0x08, 127); ok(e.crossfader == 1.0, "crossfader")
ctrl.feed(0xBF, 0x0A, 64); ok(abs(e.master_gain - 0.5) < 0.01, "MAIN volume")
ctrl.feed(0xBF, 0x08, 64)
# headphones
note(0x91, 0x1B); ok(e.pfl_chan == 2 and e.cue_chan == 2, "headphone button B: pre-listen deck B")
note(0x91, 0x1B); ok(e.pfl_chan is None, "again: back to automatic")
# pads: hot cues
d1.playing = False; d1.pos = SAMPLE_RATE * 3.0
note(0x94, 0x14); ok(d1.hotcues[0] == SAMPLE_RATE * 3.0, "pad 1 (HOT CUE) sets hot cue 1")
d1.pos = SAMPLE_RATE * 9.0
note(0x94, 0x14); ok(d1.pos == SAMPLE_RATE * 3.0, "pad 1 again jumps to it")
# pad mode loop
note(0x94, 0x0B); ok(ctrl.pad_mode[1] == "loop", "PAD MODE Loop")
note(0x94, 0x15); ok(d1.loop_beats == 2, "pad 2 in Loop mode: 2-beat loop")
note(0x94, 0x15); ok(d1.loop_beats == 0, "again: loop off")
# pad mode effect -> slot 1
note(0x95, 0x18)
u = next(x for x in win.panels.fx_cols if x.chan == 2)
was = u.is_on(); note(0x95, 0x14)
ok(u.is_on() != was, "pad 1 in Effect mode toggles deck B's first effect")
note(0x95, 0x14)
# jog: paused = search, playing = bend, scratch mode
d1.playing = False; p0 = d1.pos
ctrl.feed(0xB0, 0x06, 0x05)
ok(abs((d1.pos - p0) / SAMPLE_RATE - 5 * midi.JOG_REV_SEC / midi.JOG_TICKS_PER_REV) < 1e-6, "jog moves a paused deck")
ctrl.feed(0xB0, 0x06, 0x7D)
ok(abs(d1.pos - p0 - 2 * midi.JOG_REV_SEC / midi.JOG_TICKS_PER_REV * SAMPLE_RATE) < 1, "jog backwards (0x7D = -3)")
d1.playing = True
ctrl.feed(0xB0, 0x06, 0x03); ok(d1.pitch_bend > 0, "jog while playing bends the speed")
time.sleep(0.1); ctrl.process(); ok(d1.pitch_bend == 0.0, "bend ends when the jog stops")
note(0x90, 0x07); ctrl.feed(0xB0, 0x06, 0x04)
ok(d1.scratching and d1.scratch_vel > 0, "scratch mode: jog scratches")
time.sleep(0.1); ctrl.process(); ok(not d1.scratching and d1.scratch_vel == 0, "scratch ends when the jog stops")
note(0x90, 0x07); d1.playing = False
# sync
d2.pitch = 0.5; d2.playing = False
note(0x91, 0x02)
ok(abs(d2.effective_bpm(e.pitch_range) - d1.effective_bpm(e.pitch_range)) < 0.05, "SYNC B matches deck A's BPM")
# browse + load
win.panels.setCurrentIndex(0)
t = win.panels.files_table; t.setCurrentCell(0, 0)
ctrl.feed(0xBF, 0x00, 0x01)
ok(t.currentRow() == min(1, t.rowCount() - 1), "BROWSE turns the song list")
sel = win.panels.selected_track()
note(0x9F, 0x03)
ok(sel and d2.path == sel, "LOAD 2 loads the selected song on deck B")
# learn the FILTER knob (not in the public map)
ctrl.learn_id = "filter1"
ctrl.feed(0xB0, 0x1A, 30)
c = pm.control("filter1")
ok(c["type"] == "cc" and c["num"] == 0x1A and ctrl.learn_id is None, "FILTER A learnt from the knob")
ok(os.path.isfile(pm.override_file()), "learnt control saved for the next start")
ctrl.feed(0xB0, 0x1A, 20); ok(d1.fx_filter and d1.fx_filter_cutoff < 0.5, "FILTER left: low-pass")
ctrl.feed(0xB0, 0x1A, 64); ok(not d1.fx_filter, "FILTER centre: off")
again = next(p for p in midi.load_profiles() if p.name == "Numark Party Mix")
ok(again.control("filter1")["num"] == 0x1A, "learnt mapping loaded again")
pm.reset(); pm.save_overrides()
# dialog
dlg = midi.MidiDialog(ctrl, win.lang, win)
ok(dlg.table.rowCount() == len(pm.controls) and "Party Mix" in dlg.lbl_dev.text(), "MIDI dialog lists the controls")
dlg.done(0)
# unplugged
fb.inputs_ = []
ctrl.scan(); ok(not ctrl.connected, "unplugging is noticed")
ctrl.close()
for d in (d1, d2):
    d.playing = False
win.close()
