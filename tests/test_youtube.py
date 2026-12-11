"""YouTube source: memory store, loading from memory, option, search UI, yt-dlp swap.
The last part searches and loads a real song when there is internet (skipped offline)."""
import os, sys, tempfile, time
os.environ["APPDATA"] = os.environ.get("AITOMIX_TEST_APPDATA") or tempfile.mkdtemp(prefix="aitomix_test_")
sys.path.insert(0, os.path.join(os.getcwd(), "app")); os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QSettings, QMimeData, QPointF, Qt
from PySide6.QtGui import QDropEvent
app = QApplication(sys.argv)
import main
main.SETTINGS_ORG = "AtomixMP3ReplicaTest"
main.INSTANCE_SERVER = "AITOMIX-test-instance"
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).clear()
import youtube as yt
import stems as stems_mod
from audio_engine import decode_audio_file, is_stream_path
from paths import user_data_dir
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

# ---------- helpers ----------
ok(yt.split_title("Daft Punk - One More Time (Official Video)", "Daft Punk") == ("One More Time", "Daft Punk"),
   "title 'Artist - Song (Official Video)' split")
ok(yt.split_title("Strobe", "deadmau5 - Topic") == ("Strobe", "deadmau5"), "'- Topic' channels give the artist")
ok(yt.fmt_duration(322) == "5:22" and yt.fmt_duration(3725) == "1:02:05", "durations formatted")
ok(is_stream_path("youtube:abc") and not is_stream_path(r"C:\music\a.mp3") and not is_stream_path("a.mp3"),
   "youtube: paths told apart from files (C:\\ is not a scheme)")

# ---------- memory store + decoding from memory ----------
data = open(SONGS[0], "rb").read()
yt.STORE.put("FAKE0000001", data, {"title": "Song", "author": "Artist"})
s, meta = decode_audio_file(yt.path_for("FAKE0000001"))
ref, _ = decode_audio_file(SONGS[0])
ok(s.shape == ref.shape and meta["title"] == "Song" and meta["author"] == "Artist", "decoded from memory like the file")

# ---------- guess_ext + download_to_file (online favourites) ----------
ok(yt.guess_ext(b"\x1a\x45\xdf\xa3x") == ".webm" and yt.guess_ext(b"\0\0\0\x20ftypM4A ") == ".m4a"
   and yt.guess_ext(b"ID3abc") == ".mp3" and yt.guess_ext(b"\xff\xf1\x50") == ".aac"
   and yt.guess_ext(b"OggSxx") == ".ogg" and yt.guess_ext(b"??") == ".m4a", "guess_ext maps audio containers to extensions")
_dldir = tempfile.mkdtemp(prefix="aitomix_dl_")
yt.STORE.put("DLFAKE00001", data, {"title": "My Song", "author": "The Band", "id": "DLFAKE00001"})
_f = yt.download_to_file("youtube:DLFAKE00001", _dldir)
ok(os.path.isfile(_f) and os.path.dirname(_f) == _dldir and os.path.getsize(_f) == len(data),
   f"download_to_file saves the audio to disk ({os.path.basename(_f)})")
ok(os.path.basename(_f).startswith("The Band - My Song") and yt.download_to_file("youtube:DLFAKE00001", _dldir) == _f,
   "named 'Author - Title' and not downloaded twice")
_ds, _dm = decode_audio_file(_f)
ok(_ds.shape == ref.shape, "the downloaded file decodes like the original")
small = yt.MemoryStore(max_bytes=len(data) * 2 + 10)
for i in range(4):
    small.put(f"v{i}", data, {})
ok("v0" not in small and "v1" not in small and "v3" in small, "memory store drops the oldest songs")
try:
    decode_audio_file("youtube:NOTLOADED")
    ok(False, "missing song raises")
except RuntimeError:
    ok(True, "a song not in memory raises a clear error")

