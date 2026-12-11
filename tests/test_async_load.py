"""Loading songs without freezing the window: background decode, early start for indexed songs,
newest request wins (main.py load_track_to_deck / _on_load_event, app/deckload.py)."""
import os, shutil, sys, tempfile, time
os.environ["APPDATA"] = os.environ.get("AITOMIX_TEST_APPDATA") or tempfile.mkdtemp(prefix="aitomix_test_")
sys.path.insert(0, os.path.join(os.getcwd(), "app")); os.environ["QT_QPA_PLATFORM"] = "offscreen"
import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QSettings
app = QApplication(sys.argv)
import main
main.SETTINGS_ORG = "AtomixMP3ReplicaTest"
main.INSTANCE_SERVER = "AITOMIX-test-instance"
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).clear()
import audio_engine as ae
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
win.panels.opt_ai_stems = "off"; win._apply_stem_options()
e = win.engine; d1, d2 = e.decks[1], e.decks[2]
kinds = []
win._load_bridge.got.connect(lambda k, c, s, p: kinds.append((k, c)))

ok(not win.async_loads, "synchronous by default (tests, AutoMix); main() switches the real app to background loading")
win.load_track_to_deck(SONGS[0], 1)
ok(d1.path == SONGS[0] and d1.samples is not None, "synchronous load: the song is there when the call returns")
ok(win._load_partial == {}, "synchronous load leaves no pending background load")

# ---- indexed song, background load ----
win.async_loads = True
full = ae.decode_audio_file(SONGS[1])[0]
d1.playing = False
kinds.clear()
win.load_track_to_deck(SONGS[1], 1)
ok(d1.path == SONGS[0], "background load: the call returns at once and the deck still has the old song")
ok(pump(30, lambda: d1.path == SONGS[1] and d1.samples is not None), "…then the new song appears")
ok(pump(30, lambda: len(d1.samples) == len(full) and not win._load_partial), "…and its audio ends up complete, with the exact length")
ok(np.array_equal(d1.samples, full), "…identical to a normal load")
ok(d1.bpm > 0 and len(d1.wave) > 10 and d1.title, f"bpm / waveform / title installed (bpm {d1.bpm:.1f})")
if len(full) / SR > 8:
    ok([k for k, c in kinds] == ["partial", "done"], f"indexed song: started on the first seconds, then completed ({kinds})")
else:
    ok(kinds and kinds[-1][0] == "done", f"short sample song: loaded ({kinds})")
ok(pump(15, lambda: bool(d1.stem_source)), f"stems start after the load completes ({d1.stem_source!r})")

# ---- a song the index does not know: analysed in the worker, installed in one go ----
tmp = tempfile.mkdtemp(prefix="aitomix_async_")
fresh = os.path.join(tmp, "New Artist - Fresh song.mp3")
shutil.copy(SONGS[0], fresh)
kinds.clear()
win.load_track_to_deck(fresh, 2)
ok(d2.path != fresh, "unknown song: the call returns at once")
ok(pump(60, lambda: d2.path == fresh and d2.samples is not None), "unknown song: analysed in the background and installed")
ok([k for k, c in kinds] == ["done"] and d2.bpm > 0, f"unknown song: no early start, full result ({kinds})")

# ---- the newest request for a deck wins ----
win.load_track_to_deck(SONGS[0], 1)
win.load_track_to_deck(SONGS[1], 1)
ok(pump(30, lambda: d1.path == SONGS[1]), "two quick loads on one deck: the last one wins")
pump(2)
ok(d1.path == SONGS[1], "…and the first one never replaces it afterwards")

# ---- failure keeps the deck as it was ----
before = d1.path
win.load_track_to_deck(os.path.join(tmp, "missing.mp3"), 1)
ok(pump(15, lambda: bool(d1.error_msg)) and d1.path == before and d1.samples is not None, "unreadable file: error shown, the old song stays")

# ---- a synchronous load cancels a pending background one ----
win.load_track_to_deck(SONGS[1], 2)
win.load_track_to_deck(SONGS[0], 2, wait=True)
pump(2)
ok(d2.path == SONGS[0], "synchronous load (AutoMix) beats a pending background load")
win.async_loads = False
