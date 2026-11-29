"""Folder tree (Favoritos / Escritorio / Mi PC), favourite folders, disk scan and the search library."""
import os, sys, tempfile, threading
os.environ["APPDATA"] = os.environ.get("AITOMIX_TEST_APPDATA") or tempfile.mkdtemp(prefix="aitomix_test_")
sys.path.insert(0, os.path.join(os.getcwd(), "app")); os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QSettings, Qt
app = QApplication(sys.argv)
import main
main.SETTINGS_ORG = "AtomixMP3ReplicaTest"
QSettings(main.SETTINGS_ORG, main.SETTINGS_APP).clear()
import panels
from panels import ScanHDDialog, scan_for_music, list_drives, list_subfolders, DRIVE_CDROM
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m, flush=True)

ASSETS = os.path.abspath("assets")
SAMPLE_SONGS = os.path.join(ASSETS, "Sample Songs")

# ---------- drives / folders ----------
drives = list_drives()
ok(any(r.upper().startswith("C:") for r, _, _ in drives), f"Mi PC lists the system drive: {[n for _, n, _ in drives]}")
ok(all(n.endswith(f"({r[0]}:)") for r, n, _ in drives), "drive names look like Explorer's 'Label (X:)'")

tmp = tempfile.mkdtemp(prefix="aitomix_tree_")
for d in ("b_dir", "A_dir", "$Recycle.Bin", ".git", "music/sub", "Windows/Media", "music/AppData"):
    os.makedirs(os.path.join(tmp, d), exist_ok=True)
for f in ("music/one.mp3", "music/sub/two.FLAC", "music/sub/notes.txt", "Windows/Media/ding.wav",
          "music/AppData/cache.mp3", "A_dir/three.wav"):
    open(os.path.join(tmp, f), "wb").close()
names = [n for n, _ in list_subfolders(tmp)]
ok(names == ["A_dir", "b_dir", "music", "Windows"], f"subfolders sorted, hidden/$/. skipped: {names}")

# ---------- scan ----------
found = scan_for_music([tmp], (".mp3", ".flac", ".wav"), threading.Event())
rel = sorted(os.path.relpath(p, tmp).replace("\\", "/") for p in found)
ok(rel == ["A_dir/three.wav", "music/one.mp3", "music/sub/two.FLAC"],
   f"scan finds songs (any case), skips Windows/AppData and other types: {rel}")
ev = threading.Event(); ev.set()
ok(scan_for_music([tmp], (".mp3",), ev) == [], "a cancelled scan stops at once")
found_mp3 = scan_for_music([tmp], (".mp3",), threading.Event())
ok(len(found_mp3) == 1, "only the ticked file types are collected")

# ---------- the window ----------
w = main.AtomixMP3Window(ASSETS); w.show(); app.processEvents()
P = w.panels
tree = P.folder_tree
roots = {tree.topLevelItem(i).data(0, P._ROLE_ROOT): tree.topLevelItem(i) for i in range(tree.topLevelItemCount())}
ok(list(roots) == ["Favorites", "MyLists", "Desktop", "MyPC"], f"tree roots: Favoritos, Mis listas, Escritorio, Mi PC ({list(roots)})")
ok(roots["Favorites"].text(0) == "Favoritos" and roots["MyPC"].text(0) == "Mi PC", "root names in Spanish")
pc = roots["MyPC"]
pc_paths = [pc.child(i).data(0, P._ROLE_PATH) for i in range(pc.childCount())]
ok(any(p.upper().startswith("C:\\") and len(p) == 3 for p in pc_paths), "Mi PC branch has the drives")
ok(any(os.path.normcase(p).endswith("music") for p in pc_paths), "Mi PC branch has the Music folder")
ok(pc.isExpanded(), "Mi PC opens expanded")
desk = roots["Desktop"]
desk.setExpanded(True); app.processEvents()
ok(desk.data(0, P._ROLE_LOADED) and all(desk.child(i).text(0) != "..." for i in range(desk.childCount())),
   f"Escritorio expands into its folders ({desk.childCount()})")
fav = roots["Favorites"]
ok(fav.childCount() == 1 and os.path.normcase(fav.child(0).data(0, P._ROLE_PATH)) == os.path.normcase(SAMPLE_SONGS),
   "default favourite: Sample Songs")
ok(P.files_table.rowCount() > 0 and SAMPLE_SONGS in P.files_table.item(0, 0).data(Qt.ItemDataRole.UserRole),
   "favourite folder opens at start-up")

