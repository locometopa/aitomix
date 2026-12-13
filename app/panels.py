import collections
import glob
import json
import os
import re
import random
import shutil
import threading
import webbrowser
import time
from PySide6.QtCore import (Qt, Signal, QObject, QMimeData, QUrl, QTimer, QVariantAnimation, QEasingCurve,
                            QFileInfo, QStandardPaths, QSize)
from PySide6.QtGui import QDrag, QImage, QPixmap, QColor, QPainter, QIcon, QDesktopServices
from PySide6.QtWidgets import (
    QFileIconProvider,
    QGroupBox,
    QProgressBar,
    QToolTip,
    QGridLayout,
    QSlider,
    QRadioButton,
    QButtonGroup,
    QWidget,
    QStackedWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTreeWidget,
    QTreeWidgetItem,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QLineEdit,
    QLabel,
    QFileDialog,
    QMenu,
    QAbstractItemView,
    QListWidget,
    QListWidgetItem,
    QDialog,
    QComboBox,
    QPushButton,
    QMessageBox,
    QInputDialog,
    QCheckBox,
    QSizePolicy,
)

from audio_engine import list_output_devices, list_input_devices, decode_audio_file, detect_bpm
from skin_parser import recolor_qimage
from paths import user_data_dir, resource_dir
from version import APP_NAME, UPDATE_REPO, __version__
from shortcuts import ShortcutConfigDialog
from effects import EFFECTS, DEFAULT_SLOTS
from fxrack import FxRack, FxTheme
import youtube

AUDIO_EXTS = (".mp3", ".wav", ".wma", ".flac", ".ogg", ".m4a", ".webm", ".aac", ".opus")
CHROMA_RGB = (140, 98, 57)
LIST_FONT = "Segoe UI"  # font of the track lists and the folder tree (clearer than the skin's Tahoma)
LIST_ROW_H = 16         # compact rows, like the original lists


def recolor_pixmap(pm, rc):
    if pm is None or rc is None or pm.isNull():
        return pm
    return QPixmap.fromImage(recolor_qimage(pm.toImage(), rc))

# ---------- Windows shell helpers (folder tree, disk scan) ----------

DRIVE_REMOVABLE, DRIVE_FIXED, DRIVE_REMOTE, DRIVE_CDROM = 2, 3, 4, 5


def shell_display_name(path: str) -> str:
    """Name Explorer shows for a path ('Música', 'Disco local (C:)'...); basename as fallback."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class SHFILEINFOW(ctypes.Structure):
                _fields_ = [("hIcon", wintypes.HANDLE), ("iIcon", ctypes.c_int), ("dwAttributes", wintypes.DWORD),
                            ("szDisplayName", ctypes.c_wchar * 260), ("szTypeName", ctypes.c_wchar * 80)]

            info = SHFILEINFOW()
            if ctypes.windll.shell32.SHGetFileInfoW(path, 0, ctypes.byref(info), ctypes.sizeof(info), 0x200):
                if info.szDisplayName:
                    return info.szDisplayName
        except (OSError, AttributeError):
            pass
    return os.path.basename(os.path.normpath(path)) or path


def list_drives() -> list[tuple[str, str, int]]:
    """Ready drives as [(root, display name, drive type)], like Explorer's 'My Computer'."""
    if os.name != "nt":
        return [("/", "/", DRIVE_FIXED)]
    import ctypes
    import string
    k32 = ctypes.windll.kernel32
    out = []
    mask = k32.GetLogicalDrives()
    old_mode = k32.SetErrorMode(1)  # SEM_FAILCRITICALERRORS: no "insert a disk" pop-ups for empty readers
    try:
        for i, letter in enumerate(string.ascii_uppercase):
            if not mask & (1 << i):
                continue
            root = f"{letter}:\\"
            dtype = k32.GetDriveTypeW(root)
            if not k32.GetVolumeInformationW(root, None, 0, None, None, None, None, 0):
                continue  # not ready (empty card reader / CD drive, disconnected share)
            out.append((root, shell_display_name(root), dtype))
    finally:
        k32.SetErrorMode(old_mode)
    return out


def _is_hidden_entry(entry: os.DirEntry) -> bool:
    if entry.name.startswith(".") or entry.name.startswith("$"):
        return True
    try:
        return bool(getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & 0x6)  # hidden | system
    except OSError:
        return True


def list_subfolders(path: str) -> list[tuple[str, str]]:
    """Visible subfolders of path as [(name, full path)], sorted like Explorer."""
    try:
        with os.scandir(path) as it:
            dirs = [(e.name, e.path) for e in it if e.is_dir(follow_symlinks=False) and not _is_hidden_entry(e)]
    except OSError:
        return []
    return sorted(dirs, key=lambda d: d[0].lower())


def has_subfolders(path: str) -> bool:
    try:
        with os.scandir(path) as it:
            return any(e.is_dir(follow_symlinks=False) and not _is_hidden_entry(e) for e in it)
    except OSError:
        return False


class BpmAnalyzer(QObject):
    """Background BPM analysis for the track lists, with a persistent JSON cache.

    Only ~60 s from the middle of each file are decoded, on a single daemon
    thread, so browsing big folders never blocks the GUI or the audio.
    Cache entries are keyed by path and invalidated when size/mtime change;
    BPMs typed by the user ("Editar Bpm") are kept as manual overrides.
    """

    analyzed = Signal(str, float)

    def __init__(self, cache_path: str):
        super().__init__()
        self.cache_path = cache_path
        self._lock = threading.Lock()
        self._cache: dict[str, dict] = {}
        self._pending: collections.deque[str] = collections.deque()
        self._queued: set[str] = set()
        # "Analizar todo": full analysis (the whole song) that also fills the analysis index
        self._pending_full: collections.deque[str] = collections.deque()
        self._queued_full: set[str] = set()
        self._wake = threading.Event()
        self._stop = False
        self._dirty = 0
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                self._cache = json.load(f)
        except (OSError, ValueError):
            self._cache = {}
        self._thread = threading.Thread(target=self._run, name="bpm-analyzer", daemon=True)
        self._thread.start()

    @staticmethod
    def _stamp(path: str) -> tuple[int, int] | None:
        try:
            st = os.stat(path)
            return st.st_size, int(st.st_mtime)
        except OSError:
            return None

    def get(self, path: str) -> float | None:
        with self._lock:
            e = self._cache.get(path)
        if not e:
            return None
        if tuple(e.get("stamp", ())) != self._stamp(path):
            return None
        return float(e["bpm"])

    def get_key(self, path: str) -> str:
        with self._lock:
            e = self._cache.get(path)
        if not e or tuple(e.get("stamp", ())) != self._stamp(path):
            return ""
        return str(e.get("key", ""))

    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending) + len(self._pending_full)

    def is_manual(self, path: str) -> bool:
        with self._lock:
            e = self._cache.get(path)
        return bool(e and e.get("manual")) and self.get(path) is not None

    def set(self, path: str, bpm: float, manual: bool = False, key: str | None = None):
        stamp = self._stamp(path)
        if stamp is None or bpm <= 0:
            return
        with self._lock:
            old = self._cache.get(path)
            same = bool(old) and tuple(old.get("stamp", ())) == stamp
            if key is None and same:
                key = old.get("key")
            if old and old.get("manual") and not manual and same:
                if key and old.get("key") != key:        # keep the typed BPM, still learn the key
                    old["key"] = key
                    self._dirty += 1
                    self.analyzed.emit(path, float(old["bpm"]))
                return  # never overwrite a user-entered BPM with a detected one
            self._cache[path] = {"bpm": round(float(bpm), 2), "stamp": list(stamp), "manual": manual}
            if key:
                self._cache[path]["key"] = key
            self._dirty += 1
        self.analyzed.emit(path, float(bpm))

    def request(self, paths: list[str]):
        """Queue files for analysis; the most recently requested go first."""
        with self._lock:
            for p in reversed(paths):
                if p in self._queued:
                    continue
                e = self._cache.get(p)
                if e and tuple(e.get("stamp", ())) == self._stamp(p) and e.get("key"):
                    continue
                self._pending.appendleft(p)
                self._queued.add(p)
        self._wake.set()

    def request_full(self, paths: list[str]):
        """Queue files for the full analysis stored in the analysis index (analysis_cache.py), so
        loading them on a deck later skips the analysis. Songs already in the index are skipped."""
        with self._lock:
            for p in paths:
                if p in self._queued_full:
                    continue
                self._pending_full.append(p)
                self._queued_full.add(p)
        self._wake.set()

    def _analyse_full(self, path: str):
        import analysis_cache
        idx = analysis_cache.get()
        info = idx.info(path)
        if info is None:
            from audio_engine import Deck
            a = Deck.analyse(path, low_priority=True)   # decodes, analyses, adds the song to the index
            info = (a["bpm"], a["key"])
        if info[0] > 0:
            self.set(path, info[0], key=info[1] or None)

    def _run(self):
        try:
            from stems import _below_normal_priority
            _below_normal_priority()             # a library-wide analysis must never hog the machine
        except Exception:
            pass
        while not self._stop:
            self._wake.wait(1.0)
            while not self._stop:
                full = False
                with self._lock:
                    if self._pending:
                        path = self._pending.popleft()
                        self._queued.discard(path)
                    elif self._pending_full:
                        path = self._pending_full.popleft()
                        self._queued_full.discard(path)
                        full = True
                    else:
                        self._wake.clear()
                        break
                if full:
                    try:
                        self._analyse_full(path)
                    except Exception:
                        continue
                    if self._dirty >= 10:
                        self.save()
                    continue
                try:
                    samples, _ = decode_audio_file(path, excerpt_sec=60.0)
                    mono = 0.5 * (samples[:, 0] + samples[:, 1])
                    bpm, _ = detect_bpm(mono)
                    from keydetect import detect_key
                    key, _ = detect_key(samples)
                except Exception:
                    continue
                self.set(path, bpm, key=key or None)
                if self._dirty >= 10:
                    self.save()

    def save(self):
        with self._lock:
            data = dict(self._cache)
            self._dirty = 0
        try:
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=0)
            os.replace(tmp, self.cache_path)
        except OSError:
            pass

    def shutdown(self):
        self._stop = True
        self._wake.set()
        self.save()


SORT_ROLE = Qt.ItemDataRole.UserRole + 5


class SortItem(QTableWidgetItem):
    """Table cell that sorts by a number (BPM, Camelot key) instead of its text."""

    def __lt__(self, other):
        a, b = self.data(SORT_ROLE), other.data(SORT_ROLE)
        if a is not None and b is not None:
            return float(a) < float(b)
        return super().__lt__(other)


def _key_sort_value(code: str) -> float:
    from keydetect import parse
    p = parse(code)
    return p[0] * 2 + (1 if p[1] == "B" else 0) if p else 999.0


class UISpriteSheet:
    """Loads original AtomixMP3 RT_BITMAP #198 with chroma-key transparency."""

    def __init__(self, png_path: str):
        import numpy as np
        img = QImage(png_path).convertToFormat(QImage.Format.Format_ARGB32)
        w, h = img.width(), img.height()
        cr, cg, cb = CHROMA_RGB
        # chroma key, vectorised (BGRA in memory): matching pixels become fully transparent
        buf = np.frombuffer(img.constBits(), dtype=np.uint8, count=img.sizeInBytes()).reshape(h, img.bytesPerLine())
        px = buf[:, :w * 4].reshape(h, w, 4).copy()
        key = ((np.abs(px[..., 2].astype(int) - cr) <= 3) & (np.abs(px[..., 1].astype(int) - cg) <= 3)
               & (np.abs(px[..., 0].astype(int) - cb) <= 3))
        px[key] = 0
        out = QImage(px.tobytes(), w, h, w * 4, QImage.Format.Format_ARGB32).copy()
        self.pixmap = QPixmap.fromImage(out)

    def crop(self, x: int, y: int, w: int, h: int) -> QPixmap:
        return self.pixmap.copy(x, y, w, h)

    def circle_btn(self, idx: int, state: int = 0) -> QPixmap:
        return self.crop(idx * 26, state * 26, 26, 26)

    def file_circle_btn(self, state: int = 0) -> QPixmap:
        """The 3 'Load Playlist' document-circle icons around x=390..442 in bmp_198."""
        coords = [(390, 26), (416, 26), (390, 52)]
        x, y = coords[state % 3]
        return self.crop(x, y, 26, 26)

    def small_icon_cd(self) -> QIcon:
        return QIcon(self.crop(408, 0, 12, 12))

    def small_icon_folder(self) -> QIcon:
        return QIcon(self.crop(408, 12, 15, 13))

    def start_rec(self, state: int = 0) -> QPixmap:
        return self.crop(481, state * 26, 129, 26)

    def stop_rec(self, state: int = 0) -> QPixmap:
        return self.crop(610, state * 26, 129, 26)

    def tab_playlist(self) -> QPixmap:
        return self.crop(458, 0, 11, 58)

    def tab_folders(self) -> QPixmap:
        return self.crop(469, 0, 11, 58)

    def vu_meter(self) -> QPixmap:
        return self.crop(739, 0, 11, 90)

    def tri_track(self) -> QPixmap:
        return self.crop(751, 0, 27, 82)

    def tri_thumb(self) -> QPixmap:
        return self.crop(779, 0, 19, 14)

    def gear_tile(self, active: bool, frame: int = 0) -> QPixmap:
        idx = (2 if active else 0) + (frame % 2)
        return self.crop(idx * 99, 90, 99, 115)


class SpriteButton(QWidget):
    """Original AtomixMP3 sprite button using bmp_198 normal/over/down states."""

    clicked = Signal()
    toggled = Signal(bool)
    hovered = Signal()

    def __init__(self, pm_norm: QPixmap, pm_over: QPixmap, pm_down: QPixmap,
                 pm_sel: QPixmap | None = None, checkable: bool = False, tooltip: str = "", parent=None):
        super().__init__(parent)
        self.pm_norm = pm_norm
        self.pm_over = pm_over
        self.pm_down = pm_down
        self.pm_sel = pm_sel
        self.checkable = checkable
        self.checked = False
        self._hover = False
        self._down = False
        self.setFixedSize(pm_norm.size())
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tt_key = _TOOLTIP_KEYS.get(tooltip)  # translated by AtomixBrowserPanels.retranslate
        if tooltip:
            self.setToolTip(tooltip)

    def setChecked(self, val: bool):
        self.checked = val
        self.update()

    def apply_recolor(self, rc):
        """Re-tints the sprite for the current skin (rc=None restores the original artwork)."""
        if not hasattr(self, "_orig_pms"):
            self._orig_pms = (self.pm_norm, self.pm_over, self.pm_down, self.pm_sel)
        self.pm_norm, self.pm_over, self.pm_down, self.pm_sel = (recolor_pixmap(p, rc) for p in self._orig_pms)
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self.hovered.emit()
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self._down = False
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._down = True
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._down:
            self._down = False
            if self.rect().contains(e.position().toPoint()):
                if self.checkable:
                    self.checked = not self.checked
                    self.toggled.emit(self.checked)
                self.clicked.emit()
            self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        if self._down:
            pm = self.pm_down
        elif self.checked and self.pm_sel is not None:
            pm = self.pm_sel
        elif self._hover:
            pm = self.pm_over
        else:
            pm = self.pm_norm
        p.drawPixmap(0, 0, pm)
        p.end()


class LiveVUMeter(QWidget):
    """Animated vertical LED VU meter using the original bmp_198 VU sprite."""

    def __init__(self, sheet: UISpriteSheet, always_visible_bg: bool = True, parent=None):
        super().__init__(parent)
        self.pm = sheet.vu_meter()
        self.always_visible_bg = always_visible_bg
        self.level = 0.0
        self.setFixedSize(self.pm.size())

    def setLevel(self, val: float):
        self.level = max(0.0, min(1.0, val))
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        if self.always_visible_bg:
            p.setOpacity(0.95)
            p.drawPixmap(0, 0, self.pm)
            if self.level < 0.99:
                # Dim unlit top portion when playing/idle
                dim_h = int((1.0 - max(self.level, 0.0)) * self.height())
                if dim_h > 0:
                    p.setOpacity(0.55 if self.level > 0.02 else 0.0)
                    p.fillRect(0, 0, self.width(), dim_h, QColor(12, 12, 32))
        else:
            p.fillRect(self.rect(), QColor(12, 12, 35, 180))
            lit_h = int(self.level * self.height())
            if lit_h > 0:
                y = self.height() - lit_h
                p.drawPixmap(0, y, self.pm, 0, y, self.width(), lit_h)
        p.end()


class TriSlider(QWidget):
    """Original AtomixMP3 vertical triangular slider from bmp_198."""

    valueChanged = Signal(float)

    def __init__(self, sheet: UISpriteSheet, value: float = 0.5, parent=None):
        super().__init__(parent)
        self.track = sheet.tri_track()
        self.thumb = sheet.tri_thumb()
        self.value = value
        self._drag = False
        self.setFixedSize(27, 82)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def apply_recolor(self, rc):
        if not hasattr(self, "_orig_pms"):
            self._orig_pms = (self.track, self.thumb)
        self.track, self.thumb = (recolor_pixmap(p, rc) for p in self._orig_pms)
        self.update()

    def _set_from_y(self, y: float):
        v = 1.0 - (y - 7.0) / max(1.0, self.height() - 14.0)
        self.value = max(0.0, min(1.0, v))
        self.valueChanged.emit(self.value)
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = True
            self._set_from_y(e.position().y())

    def mouseMoveEvent(self, e):
        if self._drag:
            self._set_from_y(e.position().y())

    def mouseReleaseEvent(self, e):
        self._drag = False

    def paintEvent(self, e):
        p = QPainter(self)
        p.drawPixmap(0, 0, self.track)
        ty = int((1.0 - self.value) * (self.height() - self.thumb.height()))
        tx = (self.width() - self.thumb.width()) // 2
        p.drawPixmap(tx, ty, self.thumb)
        p.end()


class ClickableOptionRow(QWidget):
    """Exact AtomixMP3 option row with aligned 'Name  : Value' (white -> yellow on hover)."""

    clicked = Signal()

    def __init__(self, name: str, value: str = "", name_w: int = 138, parent=None):
        super().__init__(parent)
        self._hover = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)

        self.lbl_name = QLabel(name)
        if value:
            self.lbl_name.setFixedWidth(name_w)
        lay.addWidget(self.lbl_name)

        self.lbl_val = QLabel(value)
        if value:
            lay.addWidget(self.lbl_val, 1)
        else:
            self.lbl_val.setVisible(False)

        self._refresh_style()

    def setValue(self, value: str):
        self.lbl_val.setText(value)

    def setName(self, name: str):
        self.lbl_name.setText(name)

    def _refresh_style(self):
        col = "#FFFF00" if self._hover else "#F0F0FF"
        st = f"background: transparent; color: {col}; font-family: Tahoma; font-size: 12px; font-weight: bold;"
        self.lbl_name.setStyleSheet(st)
        self.lbl_val.setStyleSheet(st)

    def enterEvent(self, e):
        self._hover = True
        self._refresh_style()

    def leaveEvent(self, e):
        self._hover = False
        self._refresh_style()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


def _fit_name_width(rows: list[ClickableOptionRow]):
    """Aligns the ':' of a column of option rows to its longest (translated) name."""
    if not rows:
        return
    fm = rows[0].lbl_name.fontMetrics()
    w = max(fm.horizontalAdvance(r.lbl_name.text()) for r in rows) + 8
    for r in rows:
        r.lbl_name.setFixedWidth(w)


# SpriteButton default (Spanish) tooltip -> <ToolTips> category/key in the language files
_TOOLTIP_KEYS = {
    "Únicamente las canciones nuevas": ("SubButtons", "OnlyNew"),
    "Mix Automático": ("SubButtons", "AutoMix"),
    "Orden Aleatorio": ("SubButtons", "Shuffle"),
    "Cargar Playlist (.m3u)": ("SubButtons", "Load"),
    "Guardar Playlist (.m3u)": ("SubButtons", "Save"),
    "Bloquear el panel": ("SubButtons", "Lock"),
    "Seleccionar como carpeta favorita": ("SubButtons", "Favorite"),
    "Escanear Discos Duros": ("SubButtons", "ScanHD"),
    "Iniciar/Parar la grabación": ("SubButtons", "Record"),
    "Partir a otra pista": ("SubButtons", "Cut"),
    "Cargar un sample": ("SubButtons", "LoadSample"),
    "Cargar una librería de Efectos": ("SubButtons", "LoadEffect"),
}

