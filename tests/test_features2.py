"""AutoMix with stems, song lists, analyse-all, pad modes, live broadcast (fake Icecast)."""
import io, os, socket, sys, tempfile, threading, time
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
from audio_engine import SAMPLE_RATE as SR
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

win = main.AtomixMP3Window(ASSETS); win.show()
win.panels.opt_quantize = False; win._apply_stem_options()  # exact positions here; quantize has its own tests
win.panels.opt_ai_stems = "off"; win._apply_stem_options()
e = win.engine; d1, d2 = e.decks[1], e.decks[2]
win.load_track_to_deck(SONGS[0], 1); win.load_track_to_deck(SONGS[1], 2)
P = win.panels

# ---------- AutoMix with stems ----------
e.automix_stems = True
e.crossfader = 0.0; d1.playing = True; d2.playing = False
e.trigger_automix()
on = lambda d: [k for k, v in d.stem_on.items() if v]
ok(on(d2) == ["drums"] and all(d1.stem_on.values()), f"mix starts: new song drums only ({on(d2)})")
seen = {}
for p in (0.32, 0.4, 0.55, 0.65, 0.75):
    e._stem_transition(p)
    seen[p] = (sorted(on(d2)), sorted(on(d1)))
ok("vocals" not in seen[0.32][1] and "bass" in seen[0.32][1], "30 %: old vocals out (no vocal clash)")
ok("bass" in seen[0.4][0] and "bass" not in seen[0.4][1], "35 %: basses swapped (one bassline)")
ok("other" in seen[0.55][0], "50 %: new melody in")
ok("other" not in seen[0.65][1], "60 %: old melody out")
ok(sorted(seen[0.75][0]) == ["bass", "drums", "other", "vocals"], "70 %: new song complete")
e.mix_length_sec = 1.0
for _ in range(200):
    e.mix_block(512)
    if not e.automix_active:
        break
ok(not e.automix_active and e.crossfader == 1.0 and all(d1.stem_on.values()) and all(d2.stem_on.values()),
   "end of the mix: crossfader over, every part back on both decks")
d1.playing = d2.playing = False
e.automix_stems = False

# ---------- song lists ----------
import crates
name = crates.create("Para la fiesta")
P.add_to_list(SONGS[0], name); P.add_to_list(SONGS[1], name); P.add_to_list(SONGS[0], name)
ok(crates.load(name) == [SONGS[0], SONGS[1]], "list keeps each song once")
names_in_tree = [P.lists_root.child(i).text(0) for i in range(P.lists_root.childCount())]
ok(name in names_in_tree, "Mis listas shows it in the folder tree")
P.show_list(name)
ok(P.files_table.rowCount() == 2 and P.files_table.current_list == name, "clicking the list shows its songs")
P._remove_from_current_list(SONGS[1])
ok(crates.load(name) == [SONGS[0]] and P.files_table.rowCount() == 1, "remove from list")
ok(open(os.path.join(crates.lists_dir(), name + ".m3u8"), encoding="utf-8").read().startswith("#EXTM3U"),
   "lists are plain M3U files")
crates.delete(name); P._fill_lists()
ok(name not in crates.names(), "delete list")

# ---------- analyse everything ----------
P.all_indexed_tracks[:] = list(SONGS)
P.bpm._cache.clear()
P.analyze_library()
ok(pump(60, lambda: all(P.bpm.get_key(s_) for s_ in SONGS)), "Analizar todo: BPM and key of the whole library")
pump(0.3)
ok(P.btn_analyze.text() == main.extra_string(P.lang, "AnalyzeAll"), "button back to 'Analizar todo' when done")