# ---------- disk cache: a downloaded song survives for next time (no re-download) ----------
yt.clear_cache()
yt._cache_store("CACHED001", data, {"title": "Cached", "author": "Art", "id": "CACHED001"})
_back = yt._cache_load("CACHED001")
ok(_back is not None and _back[0] == data and _back[1]["title"] == "Cached", "cache: audio + metadata survive on disk")
ok(yt.fetch("CACHED001")["title"] == "Cached" and "CACHED001" in yt.STORE, "cache: fetch returns from disk (no network)")
yt._cache_store("soundcloud:777", data, {"title": "SC", "author": "A", "id": "777"})
ok(yt._cache_load("soundcloud:777")[1]["title"] == "SC", "cache: a 'soundcloud:id' key maps to a safe filename")
ok(yt.cache_size_bytes() >= len(data), "cache: size is reported")
_tiny = tempfile.mkdtemp()
yt.CACHE_MAX_BYTES, _old_max = len(data), yt.CACHE_MAX_BYTES
yt._cache_store("PRUNE_A", data, {"id": "a"}); time.sleep(0.02); yt._cache_store("PRUNE_B", data, {"id": "b"})
ok(yt._cache_load("CACHED001") is None or yt.cache_size_bytes() <= len(data) * 2, "cache: oldest files are pruned over the limit")
yt.CACHE_MAX_BYTES = _old_max
yt.clear_cache()
ok(yt.cache_size_bytes() == 0, "cache: clear_cache empties the folder")

# ---------- window: option, loading through the background loader ----------
win = main.AtomixMP3Window(ASSETS); win.show()
P = win.panels
win.stems.cache = stems_mod.StemCache(tempfile.mkdtemp(prefix="aitomix_stemcache_"))
ok(P.opt_youtube is False and P.src_btns["youtube"].isHidden(), "YouTube off by default (no source buttons)")
win.load_track_to_deck("youtube:NOTLOADED", 1)
ok(win.engine.decks[1].path != "youtube:NOTLOADED" and not win.yt_loader.pending, "with the option off, YouTube paths are ignored")
P._cyc_youtube()
ok(P.opt_youtube and not P.src_btns["youtube"].isHidden(), "Opciones -> YouTube: Activo shows the source buttons")
P.set_search_source("youtube")
ok(P.search_stack.currentWidget() is P.yt_table and P.search_edit.placeholderText(), "YouTube source shows its table")
P.set_search_source("local")
ok(P.search_stack.currentWidget() is P.search_table, "back to my music")
ok(P.get_settings()["opt_youtube"] is True, "option saved with the settings")

# ---------- online favourites (star + download) ----------
os.environ["AITOMIX_DOWNLOADS"] = tempfile.mkdtemp(prefix="aitomix_favdl_")
ok("favonline" in P.src_btns and not P.src_btns["favonline"].isHidden(), "the ★ Favoritas source button is there")
_op = "youtube:FAVTEST0001"
yt.STORE.put("FAVTEST0001", data, {"title": "Fav Song", "author": "Fav Artist", "id": "FAVTEST0001"})
ok(not P.is_online_favorite(_op), "a song starts not favourited")
P.toggle_online_favorite(_op, "Fav Song", "Fav Artist", 200)
ok(P.is_online_favorite(_op) and P.online_fav_entry(_op)["author"] == "Fav Artist", "star an online song keeps its title/author")
P.set_search_source("favonline")
ok(P._search_source == "favonline" and P.search_stack.currentWidget() is P.yt_table and P.yt_table.rowCount() == 1,
   "★ Favoritas lists the starred songs in the online table")
_c = P.yt_table.item(0, 0)
ok(_c.data(Qt.ItemDataRole.UserRole + 2) == _op and "\u2605" in _c.text(), "a not-downloaded favourite shows the ★ mark")
# download it (writes a real file, favourites the Descargas folder, marks it ✓)
P.download_online(_op, "Fav Song", "Fav Artist", 200)
ok(pump(10, lambda: bool(P.online_fav_entry(_op).get("file"))), "download_online saves a real file for the favourite")
_ent = P.online_fav_entry(_op)
ok(os.path.isfile(_ent["file"]) and os.path.dirname(_ent["file"]) in P.favorites,
   "the downloaded song is a real file and its folder is a favourite folder")