# The few strings this replica adds that the original language files don't have
_EXTRA_STRINGS = {
    "LoadDeck1": {"Español": "Cargar en Plato 1", "English": "Load on Deck 1", "Français": "Charger sur la Platine 1", "German": "Auf Deck 1 laden"},
    "LoadDeck2": {"Español": "Cargar en Plato 2", "English": "Load on Deck 2", "Français": "Charger sur la Platine 2", "German": "Auf Deck 2 laden"},
    "CheckUpdates": {"Español": "Buscar actualizaciones...", "English": "Check for updates...",
                     "Français": "Rechercher des mises à jour...", "German": "Nach Updates suchen..."},
    "AddPlaylist": {"Español": "Añadir a Playlist", "English": "Add to Playlist", "Français": "Ajouter à la Playlist", "German": "Zur Playlist hinzufügen"},
    "Favorites": {"Español": "Favoritos", "English": "Favorites", "Français": "Favoris", "German": "Favoriten"},
    "Desktop": {"Español": "Escritorio", "English": "Desktop", "Français": "Bureau", "German": "Desktop"},
    "MyPC": {"Español": "Mi PC", "English": "My Computer", "Français": "Poste de travail", "German": "Arbeitsplatz"},
    "FavAdded": {"Español": "Añadida a Favoritos", "English": "Added to Favorites",
                 "Français": "Ajouté aux Favoris", "German": "Zu Favoriten hinzugefügt"},
    "FavRemoved": {"Español": "Quitada de Favoritos", "English": "Removed from Favorites",
                   "Français": "Retiré des Favoris", "German": "Aus Favoriten entfernt"},
    "FavPickFolder": {"Español": "Selecciona primero una carpeta en el árbol", "English": "Select a folder in the tree first",
                      "Français": "Sélectionnez d'abord un dossier", "German": "Zuerst einen Ordner auswählen"},
    "FavMenuAdd": {"Español": "Marcar como carpeta favorita", "English": "Set as favorite folder",
                   "Français": "Marquer comme dossier favori", "German": "Als Favorit merken"},
    "FavMenuRemove": {"Español": "Quitar de Favoritos", "English": "Remove from Favorites",
                      "Français": "Retirer des Favoris", "German": "Aus Favoriten entfernen"},
    "OpenExplorer": {"Español": "Abrir en el Explorador", "English": "Open in Explorer",
                     "Français": "Ouvrir dans l'Explorateur", "German": "Im Explorer öffnen"},
    "OptWaveform": {"Español": "Ondas", "English": "Waveforms", "Français": "Ondes", "German": "Wellenform"},
    "WaveModern": {"Español": "Modernas", "English": "Modern", "Français": "Modernes", "German": "Modern"},
    "WaveClassic": {"Español": "Clásicas", "English": "Classic", "Français": "Classiques", "German": "Klassisch"},
    "OptAiStems": {"Español": "Stems IA", "English": "AI stems", "Français": "Stems IA", "German": "KI-Stems"},
    "StemsGpu": {"Español": "Activo", "English": "On", "Français": "Actif", "German": "Aktiv"},
    "StemsCpu": {"Español": "Solo CPU", "English": "CPU only", "Français": "CPU seul", "German": "Nur CPU"},
    "StemsOff": {"Español": "Inactivo", "English": "Off", "Français": "Inactif", "German": "Aus"},
    "StemVocals": {"Español": "VOZ", "English": "VOCALS", "Français": "VOIX", "German": "GESANG"},
    "StemDrums": {"Español": "BATERÍA", "English": "DRUMS", "Français": "BATTERIE", "German": "DRUMS"},
    "StemBass": {"Español": "BAJO", "English": "BASS", "Français": "BASSE", "German": "BASS"},
    "StemOther": {"Español": "MELODÍA", "English": "MELODY", "Français": "MÉLODIE", "German": "MELODIE"},
    "OptRequests": {"Español": "Peticiones por móvil", "English": "Requests from phones",
                    "Français": "Demandes par mobile", "German": "Wünsche per Handy"},
    "ReqUrl": {"Español": "La gente puede pedir canciones desde el móvil, conectada a tu misma red Wi‑Fi, abriendo:<br><br>%s"
                          "<br><br>Si Windows pregunta por el firewall, permite el acceso en redes privadas.",
               "English": "People on your Wi‑Fi can request songs from their phones by opening:<br><br>%s"
                          "<br><br>If Windows asks about the firewall, allow access on private networks.",
               "Français": "Sur votre Wi‑Fi, ouvrez :<br><br>%s", "German": "Im WLAN öffnen:<br><br>%s"},
    "ReqPortBusy": {"Español": "No se pudo abrir la página de peticiones (%s)", "English": "Could not open the requests page (%s)",
                    "Français": "Impossible d'ouvrir la page (%s)", "German": "Seite konnte nicht geöffnet werden (%s)"},
    "ReqButton": {"Español": "Peticiones (%d)", "English": "Requests (%d)", "Français": "Demandes (%d)", "German": "Wünsche (%d)"},
    "ReqNew": {"Español": "¡Nueva petición!", "English": "New request!", "Français": "Nouvelle demande !", "German": "Neuer Wunsch!"},
    "ReqTitle": {"Español": "Peticiones del público", "English": "Requests", "Français": "Demandes", "German": "Wünsche"},
    "ReqCols": {"Español": "Canción|Artista|Veces|Quién", "English": "Song|Artist|Times|Who",
                "Français": "Titre|Artiste|Fois|Qui", "German": "Titel|Künstler|Mal|Wer"},
    "ReqToPl": {"Español": "A la playlist", "English": "To playlist", "Français": "À la playlist", "German": "Zur Playlist"},
    "ReqRemove": {"Español": "Quitar", "English": "Remove", "Français": "Retirer", "German": "Entfernen"},
    "MicTalk": {"Español": "Talkover", "English": "Talkover", "Français": "Talkover", "German": "Talkover"},
    "MicMix": {"Español": "Mezcla", "English": "Mix in", "Français": "Mixer", "German": "Mischen"},
    "MicTip": {"Español": "Micrófono: Talkover baja la música mientras hablas; Mezcla lo suma sin bajarla. "
                          "La tarjeta de micro se elige en Configuración del Sonido.",
               "English": "Microphone: Talkover ducks the music while you speak; Mix in adds it without ducking. "
                          "Pick the mic card in Sound setup.",
               "Français": "Micro : Talkover baisse la musique quand vous parlez.",
               "German": "Mikrofon: Talkover senkt die Musik beim Sprechen."},
    "MicTitle": {"Español": "Micrófono", "English": "Microphone", "Français": "Microphone", "German": "Mikrofon"},
    "MicFail": {"Español": "No se pudo abrir el micrófono (%s)", "English": "Could not open the microphone (%s)",
                "Français": "Impossible d'ouvrir le micro (%s)", "German": "Mikrofon konnte nicht geöffnet werden (%s)"},
    "MicDev": {"Español": "Micrófono:", "English": "Microphone:", "Français": "Micro :", "German": "Mikrofon:"},
    "MicNone": {"Español": "— por defecto —", "English": "— default —", "Français": "— par défaut —", "German": "— Standard —"},
    "MicVol": {"Español": "Volumen micrófono:", "English": "Mic volume:", "Français": "Volume micro :", "German": "Mikrofonlautstärke:"},
    "SuggestBtn": {"Español": "Sugerir", "English": "Suggest", "Français": "Suggérer", "German": "Vorschlag"},
    "SuggestTitle": {"Español": "Canciones que combinan", "English": "Tracks that mix well",
                     "Français": "Titres qui s'enchaînent", "German": "Passende Titel"},
    "SuggestFor": {"Español": "Combinan con lo que suena: %s · %.0f BPM", "English": "Mix with what's playing: %s · %.0f BPM",
                   "Français": "S'enchaînent avec : %s · %.0f BPM", "German": "Passen zu: %s · %.0f BPM"},
    "SuggestCols": {"Español": "Título|Autor|BPM|Tono|Encaje", "English": "Title|Artist|BPM|Key|Match",
                    "Français": "Titre|Artiste|BPM|Ton|Accord", "German": "Titel|Künstler|BPM|Tonart|Passung"},
    "SuggestNone": {"Español": "Pon una canción sonando y analiza tu biblioteca (BPM y tono) para ver sugerencias.",
                    "English": "Play a track and analyse your library (BPM and key) to see suggestions.",
                    "Français": "Lancez un titre et analysez votre bibliothèque.", "German": "Spiele einen Titel und analysiere die Bibliothek."},
    "SuggestSame": {"Español": "mismo tono", "English": "same key", "Français": "même ton", "German": "gleiche Tonart"},
    "SuggestHarm": {"Español": "armónico", "English": "harmonic", "Français": "harmonique", "German": "harmonisch"},
    "OptManual": {"Español": "Manual...", "English": "Manual...", "Français": "Manuel...", "German": "Handbuch..."},
    "OptHdrMix": {"Español": "MEZCLA", "English": "MIXING", "Français": "MIXAGE", "German": "MISCHEN"},
    "OptDownloads": {"Español": "Carpeta de Descargas...", "English": "Downloads folder...",
                     "Français": "Dossier de téléchargements...", "German": "Download-Ordner..."},
    "DownloadsSet": {"Español": "Carpeta de descargas: %s", "English": "Downloads folder: %s",
                     "Français": "Dossier de téléchargements : %s", "German": "Download-Ordner: %s"},
    "OptHdrAutomix": {"Español": "AUTOMIX", "English": "AUTOMIX", "Français": "AUTOMIX", "German": "AUTOMIX"},
    "OptHdrAudio": {"Español": "AUDIO", "English": "AUDIO", "Français": "AUDIO", "German": "AUDIO"},
    "OptHdrVisual": {"Español": "ONDAS Y VISUAL", "English": "WAVES & VISUAL",
                     "Français": "ONDES ET VISUEL", "German": "WELLEN & VISUELL"},
    "OptHdrOnline": {"Español": "ONLINE", "English": "ONLINE", "Français": "EN LIGNE", "German": "ONLINE"},
    "OptHdrSystem": {"Español": "SISTEMA", "English": "SYSTEM", "Français": "SYSTÈME", "German": "SYSTEM"},
    "OptBackup": {"Español": "Copia de seguridad...", "English": "Backup...", "Français": "Sauvegarde...",
                  "German": "Sicherung..."},
    "BackupInfo": {"Español": "Guarda en un .zip tus ajustes, atajos, listas, biblioteca, BPM, la memoria de cada canción "
                              "(hot cues, rejilla, tono) y los controles MIDI aprendidos; o recupéralos de una copia.",
                   "English": "Saves your settings, shortcuts, lists, library, BPMs, song memory and learnt MIDI controls "
                              "in one .zip, or restores them from a backup.",
                   "Français": "Sauvegarde réglages, listes, mémoire des titres... dans un .zip.",
                   "German": "Speichert Einstellungen, Listen, Song-Speicher... in einer .zip."},
    "BackupExport": {"Español": "Exportar copia...", "English": "Export...", "Français": "Exporter...", "German": "Exportieren..."},
    "BackupImport": {"Español": "Importar copia...", "English": "Import...", "Français": "Importer...", "German": "Importieren..."},
    "BackupDone": {"Español": "Copia guardada en:\n%s\n(%d archivos y los ajustes)",
                   "English": "Backup saved to:\n%s\n(%d files and the settings)",
                   "Français": "Sauvegarde :\n%s\n(%d fichiers)", "German": "Gesichert:\n%s\n(%d Dateien)"},
    "BackupAsk": {"Español": "Se reemplazarán tus ajustes, listas y memoria de canciones por los de la copia. ¿Seguir?",
                  "English": "Your settings, lists and song memory will be replaced by the backup's. Continue?",
                  "Français": "Remplacer vos réglages par ceux de la sauvegarde ?", "German": "Einstellungen ersetzen?"},
    "BackupRestored": {"Español": "Copia recuperada (%d archivos y los ajustes). Cierra y vuelve a abrir AITOMIX para aplicarla.",
                       "English": "Backup restored (%d files and the settings). Close and reopen AITOMIX to apply it.",
                       "Français": "Restauré (%d fichiers). Redémarrez AITOMIX.", "German": "Wiederhergestellt (%d). AITOMIX neu starten."},
    "BackupBad": {"Español": "Ese archivo no es una copia de AITOMIX (%s)", "English": "That file is not an AITOMIX backup (%s)",
                  "Français": "Ce fichier n'est pas une sauvegarde AITOMIX (%s)", "German": "Keine AITOMIX-Sicherung (%s)"},
    "OptQuantize": {"Español": "Quantize", "English": "Quantize", "Français": "Quantize", "German": "Quantisierung"},
    "QuantizeTip": {"Español": "Hot cues, loops y cue caen siempre en el beat; los saltos mantienen el compás",
                    "English": "Hot cues, loops and cue always land on the beat; jumps keep the phase",
                    "Français": "Hot cues, boucles et cue sur le temps", "German": "Hot Cues, Loops und Cue auf dem Beat"},
    "GridHere": {"Español": "Fijar un beat aquí", "English": "A beat here", "Français": "Un temps ici", "German": "Beat hier"},
    "GridLeft": {"Español": "Mover rejilla ← 5 ms", "English": "Move grid ← 5 ms", "Français": "Grille ← 5 ms", "German": "Raster ← 5 ms"},
    "GridRight": {"Español": "Mover rejilla → 5 ms", "English": "Move grid → 5 ms", "Français": "Grille → 5 ms", "German": "Raster → 5 ms"},
    "BpmUp": {"Español": "BPM +0,05", "English": "BPM +0.05", "Français": "BPM +0,05", "German": "BPM +0,05"},
    "BpmDown": {"Español": "BPM -0,05", "English": "BPM -0.05", "Français": "BPM -0,05", "German": "BPM -0,05"},
    "BpmDouble": {"Español": "BPM ×2", "English": "BPM ×2", "Français": "BPM ×2", "German": "BPM ×2"},
    "BpmHalf": {"Español": "BPM ÷2", "English": "BPM ÷2", "Français": "BPM ÷2", "German": "BPM ÷2"},
    "GridReset": {"Español": "Volver a la rejilla detectada", "English": "Back to the detected grid",
                  "Français": "Grille détectée", "German": "Erkanntes Raster"},
    "KeyUp": {"Español": "Tono +1 semitono", "English": "Key +1 semitone", "Français": "Ton +1", "German": "Tonart +1"},
    "KeyDown": {"Español": "Tono −1 semitono", "English": "Key −1 semitone", "Français": "Ton −1", "German": "Tonart −1"},
    "KeyMatch": {"Español": "Igualar tono con el otro plato", "English": "Match key to the other deck",
                 "Français": "Accorder à l'autre platine", "German": "Tonart ans andere Deck anpassen"},
    "KeyReset": {"Español": "Tono original", "English": "Original key", "Français": "Ton d'origine", "German": "Originaltonart"},
    "OptAmStems": {"Español": "AutoMix con stems", "English": "AutoMix with stems",
                   "Français": "AutoMix avec stems", "German": "AutoMix mit Stems"},
    "OptEqMode": {"Español": "Modo EQ", "English": "EQ mode", "Français": "Mode EQ", "German": "EQ-Modus"},
    "EqModeNormal": {"Español": "Frecuencias", "English": "Frequencies", "Français": "Fréquences", "German": "Frequenzen"},
    "EqModeStems": {"Español": "Stems", "English": "Stems", "Français": "Stems", "German": "Stems"},
    "EqModeTip": {"Español": "Stems: graves = batería + bajo, medios = melodía, agudos = voz",
                  "English": "Stems: low = drums + bass, mid = melody, high = vocals",
                  "Français": "Stems : graves = batterie + basse, médiums = mélodie, aigus = voix",
                  "German": "Stems: Bass = Drums + Bass, Mitten = Melodie, Höhen = Gesang"},
    "OptWaveSize": {"Español": "Tamaño de la onda", "English": "Waveform size", "Français": "Taille de l'onde",
                    "German": "Wellenform-Größe"},
    "OptWaveShape": {"Español": "Forma de la onda", "English": "Waveform shape", "Français": "Forme de l'onde",
                     "German": "Wellenform-Form"},
    "WaveSmall": {"Español": "Pequeña", "English": "Small", "Français": "Petite", "German": "Klein"},
    "WaveMedium": {"Español": "Mediana", "English": "Medium", "Français": "Moyenne", "German": "Mittel"},
    "WaveLarge": {"Español": "Grande", "English": "Large", "Français": "Grande", "German": "Groß"},
    "WaveFilled": {"Español": "Relleno", "English": "Filled", "Français": "Pleine", "German": "Gefüllt"},
    "WaveBars": {"Español": "Barras", "English": "Bars", "Français": "Barres", "German": "Balken"},
    "WaveOutline": {"Español": "Contorno", "English": "Outline", "Français": "Contour", "German": "Kontur"},
    "WaveHalves": {"Español": "Mitades (A arriba, B abajo)", "English": "Halves (A top, B bottom)",
                   "Français": "Moitiés (A haut, B bas)", "German": "Hälften (A oben, B unten)"},
    "MyLists": {"Español": "Mis listas", "English": "My lists", "Français": "Mes listes", "German": "Meine Listen"},
    "NewList": {"Español": "Nueva lista...", "English": "New list...", "Français": "Nouvelle liste...", "German": "Neue Liste..."},
    "ListName": {"Español": "Nombre de la lista:", "English": "List name:", "Français": "Nom de la liste :", "German": "Name der Liste:"},
    "AddToList": {"Español": "Añadir a lista", "English": "Add to list", "Français": "Ajouter à la liste", "German": "Zur Liste hinzufügen"},
    "RemoveFromList": {"Español": "Quitar de «%s»", "English": "Remove from '%s'", "Français": "Retirer de « %s »",
                       "German": "Aus „%s“ entfernen"},
    "DeleteList": {"Español": "Borrar lista", "English": "Delete list", "Français": "Supprimer la liste", "German": "Liste löschen"},
    "DeleteListAsk": {"Español": "¿Borrar la lista «%s»? (las canciones no se borran)",
                      "English": "Delete the list '%s'? (the songs are kept)",
                      "Français": "Supprimer la liste « %s » ? (les titres restent)", "German": "Liste „%s“ löschen? (Songs bleiben)"},
    "AnalyzeAll": {"Español": "Analizar todo", "English": "Analyse all", "Français": "Tout analyser", "German": "Alles analysieren"},
    "Analyzing": {"Español": "Analizando… %d", "English": "Analysing… %d", "Français": "Analyse… %d", "German": "Analyse… %d"},
    "AnalyzeTip": {"Español": "Analiza todas las canciones de la biblioteca en segundo plano (BPM, tono, onda) y las guarda en un índice para que carguen antes",
                   "English": "Analyses every song in the library in the background (BPM, key, waveform) and keeps it in one index so they load faster",
                   "Français": "Analyse toute la bibliothèque (BPM, tonalité, forme d'onde) et la garde dans un index pour charger plus vite",
                   "German": "Analysiert die ganze Bibliothek (BPM, Tonart, Wellenform) und speichert sie in einem Index für schnelleres Laden"},
    "ColKey": {"Español": "Tono", "English": "Key", "Français": "Tonalité", "German": "Tonart"},
    "BcTitle": {"Español": "Emitir en directo (Icecast)", "English": "Live broadcast (Icecast)",
                "Français": "Diffusion en direct (Icecast)", "German": "Live-Sendung (Icecast)"},
    "BcLive": {"Español": "Emitir en directo", "English": "Live broadcast", "Français": "Diffusion en direct", "German": "Live-Sendung"},
    "BcNotSet": {"Español": "(sin configurar)", "English": "(not set)", "Français": "(non configuré)", "German": "(nicht eingerichtet)"},
    "BcStart": {"Español": "Emitir", "English": "Go live", "Français": "Diffuser", "German": "Senden"},
    "BcStop": {"Español": "Parar emisión", "English": "Stop broadcast", "Français": "Arrêter", "German": "Sendung stoppen"},
    "BcHost": {"Español": "Servidor", "English": "Server", "Français": "Serveur", "German": "Server"},
    "BcPort": {"Español": "Puerto", "English": "Port", "Français": "Port", "German": "Port"},
    "BcMount": {"Español": "Punto de montaje", "English": "Mount point", "Français": "Point de montage", "German": "Mountpoint"},
    "BcUser": {"Español": "Usuario", "English": "User", "Français": "Utilisateur", "German": "Benutzer"},
    "BcPassword": {"Español": "Contraseña", "English": "Password", "Français": "Mot de passe", "German": "Passwort"},
    "BcName": {"Español": "Nombre de la emisión", "English": "Stream name", "Français": "Nom du flux", "German": "Name"},
    "BcBitrate": {"Español": "Calidad (kbps)", "English": "Quality (kbps)", "Français": "Qualité (kbps)", "German": "Qualität (kbps)"},
    "BcOnAir": {"Español": "● EN DIRECTO  %d:%02d:%02d  ·  %.1f MB enviados", "English": "● ON AIR  %d:%02d:%02d  ·  %.1f MB sent",
                "Français": "● EN DIRECT  %d:%02d:%02d  ·  %.1f Mo", "German": "● LIVE  %d:%02d:%02d  ·  %.1f MB"},
    "BcConnecting": {"Español": "Conectando con el servidor…", "English": "Connecting to the server…",
                     "Français": "Connexion au serveur…", "German": "Verbinde mit dem Server…"},
    "BcErrAuth": {"Español": "El servidor no acepta el usuario o la contraseña%.0s",
                  "English": "The server refused the user or password%.0s",
                  "Français": "Utilisateur ou mot de passe refusé%.0s", "German": "Benutzer oder Passwort abgelehnt%.0s"},
    "BcError": {"Español": "No se pudo emitir: %s", "English": "Broadcast failed: %s", "Français": "Échec : %s",
                "German": "Senden fehlgeschlagen: %s"},
    "RecFormat": {"Español": "Formato", "English": "Format", "Français": "Format", "German": "Format"},
    "RecConverting": {"Español": "Convirtiendo a MP3…", "English": "Converting to MP3…",
                      "Français": "Conversion en MP3…", "German": "Umwandlung in MP3…"},
    "OptMidi": {"Español": "Controlador MIDI...", "English": "MIDI controller...",
                "Français": "Contrôleur MIDI...", "German": "MIDI-Controller..."},
    "OptYouTube": {"Español": "Música online", "English": "Online music", "Français": "Musique en ligne",
                   "German": "Online-Musik"},
    "SrcSoundCloud": {"Español": "SoundCloud", "English": "SoundCloud", "Français": "SoundCloud", "German": "SoundCloud"},
    "ScHint": {"Español": "Escribe y pulsa Enter para buscar en SoundCloud", "English": "Type and press Enter to search SoundCloud",
               "Français": "Tapez et appuyez sur Entrée pour chercher sur SoundCloud",
               "German": "Eingeben und Enter drücken, um SoundCloud zu durchsuchen"},
    "ScSearching": {"Español": "Buscando en SoundCloud…", "English": "Searching SoundCloud…",
                    "Français": "Recherche sur SoundCloud…", "German": "Suche auf SoundCloud…"},
    "ScErrPreview": {"Español": "SoundCloud solo da 30 s de esta canción (es de pago, Go+)",
                     "English": "SoundCloud only gives 30 s of this song (paid, Go+)",
                     "Français": "SoundCloud ne donne que 30 s (titre payant, Go+)",
                     "German": "SoundCloud liefert nur 30 s (kostenpflichtig, Go+)"},
    "ScOpen": {"Español": "Abrir en SoundCloud", "English": "Open on SoundCloud", "Français": "Ouvrir sur SoundCloud",
               "German": "Auf SoundCloud öffnen"},
    "SrcLocal": {"Español": "Mi música", "English": "My music", "Français": "Ma musique", "German": "Meine Musik"},
    "SrcYouTube": {"Español": "YouTube", "English": "YouTube", "Français": "YouTube", "German": "YouTube"},
    "YtHint": {"Español": "Escribe y pulsa Enter para buscar en YouTube", "English": "Type and press Enter to search YouTube",
               "Français": "Tapez et appuyez sur Entrée pour chercher sur YouTube",
               "German": "Eingeben und Enter drücken, um YouTube zu durchsuchen"},
    "YtSearching": {"Español": "Buscando en YouTube…", "English": "Searching YouTube…",
                    "Français": "Recherche sur YouTube…", "German": "Suche auf YouTube…"},
    "YtResults": {"Español": "%d resultados · doble clic o arrastra a un plato",
                  "English": "%d results · double-click or drag to a deck",
                  "Français": "%d résultats · double-clic ou glisser sur une platine",
                  "German": "%d Ergebnisse · Doppelklick oder auf ein Deck ziehen"},
    "YtNone": {"Español": "Sin resultados", "English": "No results", "Français": "Aucun résultat", "German": "Keine Ergebnisse"},
    "YtLoading": {"Español": "YouTube: cargando", "English": "YouTube: loading", "Français": "YouTube : chargement",
                  "German": "YouTube: lädt"},
    "YtErrNetwork": {"Español": "Sin conexión con YouTube", "English": "Can't reach YouTube",
                     "Français": "YouTube injoignable", "German": "YouTube nicht erreichbar"},
    "YtErrFailed": {"Español": "YouTube no responde como se esperaba (yt-dlp sin actualizar)",
                    "English": "YouTube didn't answer as expected (yt-dlp not updated)",
                    "Français": "YouTube ne répond pas comme prévu", "German": "YouTube antwortet nicht wie erwartet"},
    "YtErrUnavailable": {"Español": "Vídeo no disponible (privado, con edad o bloqueado)",
                         "English": "Video not available (private, age-restricted or blocked)",
                         "Français": "Vidéo indisponible", "German": "Video nicht verfügbar"},
    "YtErrUpdated": {"Español": "yt-dlp actualizado: reinicia AITOMIX para usar YouTube",
                     "English": "yt-dlp updated: restart AITOMIX to use YouTube",
                     "Français": "yt-dlp mis à jour : redémarrez AITOMIX", "German": "yt-dlp aktualisiert: AITOMIX neu starten"},
    "YtOpen": {"Español": "Abrir en YouTube", "English": "Open on YouTube", "Français": "Ouvrir sur YouTube",
               "German": "Auf YouTube öffnen"},
    "FavOnline": {"Español": "★ Favoritas", "English": "★ Favourites", "Français": "★ Favoris", "German": "★ Favoriten"},
    "FavOnlineAdd": {"Español": "Añadir a Favoritas online", "English": "Add to online favourites",
                     "Français": "Ajouter aux favoris en ligne", "German": "Zu Online-Favoriten"},
    "FavOnlineRemove": {"Español": "Quitar de Favoritas online", "English": "Remove from online favourites",
                        "Français": "Retirer des favoris en ligne", "German": "Aus Online-Favoriten entfernen"},
    "FavOnlineDownload": {"Español": "Descargar al disco", "English": "Download to disk",
                          "Français": "Télécharger sur le disque", "German": "Auf die Festplatte laden"},
    "FavOnlineDownloading": {"Español": "Descargando: %s", "English": "Downloading: %s",
                             "Français": "Téléchargement : %s", "German": "Laden: %s"},
    "FavOnlineSaved": {"Español": "Descargada en Descargas: %s", "English": "Saved to Downloads: %s",
                       "Français": "Enregistré dans Téléchargements : %s", "German": "In Downloads gespeichert: %s"},
    "FavOnlineErr": {"Español": "No se pudo descargar la canción", "English": "Couldn't download the song",
                     "Français": "Téléchargement impossible", "German": "Download fehlgeschlagen"},
    "FavOnlineEmpty": {"Español": "Marca canciones online con ★ (clic derecho) para tenerlas aquí",
                       "English": "Star online songs (right-click) to keep them here",
                       "Français": "Marquez des titres en ligne avec ★ (clic droit) pour les garder ici",
                       "German": "Online-Titel mit ★ (Rechtsklick) markieren, um sie hier zu behalten"},
    "FavOnlineHint": {"Español": "%d favoritas · doble clic o arrastra a un plato · clic derecho para descargar",
                      "English": "%d favourites · double-click or drag to a deck · right-click to download",
                      "Français": "%d favoris · double-clic ou glisser vers une platine · clic droit pour télécharger",
                      "German": "%d Favoriten · Doppelklick oder auf ein Deck ziehen · Rechtsklick zum Laden"},
    "FavOnlineMark": {"Español": "✓ descargada", "English": "✓ downloaded", "Français": "✓ téléchargé", "German": "✓ geladen"},
    "YtMissing": {"Español": "Falta yt-dlp", "English": "yt-dlp missing", "Français": "yt-dlp manquant",
                  "German": "yt-dlp fehlt"},
    "ColDuration": {"Español": "Duración", "English": "Length", "Français": "Durée", "German": "Länge"},
    "AiDeviceTip": {"Español": "Separando con: %s", "English": "Separating with: %s",
                    "Français": "Séparation avec : %s", "German": "Trennung mit: %s"},
    "AiDeviceNone": {"Español": "Se verá qué GPU o CPU se usa al separar la primera canción",
                     "English": "The GPU or CPU in use shows after the first song is separated",
                     "Français": "Le GPU ou CPU utilisé s'affiche après la première chanson",
                     "German": "GPU oder CPU wird nach dem ersten Song angezeigt"},
}


