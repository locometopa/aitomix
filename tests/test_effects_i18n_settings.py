import os, sys, tempfile
os.environ['APPDATA'] = os.environ.get('AITOMIX_TEST_APPDATA') or tempfile.mkdtemp(prefix='aitomix_test_')
import time
sys.path.insert(0, os.path.join(os.getcwd(), 'app')); os.environ["QT_QPA_PLATFORM"] = "offscreen"
import numpy as np
from PySide6.QtWidgets import QApplication, QToolTip
from PySide6.QtCore import Qt, QPoint, QPointF, QEvent, QSettings
from PySide6.QtGui import QColor, QMouseEvent, QHelpEvent
app = QApplication(sys.argv)
import main
main.SETTINGS_ORG = "AtomixMP3ReplicaTest"
main.INSTANCE_SERVER = "AITOMIX-test-instance"  # don't talk to a real AITOMIX that may be open
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).clear()
from audio_engine import Deck, SAMPLE_RATE as SR, _Ring
from fxrack import FxUnit
from effects import EFFECTS, EFFECT_LIST
from audio_engine import Deck
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m, flush=True)

# ---------- effects DSP ----------
def deck_with_tone():
    d = Deck(1)
    t = np.arange(SR * 20) / SR
    sig = (0.3 * np.sin(2 * np.pi * 220 * t) + 0.3 * np.sin(2 * np.pi * 5000 * t)).astype(np.float32)
    d.samples = np.column_stack([sig, sig]); d.playing = True; d.bpm = 120.0
    return d

def run(d, n=200):
    return np.concatenate([d.render(512, 0.08, False) for _ in range(n)])

def band(x, lo, hi):
    sp = np.abs(np.fft.rfft(x[:, 0] * np.hanning(len(x)))); f = np.fft.rfftfreq(len(x), 1 / SR)
    return float(sp[(f > lo) & (f < hi)].sum())

d = deck_with_tone(); dry = run(d)
d = deck_with_tone(); d.fx_filter_cutoff = 0.15; d.set_effect("filter", True); lp = run(d)
ok(band(lp, 4000, 6000) < 0.05 * band(dry, 4000, 6000) and band(lp, 150, 300) > 0.5 * band(dry, 150, 300), "Filter low-pass cuts 5 kHz, keeps 220 Hz")
d = deck_with_tone(); d.fx_filter_cutoff = 0.85; d.set_effect("filter", True); hp = run(d)
ok(band(hp, 150, 300) < 0.05 * band(dry, 150, 300) and band(hp, 4000, 6000) > 0.5 * band(dry, 4000, 6000), "Filter high-pass cuts 220 Hz, keeps 5 kHz")
# echo: impulse -> repeats at beat fraction
d = Deck(1); imp = np.zeros((SR * 5, 2), np.float32); imp[100] = 1.0
d.samples = imp; d.playing = True; d.bpm = 120.0; d.fx_echo_time = 0.3; d.fx_echo_feedback = 0.6; d.set_effect("echo", True)
y = run(d, 300)[:, 0]
peaks = [i for i in np.flatnonzero(np.abs(y) > 0.05)]
d_exp = int(0.5 * 60 / 120 * SR)  # 1/2 beat at 120 BPM
ok(any(abs(p - (100 + d_exp)) < 3 for p in peaks) and any(abs(p - (100 + 2 * d_exp)) < 3 for p in peaks), f"Echo repeats every 1/2 beat ({d_exp} frames)")
ok(np.isfinite(y).all() and np.abs(y).max() <= 1.01, "Echo stable (no blow-up)")
# echo tail rings out after switching off
d.set_effect("echo", False); tail = run(d, 50)
ok(d._echo_tail < SR * 4, "Echo tail decays after switching off")
# overloop: track keeps advancing underneath
d = deck_with_tone(); d.pos = SR * 2.0; d.set_effect("overloop", True); p0 = d.pos; out = run(d, 100)
ok(d.pos > p0 + 100 * 512 * 0.9 and np.isfinite(out).all(), "Over-Loop plays over the running track (position advances)")
d.fx_overloop_mix = 1.0; a = run(d, 20); d.fx_overloop_mix = 0.0; b = run(d, 20)
ok(not np.allclose(a, b), "Over-Loop mix slider changes the blend")
# flanger rate slider changes output
d1 = deck_with_tone(); d1.fx_flanger_rate = 0.0; d1.set_effect("flanger", True); f1 = run(d1, 60)
d2 = deck_with_tone(); d2.fx_flanger_rate = 1.0; d2.set_effect("flanger", True); f2 = run(d2, 60)
ok(not np.allclose(f1, f2), "Flanger speed slider changes output")
# scratch modes
d = deck_with_tone(); d.scratching = True; d.scratch_vel = 0.0; d.scratch_hold = True; p = d.pos; run(d, 10)
ok(d.pos == p, "Scratch 'Activo': platter stops when mouse still")
d.scratch_hold = False; p = d.pos; run(d, 10)
ok(d.pos > p, "Scratch 'Sostener': track keeps playing while held")