# favourite button: needs a selected folder, toggles it
tree.setCurrentItem(None)
P._toggle_favorite_selected()
ok(len(P.favorites) == 1, "favourite button with nothing selected changes nothing")
music_dir = os.path.join(tmp, "music")
node = P._add_folder_node(pc, "music", music_dir)
tree.setCurrentItem(node)
P._toggle_favorite_selected()
ok(P.is_favorite(music_dir) and fav.childCount() == 2, "favourite button adds the selected folder to Favoritos")
fav_child = fav.child(1)
ok(fav_child.childCount() == 1, "a favourite folder can be expanded (has its subfolder)")
tree.setCurrentItem(node)
P._toggle_favorite_selected()
ok(not P.is_favorite(music_dir) and fav.childCount() == 1, "pressing it again removes the favourite")
P.toggle_favorite(music_dir)
ok(P.btn_favorite.toolTip() == "Seleccionar como carpeta favorita", f"button tooltip: {P.btn_favorite.toolTip()!r}")

# favourites persist
w.save_settings()
w.close()
w2 = main.AtomixMP3Window(ASSETS); app.processEvents()
ok(w2.panels.is_favorite(music_dir) and w2.panels.is_favorite(SAMPLE_SONGS), "favourites are kept after restarting")
w2.panels.toggle_favorite(SAMPLE_SONGS)
w2.save_settings(); w2.close()
w3 = main.AtomixMP3Window(ASSETS); app.processEvents()
ok(w3.panels.favorites == [os.path.normpath(music_dir)], "removing the default favourite is kept too")
ok(w3.panels.files_table.rowCount() == 1, "start-up opens the first favourite (music: one.mp3)")

# translation of the roots
es = w3.panels.lang_path
en = os.path.join(ASSETS, "Languages", "English.xml")
w3.panels.set_language(en)
r3 = [w3.panels.folder_tree.topLevelItem(i).text(0) for i in range(4)]
ok(r3 == ["Favorites", "My lists", "Desktop", "My Computer"], f"roots translated: {r3}")
if es:
    w3.panels.set_language(es)

# ---------- search panel: no CD buttons, scan dialog, library ----------
P3 = w3.panels
tips = [b.toolTip() for b in P3.findChildren(panels.SpriteButton)]
ok(not any("CD" in t for t in tips), "no CD scan/delete buttons any more")
got = []
dlg = ScanHDDialog(lambda paths: (got.extend(paths), P3._add_scanned_tracks(paths))[1], P3.lang, P3)
items = [dlg.lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(dlg.lst.count())]
cd_roots = [r for r, _, t in drives if t == DRIVE_CDROM]
ok(items and not any(r in cd_roots for r in items), f"scan dialog lists the disks, not CDs: {items}")
for i in range(dlg.lst.count()):
    dlg.lst.item(i).setCheckState(Qt.CheckState.Unchecked)
dlg._start()
ok("Marca al menos" in dlg.lbl_status.text(), "nothing ticked: asks to tick a disk")
dlg._add_place(tmp, tmp, panels.QIcon(), True)
dlg._start()
ok(not dlg.b_scan.isEnabled() and dlg.b_close.text() == "Cancelar", "while scanning: Scan disabled, Close becomes Cancel")
for _ in range(200):
    app.processEvents()
    if dlg.b_scan.isEnabled():
        break
    threading.Event().wait(0.02)
ok(len(got) == 3 and "3 canciones encontradas, 2 nuevas" in dlg.lbl_status.text(),  # one.mp3 was already listed
   f"result: {dlg.lbl_status.text()!r}")
dlg._start()
for _ in range(200):
    app.processEvents()
    if dlg.b_scan.isEnabled():
        break
    threading.Event().wait(0.02)
ok("0 nuevas" in dlg.lbl_status.text(), "scanning again adds no duplicates")
dlg.accept()
P3._run_search("two")
ok(P3.search_table.rowCount() == 1 and "two.FLAC" in P3.search_table.item(0, 0).data(Qt.ItemDataRole.UserRole),
   "scanned songs are searchable")
P3._run_search("sub two")
ok(P3.search_table.rowCount() == 0, "every search word must match the file name")
P3._run_search("three")
ok(P3.search_table.rowCount() == 1, "search by one word")
w3.close()
w4 = main.AtomixMP3Window(ASSETS); app.processEvents()
w4.panels._run_search("two")
ok(w4.panels.search_table.rowCount() == 1, "the scanned library is kept after restarting (library.json)")

# ---------- table font ----------
ok(panels.LIST_FONT in w4.panels.styleSheet() and w4.panels.files_table.font().family() == panels.LIST_FONT,
   f"track lists use {panels.LIST_FONT} ({w4.panels.files_table.font().family()})")

