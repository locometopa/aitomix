import os, sys, tempfile
os.environ['APPDATA'] = os.environ.get('AITOMIX_TEST_APPDATA') or tempfile.mkdtemp(prefix='aitomix_test_')
import time, threading
sys.path.insert(0, os.path.join(os.getcwd(), 'app')); os.environ["QT_QPA_PLATFORM"]="offscreen"
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt, QPoint, QPointF, QEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
app=QApplication(sys.argv)
import main; main.SETTINGS_ORG="AtomixMP3ReplicaTest"
from audio_engine import decode_audio_file
w=main.AtomixMP3Window(os.path.abspath("assets")); w.show(); app.processEvents()
ok=lambda c,m: print(("PASS " if c else "FAIL ")+m, flush=True)
# 4. audio thread
tids=[]; o=w.engine.mix_block
w.engine.mix_block=lambda n:(tids.append(threading.get_ident()),o(n)*0.0)[1]  # muted
import sounddevice as sd
print("device:", sd.query_devices(w.engine.output_device)["name"] if w.engine.output_device is not None else "default", "| latency ms:", round(w.engine.output_latency_ms,1), "| fallback err:", repr(w.engine.last_error))
t0=time.time()
while time.time()-t0<0.6: app.processEvents()
ok(len(tids)>0 and threading.get_ident() not in tids, f"audio off GUI thread ({len(tids)} blocks)")
# blocking GUI doesn't stop audio
n0=len(tids); time.sleep(0.5); ok(len(tids)>n0, f"audio keeps running while GUI blocked ({len(tids)-n0} blocks)")
# 2. shortcuts with table focus
fw=app.focusWidget(); print("focus:",type(fw).__name__)
d=w.engine.decks[1]; d.playing=False
QTest.keyClick(fw, Qt.Key.Key_Space); app.processEvents(); ok(d.playing, "Space via focused table toggles play")
QTest.keyClick(fw, Qt.Key.Key_Tab); app.processEvents(); ok(w.active_deck==2, "Tab switches active deck")
d2=w.engine.decks[2]
if d2.samples is None: w.load_track_to_deck(d.path, 2); app.processEvents()
d2.playing=False; d2.pos=44100*5.0; p0=d2.pos; xf=w.engine.crossfader
QTest.keyClick(app.focusWidget(), Qt.Key.Key_Right); app.processEvents()
ok(abs((d2.pos-p0)/44100+0.010)<1e-3 and w.engine.crossfader==xf, f"Right arrow moves the paused waveform right: song 10 ms back ({(d2.pos-p0)/44.1:.1f} ms), crossfader untouched")
QTest.keyClick(app.focusWidget(), Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier); app.processEvents()
ok(w.engine.crossfader>xf, "Shift+Right moves the crossfader")
d2.playing=True
QTest.keyPress(app.focusWidget(), Qt.Key.Key_Left); app.processEvents(); bend=d2.pitch_bend
QTest.keyRelease(app.focusWidget(), Qt.Key.Key_Left); app.processEvents()
ok(bend>0 and d2.pitch_bend==0, f"Left arrow while playing: waveform moves left = slight speed-up while held ({bend:+.2f})")
d2.playing=False
# saved shortcuts from before: Left/Right = crossfader are moved to the fine adjustment
from shortcuts import ShortcutMap, Binding
sm=ShortcutMap(); sm.set_bindings([Binding("Left","crossfader_left"),Binding("Right","crossfader_right"),Binding("Space","play_pause")])
sm.migrate_arrows()
acts={b.keys:b.action for b in sm.bindings}
ok(acts.get("Left")=="nudge_fwd" and acts.get("Right")=="nudge_back" and acts.get("Shift+Left")=="crossfader_left", f"old saved arrows migrated: {acts}")
sm.set_bindings([Binding("Left","nudge_back"),Binding("Right","nudge_fwd")]); sm.migrate_nudge_direction()
acts={b.keys:b.action for b in sm.bindings}
ok(acts=={"Left":"nudge_fwd","Right":"nudge_back"}, "1.0.4/1.0.5 arrows swapped so the waveform follows the arrow")
# wand: right = BPM only, left = BPM + phase + start on the beat
e=w.engine; a,b=e.decks[1],e.decks[2]
if a.samples is not None and b.samples is not None:
    b.playing=False; a.playing=True; a.pos=44100*10.0; b.pos=44100*5.0+1234
    b.pitch=0.5; e.magic_sync(2, align=False)
    ok(abs(b.effective_bpm(e.pitch_range)-a.effective_bpm(e.pitch_range))<0.05 and not b.playing and b.pos==44100*5.0+1234,
       "wand right-click: same BPM, position and play state untouched")
    e.magic_sync(2, align=True, start=True)
    ph=(b.beat_phase()-a.beat_phase()); ph-=round(ph)
    ok(b.playing and abs(ph)<0.01, f"wand left-click: starts the paused deck in phase (offset {ph:+.3f} beat)")
    a.playing=b.playing=False
w.panels.setCurrentIndex(1); w.panels.search_edit.setFocus(); app.processEvents()
pd=w.engine.decks[2].playing
QTest.keyClicks(w.panels.search_edit, "s p"); ok(w.panels.search_edit.text()=="s p" and w.engine.decks[2].playing==pd, "typing in search box not hijacked")
# 3. double click
calls=[]; ob=w._trigger_button; w._trigger_button=lambda b:(calls.append(b.action),ob(b))
b=[b for b in w.skin.buttons if b.action=="loop1"][0]; pt=None
for dy in range(b.h):
  for dx in range(b.w):
    if w._hit_button(QPoint(b.x+dx,b.y+dy)) is b: pt=QPointF(b.x+dx,b.y+dy); break
  if pt: break
