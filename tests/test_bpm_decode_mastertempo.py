import os, sys, tempfile
os.environ['APPDATA'] = os.environ.get('AITOMIX_TEST_APPDATA') or tempfile.mkdtemp(prefix='aitomix_test_')
import time
sys.path.insert(0, os.path.join(os.getcwd(), 'app'))
import numpy as np
from audio_engine import detect_bpm, analyze_track, decode_audio_file, Deck, SAMPLE_RATE
SR=SAMPLE_RATE; rng=np.random.default_rng(1)
ok=lambda c,m: print(("PASS " if c else "FAIL ")+m, flush=True)
def synth(bpm, sec=90, offset=0.137):
    n=int(sec*SR); x=np.zeros(n,np.float32); t=np.arange(int(0.12*SR))/SR
    kick=(np.sin(2*np.pi*55*t*(1+2*np.exp(-t*30)))*np.exp(-t*25)).astype(np.float32)
    hat=(rng.standard_normal(int(0.03*SR))*np.exp(-np.arange(int(0.03*SR))/300)*0.3).astype(np.float32)
    b=60/bpm; k=0
    while offset+k*b < sec-0.2:
        i=int((offset+k*b)*SR); x[i:i+len(kick)]+=kick[:n-i]
        j=int((offset+(k+0.5)*b)*SR); 
        if j+len(hat)<n: x[j:j+len(hat)]+=hat
        k+=1
    x+=rng.standard_normal(n).astype(np.float32)*0.02
    return x
print("BPM synthetic (true -> detected, beat offset):")
errs=[]
for true in (92.0, 118.5, 124.0, 127.3, 128.0, 133.33, 140.0, 174.0/2+0.5):
    t=time.time(); bpm,fb=detect_bpm(synth(true)); errs.append(abs(bpm-true))
    b=60/true; ph=((fb-0.137)/b)%1; ph=min(ph,1-ph)
    print(f"  {true:7.2f} -> {bpm:7.2f}  phase err {ph*b*1000:5.1f} ms  ({time.time()-t:.2f}s)")
print("max BPM error:",round(max(errs),3)); ok(max(errs) < 0.05, "BPM detection within 0.05 on synthetic tracks")
for f in sorted(os.listdir("assets/Sample Songs")):
    t=time.time(); a,m=decode_audio_file("assets/Sample Songs/"+f); td=time.time()-t
    t=time.time(); bpm,fb,ag,env=analyze_track(a)
    print(f"{f[:45]:45s} dur {len(a)/SR:5.1f}s decode {td:.2f}s analyze {time.time()-t:.2f}s bpm {bpm} first {fb:.3f} | {m['author']} / {m['title']}")
# wav samples decode
a,_=decode_audio_file("assets/Samples/clap.wav"); print("wav sample", a.shape, a.dtype, float(abs(a).max()))
# corrupt
bad=os.path.join(os.environ.get("SP", os.environ.get("TEMP", ".")),"bad.mp3"); open(bad,"wb").write(b"\x00"*5000)
t=time.time()
try: decode_audio_file(bad); print("FAIL bad decoded")
except RuntimeError as e: ok(time.time()-t < 5, f"corrupt file -> RuntimeError in {time.time()-t:.2f}s")
# truncated real mp3 (corrupt tail)
raw=open("assets/Sample Songs/"+f,"rb").read(); tr=os.path.join(os.environ.get("SP", os.environ.get("TEMP", ".")),"trunc.mp3"); open(tr,"wb").write(raw[:len(raw)//2]+b"\xff\x00"*3000)
a,_=decode_audio_file(tr); ok(len(a) > SR*30, f"truncated mp3 decodes {len(a)/SR:.1f}s")
# master tempo: tone at 440Hz, pitch +8% -> output should stay 440 Hz, consume 1.08x
d=Deck(1); tone=np.sin(2*np.pi*440*np.arange(SR*20)/SR).astype(np.float32)*0.5
d.samples=np.column_stack([tone,tone]); d.playing=True; d.pitch=1.0
def run(mt, blocks=400):
    d.pos=0.0; d._rb_active=False; outs=[]
    t=time.time()
    for _ in range(blocks): outs.append(d.render(512,0.08,True,mt))
    el=(time.time()-t)/blocks*1000
    y=np.concatenate(outs)[:,0][SR//2:]; sp=np.abs(np.fft.rfft(y*np.hanning(len(y)))); f0=np.argmax(sp)*SR/len(y)
    return f0, d.pos/(blocks*512), el, float(np.abs(y).max())
for mt in (False,True):
    f0,ratio,ms,pk=run(mt); print(f"master_tempo={mt}: freq {f0:.1f} Hz, speed {ratio:.3f}x, {ms:.2f} ms/block, peak {pk:.2f}")
    ok(abs(f0 - (440.0 if mt else 475.2)) < 2 and abs(ratio - 1.08) < 0.02, f"master_tempo={mt}: pitch {'kept' if mt else 'follows speed'}")
# master tempo across loop + to end of track
d.pos=0; d.set_loop(4); [d.render(512,0.08,True,True) for _ in range(300)]
ok(d.loop_start<=d.pos<=d.loop_end, "loop with Master Tempo stays inside the loop")
d.loop_beats=0; d.pos=len(tone)-3000; d._rb_active=False
for _ in range(50): d.render(512,0.08,True,True)
ok(d.playing is False, "Master Tempo stops at end of track")