P.set_search_source("favonline")
_c = P.yt_table.item(0, 0)
ok("\u2713" in _c.text() and _c.data(Qt.ItemDataRole.UserRole) == _ent["file"],
   "a downloaded favourite shows ✓ and loads from the local file")
# settings round-trip
_st = P.get_settings()
P.online_favorites = []
P.apply_settings(_st)
ok(P.is_online_favorite(_op) and P.online_fav_entry(_op)["file"] == _ent["file"], "online favourites survive save/restore")
# a downloaded favourite drags as a file URL; an online one as a 'youtube:' text path
P.set_search_source("favonline")
_rowd = next(r for r in range(P.yt_table.rowCount()) if P.yt_table.item(r, 0).data(Qt.ItemDataRole.UserRole + 2) == _op)
_md = P.yt_table._drag_mime(P.yt_table.item(_rowd, 0).data(Qt.ItemDataRole.UserRole))
ok(_md.hasUrls() and os.path.normpath(_md.urls()[0].toLocalFile()) == os.path.normpath(_ent["file"]),
   "a downloaded favourite drags to a deck as a file URL")
ok("#38d39f" in P.yt_table.item(_rowd, 0).foreground().color().name().lower(), "the downloaded favourite is marked (green)")
_mo = P.yt_table._drag_mime("youtube:FAVTEST0001")
ok(not _mo.hasUrls() and _mo.text() == "youtube:FAVTEST0001", "a not-downloaded favourite drags as a 'youtube:' path")
# downloads folder: an in-app choice overrides the env var and is saved with the settings
import tempfile as _tf
ok("downloads" in P._opt_rows, "Opciones has a 'Carpeta de Descargas...' row")
_newdir = _tf.mkdtemp(prefix="aitomix_dldir_")
P.download_dir_user = _newdir
ok(P.downloads_dir() == _newdir, "the chosen downloads folder is used, over the env var")
_st2 = P.get_settings(); P.download_dir_user = ""; P.apply_settings(_st2)
ok(P.download_dir_user == _newdir, "the downloads folder is saved with the settings")
P.download_dir_user = ""
P.toggle_online_favorite(_op)
ok(not P.is_online_favorite(_op), "un-starring removes it from the favourites")
P.set_search_source("local")
del os.environ["AITOMIX_DOWNLOADS"]

# fake fetch: the loader thread fills the store, then the deck loads from memory
real_fetch = yt.fetch
def fake_fetch(vid, progress=None, cancel=None):
    for f in (0.3, 0.6, 1.0):
        time.sleep(0.05)
        if progress: progress(f)
    yt.STORE.put(vid, data, {"title": "Fake title", "author": "Fake artist"})
    return {}
yt.fetch = fake_fetch
d1 = win.engine.decks[1]
win.load_track_to_deck("youtube:FAKE0000002", 1)
ok("YouTube" in d1.error_msg and win.yt_loader.pending.get(1) == "youtube:FAKE0000002", "deck shows 'YouTube: cargando'")
ok(pump(10, lambda: d1.samples is not None and d1.path == "youtube:FAKE0000002"), "song loaded on deck A from memory")
ok(d1.title == "Fake title" and d1.author == "Fake artist" and d1.bpm > 0 and not d1.error_msg,
   f"title/author from YouTube, BPM {d1.bpm:.1f}")