# ---------- compact rows, resizable drawers ----------
P4 = w4.panels
ok(P4.files_table.verticalHeader().defaultSectionSize() == panels.LIST_ROW_H == 16, "compact 16 px rows like the original")
fd = P4.folders_drawer
fd.lock_btn.setChecked(True); fd.open_drawer()
for _ in range(40):
    app.processEvents(); threading.Event().wait(0.01)
from PySide6.QtGui import QMouseEvent
from PySide6.QtCore import QEvent, QPointF
def mouse(kind, x, btn=Qt.MouseButton.LeftButton):
    return QMouseEvent(kind, QPointF(2, 10), QPointF(x, 10), btn, btn, Qt.KeyboardModifier.NoModifier)
w0 = fd.width()
fd._grip_press(mouse(QEvent.Type.MouseButtonPress, 100))
fd._grip_move(mouse(QEvent.Type.MouseMove, 180))
fd._grip_release(mouse(QEvent.Type.MouseButtonRelease, 180))
app.processEvents()
ok(fd.expanded_w == w0 + 80 and fd.width() == w0 + 80, f"dragging the Folders edge widens it ({w0} -> {fd.width()})")
fd._grip_press(mouse(QEvent.Type.MouseButtonPress, 100))
fd._grip_move(mouse(QEvent.Type.MouseMove, -900))
fd._grip_release(mouse(QEvent.Type.MouseButtonRelease, -900))
ok(fd.expanded_w == fd.MIN_W, "it cannot get narrower than the minimum")
fd.set_expanded_width(333)
pd = P4.playlist_drawer
pd._grip_press(mouse(QEvent.Type.MouseButtonPress, 500))
pd._grip_move(mouse(QEvent.Type.MouseMove, 450))  # right drawer: dragging left widens it
pd._grip_release(mouse(QEvent.Type.MouseButtonRelease, 450))
ok(pd.expanded_w == 275 + 50 and P4.search_playlist_drawer.expanded_w == 325,
   "the Playlist drawer is resizable too and both playlists share the width")
w4.save_settings(); w4.close()
w5 = main.AtomixMP3Window(ASSETS); app.processEvents()
ok(w5.panels.folders_drawer.expanded_w == 333 and w5.panels.playlist_drawer.expanded_w == 325, "drawer widths are kept")

# ---------- black skin ----------
from skin_parser import parse_atomix_skin
negro = os.path.join(ASSETS, "Skins", "Negro.xml")
sk = parse_atomix_skin(negro)
ok(sk.browser.recolor is not None and sk.browser.border_color == "#4A4A4A" and not sk.image.isNull(),
   "Negro skin: own bitmap, panel colours and sprite tint")
ok(len(sk.buttons) == len(parse_atomix_skin(os.path.join(ASSETS, "Skins", "Default.xml")).buttons),
   "Negro skin has every control of the original")
c = sk.image.pixelColor(400, 450)  # browser background
ok(max(c.red(), c.green(), c.blue()) < 90 and abs(c.red() - c.blue()) < 12, f"browser background is dark grey ({c.name()})")
P5 = w5.panels
fav_btn = P5.btn_favorite
orig_pm = fav_btn.pm_norm.toImage().pixelColor(13, 13)
w5.load_skin(negro); app.processEvents()
dark_pm = fav_btn.pm_norm.toImage().pixelColor(13, 13)
ok("rgba(12, 12, 12, 215)" in P5.folders_drawer.content.styleSheet(), "drawers take the skin's panel colour")
ok(dark_pm.saturation() < orig_pm.saturation() or orig_pm.saturation() < 40,
   f"browser buttons are re-tinted ({orig_pm.name()} -> {dark_pm.name()})")
w5.load_skin(os.path.join(ASSETS, "Skins", "Default.xml")); app.processEvents()
ok(fav_btn.pm_norm.toImage().pixelColor(13, 13) == orig_pm and "rgba(24, 24, 58, 195)" in P5.folders_drawer.content.styleSheet(),
   "back to the original skin restores its colours exactly")
w5.close()

shots = os.environ.get("AITOMIX_SHOTS")
if shots:
    P4 = w4.panels
    w4.show(); P4.setCurrentIndex(0); P4.btn_lock_fld.setChecked(True); P4.folders_drawer.open_drawer()
    for _ in range(40):
        app.processEvents(); threading.Event().wait(0.01)
    w4.grab().save(os.path.join(shots, "files.png"))
    P4.setCurrentIndex(1); P4._run_search("")
    app.processEvents()
    w4.grab().save(os.path.join(shots, "search.png"))
    d = ScanHDDialog(None, P4.lang, P4); d.show(); app.processEvents()
    d.grab().save(os.path.join(shots, "scan.png"))
w4.close()