def extra_string(lang, key: str) -> str:
    d = _EXTRA_STRINGS[key]
    return d.get(lang.lang_name if lang else "Español", d["Español"])


# ---------- Classic Win32-style Dialogs ----------

_SOUND_ALIASES = ("asignador de sonido microsoft", "microsoft sound mapper",
                  "controlador primario de sonido", "primary sound driver")
_API_RANK = {"asio": 0, "windows wasapi": 1, "windows directsound": 2, "mme": 3, "windows wdm-ks": 4}
_BT_RE = re.compile(r"bluetooth|hands-?free|a2dp|airpods|\bbuds\b|\bbt\d", re.I)


def group_output_devices(devs, all_apis: bool = False):
    """Una entrada por aparato fisico: [(indice, nombre, canales, (indices del mismo aparato))].

    Windows ensena cada tarjeta 3 o 4 veces (MME, DirectSound, WASAPI...). Aqui se agrupan por nombre
    (MME corta los nombres a 31 letras, asi que se comparan las primeras 28) y se queda la mejor via:
    ASIO > WASAPI > DirectSound > MME. Los alias de Windows (Asignador de sonido...) se quitan.
    Con all_apis=True se devuelven todas las entradas tal cual, con la via entre parentesis."""
    if all_apis:
        return [(i, lab, ch, (i,)) for i, lab, ch in devs]
    groups: dict[str, list] = {}
    order: list[str] = []
    for i, lab, ch in devs:
        cut = lab.rfind(" (")
        name, api = (lab[:cut], lab[cut + 2:-1]) if cut > 0 and lab.endswith(")") else (lab, "")
        if name.lower().startswith(_SOUND_ALIASES):
            continue
        key = name.lower().strip()[:28]
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append((_API_RANK.get(api.lower(), 5), -len(name), i, name, ch))
    out = []
    for key in order:
        members = sorted(groups[key])
        _, _, i, name, ch = members[0]
        out.append((i, name, ch, tuple(m[2] for m in members)))
    return out


class SoundConfigDialog(QDialog):
    """Ventana de sonido sencilla: donde suena, como se usa (altavoces / auriculares) y el retardo.

    Cada tarjeta sale una sola vez (ver group_output_devices); lo raro (mesa de mezclas externa,
    tarjeta partida en mono, vias de Windows, WASAPI exclusivo, microfono) va en Opciones avanzadas.
    Un contador en vivo ensena los cortes de audio para comprobar al momento si un cambio los quita."""

    # (clave "tarjeta:salidas", texto del desplegable, explicacion, avanzado)
    MODES = [
        ("1card:master", "Solo altavoces (o solo auriculares)", "Todo suena por una sola salida.", False),
        ("2cards:headphones", "Altavoces + auriculares, cada uno en su tarjeta",
         "Altavoces: la mezcla que oye la gente. Auriculares: lo que preescuchas.", False),
        ("4ch:headphones", "Altavoces + auriculares en una tarjeta de 4 salidas",
         "Salidas 1-2 = altavoces, salidas 3-4 = auriculares (ambas en estereo).", False),
        ("1card:headphones", "Altavoces + auriculares en una tarjeta normal (cada uno en mono)",
         "Una tarjeta partida en dos: Izquierdo = Master (mono), Derecho = PreEscucha (mono).", True),
        ("4ch:master", "Tarjeta de 4 salidas, solo altavoces", "La mezcla sale por las salidas 1-2.", True),
        ("4ch:mixer", "Mesa de mezclas externa · tarjeta de 4 salidas",
         "Salidas 1-2 = Plato 1, salidas 3-4 = Plato 2 (estereo, sin crossfader).", True),
        ("2cards:mixer", "Mesa de mezclas externa · dos tarjetas",
         "Tarjeta 1 = Plato 1, Tarjeta 2 = Plato 2 (sin crossfader).", True),
        ("1card:mixer", "Mesa de mezclas externa · una tarjeta partida (mono)",
         "Izquierdo = Plato 1, Derecho = Plato 2 (mono, sin crossfader).", True),
    ]
    BUFFERS = [(256, "Minimo (6 ms) · puede cortar"), (512, "Bajo (12 ms)"),
               (1024, "Normal (23 ms) · recomendado"), (2048, "Muy estable (46 ms)")]

    def __init__(self, engine, ui_dir: str, lang=None, parent=None):
        super().__init__(parent)
        self.engine = engine
        w = (lambda k, d: lang.win("SoundConfig", k, d)) if lang else (lambda k, d: d)
        self.setWindowTitle("Sonido")
        self.setMinimumWidth(520)
        self._devs = list_output_devices(with_channels=True)  # [(indice, 'Nombre (Via)', canales)]
        lay = QVBoxLayout(self)
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        r = 0

        grid.addWidget(QLabel("Como lo usas:"), r, 0)
        self.cmb_mode = QComboBox()
        grid.addWidget(self.cmb_mode, r, 1, 1, 2)
        r += 1
        self.lbl_desc = QLabel()
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setStyleSheet("color: #9AA3B8;")
        grid.addWidget(self.lbl_desc, r, 1, 1, 2)
        r += 1

        self.lbl_dev1 = QLabel("Altavoces en:")
        self.cmb_dev = QComboBox()
        self.btn_test_a = QPushButton("Probar")
        self.btn_test_a.clicked.connect(lambda: self._test("a"))
        grid.addWidget(self.lbl_dev1, r, 0)
        grid.addWidget(self.cmb_dev, r, 1)
        grid.addWidget(self.btn_test_a, r, 2)
        r += 1
        self.lbl_dev2 = QLabel("Auriculares en:")
        self.cmb_dev2 = QComboBox()
        self.btn_test_b = QPushButton("Probar")
        self.btn_test_b.clicked.connect(lambda: self._test("b"))
        grid.addWidget(self.lbl_dev2, r, 0)
        grid.addWidget(self.cmb_dev2, r, 1)
        grid.addWidget(self.btn_test_b, r, 2)
        r += 1
        self.lbl_bt = QLabel("Parece un aparato Bluetooth: anade retardo y puede dar cortes. "
                             "Para pinchar, mejor con cable.")
        self.lbl_bt.setWordWrap(True)
        self.lbl_bt.setStyleSheet("color: #FFB020;")
        grid.addWidget(self.lbl_bt, r, 1, 1, 2)
        r += 1

        self.lbl_cue_vol = QLabel("Volumen auriculares:")
        self.sld_cue_vol = QSlider(Qt.Orientation.Horizontal)
        self.sld_cue_vol.setRange(0, 100)
        self.sld_cue_vol.setValue(int(engine.cue_volume * 100))
        self.sld_cue_vol.valueChanged.connect(lambda v: setattr(engine, "cue_volume", v / 100.0))
        self.lbl_cue_mix = QLabel("En auriculares: preescucha / mezcla:")
        self.sld_cue_mix = QSlider(Qt.Orientation.Horizontal)
        self.sld_cue_mix.setRange(0, 100)
        self.sld_cue_mix.setValue(int(engine.cue_mix * 100))
        self.sld_cue_mix.valueChanged.connect(lambda v: setattr(engine, "cue_mix", v / 100.0))
        grid.addWidget(self.lbl_cue_vol, r, 0)
        grid.addWidget(self.sld_cue_vol, r, 1, 1, 2)
        r += 1
        grid.addWidget(self.lbl_cue_mix, r, 0)
        grid.addWidget(self.sld_cue_mix, r, 1, 1, 2)
        r += 1

        grid.addWidget(QLabel("Retardo del sonido:"), r, 0)
        self.cmb_buf = QComboBox()
        for n, label in self.BUFFERS:
            self.cmb_buf.addItem(label, n)
        self.cmb_buf.setCurrentIndex(max(0, self.cmb_buf.findData(engine.block_frames)))
        grid.addWidget(self.cmb_buf, r, 1, 1, 2)
        r += 1
        hint = QLabel("Si oyes cortes, sube un escalon.")
        hint.setStyleSheet("color: #9AA3B8;")
        grid.addWidget(hint, r, 1, 1, 2)
        lay.addLayout(grid)

        # ---- opciones avanzadas (plegadas) ----
        self.btn_adv = QPushButton("Opciones avanzadas ▸")
        self.btn_adv.setCheckable(True)
        self.btn_adv.setFlat(True)
        self.btn_adv.toggled.connect(self._show_advanced)
        lay.addWidget(self.btn_adv, 0, Qt.AlignmentFlag.AlignLeft)
        self.adv = QWidget()
        ag = QGridLayout(self.adv)
        ag.setContentsMargins(0, 0, 0, 0)
        ag.setColumnStretch(1, 1)
        self.chk_allapis = QCheckBox("Ver cada tarjeta en todas sus vias de Windows (MME, DirectSound, WASAPI...)")
        self.chk_allapis.toggled.connect(lambda _: self._fill_devices())
        ag.addWidget(self.chk_allapis, 0, 0, 1, 2)
        self.chk_excl = QCheckBox("WASAPI exclusivo (minimo retardo; la tarjeta queda solo para AITOMIX)")
        self.chk_excl.setChecked(engine.wasapi_exclusive)
        ag.addWidget(self.chk_excl, 1, 0, 1, 2)
        self.cmb_mic = QComboBox()
        self.cmb_mic.addItem("— por defecto —", None)
        try:
            for dev_idx, label in list_input_devices():
                self.cmb_mic.addItem(label, dev_idx)
        except Exception:
            pass
        if engine.mic_device is not None:
            j = self.cmb_mic.findData(engine.mic_device)
            if j >= 0:
                self.cmb_mic.setCurrentIndex(j)
        self.sld_mic = QSlider(Qt.Orientation.Horizontal)
        self.sld_mic.setRange(0, 200)
        self.sld_mic.setValue(int(engine.mic_gain * 100))
        ag.addWidget(QLabel("Microfono:"), 2, 0)
        ag.addWidget(self.cmb_mic, 2, 1)
        ag.addWidget(QLabel("Volumen microfono:"), 3, 0)
        ag.addWidget(self.sld_mic, 3, 1)
        lay.addWidget(self.adv)

        self.lbl_status = QLabel()
        self.lbl_status.setWordWrap(True)
        lay.addWidget(self.lbl_status)

        btns = QHBoxLayout()
        btns.addStretch()
        b_apply = QPushButton("Aplicar")
        b_ok = QPushButton(w("OK", "Aceptar"))
        b_cancel = QPushButton(w("Cancel", "Cancelar"))
        b_apply.clicked.connect(self._apply)
        b_ok.clicked.connect(lambda: self._apply() and self.accept())
        b_cancel.clicked.connect(self.reject)
        for b in (b_apply, b_ok, b_cancel):
            btns.addWidget(b)
        lay.addLayout(btns)

        current = f"{engine.card_mode}:{engine.out_mode}"
        advanced_now = any(k == current and adv for k, _, _, adv in self.MODES)
        self._fill_modes(advanced_now, current)
        self._fill_devices()
        self.cmb_mode.currentIndexChanged.connect(lambda _: self._sync())
        self.cmb_dev.currentIndexChanged.connect(lambda _: self._sync())
        self.cmb_dev2.currentIndexChanged.connect(lambda _: self._sync())
        self.btn_adv.setChecked(advanced_now)
        self.adv.setVisible(advanced_now)
        self._u0 = engine.underflows
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._update_status)
        self._timer.start(500)
        self._sync()
        self._update_status()

    # ---- rellenar desplegables ----
    def _fill_modes(self, advanced: bool, keep: str | None = None):
        keep = keep or self.cmb_mode.currentData()
        self.cmb_mode.blockSignals(True)
        self.cmb_mode.clear()
        for key, label, _desc, adv in self.MODES:
            if advanced or not adv or key == keep:
                self.cmb_mode.addItem(label, key)
        j = self.cmb_mode.findData(keep)
        self.cmb_mode.setCurrentIndex(max(0, j))
        self.cmb_mode.blockSignals(False)

    def _fill_devices(self):
        groups = group_output_devices(self._devs, self.chk_allapis.isChecked())
        for cmb, cur in ((self.cmb_dev, self.engine.output_device), (self.cmb_dev2, self.engine.cue_device)):
            prev = cmb.currentData()
            want = prev[0] if prev else cur
            cmb.blockSignals(True)
            cmb.clear()
            for idx, name, ch, members in groups:
                cmb.addItem(name, (idx, ch, members))
            self._select(cmb, want)
            cmb.blockSignals(False)
        self._sync()

    @staticmethod
    def _select(cmb: QComboBox, dev_idx):
        for i in range(cmb.count()):
            d = cmb.itemData(i)
            if d and (d[0] == dev_idx or dev_idx in d[2]):
                cmb.setCurrentIndex(i)
                return

    def _show_advanced(self, on: bool):
        self.adv.setVisible(on)
        self.btn_adv.setText("Opciones avanzadas ▾" if on else "Opciones avanzadas ▸")
        self._fill_modes(on)
        self._sync()
        self.adjustSize()

    def _choice(self) -> tuple[str, str]:
        card, out = (self.cmb_mode.currentData() or "1card:master").split(":")
        return card, out

    def _sync(self):
        if not hasattr(self, "lbl_status"):
            return
        card, out = self._choice()
        desc = next((d for k, _, d, _ in self.MODES if k == f"{card}:{out}"), "")
        self.lbl_desc.setText(desc)
        two = card == "2cards"
        mixer = out == "mixer"
        self.lbl_dev1.setText("Plato 1 en:" if mixer and two else ("Suena en:" if out == "master" else "Altavoces en:"
                                                                     if not mixer else "Tarjeta:"))
        self.lbl_dev2.setText("Plato 2 en:" if mixer else "Auriculares en:")
        for wdg in (self.lbl_dev2, self.cmb_dev2):
            wdg.setVisible(two)
        self.btn_test_b.setVisible(out != "master")
        self.btn_test_b.setText("Probar plato 2" if mixer and not two else
                                ("Probar auriculares" if not two else "Probar"))
        for wdg in (self.lbl_cue_vol, self.sld_cue_vol, self.lbl_cue_mix, self.sld_cue_mix):
            wdg.setVisible(out == "headphones")
        names = [self.cmb_dev.currentText()] + ([self.cmb_dev2.currentText()] if two else [])
        self.lbl_bt.setVisible(any(_BT_RE.search(n or "") for n in names))

    def _update_status(self):
        e = self.engine
        lat = e.output_latency_ms
        cuts = e.underflows - self._u0
        txt = (f"Cortes de audio desde que abriste esta ventana: {cuts}"
               + (f"   ·   Retardo real: {lat:.0f} ms" if lat else ""))
        if e.last_error:
            txt += f"\nUltimo error: {e.last_error}"
        self.lbl_status.setText(txt)
        self.lbl_status.setStyleSheet("color: #FF6070;" if cuts else "color: #7FD49A;")

    def _apply(self) -> bool:
        card, out = self._choice()
        if (card, out) not in self.engine.VALID_CONFIGS:
            QMessageBox.warning(self, "AITOMIX", "Esa combinacion no es valida.")
            return False
        dev, ch = (self.cmb_dev.currentData() or (None, 2, ()))[:2]
        dev2 = (self.cmb_dev2.currentData() or (None, 2, ()))[0] if card == "2cards" else None
        if card == "4ch" and ch < 4:
            QMessageBox.warning(self, "AITOMIX", "La tarjeta elegida no tiene 4 salidas.")
            return False
        if card == "2cards" and dev2 == dev:
            QMessageBox.warning(self, "AITOMIX", "Elige dos tarjetas de sonido distintas.")
            return False
        e = self.engine
        e.block_frames = self.cmb_buf.currentData()
        e.latency = max(0.01, 2.5 * e.block_frames / 44100.0)
        e.wasapi_exclusive = self.chk_excl.isChecked()
        try:
            e.start(dev, card_mode=card, out_mode=out, cue_device=dev2)
        except Exception as ex:
            QMessageBox.warning(self, "AITOMIX", f"No se pudo abrir la tarjeta:\n{ex}")
            return False
        e.set_mic(device=self.cmb_mic.currentData(), gain=self.sld_mic.value() / 100.0)
        if e.last_error:
            QMessageBox.warning(self, "AITOMIX", e.last_error)
        self._select(self.cmb_dev, e.output_device)
        self._u0 = e.underflows          # el contador empieza de nuevo con la configuracion aplicada
        self._update_status()
        return True

    def _test(self, route: str):
        self.engine.play_test_tone(route, 1.0)


