"""Shortcuts editor/dispatch and sound routing. Run from the repo root: python tests/test_shortcuts_sound.py"""
import os, sys, tempfile
os.environ['APPDATA'] = os.environ.get('AITOMIX_TEST_APPDATA') or tempfile.mkdtemp(prefix='aitomix_test_')
import time
sys.path.insert(0, os.path.join(os.getcwd(), "app")); os.environ["QT_QPA_PLATFORM"] = "offscreen"
import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt, QEvent, QSettings, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
app = QApplication(sys.argv)
import main
main.SETTINGS_ORG = "AtomixMP3ReplicaTest"
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).clear()
import shortcuts as SC
from audio_engine import AudioEngine, SAMPLE_RATE as SR
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m, flush=True)

# ---------- .scu import ----------
found, total = SC.import_scu(os.path.abspath("assets/Default.scu"))
keys = {b.keys: b.action for b in found}
ok(total == 69 and keys.get("F1") == "sample1" and keys.get("F12") == "sample12" and keys.get("Space") == "play_pause"
   and keys.get("Tab") == "select_toggle" and keys.get("Esc") == "close", f"Default.scu: {len(found)} of {total} imported")

# ---------- routing ----------
e = AudioEngine()
tone = np.sin(2 * np.pi * 300 * np.arange(SR * 5) / SR).astype(np.float32) * 0.5
for c in (1, 2):
    e.decks[c].samples = np.column_stack([tone, tone]); e.decks[c].playing = True
class S: output_underflow = False
def block(card, out, ch=2, xf=0.0, d2_level=1.0):
    e.card_mode, e.out_mode, e.crossfader = card, out, xf
    e.decks[1].level, e.decks[2].level = 1.0, d2_level
    buf = np.zeros((512, ch), np.float32); e._cue_ring.clear(); e._callback(buf, 512, None, S())
    return buf, e._cue_ring.pop(512)
b, _ = block("4ch", "headphones", ch=4, xf=0.0)  # deck 1 on air, deck 2 pre-listen
ok(np.abs(b[:, 0:2]).max() > 0.1 and np.abs(b[:, 2:4]).max() > 0.1, "4ch headphones: 1-2 master, 3-4 pre-listen")
b, _ = block("4ch", "mixer", ch=4, xf=0.0, d2_level=0.0)
ok(np.abs(b[:, 0:2]).max() > 0.1 and np.abs(b[:, 2:4]).max() < 1e-6, "4ch mixer: deck 2 (muted) alone on 3-4, ignores crossfader")
b, _ = block("4ch", "mixer", ch=4, xf=1.0)
ok(np.abs(b[:, 0:2]).max() > 0.1, "mixer: deck 1 still out with crossfader on deck 2")
b, cue = block("2cards", "mixer", xf=0.5, d2_level=0.0)
ok(np.abs(b).max() > 0.1 and np.abs(cue).max() < 1e-6, "2 cards mixer: card 1 deck 1, card 2 deck 2")
b, _ = block("1card", "mixer", xf=0.5, d2_level=0.0)
ok(np.abs(b[:, 0]).max() > 0.1 and np.abs(b[:, 1]).max() < 1e-6, "1 card mixer: L deck 1, R deck 2")
e.cue_volume = 0.0; b, _ = block("1card", "headphones", xf=0.0); ok(np.abs(b[:, 1]).max() < 1e-6, "pre-listen volume 0 silences headphones")
e.cue_volume, e.cue_mix = 1.0, 1.0; e.decks[2].playing = False
b, _ = block("1card", "headphones", xf=0.0); ok(np.abs(b[:, 1]).max() > 0.1, "cue mix = 1 sends master to headphones")
e.cue_mix = 0.0
for c in (1, 2):
    e.decks[c].playing = False
e.play_test_tone("b", 0.1); b, _ = block("1card", "headphones")
ok(np.abs(b[:, 0]).max() < 1e-6 and np.abs(b[:, 1]).max() > 0.1, "test tone only on output 2")
ok(("2cards", "master") not in e.VALID_CONFIGS, "2 cards + speakers only is rejected (as the original)")

# ---------- GUI: dispatch ----------
w = main.AtomixMP3Window(os.path.abspath("assets")); w.show(); app.processEvents()
E = w.engine; E.mix_block_o = E.mix_block; E.mix_block = lambda n: E.mix_block_o(n) * 0.0
P = w.panels
def key(k, mods=Qt.KeyboardModifier.NoModifier, release=True, target=None):
    target = target or app.focusWidget() or w
    app.sendEvent(target, QKeyEvent(QEvent.Type.KeyPress, k, mods))
    if release:
        app.sendEvent(target, QKeyEvent(QEvent.Type.KeyRelease, k, mods))
