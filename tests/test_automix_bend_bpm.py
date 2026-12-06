import os, sys, tempfile
os.environ['APPDATA'] = os.environ.get('AITOMIX_TEST_APPDATA') or tempfile.mkdtemp(prefix='aitomix_test_')
import time, wave, shutil
sys.path.insert(0, os.path.join(os.getcwd(), 'app')); os.environ["QT_QPA_PLATFORM"]="offscreen"
import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt, QPoint, QPointF, QEvent
from PySide6.QtGui import QMouseEvent
app=QApplication(sys.argv)
SP=os.environ.get("SP", os.environ.get("TEMP", ".")); SR=44100
ok=lambda c,m: print(("PASS " if c else "FAIL ")+m, flush=True)
# synthetic tracks
tdir=os.path.join(SP,"tracks"); shutil.rmtree(tdir,ignore_errors=True); os.makedirs(tdir)
def mk(name,bpm,sec):
    n=sec*SR; x=np.zeros(n,np.float32); t=np.arange(int(0.1*SR))/SR
    kick=np.sin(2*np.pi*60*t)*np.exp(-t*30); b=60/bpm; k=0
    x[:]=np.random.randn(n)*0.01
    while 1.0+k*b<sec-1.5:
        i=int((1.0+k*b)*SR); x[i:i+len(kick)]+=kick; k+=1
    p=os.path.join(tdir,name); wf=wave.open(p,"wb"); wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(SR)
    wf.writeframes((np.clip(x,-1,1)*30000).astype(np.int16).tobytes()); wf.close(); return p
tracks=[mk(f"DJ {i} - Track {i}.wav",bpm,25) for i,bpm in enumerate((124,126,128))]
cache=os.path.join(os.environ["APPDATA"],"AITOMIX","bpm_cache.json")
import main; main.SETTINGS_ORG="AtomixMP3ReplicaTest"
w=main.AtomixMP3Window(os.path.abspath("assets")); w.show(); app.processEvents()
P=w.panels; e=w.engine
e.mix_block_orig=e.mix_block; e.mix_block=lambda n: e.mix_block_orig(n)*0.0  # mute speakers
def mouse(t,pt,btn):
    pf=QPointF(pt); app.sendEvent(w,QMouseEvent(t,pf,pf,btn,btn if t!=QEvent.Type.MouseButtonRelease else Qt.MouseButton.NoButton,Qt.KeyboardModifier.NoModifier))
def point_on(spec,hit):
    for dy in range(spec.h):
        for dx in range(spec.w):
            q=QPoint(spec.x+dx,spec.y+dy)
            if hit(q) is spec: return q