class SkinConfigDialog(QDialog):
    def __init__(self, skins_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Seleccionar una skin")
        self.setFixedSize(320, 260)
        self.selected_xml = ""
        lay = QVBoxLayout(self)

        self.lst = QListWidget()
        for xml in sorted(glob.glob(os.path.join(skins_dir, "*.xml"))):
            it = QListWidgetItem(os.path.splitext(os.path.basename(xml))[0])
            it.setData(Qt.ItemDataRole.UserRole, xml)
            self.lst.addItem(it)
        self.lst.itemDoubleClicked.connect(lambda _: self._ok())
        lay.addWidget(self.lst)

        btns = QHBoxLayout()
        b_browse = QPushButton("Buscar .xml...")
        b_browse.clicked.connect(self._browse)
        b_ok = QPushButton("OK")
        b_ok.clicked.connect(self._ok)
        btns.addWidget(b_browse)
        btns.addStretch()
        btns.addWidget(b_ok)
        lay.addLayout(btns)

    def _browse(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Seleccionar una skin", "", "Atomix Skin (*.xml)")
        if fn:
            self.selected_xml = fn
            self.accept()

    def _ok(self):
        it = self.lst.currentItem()
        if it:
            self.selected_xml = it.data(Qt.ItemDataRole.UserRole)
        self.accept()


# Folders never worth scanning for music (lower-case names)
_SCAN_SKIP_DIRS = {"windows", "program files", "program files (x86)", "programdata", "appdata",
                   "system volume information", "recovery", "perflogs", "msocache", "node_modules",
                   "site-packages", "__pycache__", "windowsapps"}


class _ScanSignals(QObject):
    progress = Signal(str, int)        # folder being scanned, songs found so far
    finished = Signal(list, bool)      # songs found, cancelled


def scan_for_music(roots: list[str], exts: tuple, cancel: threading.Event, on_progress=None) -> list[str]:
    """Walks roots (skipping system/hidden folders) and returns the audio files with those extensions."""
    found: list[str] = []
    last = 0.0
    stack = list(reversed(roots))
    while stack and not cancel.is_set():
        folder = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            continue
        subdirs = []
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if not _is_hidden_entry(e) and e.name.lower() not in _SCAN_SKIP_DIRS:
                        subdirs.append(e.path)
                elif e.name.lower().endswith(exts):
                    found.append(e.path)
            except OSError:
                pass
        stack.extend(sorted(subdirs, key=str.lower, reverse=True))
        now = time.monotonic()
        if on_progress and now - last > 0.1:
            last = now
            on_progress(folder, len(found))
    return found


def _fmt_int(n: int) -> str:
    return f"{n:,}".replace(",", ".")  # Spanish thousands separator


def _fmt_gb(n: int) -> str:
    return _fmt_int(round(n / 1024 ** 3)) + " GB"


class ScanHDDialog(QDialog):
    """Scans the chosen drives/folders for songs in the background, with progress and cancel.

    Each finished scan is handed to on_found(list_of_paths); the dialog stays open so
    another drive can be scanned.
    """

    FILE_TYPES = [(".mp3", "MP3"), (".wav", "WAV"), (".wma", "WMA"), (".flac", "FLAC"), (".ogg", "OGG"), (".m4a", "M4A")]

    def __init__(self, on_found, lang=None, parent=None):
        super().__init__(parent)
        self.on_found = on_found
        w = (lambda k, d: lang.win("ScanHD", k, d)) if lang else (lambda k, d: d)
        self.setWindowTitle(lang.tooltip("SubButtons", "ScanHD", "Escanear Discos Duros") if lang else "Escanear Discos Duros")
        self.setMinimumSize(480, 400)
        self._cancel = threading.Event()
        self._thread = None
        self._sig = _ScanSignals(self)
        self._sig.progress.connect(self._on_progress)
        self._sig.finished.connect(self._on_finished)
        icons = QFileIconProvider()

        lay = QVBoxLayout(self)
        intro = QLabel("Elige dónde buscar canciones. Se saltan las carpetas del sistema "
                       "(Windows, Archivos de programa...) para ir más rápido.")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        box_where = QGroupBox("Dónde buscar")
        bw = QVBoxLayout(box_where)
        self.lst = QListWidget()
        for root, name, dtype in list_drives():
            if dtype == DRIVE_CDROM:
                continue
            label = name
            try:
                usage = shutil.disk_usage(root)
                label += f"  —  {_fmt_gb(usage.free)} libres de {_fmt_gb(usage.total)}"
            except OSError:
                pass
            self._add_place(label, root, icons.icon(QFileInfo(root)), dtype == DRIVE_FIXED)
        bw.addWidget(self.lst, 1)
        row = QHBoxLayout()
        self.b_add = QPushButton("Añadir carpeta...")
        self.b_add.clicked.connect(self._add_folder)
        row.addWidget(self.b_add)
        row.addStretch()
        bw.addLayout(row)
        lay.addWidget(box_where, 1)

        box_types = QGroupBox(w("Label1", "Búsqueda de:").rstrip(":").strip() or "Tipos de fichero")
        bt = QHBoxLayout(box_types)
        self.type_checks = []
        for ext, label in self.FILE_TYPES:
            c = QCheckBox(label)
            c.setChecked(True)
            c.setProperty("ext", ext)
            self.type_checks.append(c)
            bt.addWidget(c)
        bt.addStretch()
        lay.addWidget(box_types)

        self.lbl_status = QLabel("Listo para escanear.")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setMinimumHeight(34)
        lay.addWidget(self.lbl_status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)  # busy indicator
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        lay.addWidget(self.progress)

        btns = QHBoxLayout()
        btns.addStretch()
        self.b_scan = QPushButton("Escanear")
        self.b_scan.setDefault(True)
        self.b_scan.clicked.connect(self._start)
        self.b_close = QPushButton("Cerrar")
        self.b_close.clicked.connect(self._close_or_cancel)
        btns.addWidget(self.b_scan)
        btns.addWidget(self.b_close)
        lay.addLayout(btns)

    def _add_place(self, label: str, path: str, icon: QIcon, checked: bool):
        it = QListWidgetItem(icon, label)
        it.setData(Qt.ItemDataRole.UserRole, path)
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self.lst.addItem(it)

    def _add_folder(self):
        f = QFileDialog.getExistingDirectory(self, "Añadir carpeta a escanear")
        if f:
            f = os.path.normpath(f)
            self._add_place(f, f, QFileIconProvider().icon(QFileIconProvider.IconType.Folder), True)

    def selected_roots(self) -> list[str]:
        return [self.lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.lst.count())
                if self.lst.item(i).checkState() == Qt.CheckState.Checked]

    def selected_exts(self) -> tuple:
        return tuple(c.property("ext") for c in self.type_checks if c.isChecked())

    def _set_running(self, running: bool):
        self.b_scan.setEnabled(not running)
        self.b_add.setEnabled(not running)
        self.lst.setEnabled(not running)
        for c in self.type_checks:
            c.setEnabled(not running)
        self.progress.setVisible(running)
        self.b_close.setText("Cancelar" if running else "Cerrar")

    def _start(self):
        roots, exts = self.selected_roots(), self.selected_exts()
        if not roots:
            self.lbl_status.setText("Marca al menos un disco o una carpeta.")
            return
        if not exts:
            self.lbl_status.setText("Marca al menos un tipo de fichero.")
            return
        self._cancel.clear()
        self._set_running(True)
        self.lbl_status.setText("Buscando...")
        sig, cancel = self._sig, self._cancel

        def run():
            found = scan_for_music(roots, exts, cancel, lambda f, n: sig.progress.emit(f, n))
            sig.finished.emit(found, cancel.is_set())

        self._thread = threading.Thread(target=run, name="ScanHD", daemon=True)
        self._thread.start()

    def _on_progress(self, folder: str, count: int):
        fm = self.lbl_status.fontMetrics()
        shown = fm.elidedText(folder, Qt.TextElideMode.ElideMiddle, max(200, self.lbl_status.width() - 10))
        self.lbl_status.setText(f"{_fmt_int(count)} canciones encontradas\n{shown}")

    def _on_finished(self, found: list, cancelled: bool):
        self._thread = None
        self._set_running(False)
        new = self.on_found(found) if self.on_found else 0
        msg = "Escaneo cancelado" if cancelled else "Escaneo terminado"
        self.lbl_status.setText(f"{msg}: {_fmt_int(len(found))} canciones encontradas, "
                                f"{_fmt_int(new)} nuevas en la biblioteca.")

    def _close_or_cancel(self):
        if self._thread is not None:
            self._cancel.set()
        else:
            self.accept()

    def reject(self):  # Esc / window close: stop a running scan first
        self._cancel.set()
        if self._thread is not None:
            self._thread.join(2.0)
        super().reject()


# ---------- Smooth Animated Hover-Activated Side Drawers ----------

class SmoothHoverDrawer(QWidget):
    """
    Smooth sliding AtomixMP3 side drawer (220ms EaseOutCubic animation):
      - Collapsed: shows only the 11x58 vertical tab ('FOLDERS' on left, 'PLAYLIST' on right).
      - Hover over tab: smoothly animates open!
      - Mouse leaves drawer: smoothly animates closed unless locked with its padlock button.
    """

    MIN_W, MAX_W = 120, 560
    width_changed = Signal(int)

    def __init__(self, side: str, tab_pm: QPixmap, lock_btn: SpriteButton, content: QWidget, expanded_w: int = 275, parent=None):
        super().__init__(parent)
        self.side = side
        self.collapsed_w = 13
        self.expanded_w = expanded_w
        self.lock_btn = lock_btn
        self.content = content
        self._target_open = False
        self._drag_x = None

        # Grip on the inner edge: drag it to change the drawer's width (like the original)
        self.grip = QWidget()
        self.grip.setFixedWidth(5)
        self.grip.setCursor(Qt.CursorShape.SizeHorCursor)
        self.grip.setToolTip("Arrastra para cambiar el ancho")
        self.grip.setVisible(False)
        self.grip.mousePressEvent = self._grip_press
        self.grip.mouseMoveEvent = self._grip_move
        self.grip.mouseReleaseEvent = self._grip_release

        self.tab_btn = SpriteButton(tab_pm, tab_pm, tab_pm, tooltip="Pasar el ratón para abrir")
        self.tab_btn.hovered.connect(self.open_drawer)
        self.tab_btn.clicked.connect(self.toggle_drawer)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        tab_wrap = QVBoxLayout()
        tab_wrap.setContentsMargins(0, 0, 0, 0)
        tab_wrap.addStretch()
        tab_wrap.addWidget(self.tab_btn)
        tab_wrap.addStretch()

        if side == "left":
            lay.addWidget(self.content, 1)
            lay.addWidget(self.grip)
            lay.addLayout(tab_wrap)
        else:
            lay.addLayout(tab_wrap)
            lay.addWidget(self.grip)
            lay.addWidget(self.content, 1)

        self.content.setVisible(False)
        self.setFixedWidth(self.collapsed_w)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_val)
        self._anim.finished.connect(self._on_anim_done)

        self._close_timer = QTimer(self)
        self._close_timer.setSingleShot(True)
        self._close_timer.timeout.connect(self._check_close)

    def _on_anim_val(self, val):
        w = int(val)
        self.setFixedWidth(w)
        is_open = w > self.collapsed_w + 6
        self.content.setVisible(is_open)
        self.grip.setVisible(is_open)
        self.tab_btn.setVisible(not is_open)

    def _on_anim_done(self):
        if not self._target_open:
            self.content.setVisible(False)
            self.grip.setVisible(False)
            self.tab_btn.setVisible(True)
            self.setFixedWidth(self.collapsed_w)

    def set_expanded_width(self, w: int):
        self.expanded_w = max(self.MIN_W, min(self.MAX_W, int(w)))
        if self._target_open and self._anim.state() != QVariantAnimation.State.Running:
            self.setFixedWidth(self.expanded_w)

    def _grip_press(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag_x = e.globalPosition().x()
            self._drag_w = self.expanded_w

    def _grip_move(self, e):
        if self._drag_x is None:
            return
        dx = e.globalPosition().x() - self._drag_x
        if self.side != "left":
            dx = -dx
        self.set_expanded_width(self._drag_w + dx)

    def _grip_release(self, e):
        if self._drag_x is not None:
            self._drag_x = None
            self.width_changed.emit(self.expanded_w)

    def open_drawer(self):
        self._close_timer.stop()
        if self._target_open and self.width() >= self.expanded_w:
            return
        self._target_open = True
        self.content.setVisible(True)
        self._anim.stop()
        self._anim.setStartValue(self.width())
        self._anim.setEndValue(self.expanded_w)
        self._anim.start()

    def close_drawer(self):
        if self.lock_btn.checked:
            return
        if not self._target_open and self.width() <= self.collapsed_w:
            return
        self._target_open = False
        self._anim.stop()
        self._anim.setStartValue(self.width())
        self._anim.setEndValue(self.collapsed_w)
        self._anim.start()

    def toggle_drawer(self):
        if self._target_open:
            self.lock_btn.setChecked(False)
            self.close_drawer()
        else:
            self.open_drawer()

    def enterEvent(self, e):
        self._close_timer.stop()

    def leaveEvent(self, e):
        if not self.lock_btn.checked:
            self._close_timer.start(260)

    def _check_close(self):
        if self._drag_x is not None:
            return
        if not self.underMouse() and not self.lock_btn.checked:
            self.close_drawer()


_ACTION_BTN_CSS = (
    "QPushButton { border: 1px solid #535393; border-radius: 3px; padding: 0 8px; color: #B8B8E0;"
    " background: rgba(24, 24, 58, 195); }"
    "QPushButton:hover { color: #FFFFFF; background: rgba(60, 60, 120, 210); }"
    "QPushButton:pressed { background: #535393; }"
    "QPushButton:disabled { color: #6C6C8C; border-color: #3A3A66; }")


def _segment_css(first: bool, last: bool) -> str:
    """One button of a joined row (a segmented control): rounded only at the ends, shared borders."""
    r = ("border-top-left-radius: 3px; border-bottom-left-radius: 3px;" if first else "") + \
        ("border-top-right-radius: 3px; border-bottom-right-radius: 3px;" if last else "")
    return ("QPushButton { border: 1px solid #535393; border-radius: 0; padding: 0 9px; color: #B8B8E0;"
            " background: rgba(24, 24, 58, 195); " + r + ("" if first else " border-left: none;") + " }"
            "QPushButton:checked { background: #535393; color: #FFFFFF; }"
            "QPushButton:hover:!checked { color: #FFFFFF; background: rgba(60, 60, 120, 210); }")


class DraggableTrackTable(QTableWidget):
    """Transparent AtomixMP3 track list matching original framed header & CD icons."""

    load_requested = Signal(str, int)
    add_playlist_requested = Signal(str)
    bpm_edited = Signal(str, float)
    add_to_list_requested = Signal(str, str)     # path, list name ("" = new list)
    remove_from_list_requested = Signal(str)
    list_names = None                            # callable -> list of "Mis listas" names (set by the panel)
    current_list = ""                            # the list shown in this table, if any

    def __init__(self, cd_icon: QIcon, parent=None):
        super().__init__(parent)
        self.cd_icon = cd_icon
        self.lang = None  # set by AtomixBrowserPanels.retranslate
        self.setDragEnabled(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setMinimumSectionSize(LIST_ROW_H)
        self.verticalHeader().setDefaultSectionSize(LIST_ROW_H)
        self.setIconSize(QSize(12, 12))
        self.setWordWrap(False)
        self.setShowGrid(False)
        self.setFrameShape(QTableWidget.Shape.NoFrame)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu)
        self.cellDoubleClicked.connect(self._on_double_click)

    def _selected_path(self) -> str:
        row = self.currentRow()
        if row < 0:
            return ""
        it = self.item(row, 0)
        return it.data(Qt.ItemDataRole.UserRole) if it else ""

    def startDrag(self, supportedActions):
        path = self._selected_path()
        if not path:
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(path)])
        mime.setText(path)
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.CopyAction)

    def _on_double_click(self, row, col):
        path = self._selected_path()
        if path:
            self.load_requested.emit(path, 0)

    def _on_context_menu(self, pos):
        row = self.currentRow()
        path = self._selected_path()
        if not path or row < 0:
            return
        menu = QMenu(self)
        cm = (lambda k, d: self.lang.data.get("ContextMenu", {}).get(k, d)) if self.lang else (lambda k, d: d)
        a1 = menu.addAction(extra_string(self.lang, "LoadDeck1"))
        a2 = menu.addAction(extra_string(self.lang, "LoadDeck2"))
        ap = menu.addAction(extra_string(self.lang, "AddPlaylist"))
        list_acts = {}
        a_rm = None
        if self.list_names is not None:
            sub = menu.addMenu(extra_string(self.lang, "AddToList"))
            for name in self.list_names():
                list_acts[sub.addAction(name)] = name
            sub.addSeparator()
            list_acts[sub.addAction(extra_string(self.lang, "NewList"))] = ""
            if self.current_list:
                a_rm = menu.addAction(extra_string(self.lang, "RemoveFromList") % self.current_list)
        menu.addSeparator()
        a_bpm = menu.addAction(cm("EditBpm", "Editar Bpm"))
        a_com = menu.addAction(cm("EditComment", "Editar Comentario"))
        a_ren = menu.addAction(cm("Rename", "Renombrar"))
        a_cpy = menu.addAction(cm("CopyTo", "Copiar a") + "...")
        act = menu.exec(self.viewport().mapToGlobal(pos))
        if act in list_acts:
            self.add_to_list_requested.emit(path, list_acts[act])
        elif act is not None and act == a_rm:
            self.remove_from_list_requested.emit(path)
        elif act == a1:
            self.load_requested.emit(path, 1)
        elif act == a2:
            self.load_requested.emit(path, 2)
        elif act == ap:
            self.add_playlist_requested.emit(path)
        elif act == a_bpm and self.columnCount() > 2:
            cur = self.item(row, 2).text() if self.item(row, 2) else ""
            val, ok = QInputDialog.getText(self, "BPM", "BPM:", text=cur)
            if ok:
                try:
                    bpm = float(val.replace(",", "."))
                except ValueError:
                    bpm = 0.0
                if 40.0 <= bpm <= 250.0:
                    self.setItem(row, 2, QTableWidgetItem(f"{bpm:.1f}"))
                    self.bpm_edited.emit(path, bpm)
                else:
                    QMessageBox.warning(self, "BPM", "Introduzca un valor entre 40 y 250.")
        elif act == a_com and "comment" in getattr(self, "cols", []):
            cc = self.cols.index("comment")
            cur = self.item(row, cc).text() if self.item(row, cc) else ""
            val, ok = QInputDialog.getText(self, "Comentario", "Comentario:", text=cur)
            if ok:
                self.setItem(row, cc, QTableWidgetItem(val))
        elif act == a_ren:
            cur = os.path.basename(path)
            val, ok = QInputDialog.getText(self, "Nombre del fichero", "Nuevo nombre:", text=cur)
            if ok and val and val != cur:
                new_p = os.path.join(os.path.dirname(path), val)
                try:
                    os.rename(path, new_p)
                    self.item(row, 0).setText(os.path.splitext(val)[0])
                    self.item(row, 0).setData(Qt.ItemDataRole.UserRole, new_p)
                except OSError as e:
                    QMessageBox.warning(self, "Error", str(e))
        elif act == a_cpy:
            dst = QFileDialog.getExistingDirectory(self, "Seleccione donde quiere copiar esta canción")
            if dst:
                try:
                    shutil.copy2(path, os.path.join(dst, os.path.basename(path)))
                except OSError as e:
                    QMessageBox.warning(self, "Error", str(e))


# ---------- Exact Sample Strip (1 of 12 vertical columns) ----------

class SampleStripWidget(QWidget):
    """Matches Screenshot 3: 1 of 12 vertical sample strips (pad + num + eject + VU + TriSlider)."""

    def __init__(self, idx: int, path: str, sheet: UISpriteSheet, on_play, on_load, parent=None):
        super().__init__(parent)
        self.idx = idx
        self.path = path
        self.volume = 0.85
        self.on_play = on_play
        self.on_load = on_load

        self.setStyleSheet("QWidget#stripFrame { border: 1px solid #535393; background: transparent; }")
        self.setObjectName("stripFrame")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 3, 2, 3)
        lay.setSpacing(3)

        # Top clickable pad box
        self.empty_text = "(Vacío)"
        name = os.path.splitext(os.path.basename(path))[0] if path else self.empty_text
        self.pad = QLabel(name)
        self.pad.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pad.setWordWrap(True)
        self.pad.setFixedHeight(104)
        self.pad.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pad.setStyleSheet(
            "border: 1px solid #535393; background: rgba(35, 35, 78, 70); color: #F0F0FF; font-size: 11px;"
        )
        self.pad.mousePressEvent = lambda e: self.on_play(self.idx, self.volume)
        lay.addWidget(self.pad)

        # Middle row: number (1..12) + Eject/Load circle button (idx=14)
        mid = QHBoxLayout()
        mid.setContentsMargins(2, 0, 0, 0)
        mid.setSpacing(2)
        num = QLabel(str(idx + 1))
        num.setStyleSheet("border: none; color: #F0F0FF; font-weight: bold; font-size: 11px;")
        mid.addWidget(num)
        mid.addStretch()
        b_load = SpriteButton(
            sheet.circle_btn(14, 0), sheet.circle_btn(14, 1), sheet.circle_btn(14, 2),
            tooltip="Cargar un sample"
        )
        b_load.clicked.connect(lambda: self.on_load(self.idx))
        mid.addWidget(b_load)
        lay.addLayout(mid)

        # Bottom row: VU meter + TriSlider
        bot = QHBoxLayout()
        bot.setContentsMargins(2, 0, 2, 0)
        bot.setSpacing(4)
        self.vu = LiveVUMeter(sheet, always_visible_bg=True)
        self.slider = TriSlider(sheet, self.volume)
        self.slider.valueChanged.connect(lambda v: setattr(self, "volume", v))
        bot.addWidget(self.vu)
        bot.addWidget(self.slider)
        lay.addLayout(bot)

    def set_sample(self, path: str):
        self.path = path
        self.pad.setText(os.path.splitext(os.path.basename(path))[0] if path else self.empty_text)

    def set_empty_text(self, text: str):
        self.empty_text = text
        if not self.path:
            self.pad.setText(text)