d1 = E.decks[1]; w.active_deck = 1
key(Qt.Key.Key_1); ok(d1.loop_beats == 1, "key 1 -> loop1")
key(Qt.Key.Key_0); ok(d1.loop_beats == 0, "key 0 -> loop off")
key(Qt.Key.Key_PageUp); ok(d1.pitch > 0.5, "PgUp -> pitch +")
key(Qt.Key.Key_Backspace); ok(d1.pitch == 0.5, "Backspace -> pitch reset")
key(Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier, release=False); held = d1.pitch_bend
key_target = app.focusWidget() or w
app.sendEvent(key_target, QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier))
ok(held > 0 and d1.pitch_bend == 0.0, f"Ctrl+Right bends while held ({held}) and releases even if Ctrl is let go first")
key(Qt.Key.Key_Q); ok(d1.fx_brake, "Q -> effect 1 (Brake) on default deck"); key(Qt.Key.Key_Q)
key(Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier); ok(d1.kill_bass, "Ctrl+B -> kill bass")
P.files_table.setFocus(); P.files_table.selectRow(1); app.processEvents()
sel = P.selected_track()
key(Qt.Key.Key_2, Qt.KeyboardModifier.ControlModifier)
ok(sel and E.decks[2].path == sel, "Ctrl+2 loads the selected song on the right deck")
key(Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier); ok(P.playlist and P.playlist[-1] == sel, "Shift+Enter adds selection to playlist")
key(Qt.Key.Key_F3); time.sleep(0.05)
ok(any(v.pad_idx == 2 for v in E._active_samples) or E.sample_levels[2] > 0, "F3 triggers sample 3")
key(Qt.Key.Key_Tab); ok(w.active_deck == 2, "Tab still switches deck (focus in table)")

# ---------- shortcut dialog ----------
dlg = SC.ShortcutConfigDialog(w.shortcuts, w.lang, w)
n0 = dlg.tree.topLevelItemCount()
ok(n0 == len(SC.DEFAULT_BINDINGS) and n0 > 40, f"dialog lists {n0} shortcuts")
def fill_edit():
    ed = app.activeModalWidget()
    QTest.keyClick(ed.key_edit, Qt.Key.Key_K, Qt.KeyboardModifier.AltModifier)
    ed.cmb.setCurrentIndex(ed.cmb.findData("magic"))
    ed.deck_group.button(3).setChecked(True)
    ed._ok()
QTimer.singleShot(50, fill_edit); dlg._add()
new = next((b for b in dlg.bindings if b.keys == "Alt+K"), None)
ok(new is not None and new.action == "magic" and new.deck == "right", "Add: captured Alt+K -> Beatmix on right deck")
def tab_edit():
    ed = app.activeModalWidget()
    QTest.keyClick(ed.key_edit, Qt.Key.Key_Tab)
    ok(ed.key_edit.keys == "Tab", "Key capture records Tab (not focus change)")
    ed.reject()
QTimer.singleShot(50, tab_edit); dlg._add()
dlg._ok(); ok(w.shortcuts.lookup(Qt.Key.Key_K, Qt.KeyboardModifier.AltModifier) is not None, "OK applies the new binding")
w.active_deck = 1; E.decks[1].samples = E.decks[2].samples; E.decks[1].bpm, E.decks[2].bpm = 120.0, 126.0
key(Qt.Key.Key_K, Qt.KeyboardModifier.AltModifier)
ok(abs(E.decks[2].effective_bpm(E.pitch_range) - 120.0) < 0.5, "Alt+K syncs the RIGHT deck (target honoured)")
# persistence
P.opt_security = "None"; w.close()
w2 = main.AtomixMP3Window(os.path.abspath("assets"))
ok(w2.shortcuts.lookup(Qt.Key.Key_K, Qt.KeyboardModifier.AltModifier) is not None, "custom shortcuts persist across restarts")
# sound dialog
from panels import SoundConfigDialog
sd_ = SoundConfigDialog(w2.engine, w2.panels.ui_dir, w2.lang)
modes = [sd_.cmb_mode.itemData(i) for i in range(sd_.cmb_mode.count())]
ok("2cards:master" not in modes and all(tuple(m.split(":")) in w2.engine.VALID_CONFIGS for m in modes),
   "sound dialog only offers valid setups")
ok(sd_.cmb_mode.findData("1card:mixer") < 0, "unusual setups are hidden until 'Opciones avanzadas'")
sd_.btn_adv.setChecked(True)
sd_.cmb_mode.setCurrentIndex(sd_.cmb_mode.findData("1card:headphones"))
ok("Izquierdo = Master" in sd_.lbl_desc.text() and not sd_.sld_cue_vol.isHidden() and sd_.cmb_dev2.isHidden(),
   "1 card + headphones: description and headphone controls, no second card")
from panels import group_output_devices
_devs = [(0, "Asignador de sonido Microsoft - Output (MME)", 2), (1, "Auriculares (2- BT4877) (MME)", 2),
         (2, "1 - BenQ XR3501 (AMD High Defin (MME)", 2), (5, "Auriculares (2- BT4877) (Windows DirectSound)", 2),
         (6, "1 - BenQ XR3501 (AMD High Definition Audio Device) (Windows DirectSound)", 2),
         (8, "1 - BenQ XR3501 (AMD High Definition Audio Device) (Windows WASAPI)", 2),
         (9, "Auriculares (2- BT4877) (Windows WASAPI)", 2)]
_g = group_output_devices(_devs)
ok([x[0] for x in _g] == [9, 8] and _g[1][1].endswith("Audio Device)"),
   f"each card listed once, best Windows way (WASAPI), aliases dropped: {[x[1] for x in _g]}")
ok(len(group_output_devices(_devs, all_apis=True)) == len(_devs), "advanced: every Windows way can still be listed")
sd_.cmb_buf.setCurrentIndex(sd_.cmb_buf.findData(1024))
ok(sd_._apply() and w2.engine.block_frames == 1024 and w2.engine.out_mode == "headphones", f"apply reopens card ({w2.engine.output_latency_ms:.0f} ms)")
w2.panels.opt_security = "None"; w2.close()
w3 = main.AtomixMP3Window(os.path.abspath("assets"))
ok(w3.engine.block_frames == 1024 and w3.engine.out_mode == "headphones", "sound config persists")
w3.panels.opt_security = "None"; w3.close()
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).clear()