for t in (QEvent.Type.MouseButtonPress,QEvent.Type.MouseButtonRelease,QEvent.Type.MouseButtonDblClick,QEvent.Type.MouseButtonRelease):
    app.sendEvent(w,QMouseEvent(t,pt,pt,Qt.MouseButton.LeftButton,Qt.MouseButton.NoButton,Qt.KeyboardModifier.NoModifier))
ok(calls==["loop1","loop1"], f"fast double click = 2 clicks {calls}")
# dblclick reset still works on level slider
s=[s for s in w.skin.sliders if s.action=="level" and s.chan==1][0]
w.engine.decks[1].level=0.3; sp=None
for dy in range(s.h):
  for dx in range(s.w):
    q=QPoint(s.x+dx,s.y+dy)
    if w._hit_slider(q) is s and w._hit_button(q) is None: sp=QPointF(q); break
  if sp: break
for t in (QEvent.Type.MouseButtonPress,QEvent.Type.MouseButtonRelease,QEvent.Type.MouseButtonDblClick,QEvent.Type.MouseButtonRelease):
    app.sendEvent(w,QMouseEvent(t,sp,sp,Qt.MouseButton.LeftButton,Qt.MouseButton.NoButton,Qt.KeyboardModifier.NoModifier))
ok(abs(w.engine.decks[1].level-1.0)<1e-6, "double click resets level slider")
# 5. scratch stops when mouse still (classic curves: drag = scratch by speed; modern waves grab the song)
w.panels.opt_waveform='classic'; w.active_deck=1; r=w.skin.rhythm; p1=QPointF(r.x+100,r.y+20); p2=QPointF(r.x+120,r.y+20)  # upper half = deck A
app.sendEvent(w,QMouseEvent(QEvent.Type.MouseButtonPress,p1,p1,Qt.MouseButton.LeftButton,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier))
app.sendEvent(w,QMouseEvent(QEvent.Type.MouseMove,p2,p2,Qt.MouseButton.NoButton,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier))
v=w.engine.decks[1].scratch_vel
t0=time.time()
while time.time()-t0<0.3: app.processEvents()
ok(v!=0 and w.engine.decks[1].scratch_vel==0, f"scratch vel {v} -> {w.engine.decks[1].scratch_vel} when mouse still")
app.sendEvent(w,QMouseEvent(QEvent.Type.MouseButtonRelease,p2,p2,Qt.MouseButton.LeftButton,Qt.MouseButton.NoButton,Qt.KeyboardModifier.NoModifier))
w.panels.opt_waveform='modern'
# 1. corrupt file
bad=os.path.join(os.environ.get("SP", os.environ.get("TEMP", ".")),"bad.mp3"); open(bad,"wb").write(b"\x00"*5000)
t=time.time()
try: decode_audio_file(bad); ok(False,"bad decode raised")
except Exception as e: ok(time.time()-t<15, f"corrupt file -> error in {time.time()-t:.1f}s: {e}")
try: decode_audio_file(bad+"x"); ok(False,"missing")
except Exception as e: ok(True, f"missing file -> {e}")
w.load_track_to_deck(bad,2); ok(bool(w.engine.decks[2].error_msg), "deck shows error message, app alive")
t=time.time(); a,_=decode_audio_file(os.path.abspath("assets/Sample Songs/We in Music - Now that love has gone [extract].mp3")); ok(len(a)>44100*80, f"good mp3 still decodes ({len(a)/44100:.1f}s in {time.time()-t:.1f}s)")
# play both decks with master tempo + pitch while GUI is busy -> count underflows
e=w.engine; e.master_tempo=True
for c in (1,2):
    dd=e.decks[c]; dd.pos=0; dd.pitch=0.9; dd.playing=True
u0=e.underflows; t0=time.time()
while time.time()-t0<3:
    app.processEvents(); x=sum(i*i for i in range(200000))  # busy GUI thread
ok(e.decks[1].pos>0 and e.decks[2].pos>0, f"both decks advance with master tempo (pos {e.decks[1].pos/44100:.1f}s)")
ok(e.underflows-u0==0, f"underflows during 3s busy GUI: {e.underflows-u0}; last_error={e.last_error!r}")
# panel toggle
w.panels._opt_rows["master_tempo"].clicked.emit(); ok(e.master_tempo is False and "Inactivo" in w.panels._opt_rows["master_tempo"].lbl_val.text(), "Master Tempo option row toggles engine")
from panels import SoundConfigDialog
dlg=SoundConfigDialog(e, w.panels.ui_dir); print("devices listed:", dlg.cmb_dev.count(), "| selected:", dlg.cmb_dev.currentText())
# recording still works
rec=os.path.join(os.environ.get("SP", os.environ.get("TEMP", ".")),"rec.wav"); e.rec_autostart=False; e.start_recording(rec); time.sleep(0.5); e.stop_recording()
import wave; wf=wave.open(rec); ok(wf.getnframes()>10000, f"recording wrote {wf.getnframes()} frames"); wf.close()
w.panels.opt_security="None"; w.close(); ok(w.engine._stream is None, "audio stream closed on close")