# --- bend: crossfader
xf=[s for s in w.skin.sliders if s.action=="crossfader"][0]
e.crossfader=0.5; q=QPoint(xf.x+xf.w-3, xf.y+xf.h//2)
if w._hit_slider(q) is not xf: q=point_on(xf,w._hit_slider)
mouse(QEvent.Type.MouseButtonPress,q,Qt.MouseButton.RightButton); during=e.crossfader
mouse(QEvent.Type.MouseButtonRelease,q,Qt.MouseButton.RightButton)
ok(abs(during-0.5)>0.1 and abs(e.crossfader-0.5)<1e-6, f"crossfader bend {during:.2f} -> back to {e.crossfader:.2f}")
# --- bend: pitch circle deck 1
ps=[s for s in w.skin.sliders if s.action=="pitch" and s.chan==1][0]; d1=e.decks[1]; d1.pitch=0.5
q=None
for dy in range(ps.h):
    for dx in range(ps.w):
        qq=QPoint(ps.x+dx,ps.y+dy)
        if w._hit_slider(qq) is ps and w._hit_button(qq) is None and abs(w._slider_val_from_point(ps,qq)-0.5)>0.2: q=qq; break
    if q: break
mouse(QEvent.Type.MouseButtonPress,q,Qt.MouseButton.RightButton); during=d1.pitch
mouse(QEvent.Type.MouseButtonRelease,q,Qt.MouseButton.RightButton)
ok(abs(during-0.5)>0.1 and d1.pitch==0.5, f"pitch bend {during:.2f} -> back to {d1.pitch}")
# --- bend: loop button momentary
lb=[b for b in w.skin.buttons if b.action=="loop2" and b.chan==1][0]; q=point_on(lb,w._hit_button)
d1.pos=SR*10; mouse(QEvent.Type.MouseButtonPress,q,Qt.MouseButton.RightButton); during=d1.loop_beats
mouse(QEvent.Type.MouseButtonRelease,q,Qt.MouseButton.RightButton)
ok(during==2 and d1.loop_beats==0, f"loop2 momentary: held={during} released={d1.loop_beats}")
# --- left click still toggles loop normally
mouse(QEvent.Type.MouseButtonPress,q,Qt.MouseButton.LeftButton); mouse(QEvent.Type.MouseButtonRelease,q,Qt.MouseButton.LeftButton)
ok(d1.loop_beats==2, "left click loop still latches")
# --- seek out of loop releases it
sp=[s for s in w.skin.sliders if s.action=="song_pos" and s.chan==1][0]
w._set_slider_value(sp,0.9); ok(d1.loop_beats==0 and d1.pos>SR*40, "seeking outside loop releases it")
# --- BPM table
P._populate_track_table(P.files_table, tdir)
ok(P.bpm.pending_count()==0, "showing a list does not start any analysis by itself")
P.bpm.request(list(tracks))     # what "Analizar biblioteca" does first
t0=time.time(); vals=[]
while time.time()-t0<20:
    app.processEvents(); vals=[P.files_table.item(r,2).text() for r in range(P.files_table.rowCount())]
    if all(vals): break
    time.sleep(0.05)
ok(vals==["124.0","126.0","128.0"], f"BPM column filled once analysis is requested: {vals} ({time.time()-t0:.1f}s)")
P.bpm.set(tracks[0],150.0,manual=True); P.bpm.set(tracks[0],124.0)  # detection must not overwrite manual
ok(P.bpm.get(tracks[0])==150.0, "manual BPM survives re-detection")
w.load_track_to_deck(tracks[0],1,force=True); ok(e.decks[1].bpm==150.0, "deck uses manual BPM")
P.bpm.set(tracks[0],124.0,manual=True)
# --- security
d2=e.decks[2]; d2.playing=True; before=d2.path
P.opt_security="Always"; w.load_track_to_deck(tracks[1],2); ok(d2.path==before, "Seguridad=Siempre blocks loading on air")
P.opt_security="Ask"; w._confirm=lambda *a: False; w.load_track_to_deck(tracks[1],2); ok(d2.path==before, "Seguridad=Preguntar + No keeps track")
w._confirm=lambda *a: True; w.load_track_to_deck(tracks[1],2); ok(d2.path==tracks[1], "Seguridad=Preguntar + Yes loads")
d2.playing=True; w._confirm=lambda *a: False; w._handle_shortcut(Qt.Key.Key_Escape); app.processEvents(); ok(w.isVisible(), "Esc while playing asks and stays open")
d2.playing=False; e.decks[1].playing=False
# --- AutoMix simulation (drive the mixer manually, fast)
e.stop(); e.mix_block=e.mix_block_orig
for c in (1,2):
    dd=e.decks[c]; dd.samples=None; dd.path=""; dd.playing=False
e.crossfader=0.0; e.mix_length_sec=5.0; P.opt_mix_end="End"
P.playlist[:]=list(tracks); P._sync_playlist_tables()
P._amix_btns[0].setChecked(True); P._on_amix_toggled(True)
ok(all(b.checked for b in P._amix_btns), "AutoMix button state synced in both drawers")
log=[]; on_air_prev=None; silent_blocks=0; sim=0.0
while sim<110 and w.automix_on:
    out=e.mix_block(1024); sim+=1024/SR
    if np.abs(out).max()<1e-3 and sim>1.5: silent_blocks+=1
    if int(sim*30)!=int((sim-1024/SR)*30): w._automix_step()
    air=tuple(c for c in (1,2) if e.decks[c].playing)
    if air!=on_air_prev:
        log.append((round(sim,1), air, round(e.crossfader,2), [os.path.basename(e.decks[c].path)[:9] for c in air])); on_air_prev=air
for l in log: print("   ",l)
played=[l for l in log if len(l[1])==2]
ok(len(played)==2, f"two crossfades happened (overlaps: {len(played)})")
ok(not w.automix_on and P.playlist==[], f"automix ended when playlist exhausted at {sim:.0f}s")
ok(not any(b.checked for b in P._amix_btns), "AutoMix buttons unchecked at the end")
ok(silent_blocks*1024/SR<4.0, f"silence during set: {silent_blocks*1024/SR:.1f}s (track tails/intros only)")
P.opt_security="None"; w.close()
ok(os.path.exists(cache), "bpm_cache.json written")