pump(8, lambda: d1.stem_source != "")
ok(d1.stem_source in ("eq", "ai") and not os.listdir(win.stems.cache.root), "stems work but nothing is cached on disk")
# a newer request for the same deck wins
yt.fetch = lambda vid, progress=None, cancel=None: (time.sleep(0.4), yt.STORE.put(vid, data, {"title": vid}))[1] or {}
win.load_track_to_deck("youtube:FAKE0000003", 2)
win.load_track_to_deck(SONGS[1], 2)
pump(1.2)
ok(win.engine.decks[2].path == SONGS[1], "loading a file meanwhile cancels the YouTube load on that deck")
# failure message
def bad_fetch(vid, progress=None, cancel=None):
    raise yt.YouTubeError("unavailable", "private")
yt.fetch = bad_fetch
win.load_track_to_deck("youtube:FAKE0000004", 2)
ok(pump(3, lambda: "disponible" in win.engine.decks[2].error_msg), f"unavailable video reported ({win.engine.decks[2].error_msg})")
yt.fetch = real_fetch

# drag a result onto deck B (text "youtube:<id>", no file URL)
md = QMimeData(); md.setText("youtube:FAKE0000001")
pt = QPointF(win.width() * 0.75, 200)
ev = QDropEvent(pt, Qt.DropAction.CopyAction, md, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
win.dropEvent(ev)
ok(win.engine.decks[2].path == "youtube:FAKE0000001", "dropping a YouTube result on a deck loads it")

# results table
res = [yt.YtResult("FAKE0000001", "Song", "Artist", 200.0), yt.YtResult("FAKE0000005", "Other", "Band", 3700.0)]
P._yt_query_id = 7; P._on_yt_results(7, res, "")
ok(P.yt_table.rowCount() == 2 and P.yt_table.item(1, 2).text() == "1:01:40" and "2" in P.lbl_yt_status.text(),
   "results listed with their length")
P._on_yt_results(6, [], "")
ok(P.yt_table.rowCount() == 2, "an older search's answer is ignored")
P._yt_query_id = 8; P._on_yt_results(8, [], "network")
ok(P.lbl_yt_status.text() == main.extra_string(P.lang, "YtErrNetwork"), "network error shown")

# ---------- yt-dlp: a newer copy in the user folder replaces the bundled one (next start) ----------
import subprocess
fake_app = tempfile.mkdtemp(prefix="aitomix_ytdlp_")
fake_dir = os.path.join(fake_app, "AITOMIX", "yt-dlp", "9999.1.1", "yt_dlp")
os.makedirs(fake_dir)
open(os.path.join(fake_dir, "__init__.py"), "w").write("from . import version\n")
open(os.path.join(fake_dir, "version.py"), "w").write("__version__ = '9999.1.1'\n")
code = "import sys; sys.path.insert(0, 'app'); import youtube as y; print(y.current_version(), y._bundled_version())"
out = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, APPDATA=fake_app), capture_output=True,
                     text=True, timeout=60).stdout.split()
ok(out[:1] == ["9999.1.1"] and out[1:] != ["9999.1.1"], f"a newer yt-dlp in the user folder is used at start ({out})")
import youtube as _y
_y._ytdlp()  # first load may legitimately pick a newer copy from the real user folder
_ad, _sp = _y._active_dir, list(sys.path)
_y._activate_newest()
ok("yt_dlp" in sys.modules and _y._active_dir == _ad and sys.path == _sp, "never swapped after yt-dlp is loaded (it patches urllib3)")

# ---------- SoundCloud: paths, HLS loading (local server) ----------
ok(yt.path_for("123", yt.SC_SCHEME) == "soundcloud:123" and yt.video_id("soundcloud:123") == "123"
   and yt.source_of("soundcloud:123") == "soundcloud" and yt.store_key("youtube:abc") == "abc",
   "soundcloud:<id> paths")