# ---------- pre-listen output modes ----------
from audio_engine import AudioEngine
e = AudioEngine()
e.decks[1].samples = deck_with_tone().samples; e.decks[1].playing = True
e.crossfader = 1.0  # deck 1 off air -> deck 1 is pre-listen
class S: output_underflow = False
e.card_mode, e.out_mode = "1card", "headphones"; buf = np.zeros((512, 2), np.float32); e._callback(buf, 512, None, S())
ok(np.abs(buf[:, 0]).max() < 1e-6 and np.abs(buf[:, 1]).max() > 0.1, "Mono split: L=master (silent), R=pre-listen deck 1")
e.card_mode, e.out_mode = "2cards", "headphones"; e._cue_ring.clear(); buf = np.zeros((512, 2), np.float32); e._callback(buf, 512, None, S())
cue = np.zeros((512, 2), np.float32); e._cue_callback(cue, 512, None, S())
ok(np.abs(buf).max() < 1e-6 and np.abs(cue).max() > 0.1, "Dual: master silent, 2nd card gets pre-listen")
r = _Ring(SR, max_fill=1000); r.push(np.ones((5000, 2), np.float32)); ok(len(np.flatnonzero(r.pop(2000)[:, 0])) == 1000, "Ring caps latency (drops old audio)")

# ---------- GUI ----------
w = main.AtomixMP3Window(os.path.abspath("assets")); w.show(); app.processEvents()
P = w.panels; E = w.engine
E.mix_block_orig = E.mix_block; E.mix_block = lambda n: E.mix_block_orig(n) * 0.0
# effect slots
col = P.fx_cols[0]; col.set_effect("echo")
ok(isinstance(col, FxUnit) and col.effect == "echo" and len(col.knob_geoms()) == 2, "Slot swapped to Echo with 2 knobs")
col._toggle(); col.tick(); ok(E.decks[1].fx_echo and col.active, "Pad toggles Echo on deck 1")
col.set_value(0, 0.1); ok(abs(E.decks[1].fx_echo_feedback - 0.1) < 1e-9, "Knob drives echo feedback")
col.set_effect("brake"); ok(not E.decks[1].fx_echo, "Swapping slot switches the old effect off")
ok(len(col.knob_geoms()) == 1, "Brake shows a single knob")
# effects registry: every effect and parameter exists on the deck, defaults match the engine
dk = Deck(1)
std = [e for e in EFFECT_LIST if e.ui == "standard"]
ok(all(hasattr(dk, "fx_" + e.key) and all(abs(getattr(dk, prm.attr) - prm.default) < 1e-9 for prm in e.params)
       for e in std), "effects registry matches the deck (attributes + defaults)")
ok(all(1 <= len(e.params) <= 3 and all(isinstance(prm.fmt(v), str) for prm in e.params for v in (0, 0.5, 1))
       for e in std), "every effect has 1-3 knobs with readable values")