# ---------- pad modes ----------
win.execute_action("padmode_loop", "left")
ok(win.pad_mode[1] == "loop" and win.midi.pad_mode is win.pad_mode, "pad mode shared by screen and controller")
win.execute_action("pad2", "left"); ok(d1.loop_beats == 2 and win.pad_lit(1, 1), "Loop mode: pad 2 = 2-beat loop (lit)")
win.execute_action("pad2", "left")
win.execute_action("padmode_hotcue", "left")
d1.pos = SR * 6.0; win.execute_action("pad4", "left")
ok(d1.hotcues[3] == SR * 6.0, "Hot Cue mode: pad 4 sets hot cue 4")
win.load_skin(os.path.join(ASSETS, "Skins", "Party.xml")); pump(0.1)
modes = [b for b in win.skin.buttons if b.action.startswith("padmode_") and b.chan == 1]
ok(len(modes) == 4 and any(win._is_button_selected(b) and b.action == "padmode_hotcue" for b in modes),
   "Party skin: CUE / LOOP / SMPL / FX buttons, current one lit")

# ---------- dub siren (Samples panel) ----------
sir = e.siren
sw = P.siren_widget
P.setCurrentIndex(2); pump(0.2)
ok(sw.isVisible() and all(st.isVisible() for st in P.sample_strips), "Samples: the 12 strips and the SIRENA DUB block")
from PySide6.QtGui import QMouseEvent as _ME
from PySide6.QtCore import QPointF as _PF, QEvent as _EV
def smouse(kind, pt):
    sw.__getattribute__({_EV.Type.MouseButtonPress: "mousePressEvent", _EV.Type.MouseButtonRelease: "mouseReleaseEvent"}[kind])(
        _ME(kind, pt, sw.mapToGlobal(pt), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
d1.playing = d2.playing = False
btn = _PF(sw.button_rect().center())
smouse(_EV.Type.MouseButtonPress, btn)
held = np.concatenate([e.mix_block(512) for _ in range(40)])
ok(sir.on and np.abs(held).max() > 0.05, f"holding SIRENA: it sounds ({np.abs(held).max():.2f})")
smouse(_EV.Type.MouseButtonRelease, btn)
tail = np.concatenate([e.mix_block(512) for _ in range(60)])
ok(not sir.on and np.abs(tail[-2048:]).max() > 1e-3, "released: the echo keeps bouncing")
for _ in range(1200):
    if not sir.sounding:
        break
    e.mix_block(512)
ok(not sir.sounding and np.abs(e.mix_block(512)).max() < 1e-6, "…then silence")
modes_seen, waves_seen = set(), set()
for k_ in range(8):
    modes_seen.add(sir.mode); smouse(_EV.Type.MouseButtonPress, _PF(sw.sel_rects()["mode"].center())); smouse(_EV.Type.MouseButtonRelease, _PF(sw.sel_rects()["mode"].center()))
for k_ in range(3):
    waves_seen.add(sir.wave); smouse(_EV.Type.MouseButtonPress, _PF(sw.sel_rects()["wave"].center())); smouse(_EV.Type.MouseButtonRelease, _PF(sw.sel_rects()["wave"].center()))
ok(modes_seen >= {"rise", "fall", "wave", "twotone", "raid", "horn", "laser", "riser"} and waves_seen == {"square", "saw", "sine"},
   "mode (sube/baja/ola/2 tonos/antiaérea) and wave (cuadrada/sierra/seno) selectors")
# air-raid siren: spins up while held, holds its note, spins down slowly after release
sir.mode = "raid"; sir.echo = 0.0
from siren import pitch_hz, spinup_sec
def f0(x_):
    sp_ = np.abs(np.fft.rfft(x_[:, 0] * np.hanning(len(x_)))); fr_ = np.fft.rfftfreq(len(x_), 1 / SR)
    band = (fr_ > 40) & (fr_ < 1.25 * pitch_hz(sir.raid_pitch))   # the siren has strong harmonics: never look above its note
    return fr_[band][np.argmax(sp_[band])]
sir.press()
early = np.concatenate([sir.render(512) for _ in range(40)])
up = spinup_sec(sir.raid_rate)
for _ in range(int(up * 1.5 * SR / 512)):
    sir.render(512)
top = np.concatenate([sir.render(512) for _ in range(32)])
ok(f0(early) < 0.7 * f0(top) and abs(f0(top) - pitch_hz(sir.raid_pitch)) < 15,
   f"air raid: rises from {f0(early):.0f} Hz to its note {f0(top):.0f} Hz in ~{up:.0f} s")
sir.release()
for _ in range(int(1.5 * SR / 512)):
    sir.render(512)
falling = np.concatenate([sir.render(512) for _ in range(32)])
ok(sir.sounding and f0(falling) < f0(top) and np.abs(falling).max() > 0.01,
   f"released: it keeps sounding while it slows down ({f0(falling):.0f} Hz)")
n_ = 0
while sir.sounding and n_ < 6000:
    sir.render(512); n_ += 1
ok(not sir.sounding, f"…and stops after {n_ * 512 / SR + 1.5:.0f} s")
r0, rr0 = sir.rate, sir.raid_rate
kn = dict((k_, rect) for k_, _c, _r, rect in sw.knob_geoms())
c_ = _PF(kn["rate"].center())
sw.wheelEvent(type("W", (), {"position": lambda self: c_, "modifiers": lambda self: Qt.KeyboardModifier.NoModifier,
                              "angleDelta": lambda self: __import__("PySide6.QtCore", fromlist=["QPoint"]).QPoint(0, 120),
                              "accept": lambda self: None})())
ok(sir.rate == r0 and sir.raid_rate > rr0, "in ANTIAÉREA the knobs have their own values (dub siren untouched)")
sir.mode = "rise"
sir.release()
win.execute_action("siren", "default", True); ok(sir.on, "keyboard shortcut 'Sirena dub' while held")
win.execute_action("siren", "default", False); ok(not sir.on, "…released with the key")
sir.pitch = 0.9; sir.mode = "twotone"
ok(P.get_settings()["siren"]["pitch"] == 0.9 and P.get_settings()["siren"]["mode"] == "twotone", "siren settings saved")
sw.grab()

# ---------- live broadcast (fake Icecast server) ----------
class FakeIcecast:
    def __init__(self, mode="put"):
        self.mode, self.data, self.request = mode, bytearray(), ""
        self.srv = socket.socket(); self.srv.bind(("127.0.0.1", 0)); self.srv.listen(2)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            req = c.recv(4096).decode("latin-1")
            self.request = req
            if self.mode == "auth":
                c.sendall(b"HTTP/1.1 401 Unauthorized\r\n\r\n"); c.close(); continue
            if self.mode == "legacy" and req.startswith("PUT"):
                c.sendall(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n"); c.close(); continue
            c.sendall(b"HTTP/1.1 100 Continue\r\n\r\n" if req.startswith("PUT") else b"HTTP/1.0 200 OK\r\n\r\n")
            while True:
                try:
                    chunk = c.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                self.data += chunk

    def close(self):
        self.srv.close()

bc = P.broadcaster
for mode in ("put", "legacy"):
    fake = FakeIcecast(mode)
    bc.from_dict({"host": "127.0.0.1", "port": fake.port, "mount": "/live", "user": "source",
                  "password": "test-pass", "name": "Prueba", "bitrate": 128})
    d1.playing = True
    bc.start()
    ok(pump(10, lambda: bc.status == "live"), f"{mode}: connected and on air ({bc.status} {bc.error})")
    pump(2.0)
    bc.stop(); d1.playing = False
    pump(0.5)
    import av
    try:
        with av.open(io.BytesIO(bytes(fake.data))) as c_:
            got = sum(f.samples for f in c_.decode(audio=0)) / SR
    except Exception:
        got = 0.0
    method = fake.request.split(" ", 1)[0]
    ok(got > 1.0 and "Authorization: Basic" in fake.request and "Ice-Name: Prueba" in fake.request,
       f"{mode}: the server got {got:.1f} s of MP3 ({method}, {len(fake.data) // 1024} KB)")
    ok(bc.status == "off" and bc._tap not in e.taps, f"{mode}: stopping releases the audio tap")
    fake.close()
fake = FakeIcecast("auth")
bc.from_dict({"host": "127.0.0.1", "port": fake.port})
bc.start()
ok(pump(10, lambda: bc.status == "error") and bc.error == "auth", "wrong password reported as such")
P._refresh_bc_rows()
ok("contraseña" in P._bc_status_text(), f"message: {P._bc_status_text()}")
fake.close()
ok(P.get_settings()["broadcast"]["host"] == "127.0.0.1", "server settings saved with the options")
win.close()