ok(is_stream_path("soundcloud:123"), "soundcloud paths decode from memory")
import http.server, threading as _th
blob = open(SONGS[0], "rb").read()
cut = [0, 30000, len(blob) // 2, len(blob)]
seg_hits = []
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path.startswith("/list.m3u8"):
            body = ("#EXTM3U\n#EXT-X-PLAYLIST-TYPE:VOD\n#EXT-X-MAP:URI=\"init.bin\"\n"
                    "#EXTINF:10,\nseg1.bin\n#EXTINF:10,\nseg2.bin\n#EXT-X-ENDLIST\n").encode()
        else:
            i = {"init.bin": 0, "seg1.bin": 1, "seg2.bin": 2}[self.path.strip("/")]
            seg_hits.append(i)
            body = blob[cut[i]:cut[i + 1]]
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
_th.Thread(target=srv.serve_forever, daemon=True).start()
prog = []
data = yt._fetch_hls(f"http://127.0.0.1:{srv.server_address[1]}/list.m3u8", {}, prog.append)
ok(data == blob and sorted(seg_hits) == [0, 1, 2] and prog[-1] == 1.0, "HLS: init + segments joined in order (parallel)")
srv.shutdown()
P.set_search_source("soundcloud")
ok(P.search_stack.currentWidget() is P.yt_table and "SoundCloud" in P.search_edit.placeholderText()
   and not P.src_btns["soundcloud"].isHidden(), "SoundCloud source button and hint")
P.set_search_source("local")

# ---------- real YouTube (needs internet) ----------
try:
    import urllib.request
    urllib.request.urlopen("https://www.youtube.com", timeout=5).close()
    online = True
except Exception:
    online = False
if online and yt.available():
    P.set_search_source("youtube")
    P.yt_table.set_results([])
    P.search_youtube("daft punk one more time")
    ok(pump(40, lambda: P.yt_table.rowCount() > 0), f"real search: {P.yt_table.rowCount()} results ({P.lbl_yt_status.text()})")
    if P.yt_table.rowCount():
        path = P.yt_table.item(0, 0).data(Qt.ItemDataRole.UserRole)
        t0 = time.time()
        win.load_track_to_deck(path, 1)
        loaded = pump(90, lambda: d1.path == path and d1.samples is not None)
        # YouTube itself refusing, failing or being slow is not a fault of the program: report it, don't fail
        service = {main.extra_string(P.lang, k) for k in ("YtErrNetwork", "YtErrUnavailable", "YtErrUpdated", "YtErrFailed", "ScErrPreview")}
        busy = main.extra_string(P.lang, "YtLoading")
        if not loaded and (d1.error_msg in service or d1.error_msg.startswith(busy)):
            print(f"SKIP real song: YouTube did not deliver it in time ({d1.error_msg!r})", flush=True)
        else:
            ok(loaded, f"real song loaded into memory and onto deck A in {time.time() - t0:.1f} s (BPM {d1.bpm:.1f}, deck message {d1.error_msg!r})")
        ok(not any(f.endswith((".webm", ".m4a", ".opus")) for _, _, fs in os.walk(os.environ["APPDATA"]) for f in fs),
           "no audio file written")
    # real SoundCloud
    P.set_search_source("soundcloud")
    P.search_youtube("daft punk one more time", "soundcloud")
    ok(pump(40, lambda: P.yt_table.rowCount() > 0), f"real SoundCloud search: {P.yt_table.rowCount()} results")
    if P.yt_table.rowCount():
        durs = [P.yt_table.item(r_, 2).text() for r_ in range(P.yt_table.rowCount())]
        ok("0:30" not in durs, "30 s previews left out")
        path = P.yt_table.item(0, 0).data(Qt.ItemDataRole.UserRole)
        t0 = time.time()
        win.load_track_to_deck(path, 2)
        d2_ = win.engine.decks[2]
        ok(pump(90, lambda: d2_.path == path and d2_.samples is not None) and len(d2_.samples) > 44100 * 60,
           f"real SoundCloud song on deck B in {time.time() - t0:.1f} s ({len(d2_.samples) / 44100:.0f} s long)")
else:
    print("PASS (offline: real YouTube check skipped)")

for d in win.engine.decks.values():
    d.playing = False
win.close()