ok("stems" in EFFECTS and EFFECTS["stems"].ui == "stems", "stems are in the effects catalogue")
# mouse on a unit: pad click, knob drag / double-click / wheel
from PySide6.QtGui import QMouseEvent as _ME, QWheelEvent as _WE
from PySide6.QtCore import QPointF as _PF, QEvent as _EV, QPoint as _P
def mouse(wdg, kind, pt, mods=Qt.KeyboardModifier.NoModifier):
    btn = Qt.MouseButton.LeftButton if kind != _EV.Type.MouseMove else Qt.MouseButton.NoButton
    app.sendEvent(wdg, _ME(kind, pt, wdg.mapToGlobal(pt), btn, Qt.MouseButton.LeftButton, mods))
u = P.fx_cols[4]                       # deck B, slot 2 (Flanger)
u.set_effect("flanger")
P.setCurrentIndex(3); app.processEvents()
mouse(u, _EV.Type.MouseButtonPress, _PF(u.pad_rect().center()))
ok(E.decks[2].fx_flanger, "click on the pad switches Flanger on (deck B)")
u._toggle()
c, r_, _ = u.knob_geoms()[0]
v0 = u.value(0)
mouse(u, _EV.Type.MouseButtonPress, c); mouse(u, _EV.Type.MouseMove, _PF(c.x(), c.y() - 30))
mouse(u, _EV.Type.MouseButtonRelease, _PF(c.x(), c.y() - 30))
ok(abs(u.value(0) - min(1.0, v0 + 0.2)) < 0.02, f"dragging a knob up raises it ({v0:.2f} -> {u.value(0):.2f})")
mouse(u, _EV.Type.MouseButtonDblClick, c)
ok(abs(u.value(0) - EFFECTS["flanger"].params[0].default) < 1e-9, "double-click resets the knob")
we = _WE(c, u.mapToGlobal(c), _P(0, 0), _P(0, -120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
         Qt.ScrollPhase.NoScrollPhase, False)
app.sendEvent(u, we)
ok(u.value(0) < EFFECTS["flanger"].params[0].default, "mouse wheel turns the knob")
# selector menu: grouped by category, effects used by the deck's other slots disabled
m = u.build_menu()
acts = [a for a in m.actions() if a.data()]
ok(sorted(a.data() for a in acts) == sorted(EFFECTS) and any(a.isSeparator() for a in m.actions()),
   "menu lists every effect, grouped by category")
used = {x.effect for x in P.fx_racks[1].units if x is not u}
ok(all(a.isEnabled() == (a.data() not in used) for a in acts), "effects used in the other slots are disabled")
m.popup(u.mapToGlobal(u.sel_rect().bottomLeft())); app.processEvents()
img = m.grab().toImage()
ok(img.pixelColor(img.width() // 2, img.height() - 4).alpha() == 255, "menu has an opaque background (readable)")
m.close()
w.execute_action("effect2", "right"); ok(E.decks[2].fx_flanger, "shortcut 'Efecto 2' toggles the unit"); w.execute_action("effect2", "right")
# skin colours reach the rack
w.load_skin(os.path.abspath("assets/Skins/Moderna.xml")); app.processEvents()
ok(P.fx_theme.border.name().lower() == QColor(P.spec.border_color).name().lower(), "rack takes the skin's colours")
w.load_skin(os.path.abspath("assets/Skins/Default.xml")); app.processEvents()
u.grab()
# language
names = lambda: [P._opt_rows[k].lbl_name.text() for k in ("master_tempo", "security", "auto_sync")]
es = names()
P.set_language(os.path.abspath("assets/Languages/English.xml")); app.processEvents()
en = names()
ok(en != es and P.files_table.horizontalHeaderItem(0).text() == "Title" and "English" in P._opt_rows["language"].lbl_val.text(), f"English UI: {en}")
ok(P._opt_rows["security"].lbl_val.text().strip(": ") in ("Ask", "Ask "), f"value translated: {P._opt_rows['security'].lbl_val.text()!r}")
amix_tt = P._amix_btns[0].toolTip(); ok(amix_tt and amix_tt != "Mix Automático", f"sub-button tooltip translated: {amix_tt!r}")
P._cyc_language(); fr = names(); ok(fr != en, f"cycle -> {P.lang.lang_name}: {fr}")
# tooltips on the skin
b = [b for b in w.skin.buttons if b.action == "play_pause"][0]
q = next(QPoint(b.x + dx, b.y + dy) for dy in range(b.h) for dx in range(b.w) if w._hit_button(QPoint(b.x + dx, b.y + dy)) is b)
shown = []
orig_show = QToolTip.showText
QToolTip.showText = lambda pos, text, *a: shown.append(text)
P.opt_tooltips = True; app.sendEvent(w, QHelpEvent(QEvent.Type.ToolTip, q, w.mapToGlobal(q)))
P.opt_tooltips = False; app.sendEvent(w, QHelpEvent(QEvent.Type.ToolTip, q, w.mapToGlobal(q)))
QToolTip.showText = orig_show
ok(len(shown) == 1 and shown[0], f"Info-Burbujas on skin: {shown}; off -> none")
P.opt_tooltips = True
# scratch disabled
P.opt_scratch = "Disabled"; P.apply_scratch_mode(); r_ = w.skin.rhythm; pt = QPointF(r_.x + 50, r_.y + 30)
app.sendEvent(w, QMouseEvent(QEvent.Type.MouseButtonPress, pt, pt, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
ok(not w._drag_rhythm and w._drag_window_pos is None, "Scratch 'Inactivo': rhythm drag ignored")
app.sendEvent(w, QMouseEvent(QEvent.Type.MouseButtonRelease, pt, pt, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
P.opt_scratch = "Hold"; P.apply_scratch_mode(); ok(all(not d.scratch_hold for d in E.decks.values()), "Scratch 'Sostener' applied to decks")
# skin restyle
old = P.styleSheet(); import copy; spec = copy.copy(w.skin.browser); spec.text_color = "#123456"; P.apply_skin(spec)
ok("#123456" in P.styleSheet() and P.styleSheet() != old, "Skin change re-styles the panels")
P.apply_skin(w.skin.browser)
# settings round-trip
P.set_language(os.path.abspath("assets/Languages/German.xml"))
P.opt_security = "Always"; P.opt_mix_start = "FirstBeat"; E.master_tempo = True; E.pitch_range = 0.34; E.mix_length_sec = 20.0
P.fx_cols[3].set_effect("filter"); P.opt_multi_instance = False
P.playlist[:] = [os.path.abspath("assets/Sample Songs/" + f) for f in os.listdir("assets/Sample Songs")]
P.opt_security = "None"; w.close(); P.opt_security = "Always"; w.save_settings()
w2 = main.AtomixMP3Window(os.path.abspath("assets")); P2 = w2.panels; E2 = w2.engine
ok(P2.lang.lang_name == "German" and P2.opt_security == "Always" and P2.opt_mix_start == "FirstBeat", "Restored language + options")
ok(E2.master_tempo and E2.pitch_range == 0.34 and E2.mix_length_sec == 20.0, "Restored engine options")
ok(P2.fx_cols[3].effect == "filter" and len(P2.playlist) == 2, "Restored effect slots + playlist")
# multi-instance guard
server_ok = []
from PySide6.QtNetwork import QLocalServer
srv = QLocalServer(); QLocalServer.removeServer(main.INSTANCE_SERVER); srv.listen(main.INSTANCE_SERVER)
srv.newConnection.connect(lambda: server_ok.append(1))
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).setValue("multi_instance", False)
r1 = main._another_instance_running(); app.processEvents(); time.sleep(0.1); app.processEvents()
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).setValue("multi_instance", True)
r2 = main._another_instance_running()
ok(r1 and server_ok and not r2, "Multi Instancia off: 2nd launch wakes the 1st; on: allowed")
srv.close()
P2.opt_security = "None"; w2.close()
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).clear()