class RequestsDialog(QDialog):
    """The song requests from phones, most requested first."""

    def __init__(self, panels, parent=None):
        super().__init__(parent)
        self.p = panels
        L = panels.lang
        self.setWindowTitle(extra_string(L, "ReqTitle"))
        self.resize(560, 380)
        lay = QVBoxLayout(self)
        url = QLabel(panels.requests.url)
        url.setStyleSheet("font-weight: bold;")
        lay.addWidget(url)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(extra_string(L, "ReqCols").split("|"))
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        for text, fn in ((extra_string(L, "LoadDeck1"), lambda: self._load(1)), (extra_string(L, "LoadDeck2"), lambda: self._load(2)),
                         (extra_string(L, "ReqToPl"), self._to_playlist), (extra_string(L, "ReqRemove"), self._remove)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        b = QPushButton(extra_string(L, "Close") if "Close" in _EXTRA_STRINGS else "OK")
        b.clicked.connect(self.accept)
        row.addWidget(b)
        lay.addLayout(row)
        self._fill()

    def _fill(self):
        req = self.p.requests.requests
        items = sorted(req.items(), key=lambda kv: (-kv[1]["count"], kv[1]["first"]))
        self.table.setRowCount(len(items))
        from requests_server import split_name
        for r, (path, info) in enumerate(items):
            title, author = split_name(path)
            it = QTableWidgetItem(title)
            it.setData(Qt.ItemDataRole.UserRole, path)
            self.table.setItem(r, 0, it)
            self.table.setItem(r, 1, QTableWidgetItem(author))
            self.table.setItem(r, 2, QTableWidgetItem(str(info["count"])))
            self.table.setItem(r, 3, QTableWidgetItem(", ".join(info["names"])))
        if items:
            self.table.selectRow(0)

    def _selected(self) -> str:
        r = self.table.currentRow()
        it = self.table.item(r, 0) if r >= 0 else None
        return it.data(Qt.ItemDataRole.UserRole) if it else ""

    def _load(self, chan):
        p = self._selected()
        if p:
            self.p.load_track.emit(p, chan)
            self.p.requests.remove(p)
            self._fill()

    def _to_playlist(self):
        p = self._selected()
        if p:
            self.p.add_to_playlist(p)
            self.p.requests.remove(p)
            self._fill()

    def _remove(self):
        p = self._selected()
        if p:
            self.p.requests.remove(p)
            self._fill()


class SuggestDialog(QDialog):
    """Library tracks that mix well with the deck on air (harmonic key + close BPM).
    Double-click or the buttons load one onto a deck."""

    def __init__(self, panels, tgt_key, tgt_bpm, rows, parent=None):
        super().__init__(parent)
        self.p = panels
        L = panels.lang
        self.setWindowTitle(extra_string(L, "SuggestTitle"))
        self.resize(600, 420)
        lay = QVBoxLayout(self)
        head = QLabel(extra_string(L, "SuggestFor") % (tgt_key or "?", tgt_bpm))
        head.setStyleSheet("font-weight: bold;")
        lay.addWidget(head)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(extra_string(L, "SuggestCols").split("|"))
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setColumnWidth(1, 150)
        self.table.setColumnWidth(2, 50)
        self.table.setColumnWidth(3, 46)
        self.table.setColumnWidth(4, 120)
        self.table.doubleClicked.connect(lambda: self._load(0))
        lay.addWidget(self.table, 1)
        from requests_server import split_name
        same, harm = extra_string(L, "SuggestSame"), extra_string(L, "SuggestHarm")
        self.table.setRowCount(len(rows))
        for r, (path, bpm, key, h, bdiff) in enumerate(rows):
            title, author = split_name(path)
            it = QTableWidgetItem(title)
            it.setData(Qt.ItemDataRole.UserRole, path)
            self.table.setItem(r, 0, it)
            self.table.setItem(r, 1, QTableWidgetItem(author))
            self.table.setItem(r, 2, QTableWidgetItem(f"{bpm:.0f}" if bpm else "—"))
            self.table.setItem(r, 3, QTableWidgetItem(key or "—"))
            tag = (f"★ {same}" if h == 2 else f"✓ {harm}" if h == 1 else "")
            if bdiff is not None and bdiff > 0.5:
                tag = (tag + f"  ±{bdiff:.0f}%").strip()
            elif bdiff is not None:
                tag = (tag + "  =BPM").strip()
            self.table.setItem(r, 4, QTableWidgetItem(tag))
        if rows:
            self.table.selectRow(0)
        row = QHBoxLayout()
        for text, fn in ((extra_string(L, "LoadDeck1"), lambda: self._load(1)),
                         (extra_string(L, "LoadDeck2"), lambda: self._load(2)),
                         (extra_string(L, "ReqToPl"), self._to_playlist)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        b = QPushButton("OK")
        b.clicked.connect(self.accept)
        row.addWidget(b)
        lay.addLayout(row)

    def _selected(self) -> str:
        r = self.table.currentRow()
        it = self.table.item(r, 0) if r >= 0 else None
        return it.data(Qt.ItemDataRole.UserRole) if it else ""

    def _free_deck(self) -> int:
        e = self.p.engine
        if e.decks[1].playing and not e.decks[2].playing:
            return 2
        if e.decks[2].playing and not e.decks[1].playing:
            return 1
        return 2 if e.crossfader < 0.5 else 1

    def _load(self, chan: int):
        p = self._selected()
        if p:
            self.p.load_track.emit(p, chan or self._free_deck())

    def _to_playlist(self):
        p = self._selected()
        if p:
            self.p.add_to_playlist(p)


class _YtBridge(QObject):
    result = Signal(int, object, str)     # query id, [YtResult], error kind


class YouTubeTable(DraggableTrackTable):
    """YouTube search results: Title / Author / Length. Double-click or drag onto a deck
    loads the song into memory; no playlist, BPM edit or file operations."""

    def __init__(self, cd_icon: QIcon, parent=None):
        super().__init__(cd_icon, parent)
        self.panels_ref = None
        self.setColumnCount(3)
        self.setHorizontalHeaderLabels(["Título", "Autor", "Duración"])
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.setColumnWidth(1, 220)
        self.setColumnWidth(2, 70)

    def set_results(self, results: list):
        P = getattr(self, "panels_ref", None)
        self.setRowCount(len(results))
        for r, res in enumerate(results):
            online = getattr(res, "online_path", res.path)
            file = getattr(res, "file", "")
            load_path = file or res.path
            title = res.title
            if file:
                title = "\u2713 " + title                       # downloaded
            elif P is not None and P.is_online_favorite(online):
                title = "\u2605 " + title                       # starred
            it0 = QTableWidgetItem(self.cd_icon, title)
            it0.setData(Qt.ItemDataRole.UserRole, load_path)
            it0.setData(Qt.ItemDataRole.UserRole + 1, getattr(res, "url", ""))
            it0.setData(Qt.ItemDataRole.UserRole + 2, online)
            it0.setData(Qt.ItemDataRole.UserRole + 3, (res.title, res.author, float(res.duration or 0.0)))
            if file:
                it0.setForeground(QColor("#38D39F"))     # downloaded: a real file on disk
            tip = f"{res.author} - {res.title}"
            if P is not None and P.is_online_favorite(online):
                tip += "\n" + extra_string(self.lang, "FavOnlineMark" if file else "FavOnline")
            it0.setToolTip(tip)
            self.setItem(r, 0, it0)
            self.setItem(r, 1, QTableWidgetItem(res.author))
            it2 = QTableWidgetItem(youtube.fmt_duration(res.duration))
            it2.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.setItem(r, 2, it2)

    def _drag_mime(self, path: str) -> QMimeData:
        mime = QMimeData()
        if youtube.source_of(path):
            mime.setText(path)                        # online "youtube:<id>": load from memory
        else:
            mime.setUrls([QUrl.fromLocalFile(path)])  # a downloaded favourite: a real file
            mime.setText(path)
        return mime

    def startDrag(self, supportedActions):
        path = self._selected_path()
        if not path:
            return
        drag = QDrag(self)
        drag.setMimeData(self._drag_mime(path))
        drag.exec(Qt.DropAction.CopyAction)

    def _on_context_menu(self, pos):
        it = self.item(self.currentRow(), 0)
        if it is None:
            return
        load_path = it.data(Qt.ItemDataRole.UserRole)
        if not load_path:
            return
        online = it.data(Qt.ItemDataRole.UserRole + 2) or load_path
        url = it.data(Qt.ItemDataRole.UserRole + 1) or ""
        title, author, duration = it.data(Qt.ItemDataRole.UserRole + 3) or ("", "", 0.0)
        P = getattr(self, "panels_ref", None)
        is_stream = bool(youtube.source_of(online))
        menu = QMenu(self)
        a1 = menu.addAction(extra_string(self.lang, "LoadDeck1"))
        a2 = menu.addAction(extra_string(self.lang, "LoadDeck2"))
        af = ar = ad = ao = None
        if P is not None and is_stream:
            menu.addSeparator()
            if P.is_online_favorite(online):
                ar = menu.addAction(extra_string(self.lang, "FavOnlineRemove"))
            else:
                af = menu.addAction(extra_string(self.lang, "FavOnlineAdd"))
            ent = P.online_fav_entry(online)
            downloaded = bool(ent and ent.get("file") and os.path.isfile(ent["file"]))
            if not downloaded:
                ad = menu.addAction(extra_string(self.lang, "FavOnlineDownload"))
        if is_stream:
            menu.addSeparator()
            sc = youtube.source_of(online) == youtube.SC_SCHEME
            ao = menu.addAction(extra_string(self.lang, "ScOpen" if sc else "YtOpen"))
            ao.setEnabled(bool(url) or not sc)
        act = menu.exec(self.viewport().mapToGlobal(pos))
        if act is None:
            return
        if act == a1:
            self.load_requested.emit(load_path, 1)
        elif act == a2:
            self.load_requested.emit(load_path, 2)
        elif act == af or act == ar:
            P.toggle_online_favorite(online, title, author, duration)
        elif act == ad:
            P.download_online(online, title, author, duration)
        elif act == ao:
            webbrowser.open(url or f"https://www.youtube.com/watch?v={youtube.video_id(online)}")


# ---------- Main 6-Panel Container ----------

class AtomixBrowserPanels(QStackedWidget):
    load_track = Signal(str, int)
    skin_changed = Signal(str)
    language_changed = Signal(str)
    options_changed = Signal()
    automix_toggled = Signal(bool)
    check_updates_requested = Signal()

    def __init__(self, engine, lang, assets_dir: str, browser_spec, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.lang = lang
        self.assets_dir = assets_dir
        self.ui_dir = os.path.join(assets_dir, "UI")
        self.spec = browser_spec
        self.sheet = UISpriteSheet(os.path.join(self.ui_dir, "bmp_198.png"))

        self.all_indexed_tracks: list[str] = []
        self.scanned_tracks: list[str] = []   # songs found by "Escanear Discos Duros" (library.json)
        self.favorites: list[str] = [os.path.join(assets_dir, "Sample Songs")]
        self.download_dir_user = ""              # Opciones: custom downloads folder ("" = default)
        self.online_favorites: list[dict] = []   # starred online songs: {path,title,author,duration,file}
        self._downloader = youtube.Downloader(self.downloads_dir, self)
        self._downloader.progress.connect(self._on_download_progress)
        self._downloader.done.connect(self._on_download_done)
        self._downloader.failed.connect(self._on_download_failed)
        self.playlist: list[str] = []
        self.history: list[str] = []
        self._amix_btns: list[SpriteButton] = []
        self._bpm_tables: list[DraggableTrackTable] = []

        self.bpm = BpmAnalyzer(os.path.join(user_data_dir(), "bpm_cache.json"))
        self.bpm.analyzed.connect(self._on_bpm_analyzed)

        # Option values are language-neutral <Options> keys (see _build_config_panel)
        self.opt_scratch = "Enabled"     # Enabled / Hold / Disabled
        self.opt_mix_start = "Cue"       # Cue / FirstBeat / Start
        self.opt_mix_end = "LastBeat"    # LastBeat / End / Cue1
        self.opt_security = "Ask"        # None / Ask / Always
        self.lang_path = ""
        self.shortcut_map = None  # set by the main window (shortcuts.ShortcutMap)
        self.opt_charts = True
        self.opt_waveform = "modern"     # modern (3-band lanes) / classic (AtomixMP3 curves)
        self.opt_ai_stems = "gpu"        # gpu (DirectML, CPU fallback) / cpu / off
        self.opt_youtube = False         # YouTube as a source in Buscar (off by default)
        self.opt_wave_size = "large"     # small / medium / large
        self.opt_eq_mode = "normal"      # normal (frequencies) / stems (knobs = song parts)
        self.opt_quantize = True         # hot cues / loops / cue on the beat grid
        self.opt_requests = False        # song requests from phones (local web page)
        self.opt_mic = "off"             # microphone: off / talk (talkover) / mix (no ducking)
        from requests_server import RequestServer
        self.requests = RequestServer(lambda: list(self.all_indexed_tracks))
        self.requests.requested.connect(self._on_song_requested)
        self.opt_wave_shape = "filled"   # filled / bars / outline / halves
        self.ai_device = lambda: ""      # set by the main window: GPU name / "CPU" used for AI stems
        self._search_source = "local"    # local / youtube (Buscar panel)
        self.opt_tooltips = True
        self.opt_multi_instance = False

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._apply_skin_style()

        self._build_files_panel()
        self._build_search_panel()
        self._build_samples_panel()
        self._build_effects_panel()
        self._build_record_panel()
        self._build_config_panel()

        self._ui_timer = QTimer(self)
        self._ui_timer.timeout.connect(self._on_tick)
        self._ui_timer.start(90)

        self._theme_children()
        self.apply_scratch_mode()
        self.retranslate()
        # Rellenar la lista inicial y la biblioteca cuesta ~1 s y no hace falta para que la
        # ventana aparezca: se hace justo despues de mostrarla (en las pruebas/selftest, al momento).
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            self._startup_fill()
        else:
            QTimer.singleShot(0, self._startup_fill)

    def _startup_fill(self):
        self._open_start_folder()
        self._load_library()

    def apply_skin(self, browser_spec):
        """Re-styles the browser panels with a new skin's <browser> colours/fonts."""
        self.spec = browser_spec
        self._apply_skin_style()
        self._theme_children()

    # Colours hard-coded in the child widgets' own stylesheets (original skin) -> BrowserSpec fields
    _THEMED_COLORS = {"rgba(24, 24, 58, 195)": "panel_color", "#535393": "border_color", "#B8B8E0": "header_color"}

    def _theme_children(self):
        """Applies the skin's panel colours and sprite tint to everything inside the browser."""
        s = self.spec
        for wdg in self.findChildren(QWidget):
            orig = wdg.property("aitomix_orig_ss")
            if orig is None:
                orig = wdg.styleSheet()
                if not orig:
                    continue
                wdg.setProperty("aitomix_orig_ss", orig)
            ss = orig
            for color, attr in self._THEMED_COLORS.items():
                ss = ss.replace(color, getattr(s, attr))
            if ss != wdg.styleSheet():
                wdg.setStyleSheet(ss)
        if getattr(self, "fx_theme", None) is not None:
            self.fx_theme.from_spec(s)
            for wdg in [*self.fx_racks, *self.fx_cols, *([self.siren_widget] if hasattr(self, "siren_widget") else [])]:
                wdg.update()
        rc = getattr(s, "recolor", None)
        if rc is not None or getattr(self, "_recolored", False):
            for wdg in self.findChildren(QWidget):
                if isinstance(wdg, (SpriteButton, TriSlider)):
                    wdg.apply_recolor(rc)
            self._recolored = rc is not None
            if getattr(self, "fav_root", None) is not None:
                self.fav_root.setIcon(0, self._favorite_icon())

    def _favorite_icon(self) -> QIcon:
        pm = self.sheet.circle_btn(1, 0).scaled(16, 16, Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation)
        return QIcon(recolor_pixmap(pm, getattr(self.spec, "recolor", None)))

    def _apply_skin_style(self):
        fg = self.spec.text_color
        sel = self.spec.selected_color
        ov = self.spec.over_color
        hdr = getattr(self.spec, "header_color", "#B8B8E0")
        brd = getattr(self.spec, "border_color", sel)
        self.setStyleSheet(
            f"""
            QWidget {{
                background: transparent;
                color: {fg};
                font-family: "{self.spec.font}";
                font-size: 12px;
            }}
            QTreeWidget, QTableWidget, QListWidget {{
                background: transparent;
                color: {fg};
                border: none;
                font-family: "{LIST_FONT}";
                font-size: 12px;
                selection-background-color: {sel};
                selection-color: #ffffff;
            }}
            QTableWidget::item {{
                padding: 0px 2px;
                border: none;
            }}
            QTreeWidget::item {{
                padding: 0px;
            }}
            QTreeWidget::item:hover, QTableWidget::item:hover, QListWidget::item:hover {{
                color: {ov};
            }}
            QHeaderView {{
                background: transparent;
            }}
            QHeaderView::section {{
                background: transparent;
                color: {hdr};
                border: 1px solid {brd};
                padding: 0px 4px;
                font-family: "{LIST_FONT}";
                font-size: 12px;
                font-weight: 600;
            }}
            QLineEdit {{
                background: transparent;
                color: {fg};
                border: 1px solid {brd};
                padding: 1px 4px;
            }}
            QScrollBar:vertical {{
                background: transparent;
                width: 11px;
            }}
            QScrollBar::handle:vertical {{
                background: {self.spec.widget_color};
                min-height: 18px;
                border: 1px solid {brd};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            """
        )

    def _make_playlist_drawer(self) -> SmoothHoverDrawer:
        """Builds the exact right-edge PLAYLIST drawer (Screenshot 1): vertical icon column + Título/Autor table."""
        pl_content = QWidget()
        pl_content.setStyleSheet("background: rgba(24, 24, 58, 195); border-left: 1px solid #535393;")
        outer = QHBoxLayout(pl_content)
        outer.setContentsMargins(2, 2, 2, 2)
        outer.setSpacing(3)

        # Vertical icon column on left edge of Playlist (matching Screenshot 1 exactly!)
        vbar = QVBoxLayout()
        vbar.setSpacing(4)
        b_star = SpriteButton(
            self.sheet.circle_btn(7, 0), self.sheet.circle_btn(7, 1), self.sheet.circle_btn(7, 2),
            pm_sel=self.sheet.circle_btn(11, 0), checkable=True, tooltip="Únicamente las canciones nuevas"
        )
        b_amix = SpriteButton(
            self.sheet.circle_btn(5, 0), self.sheet.circle_btn(5, 1), self.sheet.circle_btn(5, 2),
            pm_sel=self.sheet.circle_btn(13, 0), checkable=True, tooltip="Mix Automático"
        )
        b_amix.toggled.connect(self._on_amix_toggled)
        self._amix_btns.append(b_amix)
        b_shuf = SpriteButton(
            self.sheet.circle_btn(8, 0), self.sheet.circle_btn(8, 1), self.sheet.circle_btn(8, 2),
            tooltip="Orden Aleatorio"
        )
        b_shuf.clicked.connect(self._shuffle_playlist)
        b_load = SpriteButton(
            self.sheet.file_circle_btn(0), self.sheet.file_circle_btn(1), self.sheet.file_circle_btn(2),
            tooltip="Cargar Playlist (.m3u)"
        )
        b_load.clicked.connect(self._load_m3u)
        b_save = SpriteButton(
            self.sheet.circle_btn(6, 0), self.sheet.circle_btn(6, 1), self.sheet.circle_btn(6, 2),
            tooltip="Guardar Playlist (.m3u)"
        )
        b_save.clicked.connect(self._save_m3u)
        btn_lock = SpriteButton(
            self.sheet.circle_btn(0, 0), self.sheet.circle_btn(0, 1), self.sheet.circle_btn(0, 2),
            pm_sel=self.sheet.circle_btn(12, 0), checkable=True, tooltip="Bloquear el panel"
        )

        vbar.addWidget(b_star)
        vbar.addSpacing(14)
        vbar.addWidget(b_amix)
        vbar.addWidget(b_shuf)
        vbar.addWidget(b_load)
        vbar.addWidget(b_save)
        vbar.addStretch()
        vbar.addWidget(btn_lock)
        outer.addLayout(vbar)

        # Playlist Table (Título | Autor)
        pl_table = DraggableTrackTable(self.sheet.small_icon_cd())
        pl_table.setColumnCount(2)
        pl_table.setHorizontalHeaderLabels(["Título", "Autor"])
        pl_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        pl_table.setColumnWidth(1, 95)
        pl_table.load_requested.connect(self.load_track.emit)
        pl_table.bpm_edited.connect(lambda p, v: self.bpm.set(p, v, manual=True))
        outer.addWidget(pl_table, 1)

        drawer = SmoothHoverDrawer("right", self.sheet.tab_playlist(), btn_lock, pl_content, 275)
        drawer._pl_table = pl_table  # type: ignore
        return drawer

    # ---------- 0: FILES (Screenshot 1) ----------
    def _build_files_panel(self):
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(2)

        # Left Folders drawer: Tree + right vertical bar (Favorite top, Lock bottom)
        fld_content = QWidget()
        fld_content.setStyleSheet("background: rgba(24, 24, 58, 195); border-right: 1px solid #535393;")
        fl = QHBoxLayout(fld_content)
        fl.setContentsMargins(2, 2, 2, 2)
        fl.setSpacing(2)

        self.folder_tree = QTreeWidget()
        self.folder_tree.setHeaderHidden(True)
        self.folder_tree.setFrameShape(QTreeWidget.Shape.NoFrame)
        self.folder_tree.setIndentation(14)
        self.folder_tree.setIconSize(QSize(16, 16))
        self.folder_tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.folder_tree.header().setStretchLastSection(False)
        self.folder_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.folder_tree.itemClicked.connect(self._on_folder_clicked)
        self.folder_tree.itemExpanded.connect(self._on_folder_expanded)
        self.folder_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.folder_tree.customContextMenuRequested.connect(self._on_folder_menu)
        self._populate_folders()
        fl.addWidget(self.folder_tree, 1)

        fbar = QVBoxLayout()
        fbar.setSpacing(4)
        self.btn_favorite = SpriteButton(
            self.sheet.circle_btn(1, 0), self.sheet.circle_btn(1, 1), self.sheet.circle_btn(1, 2),
            tooltip="Seleccionar como carpeta favorita"
        )
        self.btn_favorite.clicked.connect(self._toggle_favorite_selected)
        self.btn_lock_fld = SpriteButton(
            self.sheet.circle_btn(0, 0), self.sheet.circle_btn(0, 1), self.sheet.circle_btn(0, 2),
            pm_sel=self.sheet.circle_btn(12, 0), checkable=True, tooltip="Bloquear el panel"
        )
        fbar.addWidget(self.btn_favorite)
        fbar.addStretch()
        fbar.addWidget(self.btn_lock_fld)
        fl.addLayout(fbar)

        self.folders_drawer = SmoothHoverDrawer("left", self.sheet.tab_folders(), self.btn_lock_fld, fld_content, 230)
        lay.addWidget(self.folders_drawer)

        # Center Track Table
        self.files_table = DraggableTrackTable(self.sheet.small_icon_cd())
        self.files_table.cols = ["title", "author", "bpm", "key", "comment"]
        self.files_table.setColumnCount(5)
        self.files_table.setHorizontalHeaderLabels([
            self.lang.get("Columns", "Title", "Título"),
            self.lang.get("Columns", "Author", "Autor"),
            self.lang.get("Columns", "Bpm", "Bpm"),
            extra_string(self.lang, "ColKey"),
            self.lang.get("Columns", "Comment", "Comentario"),
        ])
        self.files_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.files_table.setColumnWidth(1, 95)
        self.files_table.setColumnWidth(2, 42)
        self.files_table.setColumnWidth(3, 38)
        self.files_table.setColumnWidth(4, 68)
        self.files_table.setSortingEnabled(True)
        self.files_table.load_requested.connect(self.load_track.emit)
        self.files_table.add_playlist_requested.connect(self.add_to_playlist)
        self.files_table.bpm_edited.connect(lambda p, v: self.bpm.set(p, v, manual=True))
        import crates as _crates
        for t in (self.files_table,):
            t.list_names = _crates.names
            t.add_to_list_requested.connect(self.add_to_list)
            t.remove_from_list_requested.connect(self._remove_from_current_list)
        self._bpm_tables.append(self.files_table)
        lay.addWidget(self.files_table, 1)

        # Right Playlist drawer
        self.playlist_drawer = self._make_playlist_drawer()
        lay.addWidget(self.playlist_drawer)

        self.addWidget(w)

    # ---------- Folder tree: Favoritos / Escritorio / Mi PC (lazy-loaded like Explorer) ----------
    _ROLE_PATH = Qt.ItemDataRole.UserRole
    _ROLE_LOADED = Qt.ItemDataRole.UserRole + 1
    _ROLE_ROOT = Qt.ItemDataRole.UserRole + 2   # "Favorites" / "Desktop" / "MyPC" on the root nodes
    _ROLE_LIST = Qt.ItemDataRole.UserRole + 3   # name of a "Mis listas" list

    def _add_folder_node(self, parent, label: str, path: str, icon: QIcon | None = None) -> QTreeWidgetItem:
        it = QTreeWidgetItem([label])
        it.setIcon(0, icon if icon is not None else self.sheet.small_icon_folder())
        it.setData(0, self._ROLE_PATH, path)
        it.setData(0, self._ROLE_LOADED, False)
        it.setToolTip(0, path)
        if has_subfolders(path):
            it.addChild(QTreeWidgetItem(["..."]))  # placeholder so the expand arrow shows
        if isinstance(parent, QTreeWidget):
            parent.addTopLevelItem(it)
        else:
            parent.addChild(it)
        return it

    def _root_node(self, key: str, icon: QIcon, path: str = "") -> QTreeWidgetItem:
        it = QTreeWidgetItem([extra_string(self.lang, key)])
        it.setIcon(0, icon)
        it.setData(0, self._ROLE_PATH, path)
        it.setData(0, self._ROLE_LOADED, not path)  # Desktop is lazy-loaded; the others are filled here
        it.setData(0, self._ROLE_ROOT, key)
        if path and has_subfolders(path):
            it.addChild(QTreeWidgetItem(["..."]))
        self.folder_tree.addTopLevelItem(it)
        return it

    def _populate_folders(self):
        t = self.folder_tree
        t.clear()
        icons = QFileIconProvider()
        SL = QStandardPaths.StandardLocation

        self.fav_root = self._root_node("Favorites", self._favorite_icon())
        self._fill_favorites()
        self.lists_root = self._root_node("MyLists", self._favorite_icon())
        self._fill_lists()

        desktop = QStandardPaths.writableLocation(SL.DesktopLocation)
        if desktop and os.path.isdir(desktop):
            self._root_node("Desktop", icons.icon(QFileIconProvider.IconType.Desktop), os.path.normpath(desktop))

        pc = self._root_node("MyPC", icons.icon(QFileIconProvider.IconType.Computer))
        for loc in (SL.DocumentsLocation, SL.MusicLocation, SL.MoviesLocation, SL.PicturesLocation,
                    SL.DownloadLocation):
            p = QStandardPaths.writableLocation(loc)
            if p and os.path.isdir(p):
                p = os.path.normpath(p)
                self._add_folder_node(pc, shell_display_name(p), p, icons.icon(QFileInfo(p)))
        for root, name, _dtype in list_drives():
            self._add_folder_node(pc, name, root, icons.icon(QFileInfo(root)))

        self.fav_root.setExpanded(True)
        pc.setExpanded(True)

    def _fill_favorites(self):
        root = self.fav_root
        root.takeChildren()
        icons = QFileIconProvider()
        for p in self.favorites:
            if os.path.isdir(p):
                self._add_folder_node(root, shell_display_name(p), p, icons.icon(QFileIconProvider.IconType.Folder))
        root.setHidden(root.childCount() == 0)
        root.setExpanded(True)

    def _fill_lists(self):
        import crates
        root = self.lists_root
        root.takeChildren()
        for name in crates.names():
            it = QTreeWidgetItem([name])
            it.setIcon(0, self.sheet.small_icon_cd())
            it.setData(0, self._ROLE_LIST, name)
            it.setToolTip(0, name)
            root.addChild(it)
        root.setExpanded(True)

    def show_list(self, name: str):
        import crates
        paths = [p for p in crates.load(name) if os.path.isfile(p)]
        self.files_table.current_list = name
        self._fill_table_with_paths(self.files_table, paths)

    def add_to_list(self, path: str, name: str = "") -> str:
        """Adds a song to a list ('' = asks for a new list's name); returns the list name."""
        import crates
        if not name:
            name, ok = QInputDialog.getText(self.window(), extra_string(self.lang, "NewList"),
                                            extra_string(self.lang, "ListName"))
            if not ok or not name.strip():
                return ""
            name = crates.create(name)
        crates.add(name, path)
        self._fill_lists()
        if self.files_table.current_list == name:
            self.show_list(name)
        return name

    def _remove_from_current_list(self, path: str):
        import crates
        name = self.files_table.current_list
        if name:
            crates.remove(name, path)
            self.show_list(name)

    def _on_folder_expanded(self, item: QTreeWidgetItem):
        if item.data(0, self._ROLE_LOADED):
            return
        path = item.data(0, self._ROLE_PATH)
        item.setData(0, self._ROLE_LOADED, True)
        item.takeChildren()
        if not path:
            return
        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            for name, sub_path in list_subfolders(path):
                self._add_folder_node(item, name, sub_path)
        finally:
            self.unsetCursor()

    def _on_folder_clicked(self, item: QTreeWidgetItem, col: int):
        name = item.data(0, self._ROLE_LIST)
        if name:
            self.show_list(name)
            return
        path = item.data(0, self._ROLE_PATH)
        if path and os.path.isdir(path):
            self.files_table.current_list = ""
            self._populate_track_table(self.files_table, path)
            self._index_folder(path)

    def _selected_folder(self) -> str:
        it = self.folder_tree.currentItem()
        path = it.data(0, self._ROLE_PATH) if it is not None else ""
        return path if path and os.path.isdir(path) else ""

    def is_favorite(self, path: str) -> bool:
        key = os.path.normcase(os.path.normpath(path))
        return any(os.path.normcase(os.path.normpath(f)) == key for f in self.favorites)

    def toggle_favorite(self, path: str) -> bool:
        """Adds path to (or removes it from) the favourite folders; returns True if it is now a favourite."""
        key = os.path.normcase(os.path.normpath(path))
        if self.is_favorite(path):
            self.favorites = [f for f in self.favorites if os.path.normcase(os.path.normpath(f)) != key]
            now_fav = False
        else:
            self.favorites.append(os.path.normpath(path))
            now_fav = True
        self._fill_favorites()
        self.options_changed.emit()
        return now_fav

    def _toggle_favorite_selected(self):
        path = self._selected_folder()
        pos = self.btn_favorite.mapToGlobal(self.btn_favorite.rect().bottomRight())
        if not path:
            QToolTip.showText(pos, extra_string(self.lang, "FavPickFolder"), self.btn_favorite)
            return
        now_fav = self.toggle_favorite(path)
        msg = extra_string(self.lang, "FavAdded" if now_fav else "FavRemoved")
        QToolTip.showText(pos, f"{msg}: {shell_display_name(path)}", self.btn_favorite)

    def _on_folder_menu(self, pos):
        it = self.folder_tree.itemAt(pos)
        if it is not None and (it.data(0, self._ROLE_LIST) or it is getattr(self, "lists_root", None)):
            import crates
            menu = QMenu(self)
            a_new = menu.addAction(extra_string(self.lang, "NewList"))
            a_del = menu.addAction(extra_string(self.lang, "DeleteList")) if it.data(0, self._ROLE_LIST) else None
            act = menu.exec(self.folder_tree.viewport().mapToGlobal(pos))
            if act == a_new:
                name, ok = QInputDialog.getText(self.window(), extra_string(self.lang, "NewList"),
                                                extra_string(self.lang, "ListName"))
                if ok and name.strip():
                    crates.create(name)
                    self._fill_lists()
            elif act is not None and act == a_del:
                name = it.data(0, self._ROLE_LIST)
                if QMessageBox.question(self.window(), extra_string(self.lang, "DeleteList"),
                                        extra_string(self.lang, "DeleteListAsk") % name) == QMessageBox.StandardButton.Yes:
                    crates.delete(name)
                    if self.files_table.current_list == name:
                        self.files_table.current_list = ""
                    self._fill_lists()
            return
        path = it.data(0, self._ROLE_PATH) if it is not None else ""
        if not path or not os.path.isdir(path):
            return
        self.folder_tree.setCurrentItem(it)
        menu = QMenu(self)
        a_fav = menu.addAction(extra_string(self.lang, "FavMenuRemove" if self.is_favorite(path) else "FavMenuAdd"))
        a_exp = menu.addAction(extra_string(self.lang, "OpenExplorer"))
        act = menu.exec(self.folder_tree.viewport().mapToGlobal(pos))
        if act == a_fav:
            self.toggle_favorite(path)
        elif act == a_exp:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _open_start_folder(self):
        """Shows the first favourite folder's songs at start-up (the original opened its favourite folder)."""
        for p in self.favorites:
            if os.path.isdir(p):
                self._populate_track_table(self.files_table, p)
                self._index_folder(p)
                return

    def _index_folder(self, folder: str):
        existing = set(self.all_indexed_tracks)
        try:
            for fn in os.listdir(folder):
                if fn.lower().endswith(AUDIO_EXTS):
                    full = os.path.join(folder, fn)
                    if full not in existing:
                        self.all_indexed_tracks.append(full)
                        existing.add(full)
        except OSError:
            pass

    def _populate_track_table(self, table: DraggableTrackTable, folder: str):
        files = []
        try:
            for fn in sorted(os.listdir(folder)):
                if fn.lower().endswith(AUDIO_EXTS):
                    files.append(os.path.join(folder, fn))
        except OSError:
            pass
        self._fill_table_with_paths(table, files)

    def _bpm_item(self, p: str) -> QTableWidgetItem:
        bpm = self.bpm.get(p)
        it = SortItem(f"{bpm:.1f}" if bpm else "")
        it.setData(SORT_ROLE, float(bpm) if bpm else 9999.0)
        return it

    def _key_item(self, p: str) -> QTableWidgetItem:
        code = self.bpm.get_key(p)
        it = SortItem(code)
        it.setData(SORT_ROLE, _key_sort_value(code))
        self._color_key_item(it, code)
        return it

    def _color_key_item(self, it: QTableWidgetItem, code: str):
        """Harmonic mixing: green = mixes well with the song on air, bold = same key."""
        from keydetect import compatible
        c = compatible(code, getattr(self, "ref_key", "")) if code else 0
        if c:
            it.setForeground(QColor("#38D39F"))
        else:
            it.setData(Qt.ItemDataRole.ForegroundRole, None)
        f = it.font()
        f.setBold(c == 2)
        it.setFont(f)

    def set_reference_key(self, code: str):
        """Key of the song on air: the Tono column turns green for the songs that match."""
        if code == getattr(self, "ref_key", ""):
            return
        self.ref_key = code
        for table in self._bpm_tables:
            kc = table.cols.index("key") if "key" in getattr(table, "cols", []) else -1
            if kc < 0:
                continue
            for r in range(table.rowCount()):
                it = table.item(r, kc)
                if it is not None:
                    self._color_key_item(it, it.text())

    def _fill_table_with_paths(self, table: DraggableTrackTable, paths: list[str], show_path: bool = False):
        cols = getattr(table, "cols", None) or (["title", "author", "bpm", "comment"][:table.columnCount()])
        sorting = table.isSortingEnabled()
        table.setSortingEnabled(False)            # filling a sorted table would shuffle the rows
        table.setRowCount(len(paths))
        cd_ico = self.sheet.small_icon_cd()
        for r, p in enumerate(paths):
            base = os.path.splitext(os.path.basename(p))[0]
            if " - " in base:
                author, title = base.split(" - ", 1)
            else:
                author, title = "", base
            for c, kind in enumerate(cols):
                if kind == "title":
                    it = QTableWidgetItem(cd_ico, title.strip())
                    it.setData(Qt.ItemDataRole.UserRole, p)
                elif kind == "author":
                    it = QTableWidgetItem(author.strip())
                elif kind == "bpm":
                    it = self._bpm_item(p)
                elif kind == "key":
                    it = self._key_item(p)
                elif kind == "path":
                    it = QTableWidgetItem(os.path.dirname(p))
                else:
                    it = QTableWidgetItem("")
                table.setItem(r, c, it)
        table.setSortingEnabled(sorting)
        # No automatic analysis of what a list shows: only the song you load, or "Analizar biblioteca".

    def _on_bpm_analyzed(self, path: str, bpm: float):
        for table in self._bpm_tables:
            cols = getattr(table, "cols", [])
            sorting = table.isSortingEnabled()
            table.setSortingEnabled(False)
            for r in range(table.rowCount()):
                it = table.item(r, 0)
                if it is not None and it.data(Qt.ItemDataRole.UserRole) == path:
                    if "bpm" in cols:
                        table.setItem(r, cols.index("bpm"), self._bpm_item(path))
                    if "key" in cols:
                        table.setItem(r, cols.index("key"), self._key_item(path))
            table.setSortingEnabled(sorting)

    # ---------- AutoMix playlist hooks (driven by the main window) ----------
    def _on_amix_toggled(self, on: bool):
        self.set_automix_checked(on)
        self.automix_toggled.emit(on)

    def set_automix_checked(self, on: bool):
        for b in self._amix_btns:
            if b.checked != on:
                b.setChecked(on)

    def pop_next_track(self) -> str | None:
        """Removes and returns the next playable playlist entry (queue order)."""
        while self.playlist:
            p = self.playlist.pop(0)
            if os.path.isfile(p):
                self._sync_playlist_tables()
                return p
        self._sync_playlist_tables()
        return None

    def note_played(self, path: str):
        self.history.append(path)

    def _sync_playlist_tables(self):
        for drawer in (self.playlist_drawer, self.search_playlist_drawer):
            self._fill_table_with_paths(drawer._pl_table, self.playlist)  # type: ignore

    def add_to_playlist(self, path: str):
        self.playlist.append(path)
        self._sync_playlist_tables()
        self.playlist_drawer.open_drawer()

    def _shuffle_playlist(self):
        if len(self.playlist) < 2:
            return
        random.shuffle(self.playlist)
        self._sync_playlist_tables()

    def _load_m3u(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Cargar una Playlist", "", "Playlist (*.m3u *.pls)")
        if not fn:
            return
        base_dir = os.path.dirname(fn)
        with open(fn, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                p = s if os.path.isabs(s) else os.path.join(base_dir, s)
                if os.path.isfile(p):
                    self.playlist.append(p)
        self._sync_playlist_tables()

    def _save_m3u(self):
        if not self.playlist:
            return
        fn, _ = QFileDialog.getSaveFileName(self, "Guardar una Playlist", "", "Playlist (*.m3u)")
        if fn:
            with open(fn, "w", encoding="utf-8") as f:
                f.write("#EXTM3U\n")
                for p in self.playlist:
                    f.write(p + "\n")

    # ---------- 1: SEARCH (Screenshot 2) ----------
    def _build_search_panel(self):
        w = QWidget()
        outer = QHBoxLayout(w)
        outer.setContentsMargins(4, 4, 0, 2)
        outer.setSpacing(2)

        main_col = QVBoxLayout()
        main_col.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(4)
        b_hd = SpriteButton(
            self.sheet.circle_btn(2, 0), self.sheet.circle_btn(2, 1), self.sheet.circle_btn(2, 2),
            tooltip="Escanear Discos Duros"
        )
        b_hd.clicked.connect(self._scan_hd_dialog)
        top.addWidget(b_hd)
        top.addSpacing(12)
        self.btn_analyze = QPushButton()
        self.btn_analyze.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_analyze.setFixedHeight(20)
        self.btn_analyze.setStyleSheet(_ACTION_BTN_CSS)
        self.btn_analyze.clicked.connect(self.analyze_library)

        self.lbl_search = QLabel(self.lang.get("Others", "Search", "Buscar: "))
        self.lbl_search.setStyleSheet("color: #B8B8E0;")
        top.addWidget(self.lbl_search)
        self.search_edit = QLineEdit()
        # flexible: takes the room left by the buttons (it used to be a fixed 300 px and pushed the
        # right-hand buttons out of the panel on narrow windows)
        self.search_edit.setMinimumWidth(90)
        self.search_edit.setClearButtonEnabled(True)         # the little x to wipe the query
        self.search_edit.setMaximumWidth(300)
        self.search_edit.textChanged.connect(self._on_search_text)
        self.search_edit.returnPressed.connect(self._on_search_enter)
        top.addWidget(self.search_edit, 3)
        top.addSpacing(6)
        # Source: my music / YouTube (only with Opciones -> YouTube: Activo)
        self.src_btns = {}
        seg = QHBoxLayout()                 # the four sources read as one joined switch
        seg.setSpacing(0)
        sources = ("local", "youtube", "soundcloud", "favonline")
        for i, key in enumerate(sources):
            b = QPushButton()
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(20)
            b.setStyleSheet(_segment_css(i == 0, i == len(sources) - 1))
            b.clicked.connect(lambda _c=False, k=key: self.set_search_source(k))
            self.src_btns[key] = b
            seg.addWidget(b)
        top.addLayout(seg)
        top.addSpacing(6)
        top.addWidget(self.btn_analyze)
        self.btn_requests = QPushButton()
        self.btn_requests.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_requests.setFixedHeight(20)
        self.btn_requests.clicked.connect(self._open_requests)
        self.btn_requests.setVisible(False)
        top.addSpacing(4)
        top.addWidget(self.btn_requests)
        self.btn_suggest = QPushButton(extra_string(self.lang, "SuggestBtn"))
        self.btn_suggest.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_suggest.setFixedHeight(20)
        self.btn_suggest.setStyleSheet(_ACTION_BTN_CSS)
        self.btn_suggest.clicked.connect(self._open_suggest)
        top.addSpacing(4)
        top.addWidget(self.btn_suggest)
        top.addSpacing(8)
        self.lbl_yt_status = QLabel("")
        self.lbl_yt_status.setStyleSheet("color: #B8B8E0;")
        self.lbl_yt_status.setMinimumWidth(10)
        # may shrink (the text is only a counter/status) instead of forcing the row wider than the panel
        self.lbl_yt_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.lbl_yt_status, 1)
        main_col.addLayout(top)

        self.search_table = DraggableTrackTable(self.sheet.small_icon_cd())
        self.search_table.cols = ["title", "author", "bpm", "key", "path"]
        self.search_table.setColumnCount(5)
        self.search_table.setHorizontalHeaderLabels(["Título", "Autor", "Bpm", "Tono", "Ruta de Acceso"])
        self.search_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.search_table.setColumnWidth(1, 170)
        self.search_table.setColumnWidth(2, 42)
        self.search_table.setColumnWidth(3, 38)
        self.search_table.setColumnWidth(4, 200)
        self.search_table.setSortingEnabled(True)
        self._bpm_tables.append(self.search_table)
        import crates as _crates
        self.search_table.list_names = _crates.names
        self.search_table.add_to_list_requested.connect(self.add_to_list)
        self.search_table.load_requested.connect(self.load_track.emit)
        self.search_table.add_playlist_requested.connect(self.add_to_playlist)
        self.yt_table = YouTubeTable(self.sheet.small_icon_cd())
        self.yt_table.panels_ref = self
        self.yt_table.load_requested.connect(self.load_track.emit)
        self.search_stack = QStackedWidget()
        self.search_stack.addWidget(self.search_table)
        self.search_stack.addWidget(self.yt_table)
        main_col.addWidget(self.search_stack, 1)
        self._yt_results = []
        self._yt_query_id = 0
        self._yt_bridge = _YtBridge(self)
        self._yt_bridge.result.connect(self._on_yt_results)
        self._apply_youtube_option()

        outer.addLayout(main_col, 1)
        self.search_playlist_drawer = self._make_playlist_drawer()
        outer.addWidget(self.search_playlist_drawer)
        # Both playlist drawers share one width; widths are saved with the options
        for a, b in ((self.playlist_drawer, self.search_playlist_drawer),
                     (self.search_playlist_drawer, self.playlist_drawer)):
            a.width_changed.connect(b.set_expanded_width)
            a.width_changed.connect(lambda _w: self.options_changed.emit())
        self.folders_drawer.width_changed.connect(lambda _w: self.options_changed.emit())
        self.addWidget(w)

    def _scan_hd_dialog(self):
        # Parented to the main window, not to this panel: the panel's skin stylesheet
        # (transparent backgrounds, light text) would make a normal dialog unreadable.
        ScanHDDialog(self._add_scanned_tracks, self.lang, self.window()).exec()

    def _add_scanned_tracks(self, paths: list[str]) -> int:
        """Adds scan results to the library (saved to disk); returns how many were new."""
        existing = {os.path.normcase(p) for p in self.all_indexed_tracks}
        new = 0
        for p in paths:
            key = os.path.normcase(p)
            if key not in existing:
                existing.add(key)
                self.all_indexed_tracks.append(p)
                self.scanned_tracks.append(p)
                new += 1
        if new:
            self._save_library()
        self._run_search(self.search_edit.text())
        return new

    def _library_file(self) -> str:
        return os.path.join(user_data_dir(), "library.json")

    def _load_library(self):
        try:
            with open(self._library_file(), "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        if isinstance(data, list):
            self.scanned_tracks = [p for p in data if isinstance(p, str)]
            known = {os.path.normcase(p) for p in self.all_indexed_tracks}
            for p in self.scanned_tracks:
                if os.path.normcase(p) not in known:
                    known.add(os.path.normcase(p))
                    self.all_indexed_tracks.append(p)

    def _save_library(self):
        try:
            tmp = self._library_file() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.scanned_tracks, f, ensure_ascii=False)
            os.replace(tmp, self._library_file())
        except OSError:
            pass

    # ---------- YouTube source ----------
    def _apply_youtube_option(self):
        on = bool(self.opt_youtube)
        for b in self.src_btns.values():
            b.setVisible(on)
        if not on:
            self.set_search_source("local")
        elif youtube.available():
            youtube.check_for_update_async()

    def set_search_source(self, key: str):
        if key in ("youtube", "soundcloud", "favonline") and not self.opt_youtube:
            key = "local"
        if key != self._search_source and key in ("youtube", "soundcloud"):
            self.yt_table.set_results([])           # results of the other source don't apply
            self._yt_query_id += 1
        self._search_source = key
        for k, b in self.src_btns.items():
            b.setChecked(k == key)
        yt = key in ("youtube", "soundcloud", "favonline")
        self.search_stack.setCurrentWidget(self.yt_table if yt else self.search_table)
        if key == "favonline":
            self.search_edit.setPlaceholderText("")
            self._show_online_favorites()
            return
        self.search_edit.setPlaceholderText(
            extra_string(self.lang, "ScHint" if key == "soundcloud" else "YtHint") if yt else "")
        self.lbl_yt_status.setText("" if not yt else (
            "" if youtube.available() else extra_string(self.lang, "YtMissing")))
        if not yt:
            self._run_search(self.search_edit.text())

    # ---------- online favourites (starred online songs, optionally downloaded) ----------
    def _default_downloads_dir(self) -> str:
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        return os.path.join(base or os.path.expanduser("~"), APP_NAME, "Descargas")

    def downloads_dir(self) -> str:
        d = self.download_dir_user or os.environ.get("AITOMIX_DOWNLOADS") or self._default_downloads_dir()
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            d = self._default_downloads_dir()
            os.makedirs(d, exist_ok=True)
        return d

    def _open_downloads_dialog(self):
        cur = self.downloads_dir()
        d = QFileDialog.getExistingDirectory(self.window(), extra_string(self.lang, "OptDownloads").rstrip("."), cur)
        if d:
            self.download_dir_user = d
            self.options_changed.emit()
            self.set_yt_status(extra_string(self.lang, "DownloadsSet") % d)

    def is_online_favorite(self, online: str) -> bool:
        return any(f.get("path") == online for f in self.online_favorites)

    def online_fav_entry(self, online: str):
        return next((f for f in self.online_favorites if f.get("path") == online), None)

    def toggle_online_favorite(self, online: str, title: str = "", author: str = "", duration: float = 0.0):
        if not youtube.source_of(online):
            return
        ent = self.online_fav_entry(online)
        if ent is not None:
            self.online_favorites.remove(ent)
        else:
            self.online_favorites.append({"path": online, "title": title, "author": author,
                                          "duration": float(duration or 0.0), "file": ""})
        self.options_changed.emit()
        if self._search_source == "favonline":
            self._show_online_favorites()
        elif self._search_source in ("youtube", "soundcloud"):
            self.yt_table.set_results(self._yt_results)

    def download_online(self, online: str, title: str = "", author: str = "", duration: float = 0.0):
        if not youtube.source_of(online):
            return
        if self.online_fav_entry(online) is None:        # downloading also stars it
            self.toggle_online_favorite(online, title, author, duration)
        self.set_yt_status(extra_string(self.lang, "FavOnlineDownloading") % (title or online))
        self._downloader.download(online)

    def _on_download_progress(self, online: str, frac: float):
        ent = self.online_fav_entry(online)
        t = (ent or {}).get("title") or online
        self.set_yt_status((extra_string(self.lang, "FavOnlineDownloading") % t) + f"  {int(frac * 100)}%")

    def _on_download_done(self, online: str, file: str):
        ent = self.online_fav_entry(online)
        if ent is not None:
            ent["file"] = file
        folder = os.path.dirname(file)
        if folder and folder not in self.favorites:
            self.favorites.append(folder)
            self._fill_favorites()
        self.options_changed.emit()
        if self._search_source == "favonline":
            self._show_online_favorites()
        self.set_yt_status(extra_string(self.lang, "FavOnlineSaved") % os.path.basename(file))

    def _on_download_failed(self, online: str, kind: str):
        self.set_yt_status(extra_string(self.lang, "FavOnlineErr"))

    def _show_online_favorites(self):
        class _Fav:
            __slots__ = ("title", "author", "duration", "path", "url", "online_path", "file")
        items = []
        for f in self.online_favorites:
            it = _Fav()
            it.online_path = f.get("path", "")
            it.title = f.get("title", "") or youtube.video_id(it.online_path)
            it.author = f.get("author", "")
            it.duration = float(f.get("duration", 0.0) or 0.0)
            it.url = ""
            fp = f.get("file", "")
            it.file = fp if fp and os.path.isfile(fp) else ""
            it.path = it.file or it.online_path
            items.append(it)
        self.yt_table.set_results(items)
        if items:
            self.set_yt_status(extra_string(self.lang, "FavOnlineHint") % len(items))
        else:
            self.set_yt_status(extra_string(self.lang, "FavOnlineEmpty"))

    def analyze_library(self):
        """BPM + key of every song in the library, in the background (lists fill in as it goes)."""
        paths = list(self.all_indexed_tracks)
        self.bpm.request(paths)                  # quick BPM + key first, so the lists fill in fast
        self.bpm.request_full(paths)             # then the full analysis into analysis.db
        self._analyzing = True

    def set_yt_status(self, text: str):
        self.lbl_yt_status.setText(text)

    def _on_search_text(self, text: str):
        if self._search_source == "local":
            self._run_search(text)

    def _on_search_enter(self):
        if self._search_source in ("youtube", "soundcloud"):
            self.search_youtube(self.search_edit.text(), self._search_source)

    def search_youtube(self, query: str, source: str = "youtube"):
        if not query.strip():
            return
        if not youtube.available():
            self.set_yt_status(extra_string(self.lang, "YtMissing"))
            return
        self._yt_query_id += 1
        qid = self._yt_query_id
        self.set_yt_status(extra_string(self.lang, "ScSearching" if source == "soundcloud" else "YtSearching"))

        def run():
            try:
                res, err = youtube.search(query, source=source), ""
            except youtube.YouTubeError as e:
                res, err = [], e.kind
            except Exception:
                res, err = [], "failed"
            self._yt_bridge.result.emit(qid, res, err)

        threading.Thread(target=run, daemon=True, name="yt-search").start()

    def _on_yt_results(self, qid: int, results: list, err: str):
        if qid != self._yt_query_id:
            return                        # an older search
        if err:
            self.set_yt_status(extra_string(self.lang, {"network": "YtErrNetwork", "updated": "YtErrUpdated"}.get(err, "YtErrFailed")))
            return
        self._yt_results = results
        self.yt_table.set_results(results)
        self.set_yt_status(extra_string(self.lang, "YtResults") % len(results) if results
                           else extra_string(self.lang, "YtNone"))

    def _run_search(self, query: str):
        words = query.strip().lower().split()
        hits = []
        for p in self.all_indexed_tracks:
            name = os.path.basename(p).lower()
            if all(w in name for w in words):
                hits.append(p)
                if len(hits) >= 500:
                    break
        self._fill_table_with_paths(self.search_table, hits, show_path=True)

    # ---------- 2: SAMPLES (Screenshot 3 — 12 vertical mixer strips!) ----------
    def _build_samples_panel(self):
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)

        samples_dir = os.path.join(self.assets_dir, "Samples")
        # Exact original order from Screenshot 3!
        orig_order = [
            "scream.wav", "whistle.wav", "horn.wav", "siren.wav",
            "alert.wav", "explode.wav", "bell.wav", "clap.wav",
            "laugh.wav", "giddy laugh.wav", "whistle wolf.wav", "toilet.wav",
        ]
        self.sample_strips: list[SampleStripWidget] = []
        for i, fname in enumerate(orig_order):
            p = os.path.join(samples_dir, fname)
            if not os.path.isfile(p):
                p = ""
            strip = SampleStripWidget(i, p, self.sheet, self._play_sample, self._load_custom_sample)
            strip.setMinimumWidth(40)
            self.sample_strips.append(strip)
            lay.addWidget(strip, 1)
        # dub siren, synthesised live (hold to play)
        from fxrack import SirenWidget
        if getattr(self, "fx_theme", None) is None:      # shared with the Effects panel (built next)
            self.fx_theme = FxTheme()
            self.fx_theme.from_spec(self.spec)
        self.siren_widget = SirenWidget(self.engine.siren, self.fx_theme, self.lang)
        self.siren_widget.changed.connect(self.options_changed.emit)
        lay.addSpacing(4)
        lay.addWidget(self.siren_widget)

        self.addWidget(w)

    def _play_sample(self, idx: int, volume: float):
        p = self.sample_strips[idx].path
        if p:
            self.engine.trigger_sample(p, volume=volume, pad_idx=idx)

    def _load_custom_sample(self, idx: int):
        fn, _ = QFileDialog.getOpenFileName(self, "Cargar Sample", "", "Audio (*.wav *.mp3)")
        if fn:
            self.sample_strips[idx].set_sample(fn)

    # ---------- 3: EFFECTS (rack A | stems | rack B) ----------
    def _build_effects_panel(self):
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(4, 3, 4, 4)
        lay.setSpacing(6)
        if getattr(self, "fx_theme", None) is None:
            self.fx_theme = FxTheme()
            self.fx_theme.from_spec(self.spec)
        self.fx_racks = [FxRack(self.engine, chan, DEFAULT_SLOTS, self.fx_theme, self.lang) for chan in (1, 2)]
        self.fx_cols = [u for r in self.fx_racks for u in r.units]   # 3 per deck (shortcuts effect1..3)
        lay.addWidget(self.fx_racks[0], 1)
        lay.addSpacing(8)
        lay.addWidget(self.fx_racks[1], 1)
        self.addWidget(w)

    # ---------- 4: RECORD (Screenshot 5 — centered options + centered START RECORDING pill) ----------
    def _build_record_panel(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)

        self.rec_path = os.path.join(os.path.expanduser("~/Desktop"), "atomix_mix.wav")
        self.engine.rec_autostart = False

        opts_wrap = QHBoxLayout()
        opts_wrap.addStretch()
        opts_col = QVBoxLayout()
        opts_col.setSpacing(4)

        self.row_rec_auto = ClickableOptionRow("Inicio Automático", ": Inactivo", 136)
        self.row_rec_auto.clicked.connect(self._toggle_rec_autostart)
        self.row_rec_cut = ClickableOptionRow("División Automática", ": Inactivo", 136)
        self.row_rec_cut.clicked.connect(self._toggle_rec_autocut)
        self.row_rec_file = ClickableOptionRow("Nombre del fichero", ": atomix_mix.wav", 136)
        self.row_rec_file.clicked.connect(self._pick_rec_file)
        self.row_rec_fmt = ClickableOptionRow("Formato", ": WAV", 136)
        self.row_rec_fmt.clicked.connect(self._toggle_rec_format)

        opts_col.addWidget(self.row_rec_auto)
        opts_col.addWidget(self.row_rec_cut)
        opts_col.addWidget(self.row_rec_file)
        opts_col.addWidget(self.row_rec_fmt)
        opts_wrap.addLayout(opts_col)
        opts_wrap.addStretch()
        lay.addLayout(opts_wrap)

        lay.addSpacing(18)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_start_rec = SpriteButton(
            self.sheet.start_rec(0), self.sheet.start_rec(1), self.sheet.start_rec(2),
            tooltip="Iniciar/Parar la grabación"
        )
        self.btn_start_rec.clicked.connect(self._start_rec)
        self.btn_stop_rec = SpriteButton(
            self.sheet.stop_rec(0), self.sheet.stop_rec(1), self.sheet.stop_rec(2),
            tooltip="Iniciar/Parar la grabación"
        )
        self.btn_stop_rec.clicked.connect(self._stop_rec)
        self.btn_stop_rec.setVisible(False)
        self.btn_cut_rec = SpriteButton(
            self.sheet.circle_btn(10, 0), self.sheet.circle_btn(10, 1), self.sheet.circle_btn(10, 2),
            tooltip="Partir a otra pista"
        )
        self.btn_cut_rec.clicked.connect(self.engine.split_recording)
        self.btn_cut_rec.setVisible(False)

        btn_row.addWidget(self.btn_start_rec)
        btn_row.addWidget(self.btn_stop_rec)
        btn_row.addWidget(self.btn_cut_rec)
        btn_row.addStretch()
        lay.addLayout(btn_row)

        self.lbl_rec_status = QLabel("")
        self.lbl_rec_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_rec_status.setStyleSheet("color: #F0F0FF; font-weight: bold;")
        lay.addWidget(self.lbl_rec_status)

        # Live broadcast (Icecast)
        from broadcast import Broadcaster
        self.broadcaster = Broadcaster(self.engine)
        bc_row = QHBoxLayout()
        bc_row.addStretch()
        self.row_bc_server = ClickableOptionRow("Emitir en directo", ": (sin configurar)", 136)
        self.row_bc_server.clicked.connect(self._broadcast_settings)
        bc_row.addWidget(self.row_bc_server)
        self.btn_bc = QPushButton()
        self.btn_bc.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bc.setFixedHeight(22)
        self.btn_bc.setStyleSheet(
            "QPushButton { border: 1px solid #535393; border-radius: 3px; padding: 0 12px; color: #F0F0FF;"
            " background: rgba(24, 24, 58, 195); font-weight: bold; } QPushButton:hover { color: #FFFF00; }")
        self.btn_bc.clicked.connect(self._toggle_broadcast)
        bc_row.addWidget(self.btn_bc)
        bc_row.addStretch()
        lay.addLayout(bc_row)
        self.lbl_bc_status = QLabel("")
        self.lbl_bc_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_bc_status.setStyleSheet("color: #B8B8E0;")
        lay.addWidget(self.lbl_bc_status)
        lay.addStretch()
        self.addWidget(w)

    def _refresh_record_rows(self):
        o = lambda k, d: self.lang.get("Options", k, d)
        on, off = o("Enabled", ": Activo"), o("Disabled", ": Inactivo")
        self.row_rec_auto.setName(o("AutoStart", "Inicio Automático").strip())
        self.row_rec_auto.setValue(on if self.engine.rec_autostart else off)
        self.row_rec_cut.setName(o("AutoCut", "División Automática").strip())
        self.row_rec_cut.setValue(on if self.engine.rec_autocut else off)
        self.row_rec_file.setName(o("RecordFile", "Nombre del fichero : ").strip().rstrip(":").strip())
        self._refresh_rec_rows()
        tt = lambda k: self.lang.tooltip("Options", k, "")
        self.row_rec_auto.setToolTip(tt("AutoStart"))
        self.row_rec_cut.setToolTip(tt("AutoCut"))
        self.row_rec_file.setToolTip(tt("RecordFile"))
        _fit_name_width([self.row_rec_auto, self.row_rec_cut, self.row_rec_file])

    def _pick_rec_file(self):
        title = self.lang.get("BrowserTitles", "SaveWav", "Guardar el mix")
        fn, _ = QFileDialog.getSaveFileName(self, title, os.path.join(os.path.dirname(self.rec_path), self._rec_display_name()),
                                            "Audio (*.mp3 *.wav)")
        if fn:
            self.rec_path = fn
            self._refresh_record_rows()

    def _toggle_rec_autostart(self):
        self.engine.rec_autostart = not self.engine.rec_autostart
        self._refresh_record_rows()

    def _toggle_rec_autocut(self):
        self.engine.rec_autocut = not self.engine.rec_autocut
        self._refresh_record_rows()

    def _broadcast_settings(self):
        """Server, mount point, user and password of the Icecast server (typed here, kept locally)."""
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLineEdit, QSpinBox, QComboBox
        b = self.broadcaster
        dlg = QDialog(self.window())
        dlg.setWindowTitle(extra_string(self.lang, "BcTitle"))
        form = QFormLayout(dlg)
        host, port, mount = QLineEdit(b.host), QSpinBox(), QLineEdit(b.mount)
        port.setRange(1, 65535); port.setValue(b.port)
        user, pw, name = QLineEdit(b.user), QLineEdit(b.password), QLineEdit(b.name)
        pw.setEchoMode(QLineEdit.EchoMode.Password)
        rate = QComboBox(); rate.addItems(["128", "192", "320"]); rate.setCurrentText(str(b.bitrate))
        host.setPlaceholderText("ejemplo.radio.net")
        for key, wdg in (("BcHost", host), ("BcPort", port), ("BcMount", mount), ("BcUser", user),
                         ("BcPassword", pw), ("BcName", name), ("BcBitrate", rate)):
            form.addRow(extra_string(self.lang, key), wdg)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(dlg.accept); box.rejected.connect(dlg.reject)
        form.addRow(box)
        if dlg.exec():
            b.from_dict({"host": host.text().strip(), "port": port.value(), "mount": mount.text().strip(),
                         "user": user.text().strip(), "password": pw.text(), "name": name.text().strip(),
                         "bitrate": int(rate.currentText())})
            self._refresh_bc_rows()
            self.options_changed.emit()

    def _refresh_bc_rows(self):
        b = self.broadcaster
        self.row_bc_server.setName(extra_string(self.lang, "BcLive"))
        self.row_bc_server.setValue(f": {b.host}:{b.port}{b.mount}" if b.host else ": " + extra_string(self.lang, "BcNotSet"))
        self.btn_bc.setText(extra_string(self.lang, "BcStop" if b.active else "BcStart"))

    def _toggle_broadcast(self):
        b = self.broadcaster
        if b.active:
            b.stop()
        elif not b.host:
            self._broadcast_settings()
            if b.host:
                b.start()
        else:
            b.start()
        self._refresh_bc_rows()

    def _bc_status_text(self) -> str:
        b = self.broadcaster
        if b.status == "live":
            m, s = divmod(int(time.time() - b.started_at), 60)
            return extra_string(self.lang, "BcOnAir") % (m // 60, m % 60, s, b.bytes_sent / 1048576)
        if b.status == "connecting":
            return extra_string(self.lang, "BcConnecting")
        if b.status == "error":
            return extra_string(self.lang, "BcErrAuth" if b.error == "auth" else "BcError") % b.error
        return ""

    def _toggle_rec_format(self):
        e = self.engine
        if e.recording or e.rec_waiting:
            return                                   # not in the middle of a recording
        e.rec_format = "mp3" if e.rec_format == "wav" else "wav"
        self._refresh_rec_rows()
        self.options_changed.emit()

    def _rec_display_name(self) -> str:
        base = os.path.splitext(os.path.basename(self.rec_path))[0]
        return base + (".mp3" if self.engine.rec_format == "mp3" else ".wav")

    def _refresh_rec_rows(self):
        self.row_rec_fmt.setName(extra_string(self.lang, "RecFormat"))
        self.row_rec_fmt.setValue(": " + ("MP3 320 kbps" if self.engine.rec_format == "mp3" else "WAV"))
        self.row_rec_file.setValue(f": {self._rec_display_name()}")

    def _start_rec(self):
        self.engine.start_recording(self.rec_path)
        self.btn_start_rec.setVisible(False)
        self.btn_stop_rec.setVisible(True)
        self.btn_cut_rec.setVisible(True)

    def _stop_rec(self):
        self.engine.stop_recording()
        self.btn_stop_rec.setVisible(False)
        self.btn_cut_rec.setVisible(False)
        self.btn_start_rec.setVisible(True)
        self.lbl_rec_status.setText("")

    # ---------- 5: CONFIG / OPTIONS (Screenshot 6 — exact 9 / 7 / 6 columns + v2.3) ----------
    # Option values are stored as language-neutral keys of the <Options> section
    # (e.g. "Ask", "FirstBeat") and displayed through the current language file.
    def _build_config_panel(self):
        w = QWidget()
        outer = QVBoxLayout(w)
        outer.setContentsMargins(68, 8, 16, 4)
        outer.setSpacing(0)

        cols = QHBoxLayout()
        cols.setSpacing(26)

        def onoff(flag_fn):
            return lambda: ("Enabled", ": Activo") if flag_fn() else ("Disabled", ": Inactivo")

        e = self.engine
        # (row key, <Options> name key, default name, value fn -> (key, default) | None, click handler, tooltip key)
        # A bare string in a column is a section header (an extra-string key).
        R = {
            "scratch": ("scratch", "Scratch", "Scratch ", lambda: (self.opt_scratch, ""), self._cyc_scratch, "Scratch"),
            "master_tempo": ("master_tempo", "MasterTempo", "Master Tempo ", onoff(lambda: e.master_tempo), self._cyc_mtempo, "MasterTempo"),
            "pitch_range": ("pitch_range", "PitchRange", "Rango del Pitch ",
                            lambda: ("_8to8", ": -08% a +08%") if e.pitch_range < 0.2 else ("_34to34", ": -34% a +34%"), self._cyc_pitch, "PitchRange"),
            "crossfader": ("crossfader", "Crossfader", "Crossfader ", lambda: (e.crossfader_mode, ""), self._cyc_xf, "Crossfader"),
            "quantize": ("quantize", None, "Quantize ", lambda: (None, ": " + extra_string(
                self.lang, "StemsGpu" if self.opt_quantize else "StemsOff")), self._cyc_quantize, None),
            "auto_bpm": ("auto_bpm", "AutoPitch", "Auto BPM ", onoff(lambda: e.auto_bpm), self._cyc_autobpm, "AutoPitch"),
            "auto_sync": ("auto_sync", "AutoSync", "Auto Sincronización ", onoff(lambda: e.auto_sync), self._cyc_autosync, "AutoBeat"),
            "auto_gain": ("auto_gain", "AutoLevel", "Auto Ganancia ", onoff(lambda: e.auto_gain), self._cyc_autogain, "AutoLevel"),
            "auto_reset": ("auto_reset", "AutoReset", "Auto Pitch-Reset ", onoff(lambda: e.auto_pitch_reset), self._cyc_autoreset, "AutoPitchReset"),
            "mix_start": ("mix_start", "MixStart", "Inicio del AutoMix ", lambda: (self.opt_mix_start, ""), self._cyc_mixstart, "MixStart"),
            "mix_end": ("mix_end", "MixEnd", "Fin del AutoMix ", lambda: (self.opt_mix_end, ""), self._cyc_mixend, "MixEnd"),
            "mix_len": ("mix_len", "MixLength", "Duración del Mix ", self._mixlen_key, self._cyc_mixlen, "MixLength"),
            "am_stems": ("am_stems", None, "AutoMix con stems ", lambda: (None, ": " + extra_string(
                self.lang, "StemsGpu" if e.automix_stems else "StemsOff")), self._cyc_am_stems, None),
            "eq": ("eq", "Equalizer", "Ecualizador ", onoff(lambda: e.eq_enabled), self._cyc_eq, "Equalizer"),
            "eq_mode": ("eq_mode", None, "Modo EQ ", lambda: (None, ": " + extra_string(
                self.lang, "EqModeStems" if self.opt_eq_mode == "stems" else "EqModeNormal")), self._cyc_eq_mode, None),
            "ai_stems": ("ai_stems", None, "Stems IA ", lambda: (None, ": " + extra_string(
                self.lang, {"gpu": "StemsGpu", "cpu": "StemsCpu"}.get(self.opt_ai_stems, "StemsOff"))
                + self._ai_device_suffix()), self._cyc_ai_stems, None),
            "mic": ("mic", None, "Micrófono ", lambda: (None, ": " + extra_string(
                self.lang, {"talk": "MicTalk", "mix": "MicMix"}.get(self.opt_mic, "StemsOff"))),
                self._cyc_mic, "MicTip"),
            "waveform": ("waveform", None, "Ondas ", lambda: (None, ": " + extra_string(
                self.lang, "WaveModern" if self.opt_waveform == "modern" else "WaveClassic")), self._cyc_waveform, None),
            "wave_size": ("wave_size", None, "Tamaño de la onda ", lambda: (None, ": " + extra_string(
                self.lang, {"small": "WaveSmall", "medium": "WaveMedium"}.get(self.opt_wave_size, "WaveLarge"))),
                self._cyc_wave_size, None),
            "wave_shape": ("wave_shape", None, "Forma de la onda ", lambda: (None, ": " + extra_string(
                self.lang, {"bars": "WaveBars", "outline": "WaveOutline", "halves": "WaveHalves"}.get(
                    self.opt_wave_shape, "WaveFilled"))), self._cyc_wave_shape, None),
            "charts": ("charts", "Charts", "Charts ", onoff(lambda: self.opt_charts), self._cyc_charts, "Charts"),
            "tooltips": ("tooltips", "ToolTip", "Info-Burbujas ", onoff(lambda: self.opt_tooltips), self._cyc_tooltips, "ToolTip"),
            "visuals": ("visuals", "Visuals", "Seleccionar Plugin Visual...", None, self._open_visuals_dialog, "Visuals"),
            "skin": ("skin", "Skins", "Cambiar Skin...", None, self._open_skin_dialog, "Skin"),
            "requests": ("requests", None, "Peticiones por móvil ", lambda: (None, ": " + extra_string(
                self.lang, "StemsGpu" if self.opt_requests else "StemsOff")), self._cyc_requests, None),
            "youtube": ("youtube", None, "YouTube ", lambda: (None, ": " + extra_string(
                self.lang, "StemsGpu" if self.opt_youtube else "StemsOff")), self._cyc_youtube, None),
            "sound": ("sound", "SoundConfig", "Configuración del Sonido...", None, self._open_sound_dialog, "SoundCard"),
            "shortcuts": ("shortcuts", "Shortcuts", "Atajos de Teclado...", None, self._open_shortcuts_dialog, "Shortcuts"),
            "midi": ("midi", None, "Controlador MIDI...", None, self._open_midi_dialog, None),
            "backup": ("backup", None, "Copia de seguridad...", None, self._open_backup_dialog, None),
            "downloads": ("downloads", None, "Carpeta de Descargas...", None, self._open_downloads_dialog, None),
            "history": ("history", "History", "Historial...", None, self._save_history_dialog, "History"),
            "manual": ("manual", None, "Manual...", None, self._open_manual, None),
            "security": ("security", "Security", "Seguridad ", lambda: (self.opt_security, ""), self._cyc_security, "Security"),
            "multi": ("multi", "MultiInstance", "Multi Instancia ", onoff(lambda: self.opt_multi_instance), self._cyc_multi, "MultiInstance"),
            "language": ("language", None, "Language", lambda: (None, f": {self.lang.lang_name}"), self._cyc_language, None),
        }
        if UPDATE_REPO:
            R["updates"] = ("updates", None, "Updates...", None, self.check_updates_requested.emit, None)

        col1 = ["OptHdrMix", R["scratch"], R["master_tempo"], R["pitch_range"], R["crossfader"],
                R["quantize"], R["auto_bpm"], R["auto_sync"], R["auto_gain"], R["auto_reset"],
                "OptHdrAutomix", R["mix_start"], R["mix_end"], R["mix_len"], R["am_stems"]]
        col2 = ["OptHdrAudio", R["eq"], R["eq_mode"], R["ai_stems"], R["mic"],
                "OptHdrVisual", R["waveform"], R["wave_size"], R["wave_shape"], R["charts"],
                R["tooltips"], R["visuals"], R["skin"]]
        col3 = ["OptHdrOnline", R["requests"], R["youtube"],
                "OptHdrSystem", R["sound"], R["shortcuts"], R["midi"], R["backup"], R["downloads"], R["history"],
                R["manual"], R["security"], R["multi"], R["language"]]
        if UPDATE_REPO:
            col3.append(R["updates"])

        self._opt_rows: dict[str, ClickableOptionRow] = {}
        self._opt_defs: dict[str, tuple] = {}
        self._opt_columns: list[list[str]] = []
        self._opt_headers: dict[str, QLabel] = {}
        for items in [col1, col2, col3]:
            v = QVBoxLayout()
            v.setSpacing(2)
            keys = []
            first_hdr = True
            for item in items:
                if isinstance(item, str):  # section header
                    if not first_hdr:
                        v.addSpacing(8)
                    first_hdr = False
                    hdr = QLabel(extra_string(self.lang, item))
                    hdr.setStyleSheet("background: transparent; color: #8A8AC8; font-family: Tahoma; "
                                      "font-size: 10px; font-weight: bold; letter-spacing: 1px;")
                    self._opt_headers[item] = hdr
                    v.addWidget(hdr)
                    v.addSpacing(1)
                    continue
                key, name_key, name_def, val_fn, cb, tt_key = item
                row = ClickableOptionRow(name_def.strip(), ": -" if val_fn else "", name_w=100)
                if val_fn:
                    row.clicked.connect(lambda c=cb, k=key: (c(), self._refresh_option_row(k)))
                else:
                    row.clicked.connect(cb)
                self._opt_rows[key] = row
                self._opt_defs[key] = (name_key, name_def, val_fn, tt_key)
                keys.append(key)
                v.addWidget(row)
            v.addStretch()
            cols.addLayout(v)
            self._opt_columns.append(keys)

        cols.addStretch()
        outer.addLayout(cols, 1)

        # Bottom-right version badge 'v2.3'
        ver_row = QHBoxLayout()
        ver_row.addStretch()
        v_lbl = QLabel(f"{APP_NAME} {__version__}  ·  AtomixMP3 v2.3")
        v_lbl.setStyleSheet("color: #B8B8E0; font-weight: bold; font-size: 11px;")
        ver_row.addWidget(v_lbl)
        outer.addLayout(ver_row)

        self.addWidget(w)

    def _mixlen_key(self):
        sec = int(self.engine.mix_length_sec)
        if sec <= 0:
            return ("NoMix", ": Sin Mix")
        return (f"_{sec}s", f": {sec:02d} segundos")

    def _refresh_option_row(self, key: str):
        name_key, name_def, val_fn, tt_key = self._opt_defs[key]
        row = self._opt_rows[key]
        extra_names = {"updates": "CheckUpdates", "waveform": "OptWaveform", "ai_stems": "OptAiStems",
                       "youtube": "OptYouTube", "midi": "OptMidi", "wave_size": "OptWaveSize",
                       "wave_shape": "OptWaveShape", "eq_mode": "OptEqMode", "am_stems": "OptAmStems",
                       "quantize": "OptQuantize", "requests": "OptRequests",
                       "backup": "OptBackup", "manual": "OptManual", "downloads": "OptDownloads"}
        name = self.lang.get("Options", name_key, name_def) if name_key else (
            extra_string(self.lang, extra_names[key]) if key in extra_names else name_def)
        row.setName(name.strip())
        if val_fn:
            vkey, vdef = val_fn()
            row.setValue(self.lang.get("Options", vkey, vdef or f": {vkey}") if vkey else vdef)
        row.setToolTip(self.lang.tooltip("Options", tt_key, "") if tt_key else "")
        if key == "eq_mode":
            row.setToolTip(extra_string(self.lang, "EqModeTip"))
        if key == "quantize":
            row.setToolTip(extra_string(self.lang, "QuantizeTip"))
        if key == "ai_stems" and self.opt_ai_stems != "off":
            dev = self.ai_device()
            row.setToolTip(extra_string(self.lang, "AiDeviceTip") % dev if dev
                           else extra_string(self.lang, "AiDeviceNone"))

    def _refresh_all_options(self):
        for key in self._opt_rows:
            self._refresh_option_row(key)
        for hkey, hdr in getattr(self, "_opt_headers", {}).items():
            hdr.setText(extra_string(self.lang, hkey))
        for keys in self._opt_columns:
            _fit_name_width([self._opt_rows[k] for k in keys if self._opt_defs[k][2] is not None])

    def _cycle(self, attr: str, order: list[str]):
        cur = getattr(self, attr)
        setattr(self, attr, order[(order.index(cur) + 1) % len(order)] if cur in order else order[0])

    def _cyc_autobpm(self): self.engine.auto_bpm = not self.engine.auto_bpm
    def _cyc_autoreset(self): self.engine.auto_pitch_reset = not self.engine.auto_pitch_reset
    def _cyc_autogain(self): self.engine.auto_gain = not self.engine.auto_gain
    def _cyc_autosync(self): self.engine.auto_sync = not self.engine.auto_sync
    def _cyc_mtempo(self): self.engine.master_tempo = not self.engine.master_tempo
    def _cyc_eq(self): self.engine.eq_enabled = not self.engine.eq_enabled
    def _cyc_charts(self): self.opt_charts = not self.opt_charts

    def _cyc_waveform(self):
        self.opt_waveform = "classic" if self.opt_waveform == "modern" else "modern"
        self.options_changed.emit()

    def _ai_device_suffix(self) -> str:
        """' · GPU' / ' · CPU' after 'Stems IA: Activo' once the AI has run."""
        dev = self.ai_device() if self.opt_ai_stems != "off" else ""
        return "" if not dev else (" · CPU" if dev == "CPU" else " · GPU")

    def set_stem_labels(self, labels: dict):
        self.fx_theme.stem_labels.update(labels)
        for u in self.fx_cols:
            u.update()

    def _cyc_am_stems(self):
        self.engine.automix_stems = not self.engine.automix_stems
        self.options_changed.emit()

    def _cyc_mic(self):
        self.opt_mic = {"off": "talk", "talk": "mix", "mix": "off"}[self.opt_mic]
        self._apply_mic_option()
        if self.opt_mic != "off" and not self.engine.mic_enabled:   # device busy / none: fall back to off
            self.opt_mic = "off"
            QMessageBox.warning(self.window(), extra_string(self.lang, "MicTitle"),
                                extra_string(self.lang, "MicFail") % (self.engine.last_error or "?"))
        if "mic" in getattr(self, "_opt_rows", {}):
            self._refresh_option_row("mic")
        self.options_changed.emit()

    def _apply_mic_option(self):
        self.engine.set_mic(enabled=(self.opt_mic != "off"), talkover=(self.opt_mic == "talk"))

    def toggle_mic(self):
        """Quick on/off from a shortcut: off <-> talkover (keeps 'mix' if it was set)."""
        self.opt_mic = "off" if self.opt_mic != "off" else "talk"
        self._apply_mic_option()
        if self.opt_mic != "off" and not self.engine.mic_enabled:
            self.opt_mic = "off"
        if "mic" in getattr(self, "_opt_rows", {}):
            self._refresh_option_row("mic")

    def _cyc_requests(self):
        if self.opt_requests:
            self.opt_requests = False
            self.requests.stop()
        else:
            self.opt_requests = self.requests.start()
            if self.opt_requests:
                self._show_requests_url()
            else:
                QMessageBox.warning(self.window(), extra_string(self.lang, "OptRequests"),
                                    extra_string(self.lang, "ReqPortBusy") % self.requests.error)
        self._apply_requests_option()
        self.options_changed.emit()

    def _apply_requests_option(self):
        if hasattr(self, "btn_requests"):
            self.btn_requests.setVisible(self.opt_requests)
            self._refresh_requests_button()

    def _show_requests_url(self):
        url = self.requests.url
        box = QMessageBox(self.window())
        box.setWindowTitle(extra_string(self.lang, "OptRequests"))
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(extra_string(self.lang, "ReqUrl") % (f"<span style='font-size:20px;font-weight:bold'>{url}</span>"))
        box.exec()

    def _on_song_requested(self, path: str):
        self._refresh_requests_button(flash=True)

    def _refresh_requests_button(self, flash: bool = False):
        if not hasattr(self, "btn_requests"):
            return
        n = sum(r["count"] for r in self.requests.requests.values())
        self.btn_requests.setText(extra_string(self.lang, "ReqButton") % n)
        self.btn_requests.setStyleSheet(
            "QPushButton { border: 1px solid %s; border-radius: 3px; padding: 0 8px; color: #FFFFFF;"
            " background: %s; font-weight: bold; }" % (("#FF3B30", "rgba(120, 20, 20, 220)") if n else
                                                      ("#535393", "rgba(24, 24, 58, 195)")))
        if flash:
            QToolTip.showText(self.btn_requests.mapToGlobal(self.btn_requests.rect().bottomLeft()),
                              extra_string(self.lang, "ReqNew"), self.btn_requests)

    def _open_requests(self):
        RequestsDialog(self, self.window()).exec()
        self._refresh_requests_button()

    def _suggest_target(self):
        """The deck a suggestion should mix with: the one on air (the louder, if both play),
        else any loaded deck."""
        e = self.engine
        loaded = [d for d in (e.decks[1], e.decks[2]) if d.samples is not None]
        playing = [d for d in loaded if d.playing]
        if len(playing) == 2:
            return e.decks[1] if e.crossfader < 0.5 else e.decks[2]
        if playing:
            return playing[0]
        return loaded[0] if loaded else None

    def suggest_tracks(self, limit: int = 40) -> list:
        """Library tracks that mix well with the deck on air: harmonically compatible key and a
        close BPM (half / double counted). Returns [(path, bpm, key, harm, bpm_diff_pct), ...]."""
        d = self._suggest_target()
        if d is None:
            return []
        from keydetect import compatible
        tgt_key, tgt_bpm = d.effective_key(), float(d.bpm or 0.0)
        loaded = {os.path.normcase(getattr(x, "path", "")) for x in self.engine.decks.values()}
        out = []
        for p in self.all_indexed_tracks:
            if os.path.normcase(p) in loaded:
                continue
            bpm, key = self.bpm.get(p), self.bpm.get_key(p)
            harm = compatible(key, tgt_key) if (key and tgt_key) else 0
            bdiff = None
            if bpm and tgt_bpm:
                bdiff = min(abs(c - tgt_bpm) / tgt_bpm * 100.0 for c in (bpm, bpm * 2, bpm / 2))
            if harm == 0 and (bdiff is None or bdiff > 6.0):
                continue
            score = harm * 1000.0 - (bdiff if bdiff is not None else 50.0)
            out.append((score, p, bpm or 0.0, key, harm, bdiff))
        out.sort(key=lambda t: -t[0])
        return [t[1:] for t in out[:limit]]

    def _open_suggest(self):
        d = self._suggest_target()
        rows = self.suggest_tracks()
        if d is None or not rows:
            QMessageBox.information(self.window(), extra_string(self.lang, "SuggestTitle"),
                                    extra_string(self.lang, "SuggestNone"))
            return
        SuggestDialog(self, d.effective_key(), float(d.bpm or 0.0), rows, self.window()).exec()

    def _cyc_quantize(self):
        self.opt_quantize = not self.opt_quantize
        self.options_changed.emit()
        if "quantize" in getattr(self, "_opt_rows", {}):
            self._refresh_option_row("quantize")

    def _cyc_eq_mode(self):
        self.opt_eq_mode = "normal" if self.opt_eq_mode == "stems" else "stems"
        self.options_changed.emit()

    def _cyc_wave_size(self):
        self._cycle("opt_wave_size", ["small", "medium", "large"])
        self.options_changed.emit()

    def _cyc_wave_shape(self):
        self._cycle("opt_wave_shape", ["filled", "bars", "outline", "halves"])
        self.options_changed.emit()

    def _cyc_youtube(self):
        self.opt_youtube = not self.opt_youtube
        self._apply_youtube_option()
        self.options_changed.emit()

    def _cyc_ai_stems(self):
        self._cycle("opt_ai_stems", ["gpu", "cpu", "off"])
        self.options_changed.emit()
    def _cyc_multi(self): self.opt_multi_instance = not self.opt_multi_instance
    def _cyc_pitch(self): self.engine.pitch_range = 0.34 if self.engine.pitch_range < 0.2 else 0.08

    def _cyc_tooltips(self):
        self.opt_tooltips = not self.opt_tooltips
        if not self.opt_tooltips:
            QToolTip.hideText()

    def _cyc_scratch(self):
        self._cycle("opt_scratch", ["Enabled", "Hold", "Disabled"])
        self.apply_scratch_mode()

    def apply_scratch_mode(self):
        # 'Activo' = vinyl scratch (platter follows the mouse); 'Sostener' = the track
        # keeps playing and the mouse pushes/pulls it
        for d in self.engine.decks.values():
            d.scratch_hold = self.opt_scratch != "Hold"

    def _cyc_xf(self):
        order = ["Smooth", "Full", "Cut"]
        self.engine.crossfader_mode = order[(order.index(self.engine.crossfader_mode) + 1) % len(order)]

    def _cyc_mixlen(self):
        order = [0.0, 5.0, 10.0, 15.0, 20.0, 30.0]
        cur = self.engine.mix_length_sec
        self.engine.mix_length_sec = order[(order.index(cur) + 1) % len(order)] if cur in order else 5.0

    def _cyc_mixstart(self): self._cycle("opt_mix_start", ["Cue", "FirstBeat", "Start"])
    def _cyc_mixend(self): self._cycle("opt_mix_end", ["LastBeat", "End", "Cue1"])
    def _cyc_security(self): self._cycle("opt_security", ["None", "Ask", "Always"])

    # ---------- Persistence (saved by the main window with QSettings) ----------
    def get_settings(self) -> dict:
        e = self.engine
        return {
            "opt_scratch": self.opt_scratch, "opt_mix_start": self.opt_mix_start,
            "opt_mix_end": self.opt_mix_end, "opt_security": self.opt_security,
            "opt_charts": self.opt_charts, "opt_tooltips": self.opt_tooltips,
            "opt_waveform": self.opt_waveform, "opt_ai_stems": self.opt_ai_stems, "opt_youtube": self.opt_youtube,
            "opt_wave_size": self.opt_wave_size, "opt_wave_shape": self.opt_wave_shape,
            "opt_eq_mode": self.opt_eq_mode, "automix_stems": e.automix_stems, "opt_quantize": self.opt_quantize, "opt_requests": self.opt_requests,
            "opt_mic": self.opt_mic, "mic_device": e.mic_device, "mic_gain": e.mic_gain,
            "opt_multi_instance": self.opt_multi_instance,
            "master_tempo": e.master_tempo, "pitch_range": e.pitch_range,
            "crossfader_mode": e.crossfader_mode, "eq_enabled": e.eq_enabled,
            "auto_bpm": e.auto_bpm, "auto_sync": e.auto_sync, "auto_gain": e.auto_gain,
            "auto_pitch_reset": e.auto_pitch_reset, "mix_length_sec": e.mix_length_sec,
            "rec_autostart": e.rec_autostart, "rec_autocut": e.rec_autocut, "rec_path": self.rec_path,
            "rec_format": e.rec_format, "broadcast": self.broadcaster.to_dict(), "siren": e.siren.to_dict(),
            "fx_slots": [c.effect for c in self.fx_cols],
            "playlist": list(self.playlist),
            "favorites": list(self.favorites),
            "online_favorites": [dict(f) for f in self.online_favorites],
            "download_dir": self.download_dir_user,
            "folders_width": self.folders_drawer.expanded_w,
            "playlist_width": self.playlist_drawer.expanded_w,
        }

    def apply_settings(self, s: dict):
        e = self.engine
        str_opts = {"opt_scratch": ["Enabled", "Hold", "Disabled"], "opt_mix_start": ["Cue", "FirstBeat", "Start"],
                    "opt_mix_end": ["LastBeat", "End", "Cue1"], "opt_security": ["None", "Ask", "Always"],
                    "opt_waveform": ["modern", "classic"], "opt_ai_stems": ["gpu", "cpu", "off"],
                    "opt_wave_size": ["small", "medium", "large"],
                    "opt_wave_shape": ["filled", "bars", "outline", "halves"],
                    "opt_eq_mode": ["normal", "stems"]}
        for k, allowed in str_opts.items():
            if s.get(k) in allowed:
                setattr(self, k, s[k])
        if isinstance(s.get("opt_youtube"), bool):
            self.opt_youtube = s["opt_youtube"]
            self._apply_youtube_option()
        if isinstance(s.get("opt_quantize"), bool):
            self.opt_quantize = s["opt_quantize"]
        if s.get("opt_requests") is True and not self.opt_requests:
            self.opt_requests = self.requests.start()
            self._apply_requests_option()
        if isinstance(s.get("mic_device"), int) or s.get("mic_device") is None:
            e.mic_device = s.get("mic_device")
        if isinstance(s.get("mic_gain"), (int, float)):
            e.mic_gain = float(s["mic_gain"])
        if s.get("opt_mic") in ("off", "talk", "mix"):
            self.opt_mic = s["opt_mic"]
            if self.opt_mic != "off":
                self._apply_mic_option()
                if not e.mic_enabled:            # device gone / busy at startup
                    self.opt_mic = "off"
        for k in ("opt_charts", "opt_tooltips", "opt_multi_instance"):
            if isinstance(s.get(k), bool):
                setattr(self, k, s[k])
        for k in ("master_tempo", "eq_enabled", "auto_bpm", "auto_sync", "auto_gain", "auto_pitch_reset",
                  "rec_autostart", "rec_autocut", "automix_stems"):
            if isinstance(s.get(k), bool):
                setattr(e, k, s[k])
        if s.get("pitch_range") in (0.08, 0.34):
            e.pitch_range = s["pitch_range"]
        if s.get("crossfader_mode") in ("Smooth", "Full", "Cut"):
            e.crossfader_mode = s["crossfader_mode"]
        if s.get("mix_length_sec") in (0.0, 5.0, 10.0, 15.0, 20.0, 30.0):
            e.mix_length_sec = s["mix_length_sec"]
        if isinstance(s.get("rec_path"), str) and s["rec_path"]:
            self.rec_path = s["rec_path"]
        if s.get("rec_format") in ("wav", "mp3"):
            e.rec_format = s["rec_format"]
        self.broadcaster.from_dict(s.get("broadcast") or {})
        e.siren.from_dict(s.get("siren") or {})
        self._refresh_bc_rows()
        self._refresh_rec_rows()
        slots = s.get("fx_slots")
        if isinstance(slots, list) and len(slots) == len(self.fx_cols) and all(x in EFFECTS for x in slots):
            per_deck = [slots[:3], slots[3:]]
            if all(len(set(d)) == len(d) for d in per_deck):  # no duplicate effect on one deck
                for col, eff in zip(self.fx_cols, slots):
                    if getattr(col.deck, f"fx_{col.effect}", False):
                        col.deck.set_effect(col.effect, False)
                    col.effect = eff
                    col._bind()
        if isinstance(s.get("playlist"), list):
            self.playlist[:] = [p for p in s["playlist"] if isinstance(p, str) and os.path.isfile(p)]
            self._sync_playlist_tables()
        if isinstance(s.get("folders_width"), int):
            self.folders_drawer.set_expanded_width(s["folders_width"])
        if isinstance(s.get("playlist_width"), int):
            for d in (self.playlist_drawer, self.search_playlist_drawer):
                d.set_expanded_width(s["playlist_width"])
        favs = s.get("favorites")
        if isinstance(favs, list):
            old_first = next((p for p in self.favorites if os.path.isdir(p)), None)
            self.favorites = [p for p in favs if isinstance(p, str) and p]
            self._fill_favorites()
            if next((p for p in self.favorites if os.path.isdir(p)), None) != old_first:
                self._open_start_folder()
        ofs = s.get("online_favorites")
        if isinstance(ofs, list):
            self.online_favorites = []
            for f in ofs:
                if isinstance(f, dict) and youtube.source_of(f.get("path", "")):
                    fp = f.get("file", "")
                    self.online_favorites.append({
                        "path": f["path"],
                        "title": str(f.get("title", "") or ""),
                        "author": str(f.get("author", "") or ""),
                        "duration": float(f.get("duration", 0.0) or 0.0),
                        "file": fp if isinstance(fp, str) and os.path.isfile(fp) else "",
                    })
        if isinstance(s.get("download_dir"), str):
            self.download_dir_user = s["download_dir"]
        self.apply_scratch_mode()
        self.retranslate()

    def language_files(self) -> list[str]:
        return sorted(glob.glob(os.path.join(self.assets_dir, "Languages", "*.xml")))

    def _cyc_language(self):
        files = self.language_files()
        if not files:
            return
        cur = os.path.normcase(os.path.abspath(self.lang_path)) if self.lang_path else ""
        norm = [os.path.normcase(os.path.abspath(f)) for f in files]
        nxt = files[(norm.index(cur) + 1) % len(files)] if cur in norm else files[0]
        self.set_language(nxt)

    def set_language(self, xml_path: str):
        try:
            self.lang.load(xml_path)
        except Exception:
            return
        self.lang_path = xml_path
        self.retranslate()
        self.language_changed.emit(xml_path)

    def retranslate(self):
        """Re-applies every user-visible string from the current language file."""
        L = self.lang
        col = lambda k, d: L.get("Columns", k, d)
        self.btn_analyze.setText(extra_string(L, "AnalyzeAll"))
        self._refresh_requests_button()
        if hasattr(self, "btn_suggest"):
            self.btn_suggest.setText(extra_string(L, "SuggestBtn"))
        self.btn_analyze.setToolTip(extra_string(L, "AnalyzeTip"))
        if getattr(self, "lists_root", None) is not None:
            self.lists_root.setText(0, extra_string(L, "MyLists"))
        for k, b in self.src_btns.items():
            b.setText(extra_string(L, {"local": "SrcLocal", "youtube": "SrcYouTube",
                                       "favonline": "FavOnline"}.get(k, "SrcSoundCloud")))
        self.yt_table.lang = L
        self.yt_table.setHorizontalHeaderLabels([col("Title", "Título"), col("Author", "Autor"),
                                                 extra_string(L, "ColDuration")])
        if self._search_source in ("youtube", "soundcloud"):
            self.search_edit.setPlaceholderText(extra_string(L, "ScHint" if self._search_source == "soundcloud" else "YtHint"))
        for u in self.fx_cols:
            u._bind()
        if hasattr(self, "siren_widget"):
            from fxrack import SIREN_TEXT, tr as _tr
            self.siren_widget.setToolTip(_tr(SIREN_TEXT["tip"], L.lang_name))
            self.siren_widget.update()
        for r in self.fx_racks:
            r.update()
        self.files_table.setHorizontalHeaderLabels(
            [col("Title", "Título"), col("Author", "Autor"), col("Bpm", "Bpm"), extra_string(L, "ColKey"),
             col("Comment", "Comentario")])
        self.search_table.setHorizontalHeaderLabels([col("Title", "Título"), col("Author", "Autor"), col("Bpm", "Bpm"),
                                                     extra_string(L, "ColKey"), col("Path", "Ruta de Acceso")])
        pl_tables = [d._pl_table for d in (self.playlist_drawer, self.search_playlist_drawer)]  # type: ignore
        for t in pl_tables:
            t.setHorizontalHeaderLabels([col("Title", "Título"), col("Author", "Autor")])
        self.lbl_search.setText(L.get("Others", "Search", "Buscar: "))
        for i in range(self.folder_tree.topLevelItemCount()):
            it = self.folder_tree.topLevelItem(i)
            key = it.data(0, self._ROLE_ROOT)
            if key:
                it.setText(0, extra_string(L, key))
        empty = L.get("Others", "Empty", "(Vacío)")
        for strip in self.sample_strips:
            strip.set_empty_text(empty)
        for b in self.findChildren(SpriteButton):
            if b.tt_key:
                b.setToolTip(L.tooltip(b.tt_key[0], b.tt_key[1], b.toolTip()))
        for t in [self.files_table, self.search_table] + pl_tables:
            t.lang = L
        self._refresh_all_options()
        self._refresh_record_rows()

    def _open_backup_dialog(self):
        """Export / import the user's data in one .zip (backup.py)."""
        L = self.lang
        box = QMessageBox(self.window())
        box.setWindowTitle(extra_string(L, "OptBackup").rstrip("."))
        box.setText(extra_string(L, "BackupInfo"))
        b_exp = box.addButton(extra_string(L, "BackupExport"), QMessageBox.ButtonRole.AcceptRole)
        b_imp = box.addButton(extra_string(L, "BackupImport"), QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        import backup
        org, app = self.settings_ids()
        if box.clickedButton() is b_exp:
            if self.before_backup:
                self.before_backup()             # current options and song memory first
            name = time.strftime("AITOMIX-copia-%Y-%m-%d.zip")
            fn, _ = QFileDialog.getSaveFileName(self.window(), extra_string(L, "BackupExport"),
                                                os.path.join(os.path.expanduser("~/Desktop"), name), "Zip (*.zip)")
            if fn:
                r = backup.export_backup(fn, org, app, __version__)
                QMessageBox.information(self.window(), "AITOMIX", extra_string(L, "BackupDone") % (fn, r["files"]))
        elif box.clickedButton() is b_imp:
            fn, _ = QFileDialog.getOpenFileName(self.window(), extra_string(L, "BackupImport"),
                                                os.path.expanduser("~/Desktop"), "Zip (*.zip)")
            if fn and QMessageBox.question(self.window(), "AITOMIX", extra_string(L, "BackupAsk")) == \
                    QMessageBox.StandardButton.Yes:
                try:
                    r = backup.import_backup(fn, org, app)
                except (ValueError, OSError, KeyError) as e:
                    QMessageBox.warning(self.window(), "AITOMIX", extra_string(L, "BackupBad") % e)
                    return
                self.skip_save_on_close = True   # keep what was imported, not the current options
                if self.after_import:
                    self.after_import()          # reload song memory, BPMs, lists, library from the files
                QMessageBox.information(self.window(), "AITOMIX", extra_string(L, "BackupRestored") % r["files"])

    before_backup = None                     # set by the main window: save settings + song memory
    after_import = None                      # set by the main window: reload what an import replaced
    skip_save_on_close = False
    settings_ids = staticmethod(lambda: ("AtomixMP3Replica", "AtomixMP3"))

    def _open_midi_dialog(self):
        ctrl = getattr(self, "midi_controller", None)
        if ctrl is not None:
            from midi import MidiDialog
            MidiDialog(ctrl, self.lang, self.window()).exec()

    def move_selection(self, delta: int):
        """Controller BROWSE knob: moves the selection in the list on screen."""
        table = self.search_stack.currentWidget() if self.currentIndex() == 1 else self.files_table
        n = table.rowCount()
        if n == 0:
            return
        cur = table.currentRow()
        row = min(n - 1, max(0, (cur if cur >= 0 else -1) + delta))
        table.setCurrentCell(row, 0)
        table.scrollToItem(table.item(row, 0))

    def _open_sound_dialog(self):
        SoundConfigDialog(self.engine, self.ui_dir, self.lang, self).exec()

    def _open_skin_dialog(self):
        dlg = SkinConfigDialog(os.path.join(self.assets_dir, "Skins"), self)
        dlg.setWindowTitle(self.lang.win("SkinConfig", "Title", dlg.windowTitle()))
        if dlg.exec() and dlg.selected_xml:
            self.skin_changed.emit(dlg.selected_xml)

    def _open_manual(self):
        """The user manual (docs/MANUAL.md) in a window with an index."""
        old = getattr(self, "manual_window", None)
        if old is not None and old.isVisible():
            old.raise_()
            old.activateWindow()
            return
        self.manual_window = ManualWindow(self.window())
        self.manual_window.show()

    def _open_visuals_dialog(self):
        """Full-screen visuals (second screen if there is one): see visuals.py."""
        from visuals import VisualsWindow
        old = getattr(self, "visuals_window", None)
        if old is not None and old.isVisible():
            old.raise_()
            return
        win = self.window()

        def title():
            e = self.engine
            d1, d2 = e.decks[1], e.decks[2]
            d = d1 if (d1.playing and (not d2.playing or e.crossfader < 0.5)) else (d2 if d2.playing else None)
            return f"{d.author} - {d.title}" if d is not None and d.title else ""
        self.visuals_window = VisualsWindow(self.engine, title)
        self.visuals_window.open_on_best_screen()
        from PySide6.QtWidgets import QApplication
        if len(QApplication.screens()) > 1:
            win.activateWindow()                 # projector on the 2nd screen: keep mixing on the 1st

    def _open_shortcuts_dialog(self):
        if self.shortcut_map is not None:
            ShortcutConfigDialog(self.shortcut_map, self.lang, self).exec()

    def selected_track(self) -> str:
        """Path of the song selected in the browser (focused list first)."""
        if self.currentIndex() == 1 and self.search_stack.currentWidget() is self.yt_table:
            # Online search: Enter / "load" shortcuts act on the online results only. They used to fall
            # through to a song selected in the local lists, which loaded it (and asked "a song is
            # playing, stop it?") when the user only wanted to search.
            return self.yt_table._selected_path()
        tables = [self.focusWidget()] if isinstance(self.focusWidget(), DraggableTrackTable) else []
        tables += [self.files_table, self.search_table] if self.currentIndex() != 1 else [self.search_table, self.files_table]
        tables += [d._pl_table for d in (self.playlist_drawer, self.search_playlist_drawer)]  # type: ignore
        for t in tables:
            p = t._selected_path()
            if p:
                return p
        return ""

    def _save_history_dialog(self):
        title = self.lang.get("BrowserTitles", "SaveHistory", "Guardar el historial")
        fn, _ = QFileDialog.getSaveFileName(self, title, "history.txt", "Texto (*.txt)")
        if fn:
            with open(fn, "w", encoding="utf-8") as f:
                f.write("AtomixMP3 History\n")
                for item in self.history:
                    f.write(item + "\n")

    def _on_tick(self):
        for col in self.fx_cols:
            col.tick()
        if hasattr(self, "siren_widget"):
            self.siren_widget.tick()
        if hasattr(self, "broadcaster"):
            txt = self._bc_status_text()
            if self.lbl_bc_status.text() != txt:
                self.lbl_bc_status.setText(txt)
                self._refresh_bc_rows()
        if getattr(self, "_analyzing", False):
            n = self.bpm.pending_count()
            self.btn_analyze.setText(extra_string(self.lang, "Analyzing") % n if n else extra_string(self.lang, "AnalyzeAll"))
            if not n:
                self._analyzing = False
        for i, strip in enumerate(self.sample_strips):
            strip.vu.setLevel(self.engine.sample_levels[i])
        e = self.engine
        try:
            if e.rec_waiting:
                fmt = self.lang.get("Others", "SaveMsgWait",
                                    "Guardando los Archivos WAV\nNombre del Archivo: %s\n\n** Auto Comienzo cuando se active Play **")
                self.lbl_rec_status.setText(fmt % os.path.basename(e.rec_path))
            elif e.recording:
                def hms(frames):
                    m, s = divmod(int(frames / 44100), 60)
                    h, m = divmod(m, 60)
                    return h, m, s
                fmt = self.lang.get(
                    "Others", "SaveMsg",
                    "Guardando Archivo WAV\nNombre del Archivo: %s\nTiempo Grabado: %i:%.2i:%.2i\nTamaño del Archivo: %.1f MB"
                    "\n\nTiempo Total Grabado: %i:%.2i:%.2i\nTamaño Total del Archivo: %.1f MB")
                mb = e.rec_frames * 4 / (1024 * 1024)
                tmb = e.rec_total_frames * 4 / (1024 * 1024)
                self.lbl_rec_status.setText(
                    fmt % (os.path.basename(e.rec_path), *hms(e.rec_frames), mb, *hms(e.rec_total_frames), tmb))
            elif e.rec_converting > 0:
                self.lbl_rec_status.setText(extra_string(self.lang, "RecConverting"))
            elif self.lbl_rec_status.text() == extra_string(self.lang, "RecConverting"):
                self.lbl_rec_status.setText("")
        except (TypeError, ValueError):
            pass


def manual_path() -> str:
    return os.path.join(resource_dir(), "docs", "MANUAL.md")


class ManualWindow(QDialog):
    """Shows docs/MANUAL.md: the index on the left jumps to each section; text search on top."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QTextBrowser, QListWidget, QSplitter
        self.setWindowTitle(f"{APP_NAME} {__version__} · Manual")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(980, 720)
        try:
            with open(manual_path(), encoding="utf-8") as f:
                text = f.read()
        except OSError:
            text = "# Manual\n\nNo se encuentra el archivo del manual."
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(True)
        self.browser.document().setDefaultStyleSheet(
            "h1{color:#ff5a36} h2{color:#ff5a36;margin-top:18px} h3{color:#d0d6e2}"
            "table{border-collapse:collapse} td,th{padding:4px 8px;border:1px solid #444}"
            "code{background:#222;color:#ffd27a}")
        self.browser.setStyleSheet("QTextBrowser{background:#15171c;color:#e6e9ef;font:11pt 'Segoe UI';"
                                   "border:0;padding:12px}")
        self.browser.setMarkdown(text)
        self.index = QListWidget()
        self.index.setStyleSheet("QListWidget{background:#0f1115;color:#cfd5e1;font:10pt 'Segoe UI';border:0}"
                                 "QListWidget::item{padding:5px 8px}"
                                 "QListWidget::item:selected{background:#ff5a36;color:#fff}")
        self.sections = [ln[3:].strip() for ln in text.splitlines() if ln.startswith("## ") and ln[3:].strip() != "Índice"]
        self.index.addItems(self.sections)
        self.index.setWordWrap(True)
        self.index.currentRowChanged.connect(self._goto)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar en el manual (Enter = siguiente)")
        self.search.returnPressed.connect(self._find)
        split = QSplitter()
        split.addWidget(self.index)
        split.addWidget(self.browser)
        split.setSizes([290, 690])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addWidget(self.search)
        lay.addWidget(split, 1)

    def _goto(self, row: int):
        if not 0 <= row < len(self.sections):
            return
        doc = self.browser.document()
        block = doc.begin()
        while block.isValid():
            if block.text().strip() == self.sections[row] and block.blockFormat().headingLevel() == 2:
                cur = self.browser.textCursor()
                cur.setPosition(block.position())
                self.browser.setTextCursor(cur)
                sb = self.browser.verticalScrollBar()
                sb.setValue(sb.maximum())                     # put the heading at the top
                self.browser.ensureCursorVisible()
                return
            block = block.next()

    def _find(self):
        t = self.search.text().strip()
        if t and not self.browser.find(t):
            cur = self.browser.textCursor()
            cur.setPosition(0)
            self.browser.setTextCursor(cur)                   # wrap around
            self.browser.find(t)
