"""The app must keep working without any sound card (CI servers, unplugged USB cards)."""
import os, sys, tempfile, time
os.environ["APPDATA"] = os.environ.get("AITOMIX_TEST_APPDATA") or tempfile.mkdtemp(prefix="aitomix_test_")
sys.path.insert(0, os.path.join(os.getcwd(), "app")); os.environ["QT_QPA_PLATFORM"] = "offscreen"
import sounddevice as sd

ok = lambda c, m: print(("PASS " if c else "FAIL ") + m, flush=True)


class NoDevice:
    def __init__(self, *a, **k):
        raise sd.PortAudioError("no device")


sd.OutputStream = NoDevice
from audio_engine import AudioEngine  # noqa: E402

e = AudioEngine()
n = [0]
mix = e.mix_block
e.mix_block = lambda f: (n.__setitem__(0, n[0] + f), mix(f))[1]
e.start()
time.sleep(1.0)
e.stop()
ok(35000 < n[0] < 50000, f"no sound card: silent output keeps real time ({n[0]} frames in 1 s)")
ok(e.last_error.startswith("No sound card"), f"error reported: {e.last_error!r}")
