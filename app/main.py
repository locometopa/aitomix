import importlib
import json
import math
import threading
import os
import re
import sys
import time

_T0 = time.perf_counter()
_POS_TOKEN = re.compile(r"^%(\d+),(\d+)$")
_PROFILE = bool(os.environ.get("AITOMIX_PROFILE"))       # AITOMIX_PROFILE=1 -> %TEMP%\aitomix_perf.txt


def _perf(msg: str):
    """Timing log for slowness hunting (only when AITOMIX_PROFILE is set)."""
    if _PROFILE:
        with open(os.path.join(os.environ.get("TEMP", "."), "aitomix_perf.txt"), "a", encoding="utf-8") as f:
            f.write(f"{time.perf_counter() - _T0:8.3f} s  {msg}\n")


import numpy as np
from PySide6.QtCore import Qt, QRect, QPoint, QTimer, QEvent, QSettings, QTranslator, QLibraryInfo, QObject, Signal
from PySide6.QtGui import (
    QPainter,
    QPixmap,
    QColor,
    QFont,
    QPainterPath,
    QPen,
    QMouseEvent,
    QKeyEvent,
    QDragEnterEvent,
    QDropEvent,
)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QWidget, QMessageBox, QLineEdit, QAbstractSpinBox, QToolTip,
                               QProgressDialog, QAbstractItemView)

from audio_engine import AudioEngine, SAMPLE_RATE, list_output_devices, is_stream_path, preload_scipy
import youtube
import deckload
from stems import StemManager
from waveview import WaveformView
from i18n_shortcuts import LanguagePack
from skin_parser import AtomixSkin, parse_atomix_skin, ButtonSpec, SliderSpec, TextZoneSpec
from panels import AtomixBrowserPanels, AUDIO_EXTS, extra_string
from shortcuts import ACTIONS, ShortcutMap, is_momentary
from paths import assets_dir
from version import APP_NAME, __version__
from updater import UpdateChecker, download_installer, launch_installer, updates_enabled


SETTINGS_ORG = "AtomixMP3Replica"
SETTINGS_APP = "AtomixMP3"
NUDGE_BEND = 0.02        # arrow keys while playing: +-2 % speed while held (fine beat matching)
NUDGE_STEP_SEC = 0.010   # arrow keys while paused: 10 ms per press / key repeat
JOG_REV_SEC = 1.8        # a skin jog wheel: one turn = 1.8 s of song (a 33 rpm record)
PAD_MODES = ("hotcue", "loop", "sample", "effect")
GRID_ACTIONS = ("grid_left", "grid_right", "bpm_up", "bpm_down", "bpm_double", "bpm_half", "grid_here", "grid_reset")
PAD_LOOP_BEATS = (1, 2, 4, 8)
INSTANCE_SERVER = f"AtomixMP3Replica-{os.environ.get('USERNAME', 'user')}"

# Skin actions -> <ToolTips> keys in the language files ('Info-Burbujas')
BUTTON_TOOLTIPS = {
    "close": "Close", "minimize": "Minimize", "maximize": "Maximize", "magic": "Magic",
    "play_pause": "PlayPause", "stop": "Stop", "cue": "Cue", "select": "Select",
    "pitch_reset": "PitchReset", "mix": "AutoMixNow", "loop1": "Loop1", "loop2": "Loop2",
    "loop4": "Loop4", "loop8": "Loop8", "menu_files": "BrowseDirectory", "menu_search": "BrowseSearch",
    "menu_samples": "Samples", "menu_effects": "Effects", "menu_record": "Record", "menu_config": "Options",
}
SLIDER_TOOLTIPS = {
    "crossfader": "Crossfader", "song_pos": "SongPos", "pitch": "Pitch", "level": "Level",
    "bass": "Bass", "medium": "Medium", "high": "High", "gain": "Gain", "filter": "Filter",
}


def _fmt_mmss(sec: float) -> str:
    sec = max(0.0, sec)
    m = int(sec // 60)
    s = int(sec % 60)
    return f"{m:02d}:{s:02d}"


class _LoadBridge(QObject):
    """Hands the loader's worker-thread messages over to the GUI thread (queued signal)."""
    got = Signal(str, int, int, object)


class AtomixMP3Window(QWidget):
    """Pixel-accurate AtomixMP3 v2.3 Replica Window."""

    def __init__(self, assets_dir: str, selftest: bool = False):
        super().__init__()
        self.assets_dir = assets_dir
        self.selftest = selftest  # --selftest: never touch the user's saved settings
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setWindowTitle(f"{APP_NAME} {__version__}")

        # Load Language & Shortcuts
        self.lang_path = os.path.join(assets_dir, "Languages", "Spanish.xml")
        self.lang = LanguagePack(self.lang_path)
        self.shortcuts = ShortcutMap()
        self._held: dict[int, object] = {}  # momentary shortcut keys currently held

        # Audio Engine
        self.engine = AudioEngine()
        self.engine.start()
        _perf("  engine started")
        self.stems = StemManager(self.engine, self)
        self.stems.allow_download = not selftest   # the build's self-test never downloads the model
        self.pad_mode = {1: "hotcue", 2: "hotcue"}   # pads: hotcue / loop / sample / effect (skin + controller)
        # per-song memory: hot cues, cue, last loop, beat grid, key (restored on load)
        from trackdb import TrackDB
        self.trackdb = TrackDB()
        self._trackdb_timer = QTimer(self)
        self._trackdb_timer.timeout.connect(self._remember_tracks)
        self._trackdb_timer.start(5000)
        # Songs are decoded off the GUI thread (async_loads is switched on by main(); the tests and
        # AutoMix load synchronously). An indexed song shows up after its first seconds ("partial").
        self.async_loads = False
        self._load_bridge = _LoadBridge(self)
        self._load_bridge.got.connect(self._on_load_event)
        self._loader = deckload.DeckLoader(lambda kind, chan, seq, payload: self._load_bridge.got.emit(kind, chan, seq, payload))
        self._load_partial: dict[int, tuple[int, int]] = {}      # chan -> (request, deck.load_id) of a song already shown
        # YouTube songs are fetched into memory in the background, then loaded like a file
        self.yt_loader = youtube.Loader(self)
        self.yt_loader.progress.connect(self._on_yt_progress)
        self.yt_loader.done.connect(lambda path, chan: self.load_track_to_deck(path, chan, force=True))
        self.yt_loader.failed.connect(self._on_yt_failed)
        self.stems.changed.connect(lambda _chan: self.update())
        self.wave_view = WaveformView(self.engine)
        self.wave_view.model_progress = lambda: self.stems.download_progress
        self._scratch_chan = 1

        # UI State
        self.active_deck = 1
        self.active_menu = "menu_files"
        self.session_start = time.time()
        self.textzone_alt: dict[int, bool] = {}

        self._hover_btn: ButtonSpec | None = None
        self._down_btn: ButtonSpec | None = None
        self._hover_slider: SliderSpec | None = None
        self._drag_slider: SliderSpec | None = None
        self._drag_start_y = 0
        self._drag_start_val = 0.0
        self._drag_rhythm = False
        self._drag_rhythm_x = 0
        self._wave_grab = None   # (chan, start pos, start x, saved scratch_hold) while dragging the waveform
        self._jog_grab = None    # (chan, last angle, centre, saved scratch_hold) while turning a skin jog
        self._grid_grab = None   # (chan, first beat at start, start x) while Ctrl-dragging the beat grid
        self._last_scratch_move = 0.0
        self._bend_slider: SliderSpec | None = None
        self._bend_restore = 0.0
        self._bend_btn: tuple[ButtonSpec, int] | None = None
        self._drag_window_pos: QPoint | None = None

        # Pre-cached masked pixmaps
        self._mask_cache: dict[tuple, QPixmap] = {}

        # Load Default Skin
        self.skin_path = os.path.join(assets_dir, "Skins", "Default.xml")
        self.skin: AtomixSkin = parse_atomix_skin(self.skin_path)
        self.setFixedSize(self.skin.width, self.skin.height)
        _perf("  skin parsed")

        # Embedded Browser Panels inside <browser> rect
        self.panels = AtomixBrowserPanels(self.engine, self.lang, assets_dir, self.skin.browser, self)
        _perf("  panels built")
        self.panels.fx_theme.model_progress = lambda: self.stems.download_progress
        self.panels.settings_ids = lambda: (SETTINGS_ORG, SETTINGS_APP)

        def _before_backup():
            if not self.selftest:
                self.save_settings()
            self._remember_tracks()
            self.trackdb.save(force=True)
            self.panels.bpm.save()
        self.panels.before_backup = _before_backup

        def _after_import():
            import json as _json
            from trackdb import TrackDB
            self.trackdb = TrackDB()
            try:
                with open(self.panels.bpm.cache_path, encoding="utf-8") as f:
                    data = _json.load(f)
                with self.panels.bpm._lock:
                    self.panels.bpm._cache = data
            except (OSError, ValueError):
                pass
            self.panels._load_library()
            self.panels._fill_lists()
            for prof in getattr(self.midi, "profiles", []):
                prof.load_overrides()
        self.panels.after_import = _after_import
        self.panels.ai_device = lambda: self.stems.device
        # MIDI DJ controller (Numark Party Mix profile; other controls can be learnt)
        from midi import MidiController
        self.midi = MidiController(self)
        self.panels.midi_controller = self.midi
        if not selftest:
            self.midi.scan()
        self._shown_ai_device = ""
        _perf("  midi scanned")
        self.stems.changed.connect(self._on_stems_changed)
        self.panels.setGeometry(self.skin.browser.x, self.skin.browser.y, self.skin.browser.w, self.skin.browser.h)
        self.panels.load_track.connect(self.load_track_to_deck)
        self.panels.skin_changed.connect(self.load_skin)
        self.panels.language_changed.connect(self.load_language)
        self.panels.automix_toggled.connect(self.set_automix)
        self.panels.shortcut_map = self.shortcuts

        # AutoMix (playlist chaining) state
        self.automix_on = False
        self._am_prepared: int | None = None     # deck holding the next playlist track
        self._am_fading_from: int | None = None  # deck being crossfaded out

        # Restore options, language, skin and sound cards from the last session
        self.panels.lang_path = self.lang_path
        self.panels.check_updates_requested.connect(lambda: self.check_updates(manual=True))
        if not selftest:
            self.load_settings()
        self._install_qt_translation()
        self._apply_stem_options()
        _perf("  settings loaded")
        self.panels.options_changed.connect(self._apply_stem_options)

        # The real app starts with both decks empty. Only the self-test and the test suites
        # (which run off-screen) load the 2 bundled demo tracks, to exercise the decks and stems.
        songs_dir = os.path.join(assets_dir, "Sample Songs")
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen" and os.path.isdir(songs_dir):
            mp3s = sorted(os.path.join(songs_dir, f) for f in os.listdir(songs_dir) if f.lower().endswith(".mp3"))[:2]
            for chan, p in enumerate(mp3s, start=1):
                self.load_track_to_deck(p, chan)

        # 30 FPS UI repaint timer
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_frame)
        self._timer.start(33)

        # Global keyboard shortcuts (see eventFilter)
        QApplication.instance().installEventFilter(self)

    def _grid_action(self, d, action: str):
        """Beatgrid editing; the new grid is kept in the song memory and the list BPM."""
        if action == "grid_left":
            d.grid_nudge(-5)
        elif action == "grid_right":
            d.grid_nudge(5)
        elif action == "bpm_up":
            d.grid_set_bpm(d.bpm + 0.05)
        elif action == "bpm_down":
            d.grid_set_bpm(d.bpm - 0.05)
        elif action == "bpm_double":
            d.grid_set_bpm(d.bpm * 2)
        elif action == "bpm_half":
            d.grid_set_bpm(d.bpm / 2)
        elif action == "grid_here":
            d.grid_beat_here()
        elif action == "grid_reset":
            d.grid_reset()
        if d.path and not is_stream_path(d.path):
            self.panels.bpm.set(d.path, d.bpm, manual=action != "grid_reset")
        self.trackdb.remember(d)

    def _key_match_shift(self, chan: int) -> int:
        """Fewest semitones that make this deck's key mix with the other deck's (0 if none needed)."""
        from keydetect import compatible
        d, o = self.engine.decks[chan], self.engine.decks[2 if chan == 1 else 1]
        target = o.effective_key()
        if not d.key or not target:
            return d.key_shift
        saved = d.key_shift
        for s in sorted(range(-6, 7), key=lambda x: (abs(x), x)):
            d.key_shift = s
            if compatible(d.effective_key(), target):
                d.key_shift = saved
                return s
        d.key_shift = saved
        return saved

    def wave_menu(self, chan: int, global_pos):
        """Right-click on a deck's half of the waveform: beatgrid and key."""
        from PySide6.QtWidgets import QMenu
        d = self.engine.decks[chan]
        if d.samples is None:
            return
        target = "left" if chan == 1 else "right"
        L = self.lang
        menu = QMenu(self)
        items = [("grid_here", "GridHere"), ("grid_left", "GridLeft"), ("grid_right", "GridRight"), None,
                 ("bpm_up", "BpmUp"), ("bpm_down", "BpmDown"), ("bpm_double", "BpmDouble"), ("bpm_half", "BpmHalf"),
                 ("grid_reset", "GridReset"), None,
                 ("key_up", "KeyUp"), ("key_down", "KeyDown"), ("key_match", "KeyMatch"), ("key_reset", "KeyReset")]
        acts = {}
        for it in items:
            if it is None:
                menu.addSeparator()
                continue
            a = menu.addAction(extra_string(L, it[1]))
            acts[a] = it[0]
        act = menu.exec(global_pos)
        if act in acts:
            self.execute_action(acts[act], target)
            self.update()

    def _pad(self, chan: int, i: int):
        """One of the 4 pads of a deck, by the deck's pad mode (like the controller's PAD MODE)."""
        d = self.engine.decks[chan]
        target = "left" if chan == 1 else "right"
        mode = self.pad_mode.get(chan, "hotcue")
        if mode == "hotcue":
            d.hotcue(i)
        elif mode == "loop":
            d.set_loop(PAD_LOOP_BEATS[i])
        elif mode == "sample":
            self.execute_action(f"sample{(chan - 1) * 4 + i + 1}", target)
        elif mode == "effect":
            self.execute_action(f"effect{i + 1}" if i < 3 else "stem_vocals", target)

    def pad_lit(self, chan: int, i: int) -> bool:
        d = self.engine.decks[chan]
        mode = self.pad_mode.get(chan, "hotcue")
        if mode == "hotcue":
            return d.hotcues[i] is not None
        if mode == "loop":
            return d.loop_beats == PAD_LOOP_BEATS[i]
        if mode == "sample":
            return self.engine.sample_levels[(chan - 1) * 4 + i] > 0.02
        if mode == "effect":
            if i < 3:
                units = [u for u in self.panels.fx_cols if u.chan == chan]
                return i < len(units) and units[i].is_on()
            return not d.stem_on.get("vocals", True)
        return False

    def _reference_key(self) -> str:
        """Key of the song on air (the playing deck; both playing: the crossfader side)."""
        e = self.engine
        d1, d2 = e.decks[1], e.decks[2]
        if d1.playing != d2.playing:
            d = d1 if d1.playing else d2
        elif d1.playing:
            d = d1 if e.crossfader < 0.5 else d2
        else:
            d = e.decks[self.active_deck]
        return d.effective_key() if d.samples is not None else ""

    def _on_frame(self):
        # Stop scratching when the mouse is held still on the rhythm display
        if self._drag_rhythm and time.monotonic() - self._last_scratch_move > 0.05:
            self.engine.decks[self._scratch_chan].scratch_vel = 0.0
        if self.automix_on:
            self._automix_step()
        self.panels.set_reference_key(self._reference_key())
        # Everything is repainted in software: at full rate only while something moves (a deck
        # playing, scratching, AutoMix, AI stems working); idle, ~8 fps is plenty (clock, VU decay).
        now = time.monotonic()
        busy = (self.automix_on or self._drag_rhythm
                or any(d.playing or d.stem_progress >= 0 for d in self.engine.decks.values()))
        if busy or now - getattr(self, "_last_idle_paint", 0.0) >= 0.12:
            self._last_idle_paint = now
            self.update()

    # ---------- AutoMix through the playlist ----------
    def set_automix(self, on: bool):
        self.automix_on = on
        self._am_prepared = None
        self._am_fading_from = None
        self.panels.set_automix_checked(on)
        if on:
            self._automix_step()

    def _mix_in_pos(self, d) -> float:
        """Where an incoming track starts, per the 'Inicio del AutoMix' option."""
        mode = self.panels.opt_mix_start
        if mode == "FirstBeat":
            return d.first_beat_sec * SAMPLE_RATE
        if mode == "Cue":
            # First audible point of the track (auto-cue)
            env = d.rhythm_env
            idx = np.flatnonzero(env > 0.05)
            return float(idx[0] * 441) if len(idx) else 0.0
        return 0.0  # "Start"

    def _mix_out_pos(self, d) -> float:
        """Where the outgoing track should be fully mixed out ('Fin del AutoMix')."""
        n = len(d.samples) - 1
        mode = self.panels.opt_mix_end
        if mode == "LastBeat":
            idx = np.flatnonzero(d.rhythm_env > 0.05)
            return float(min(n, (idx[-1] + 1) * 441)) if len(idx) else float(n)
        if mode == "Cue1" and d.cue_pos > d.pos:
            return float(d.cue_pos)
        return float(n)  # "End"

    def _automix_load(self, chan: int) -> bool:
        path = self.panels.pop_next_track()
        if not path:
            return False
        self.load_track_to_deck(path, chan, force=True, wait=True)
        d = self.engine.decks[chan]
        if d.samples is None or d.path != path:
            return False
        start = self._mix_in_pos(d)
        with d.lock:
            d.pos = d.cue_pos = start
        self._am_prepared = chan
        return True

    def _automix_step(self):
        e = self.engine
        live = 1 if e.crossfader < 0.5 else 2
        other = 2 if live == 1 else 1
        dl, do = e.decks[live], e.decks[other]

        # Crossfade finished: stop the faded-out deck
        if self._am_fading_from is not None and not e.automix_active:
            gone = e.crossfader >= 0.98 if self._am_fading_from == 1 else e.crossfader <= 0.02
            if gone:  # don't cut a deck the user kept audible by grabbing the crossfader
                e.decks[self._am_fading_from].playing = False
            self._am_fading_from = None

        # Nothing on air: start the live deck (loading from the playlist if needed)
        if not dl.playing and not e.automix_active and self._am_fading_from is None:
            at_end = dl.samples is not None and dl.pos >= len(dl.samples) - 2
            if dl.samples is None or at_end:
                if not self._automix_load(live):
                    if not do.playing:
                        self.set_automix(False)  # playlist exhausted
                    return
            dl.playing = True
            self._am_prepared = None
            return

        # Prepare the next track on the idle deck
        if not do.playing and self._am_prepared != other and self._am_fading_from is None:
            if not self._automix_load(other):
                return

        # Time to mix?
        if self._am_prepared == other and dl.playing and not e.automix_active and dl.samples is not None:
            remaining = (self._mix_out_pos(dl) - dl.pos) / SAMPLE_RATE / dl.speed_ratio(e.pitch_range)
            if remaining <= max(e.mix_length_sec, 0.1):
                if e.mix_length_sec <= 0:  # "Sin Mix": hard cut
                    do.playing = True
                    e.crossfader = 1.0 if other == 2 else 0.0
                    dl.playing = False
                else:
                    e.trigger_automix()
                    self._am_fading_from = live
                self._am_prepared = None

    # ---------- Updates (GitHub Releases, see updater.py) ----------
    def check_updates(self, manual: bool):
        if not updates_enabled():
            if manual:
                QMessageBox.information(self, APP_NAME, f"{APP_NAME} {__version__}\n\n"
                                        "Las actualizaciones automáticas solo funcionan en la versión instalada "
                                        "y con un repositorio de GitHub configurado (UPDATE_REPO en app/version.py).")
            return
        self._update_checker = UpdateChecker()
        self._update_checker.found.connect(self._offer_update)
        if manual:
            self._update_checker.up_to_date.connect(
                lambda: QMessageBox.information(self, APP_NAME, f"{APP_NAME} {__version__} está actualizado."))
            self._update_checker.failed.connect(
                lambda err: QMessageBox.warning(self, APP_NAME, f"No se pudo comprobar si hay actualizaciones:\n{err}"))
        self._update_checker.start()

    def _offer_update(self, info):
        notes = (info.notes or "").strip()
        if len(notes) > 800:
            notes = notes[:800] + "…"
        msg = (f"Hay una versión nueva de {APP_NAME}: {info.version} (tienes la {__version__}).\n\n"
               f"{notes}\n\n¿Descargarla e instalarla ahora? {APP_NAME} se cerrará y volverá a abrirse.")
        if QMessageBox.question(self, APP_NAME, msg) != QMessageBox.StandardButton.Yes:
            return
        dlg = QProgressDialog("Descargando la actualización…", "Cancelar", 0, 100, self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        state: dict = {}

        def work():
            try:
                state["path"] = download_installer(info, lambda d, t: state.__setitem__("p", (d, t)))
            except Exception as ex:
                state["err"] = str(ex)
        th = threading.Thread(target=work, daemon=True)
        th.start()
        while th.is_alive():
            QApplication.processEvents()
            p = state.get("p")
            if p and p[1]:
                dlg.setValue(int(p[0] * 100 / p[1]))
            if dlg.wasCanceled():
                return  # the download finishes in the background and is simply not used
            time.sleep(0.03)
        dlg.close()
        if "err" in state:
            QMessageBox.warning(self, APP_NAME, f"La actualización no se pudo descargar:\n{state['err']}")
            return
        launch_installer(state["path"])
        self.panels.opt_security = "None"  # the installer is about to close us anyway
        self.close()

    def _confirm(self, key: str, default: str) -> bool:
        txt = self.lang.get("Others", key, default)
        return QMessageBox.question(self, "AtomixMP3", txt) == QMessageBox.StandardButton.Yes

    def closeEvent(self, event):
        playing = self.engine.decks[1].playing or self.engine.decks[2].playing
        if playing and self.panels.opt_security != "None":
            if not self._confirm("QueryClose", "¡La música está todavía sonando!\n¿Está seguro que quiere cerrar AtomixMP3?"):
                event.ignore()
                return
        if not self.selftest and not self.panels.skip_save_on_close:
            self.save_settings()
        self.engine.stop_recording()
        self.engine.stop_mic()
        self.stems.stop()
        self.midi.close()
        self.panels.broadcaster.stop()
        self.panels.requests.stop()
        vw = getattr(self.panels, "visuals_window", None)
        if vw is not None:
            vw.close()
        self.engine.stop()
        self.panels.bpm.shutdown()
        self._remember_tracks()
        self.trackdb.save()
        QApplication.instance().removeEventFilter(self)
        super().closeEvent(event)

    def load_skin(self, xml_path: str):
        try:
            self.skin = parse_atomix_skin(xml_path)
            self._mask_cache.clear()
            self.setFixedSize(self.skin.width, self.skin.height)
            b = self.skin.browser
            self.panels.setGeometry(b.x, b.y, b.w, b.h)
            self.panels.apply_skin(b)
            self.skin_path = xml_path
            self.update()
        except Exception as e:
            QMessageBox.warning(self, "Skin Error", str(e))

    def load_language(self, xml_path: str):
        # The panels already loaded the file into the shared LanguagePack
        self.lang_path = xml_path
        self._install_qt_translation()
        self._apply_stem_options()
        self.update()

    def _apply_stem_options(self):
        """'Stems IA' option -> stem manager; stem button labels (Effects panel) in the current language."""
        mode = self.panels.opt_ai_stems
        self.stems.ai_enabled = mode != "off"
        use_gpu = mode == "gpu"
        if self.stems.use_gpu != use_gpu:
            self.stems.use_gpu = use_gpu
            self.stems._sep = None  # recreated with the new provider on the next separation
        stems_eq = self.panels.opt_eq_mode == "stems"
        for d in self.engine.decks.values():
            d.quantize = self.panels.opt_quantize
            if d.eq_stems != stems_eq:
                d.eq_stems = stems_eq
                d._eq_dirty = True
        self.wave_view.size = self.panels.opt_wave_size
        self.wave_view.shape = self.panels.opt_wave_shape
        names = {"vocals": "StemVocals", "drums": "StemDrums", "bass": "StemBass", "other": "StemOther"}
        self.panels.set_stem_labels({k: extra_string(self.lang, v) for k, v in names.items()})

    def _install_qt_translation(self):
        """Qt's own strings (key names like 'Espacio', Yes/No buttons) in the app language."""
        code = {"Español": "es", "English": "en", "Français": "fr", "German": "de"}.get(self.lang.lang_name, "es")
        app = QApplication.instance()
        old = getattr(self, "_qt_translator", None)
        if old is not None:
            app.removeTranslator(old)
            self._qt_translator = None
        if code == "en":
            return
        tr = QTranslator(app)
        if tr.load(f"qtbase_{code}", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
            app.installTranslator(tr)
            self._qt_translator = tr

    # ---------- Settings persistence (QSettings: registry on Windows) ----------
    def _rel_asset(self, path: str) -> str:
        """Bundled skins/languages are stored relative to assets/, so they survive
        reinstalling or updating the app into another folder."""
        try:
            rel = os.path.relpath(path, self.assets_dir)
        except ValueError:
            return path
        return rel if not rel.startswith("..") else path

    def _abs_asset(self, path: str) -> str:
        return path if not path or os.path.isabs(path) else os.path.join(self.assets_dir, path)

    def load_settings(self):
        st = QSettings(SETTINGS_ORG, SETTINGS_APP)
        lang = self._abs_asset(st.value("language", "", str))
        if lang and os.path.isfile(lang):
            self.panels.set_language(lang)
        skin = self._abs_asset(st.value("skin", "", str))
        if skin and os.path.isfile(skin) and os.path.normcase(skin) != os.path.normcase(self.skin_path):
            self.load_skin(skin)
        try:
            self.panels.apply_settings(json.loads(st.value("options", "{}", str) or "{}"))
        except (ValueError, TypeError):
            pass
        try:
            self.shortcuts.from_json(st.value("shortcuts", "", str))
            rev = st.value("shortcuts_rev", 0, int)
            if rev < 2:
                self.shortcuts.migrate_arrows()   # Left/Right: crossfader -> fine adjustment
            elif rev < 3:
                self.shortcuts.migrate_nudge_direction()
        except (ValueError, TypeError, KeyError):
            pass
        # Sound cards are stored by name (PortAudio indices change between sessions)
        e = self.engine
        try:
            snd = json.loads(st.value("sound", "{}", str) or "{}")
        except ValueError:
            snd = {}
        if not isinstance(snd, dict):
            snd = {}
        devs = {label: idx for idx, label in list_output_devices()}
        dev = devs.get(st.value("device", "", str))
        cue = devs.get(st.value("cue_device", "", str))
        if snd.get("block_frames") in (256, 512, 1024, 2048):
            e.block_frames = snd["block_frames"]
        if isinstance(snd.get("latency"), (int, float)) and 0.005 <= snd["latency"] <= 0.5:
            e.latency = float(snd["latency"])
        e.wasapi_exclusive = bool(snd.get("exclusive", False))
        for k in ("cue_volume", "cue_mix"):
            if isinstance(snd.get(k), (int, float)):
                setattr(e, k, float(min(1.0, max(0.0, snd[k]))))
        mode = st.value("output_mode", "1card:master", str)
        try:
            e.start(dev, mode=mode, cue_device=cue)
        except Exception:
            e.wasapi_exclusive = False
            e.start(None, mode="1card:master")

    def save_settings(self):
        st = QSettings(SETTINGS_ORG, SETTINGS_APP)
        e = self.engine
        st.setValue("language", self._rel_asset(self.lang_path))
        st.setValue("skin", self._rel_asset(self.skin_path))
        st.setValue("options", json.dumps(self.panels.get_settings()))
        st.setValue("shortcuts", self.shortcuts.to_json())
        st.setValue("shortcuts_rev", 3)
        labels = dict(list_output_devices())
        st.setValue("device", labels.get(e.output_device, ""))
        st.setValue("cue_device", labels.get(e.cue_device, ""))
        st.setValue("output_mode", e.output_mode)
        st.setValue("sound", json.dumps({
            "block_frames": e.block_frames, "latency": e.latency, "exclusive": e.wasapi_exclusive,
            "cue_volume": e.cue_volume, "cue_mix": e.cue_mix,
        }))
        st.setValue("multi_instance", self.panels.opt_multi_instance)
        st.sync()

    def preload_async(self, paths: list[str]):
        """Analyses songs in background threads and puts them on decks 1, 2... when ready
        (unless the user loaded something there meanwhile)."""
        from PySide6.QtCore import QObject, Signal

        class _Bridge(QObject):
            ready = Signal(int, object)
        self._preload_bridge = br = _Bridge(self)
        self._preload_pending = {}

        def install(chan, a):
            d = self.engine.decks[chan]
            if self._preload_pending.pop(chan, None) is None or d.samples is not None:
                return                                   # the user got there first
            d.install(a, auto_gain_enabled=self.engine.auto_gain)
            self.trackdb.apply(d)
            if self.panels.bpm.is_manual(a["path"]):
                d.bpm = self.panels.bpm.get(a["path"]) or d.bpm
            else:
                self.panels.bpm.set(a["path"], d.bpm)
            self.stems.track_loaded(chan)
            self.update()
        br.ready.connect(install)
        for chan, p in enumerate(paths, start=1):
            self._preload_pending[chan] = p

            def run(c=chan, path=p):
                try:
                    br.ready.emit(c, AudioEngine.deck_analyse(path))
                except Exception:
                    self._preload_pending.pop(c, None)
            threading.Thread(target=run, name=f"preload-{chan}", daemon=True).start()

    def load_track_to_deck(self, path: str, chan: int, force: bool = False, wait: bool | None = None):
        if chan == 0:
            # Choose paused deck first, else active deck
            if not self.engine.decks[1].playing:
                chan = 1
            elif not self.engine.decks[2].playing:
                chan = 2
            else:
                chan = self.active_deck
        d = self.engine.decks[chan]
        # 'Seguridad' option: protect a deck that is on air
        if d.playing and not force:
            sec = self.panels.opt_security
            if sec == "Always":
                return
            if sec == "Ask" and not self._confirm(
                "Security", "Una canción está sonando en este plato.\n¿Está seguro que quiere pararla?"
            ):
                return
        if is_stream_path(path) and not youtube.in_memory(path):
            # not in memory yet: fetch it first (this deck keeps playing meanwhile)
            if not self.panels.opt_youtube:
                return
            d.error_msg = extra_string(self.lang, "YtLoading")
            self.yt_loader.load(path, chan)
            self.update()
            return
        self.yt_loader.cancel(chan)      # the newest request for this deck wins
        getattr(self, "_preload_pending", {}).pop(chan, None)   # a user load beats the start-up preload
        if wait is None:
            wait = not self.async_loads
        if not wait:
            _perf(f"load deck {chan}: requested {os.path.basename(path)}")
            self._loader.start(chan, path)   # decodes in a worker thread; the deck keeps playing meanwhile
            return
        self._loader.cancel(chan)            # a synchronous load beats any pending background one
        self._load_partial.pop(chan, None)
        self.trackdb.remember(d)         # the song leaving the deck keeps its cues
        try:
            d.load(path, auto_gain_enabled=self.engine.auto_gain)
        except Exception as e:
            d.error_msg = self.lang.get("Errors", "BadFileMessage", "Imposible abrir el fichero")
            print(f"Load error on deck {chan}: {e}")
            return
        self._after_load(path, chan, d)

    def _after_load(self, path: str, chan: int, d, stems: bool = True):
        self.trackdb.apply(d)            # hot cues, cue, loop, beat grid from last time
        # A BPM typed by the user in the browser overrides the detected one
        if self.panels.bpm.is_manual(path):
            d.bpm = self.panels.bpm.get(path) or d.bpm
        else:
            self.panels.bpm.set(path, d.bpm)
        if self.engine.auto_pitch_reset:
            d.pitch = 0.5
        self.panels.note_played(path)
        if stems:
            self.stems.track_loaded(chan)
        self.update()

    def _on_load_event(self, kind: str, chan: int, seq: int, payload):
        """GUI thread: a background load reports (see deckload.py)."""
        if not self._loader.is_current(chan, seq):
            return                       # another song was loaded on this deck meanwhile
        d = self.engine.decks[chan]
        if kind == "failed":
            d.error_msg = self.lang.get("Errors", "BadFileMessage", "Imposible abrir el fichero")
            print(f"Load error on deck {chan}: {payload}")
            self.update()
            return
        a = payload
        path = a["path"]
        _perf(f"load deck {chan}: {kind} {os.path.basename(path)}")
        if kind == "partial":            # first seconds in: show it and let it play; stems wait for the end
            self.trackdb.remember(d)
            d.install(a, auto_gain_enabled=self.engine.auto_gain)
            self._load_partial[chan] = (seq, d.load_id)
            self._after_load(path, chan, d, stems=False)
            return
        part = self._load_partial.pop(chan, None)
        if part is not None and part[0] == seq:
            if d.load_id == part[1] and d.path == path:
                with d.lock:             # same audio, now complete and with its exact length
                    d.samples = a["samples"]
                self.stems.track_loaded(chan)
                self.update()
            return
        self.trackdb.remember(d)         # a song that had to be analysed first: installed in one go
        d.install(a, auto_gain_enabled=self.engine.auto_gain)
        self._after_load(path, chan, d)

    def _remember_tracks(self):
        changed = False
        for d in self.engine.decks.values():
            changed |= self.trackdb.remember(d)
        if changed and not self.selftest:
            self.trackdb.save()

    def _on_stems_changed(self, _chan: int):
        if self.stems.device != self._shown_ai_device:   # first separation: show GPU / CPU in Opciones
            self._shown_ai_device = self.stems.device
            self.panels._refresh_option_row("ai_stems")

    def _on_yt_progress(self, chan: int, frac: float):
        d = self.engine.decks[chan]
        d.error_msg = f"{extra_string(self.lang, 'YtLoading')} {int(frac * 100)}%"
        self.update()

    def _on_yt_failed(self, path: str, chan: int, kind: str):
        msg = extra_string(self.lang, {"network": "YtErrNetwork", "unavailable": "YtErrUnavailable",
                                            "updated": "YtErrUpdated", "preview": "ScErrPreview"}.get(kind, "YtErrFailed"))
        self.engine.decks[chan].error_msg = msg
        self.panels.set_yt_status(msg)
        self.update()

    # ---------- Slider Value Accessors ----------
    def _get_slider_value(self, s: SliderSpec) -> float:
        if s.action == "crossfader":
            return self.engine.crossfader
        if s.action == "master":
            return float(np.clip(self.engine.master_gain, 0.0, 1.0))
        if s.action == "head_gain":
            return float(np.clip(self.engine.cue_volume / 1.5, 0.0, 1.0))
        if s.action == "cue_mix":
            return float(self.engine.cue_mix)
        d = self.engine.decks.get(s.chan)
        if not d:
            return 0.5
        if s.action == "song_pos":
            return d.position_norm()
        if s.action == "pitch":
            return d.pitch
        if s.action == "level":
            return d.level
        if s.action == "gain":
            return d.gain
        if s.action == "high":
            return 0.0 if d.kill_high else d.high
        if s.action == "medium":
            return 0.0 if d.kill_medium else d.medium
        if s.action == "bass":
            return 0.0 if d.kill_bass else d.bass
        if s.action == "filter":
            return float(d.fx_filter_cutoff) if d.fx_filter else 0.5
        return 0.5

    def _set_slider_value(self, s: SliderSpec, val: float):
        val = float(np.clip(val, 0.0, 1.0))
        if s.action == "crossfader":
            self.engine.crossfader = val
            self.engine.automix_active = False
            return
        if s.action == "master":
            self.engine.master_gain = val
            return
        if s.action == "head_gain":
            self.engine.cue_volume = val * 1.5
            return
        if s.action == "cue_mix":
            self.engine.cue_mix = val
            return
        d = self.engine.decks.get(s.chan)
        if not d:
            return
        if s.action == "song_pos" and d.samples is not None:
            with d.lock:
                d.pos = val * (len(d.samples) - 1)
                # Seeking outside an active loop releases it (otherwise it snaps back)
                if d.loop_beats and not (d.loop_start <= d.pos < d.loop_end):
                    d.loop_beats = 0
        elif s.action == "pitch":
            d.pitch = val
        elif s.action == "level":
            d.level = val
        elif s.action == "gain":
            d.gain = val
        elif s.action == "high":
            d.kill_high = False
            d.high = val
            d._eq_dirty = True
        elif s.action == "medium":
            d.kill_medium = False
            d.medium = val
            d._eq_dirty = True
        elif s.action == "bass":
            d.kill_bass = False
            d.bass = val
            d._eq_dirty = True
        elif s.action == "filter":      # one knob: centre = off, left = low-pass, right = high-pass
            if abs(val - 0.5) < 0.03:
                if d.fx_filter:
                    d.set_effect("filter", False)
            else:
                d.fx_filter_cutoff = val
                if not d.fx_filter:
                    d.set_effect("filter", True)

    def _is_button_selected(self, b: ButtonSpec) -> bool:
        if b.action.startswith("menu_"):
            return self.active_menu == b.action
        if b.action == "mix":
            return self.engine.automix_active
        d = self.engine.decks.get(b.chan)
        if not d:
            return False
        if b.action == "play_pause":
            return d.playing
        if b.action == "select":
            return self.active_deck == b.chan
        if b.action == "pitch_reset":
            return abs(d.pitch - 0.5) < 0.01
        if b.action.startswith("loop"):
            try:
                return d.loop_beats == int(b.action[4:])
            except Exception:
                return False
        if b.action.startswith("hotcue") and b.action[6:].isdigit():
            i = int(b.action[6:]) - 1
            return 0 <= i < len(d.hotcues) and d.hotcues[i] is not None
        if b.action == "pfl":
            return self.engine.pfl_chan == b.chan
        if b.action in ("pad1", "pad2", "pad3", "pad4"):
            return self.pad_lit(b.chan, int(b.action[-1]) - 1)
        if b.action.startswith("padmode_"):
            return self.pad_mode.get(b.chan) == b.action[8:]
        if b.action == "sync":
            o = self.engine.decks[2 if b.chan == 1 else 1]
            pr = self.engine.pitch_range
            return (d.samples is not None and o.samples is not None and d.bpm > 0 and o.bpm > 0 and
                    abs(d.effective_bpm(pr) - o.effective_bpm(pr)) < 0.05)
        if b.action in ("effect1", "effect2", "effect3"):
            units = [u for u in self.panels.fx_cols if u.chan == b.chan]
            i = int(b.action[-1]) - 1
            return i < len(units) and units[i].is_on()
        if b.action.startswith("stem_") and b.action[5:] in d.stem_on:
            return d.stem_on[b.action[5:]]
        return False

    # ---------- Masked Sprite Helper ----------
    def _get_sprite(self, sx: int, sy: int, w: int, h: int, mask: tuple[int, int] | None) -> QPixmap:
        key = (sx, sy, w, h, mask)
        pm = self._mask_cache.get(key)
        if pm is None:
            pm = self.skin.extract_masked_pixmap(sx, sy, w, h, mask)
            self._mask_cache[key] = pm
        return pm

    # ---------- Painting (Exact AtomixSkin Renderer) ----------
    _sec_times: dict = {}

    def paintEvent(self, event):
        if _PROFILE and "_sec_times" not in self.__dict__:
            self._sec_times = {}
        _t = time.perf_counter() if _PROFILE else 0.0
        self._paint_main(event)
        if _PROFILE:
            self._pt_sum = getattr(self, "_pt_sum", 0.0) + time.perf_counter() - _t
            self._pt_n = getattr(self, "_pt_n", 0) + 1
            if self._pt_n >= 60:
                parts = " ".join(f"{k}={v / self._pt_n * 1000:.1f}" for k, v in self._sec_times.items())
                playing = sum(1 for d in self.engine.decks.values() if d.playing)
                _perf(f"paintEvent avg {self._pt_sum / self._pt_n * 1000:.1f} ms ({parts}) playing={playing} "
                      f"zoom={getattr(self.wave_view, 'zoom_level', '?')} panel={getattr(self, 'active_menu', '?')}")
                self._pt_sum, self._pt_n = 0.0, 0
                self._sec_times.clear()

    def _paint_main(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        sec = self._sec_times if _PROFILE else None
        t = time.perf_counter()

        def mark(name):
            nonlocal t
            if sec is not None:
                n = time.perf_counter()
                sec[name] = sec.get(name, 0.0) + n - t
                t = n

        # 1. Main skin background (0, 0, W, H)
        p.drawPixmap(0, 0, self.skin.pixmap, 0, 0, self.skin.width, self.skin.height)
        mark("background")

        # 2. Rhythm Waveform Display (<rhythm>)
        self._paint_rhythm(p)
        mark("waveform")

        # 3. BeatTap Indicators (<beattap>)
        self._paint_beattaps(p)
        mark("beattaps")

        # 4. Sliders (circle, round, vertical, horizontal)
        for s in self.skin.sliders:
            self._paint_slider(p, s)
        mark("sliders")

        # 5. Buttons
        for b in self.skin.buttons:
            self._paint_button(p, b)
        mark("buttons")

        # 6. TextZones
        for idx, tz in enumerate(self.skin.textzones):
            self._paint_textzone(p, idx, tz)
        mark("textzones")

        p.end()

    def _paint_rhythm(self, p: QPainter):
        if self.waveform_style == "modern":
            self.wave_view.paint(p, self.skin.rhythm)
        else:
            self._paint_rhythm_classic(p)

    def _paint_rhythm_classic(self, p: QPainter):
        """The original AtomixMP3 energy curves (skin textures), kept as an option."""
        r = self.skin.rhythm
        p.save()
        p.setClipRect(r.x, r.y, r.w, r.h)

        # Draw scrolling dual-channel energy curves centered on playhead
        mid_x = r.w // 2
        half_h = r.h // 2
        sec_window = 6.0  # 6 seconds visible across 750 px (125 px/sec)
        px_per_sec = r.w / sec_window

        d1 = self.engine.decks[1]
        d2 = self.engine.decks[2]

        # Sample columns every 2 pixels for crisp, fast 30fps rendering
        for dx in range(0, r.w, 2):
            dt = (dx - mid_x) / px_per_sec
            h1 = 0
            h2 = 0
            if d1.samples is not None and len(d1.rhythm_env) > 1:
                t1 = d1.position_sec() + dt * d1.speed_ratio(self.engine.pitch_range)
                i1 = int(t1 * 100.0)
                if 0 <= i1 < len(d1.rhythm_env):
                    h1 = int(d1.rhythm_env[i1] * (r.h - 8))
            if d2.samples is not None and len(d2.rhythm_env) > 1:
                t2 = d2.position_sec() + dt * d2.speed_ratio(self.engine.pitch_range)
                i2 = int(t2 * 100.0)
                if 0 <= i2 < len(d2.rhythm_env):
                    h2 = int(d2.rhythm_env[i2] * (r.h - 8))

            # Draw from center outward using the exact BMP textures (chan1, chan2, both)
            if h1 > 0:
                y1 = half_h - h1 // 2
                p.drawPixmap(r.x + dx, r.y + y1, self.skin.pixmap, r.chan1[0] + dx, r.chan1[1] + y1, 2, max(1, h1))
            if h2 > 0:
                y2 = half_h - h2 // 2
                p.drawPixmap(r.x + dx, r.y + y2, self.skin.pixmap, r.chan2[0] + dx, r.chan2[1] + y2, 2, max(1, h2))
            overlap = min(h1, h2)
            if overlap > 0:
                yo = half_h - overlap // 2
                p.drawPixmap(r.x + dx, r.y + yo, self.skin.pixmap, r.both[0] + dx, r.both[1] + yo, 2, max(1, overlap))

        # Beat grid lines for active decks
        for chan, col in ((1, QColor(90, 140, 255, 160)), (2, QColor(255, 150, 50, 160))):
            d = self.engine.decks[chan]
            if d.samples is None or d.bpm <= 0:
                continue
            beat_s = 60.0 / d.effective_bpm(self.engine.pitch_range)
            cur = d.position_sec() / d.speed_ratio(self.engine.pitch_range)
            phase = d.beat_phase()
            p.setPen(QPen(col, 1))
            for k in range(-8, 9):
                bx = int(r.x + mid_x + (k - phase) * beat_s * px_per_sec)
                if r.x <= bx < r.x + r.w:
                    y_top = r.y + (2 if chan == 1 else r.h - 14)
                    p.drawLine(bx, y_top, bx, y_top + 12)

        # Center playhead line
        p.setPen(QPen(QColor(255, 255, 255, 220), 1))
        p.drawLine(r.x + mid_x, r.y, r.x + mid_x, r.y + r.h)
        p.restore()

    def _paint_beattaps(self, p: QPainter):
        b1 = self.engine.decks[1].playing and self.engine.decks[1].beat_phase() < 0.16
        b2 = self.engine.decks[2].playing and self.engine.decks[2].beat_phase() < 0.16
        for bt in self.skin.beattaps:
            lit = (bt.chan == "1" and b1) or (bt.chan == "2" and b2) or (bt.chan == "both" and (b1 or b2))
            if lit and bt.down is not None:
                pm = self._get_sprite(bt.down[0], bt.down[1], bt.w, bt.h, bt.clipmask)
                p.drawPixmap(bt.x, bt.y, pm)

    def _paint_slider(self, p: QPainter, s: SliderSpec):
        val = self._get_slider_value(s)
        hover = self._hover_slider is s or self._drag_slider is s

        if s.orientation == "horizontal" and s.fader and s.fader.pos:
            fx = int(s.x + val * max(0, s.w - s.fader.w))
            fy = s.y + (s.h - s.fader.h) // 2
            src = s.fader.over if (hover and s.fader.over) else s.fader.pos
            p.drawPixmap(fx, fy, self.skin.pixmap, src[0], src[1], s.fader.w, s.fader.h)

        elif s.orientation == "vertical" and s.fader and s.fader.pos:
            fx = s.x + (s.w - s.fader.w) // 2
            fy = int(s.y + (1.0 - val) * max(0, s.h - s.fader.h))
            src = s.fader.over if (hover and s.fader.over) else s.fader.pos
            p.drawPixmap(fx, fy, self.skin.pixmap, src[0], src[1], s.fader.w, s.fader.h)

        elif s.orientation == "round" and s.fader and s.fader.pos:
            nb = max(1, s.fader.nb)
            frame = int(round(val * (nb - 1)))
            src_base = s.fader.over if (hover and s.fader.over) else s.fader.pos
            # Note: in Default.xml, <over> sometimes omits nb, meaning same horizontal frame strip
            sx = src_base[0] + frame * s.w
            sy = src_base[1]
            pm = self._get_sprite(sx, sy, s.w, s.h, s.clipmask)
            p.drawPixmap(s.x, s.y, pm)

        elif s.orientation == "bar" and s.selected:
            # progress bar: the lit image up to the current value
            w = int(round(val * s.w))
            if w > 0:
                p.drawPixmap(s.x, s.y, self.skin.pixmap, s.selected[0], s.selected[1], w, s.h)

        elif s.orientation == "circle" and s.circle and s.selected:
            c = s.circle
            pm = self._get_sprite(s.selected[0], s.selected[1], s.w, s.h, s.clipmask)
            p.save()
            # Build pie clip path from anglemin to current angle
            # AtomixMP3 angles: 0 deg = 12 o'clock (top), clockwise (or ccw if direction="ccw")
            path = QPainterPath()
            path.moveTo(c.cx, c.cy)
            if c.direction == "ccw":
                span = c.anglemin - c.anglemax
                cur_span = val * span
                qt_start = 90.0 - c.anglemin
                qt_sweep = cur_span  # positive = CCW in Qt
            else:
                span = c.anglemax - c.anglemin
                cur_span = val * span
                qt_start = 90.0 - c.anglemin
                qt_sweep = -cur_span  # negative = CW in Qt
            rect = QRect(c.cx - c.r - 40, c.cy - c.r - 40, (c.r + 40) * 2, (c.r + 40) * 2)
            path.arcTo(rect, qt_start, qt_sweep)
            path.closeSubpath()
            p.setClipPath(path)
            p.drawPixmap(s.x, s.y, pm)
            p.restore()

    def _paint_button(self, p: QPainter, b: ButtonSpec):
        sel = self._is_button_selected(b)
        down = self._down_btn is b
        over = self._hover_btn is b

        src = None
        if sel:
            if down and b.downselected:
                src = b.downselected
            elif over and b.overselected:
                src = b.overselected
            elif b.selected:
                src = b.selected
        else:
            if down and b.down:
                src = b.down
            elif over and b.over:
                src = b.over

        if src is not None:
            pm = self._get_sprite(src[0], src[1], b.w, b.h, b.clipmask)
            p.drawPixmap(b.x, b.y, pm)

    def _expand_vars(self, fmt: str, tz: TextZoneSpec) -> str:
        now = time.localtime()
        elapsed = time.time() - self.session_start
        d = self.engine.decks.get(tz.chan)
        if tz.geterrormessage and d and d.error_msg:
            return d.error_msg

        rep = {
            "%hour": time.strftime("%H:%M:%S", now),
            "%counter": _fmt_mmss(elapsed),
        }
        if d:
            dur = d.duration_sec()
            pos = max(0.0, d.position_sec())        # before the start (pre-roll) shows 00:00
            eff_bpm = d.effective_bpm(self.engine.pitch_range)
            pitch_pct = (d.pitch - 0.5) * 2.0 * self.engine.pitch_range * 100.0
            rep.update({
                "%title": d.title or self.lang.get("Others", "Empty", "(Vacío)"),
                "%author": d.author or "AtomixMP3",
                "%spent": _fmt_mmss(pos),
                "%left": "-" + _fmt_mmss(max(0.0, dur - pos)),
                "%cue": _fmt_mmss(d.cue_pos / SAMPLE_RATE),
                "%end": _fmt_mmss(dur),
                "%bpm": f"{d.bpm:.1f}" if d.samples is not None else "---",
                "%Lbpm": f"{eff_bpm:.1f}" if d.samples is not None else "---",
                "%key": (d.effective_key() + (f"{d.key_shift:+d}" if d.key_shift else "")) if d.key else "--",
                "%keyname": d.key_name or "",
                "%pitch": f"{pitch_pct:+.1f}%",
                "%level": f"{int(d.level * 100)}%",
            })
        out = fmt.replace("\\n", "\n")
        for k, v in rep.items():
            out = out.replace(k, v)
        return out

    _font_cache: dict = {}
    _pen_cache: dict = {}
    _fmt_cache: dict = {}

    def _paint_textzone(self, p: QPainter, idx: int, tz: TextZoneSpec):
        use_alt = self.textzone_alt.get(idx, False) and tz.text2 is not None
        ts = tz.text2 if use_alt else tz.text1
        if ts is None:
            return

        fkey = (ts.font, ts.size, ts.weight)
        font = self._font_cache.get(fkey)
        if font is None:
            font = QFont(ts.font)
            font.setPixelSize(max(9, ts.size - 1))
            font.setBold(ts.weight.lower() == "bold")
            self._font_cache[fkey] = font
        p.setFont(font)
        pen = self._pen_cache.get(ts.color)
        if pen is None:
            pen = self._pen_cache[ts.color] = QColor(ts.color)
        p.setPen(pen)

        p.save()
        p.setClipRect(tz.x, tz.y, tz.w, tz.h)

        # Support AtomixMP3's %X,Y positioned text segments BEFORE expanding %vars
        tokens = self._fmt_cache.get(ts.fmt)
        if tokens is None:
            tokens = self._fmt_cache[ts.fmt] = re.split(r"(%\d+,\d+)", ts.fmt)
        if len(tokens) > 1:
            cx, cy = 0, 0
            line_h = max(11, ts.size)
            for tok in tokens:
                if not tok:
                    continue
                m = _POS_TOKEN.match(tok)
                if m:
                    cx, cy = int(m.group(1)), int(m.group(2))
                else:
                    expanded = self._expand_vars(tok, tz)
                    for li, line in enumerate(expanded.split("\n")):
                        p.drawText(tz.x + cx, tz.y + cy + (li + 1) * line_h - 2, line)
        else:
            raw = self._expand_vars(ts.fmt, tz)
            align = Qt.AlignmentFlag.AlignVCenter
            if ts.align == "center":
                align |= Qt.AlignmentFlag.AlignHCenter
            elif ts.align == "right":
                align |= Qt.AlignmentFlag.AlignRight
            else:
                align |= Qt.AlignmentFlag.AlignLeft
            p.drawText(QRect(tz.x, tz.y, tz.w, tz.h), align, raw)
        p.restore()

    # ---------- Hit Testing ----------
    def _hit_button(self, pt: QPoint) -> ButtonSpec | None:
        for b in reversed(self.skin.buttons):
            if b.x <= pt.x() < b.x + b.w and b.y <= pt.y() < b.y + b.h:
                if self.skin.is_mask_opaque(b.clipmask, pt.x() - b.x, pt.y() - b.y):
                    return b
        return None

    def _hit_slider(self, pt: QPoint) -> SliderSpec | None:
        for s in reversed(self.skin.sliders):
            if s.x <= pt.x() < s.x + s.w and s.y <= pt.y() < s.y + s.h:
                mask = s.mousemask or s.clipmask
                if self.skin.is_mask_opaque(mask, pt.x() - s.x, pt.y() - s.y):
                    return s
        return None

    def _slider_val_from_point(self, s: SliderSpec, pt: QPoint) -> float:
        if s.orientation == "bar":
            return (pt.x() - s.x) / max(1.0, s.w)
        if s.orientation == "horizontal":
            fw = s.fader.w if s.fader else 0
            return (pt.x() - s.x - fw / 2.0) / max(1.0, s.w - fw)
        if s.orientation == "vertical":
            fh = s.fader.h if s.fader else 0
            return 1.0 - (pt.y() - s.y - fh / 2.0) / max(1.0, s.h - fh)
        if s.orientation == "circle" and s.circle:
            c = s.circle
            ang = math.degrees(math.atan2(pt.x() - c.cx, -(pt.y() - c.cy))) % 360.0
            if c.direction == "ccw":
                span = c.anglemin - c.anglemax
                return (c.anglemin - ang) / max(1.0, span)
            else:
                span = c.anglemax - c.anglemin
                return ((ang - c.anglemin) % 360.0) / max(1.0, span)
        return self._get_slider_value(s)

    # ---------- Mouse Events ----------
    def mouseMoveEvent(self, event: QMouseEvent):
        pt = event.position().toPoint()
        if self._drag_window_pos is not None:
            self.move(event.globalPosition().toPoint() - self._drag_window_pos)
            return
        if self._grid_grab is not None:
            chan, fb0, x0 = self._grid_grab
            d = self.engine.decks[chan]
            d.first_beat_sec = fb0 + (pt.x() - x0) * self.wave_view.sec_per_px(self.skin.rhythm, d)
            self.update()
            return
        if self._jog_grab is not None:
            chan, a0, (cx, cy), hold = self._jog_grab
            d = self.engine.decks[chan]
            a1 = math.atan2(pt.y() - cy, pt.x() - cx)
            da = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi     # clockwise = forward
            self._jog_grab = (chan, a1, (cx, cy), hold)
            if d.samples is not None:
                with d.lock:
                    d.pos = float(np.clip(d.pos + da / (2 * math.pi) * JOG_REV_SEC * SAMPLE_RATE,
                                          0.0, len(d.samples) - 1))
                self.update()
            return
        if self._wave_grab is not None:
            # the song follows the mouse: no speed limit, from the start to the very end
            chan, pos0, x0, _ = self._wave_grab
            d = self.engine.decks[chan]
            if d.samples is not None:
                spp = self.wave_view.sec_per_px(self.skin.rhythm, d)
                # the start of the song can be dragged right past the centre line, up to the
                # right edge of the waveform: the deck then plays silence until the song starts
                preroll = spp * self.wave_view.row(self.skin.rhythm).width() / 2.0 * SAMPLE_RATE
                with d.lock:
                    d.pos = float(np.clip(pos0 + (x0 - pt.x()) * spp * SAMPLE_RATE, -preroll, len(d.samples) - 1))
                self.update()
            return
        if self._drag_rhythm:
            dx = pt.x() - self._drag_rhythm_x
            self._drag_rhythm_x = pt.x()
            d = self.engine.decks[self._scratch_chan]
            d.scratching = True
            d.scratch_vel = float(np.clip(-dx * 0.25, -4.0, 4.0))
            self._last_scratch_move = time.monotonic()
            return
        if self._drag_slider is not None:
            s = self._drag_slider
            if s.orientation == "round":
                sens = float(s.fader.sensibility if s.fader else 100)
                val = self._drag_start_val + (self._drag_start_y - pt.y()) / sens
                self._set_slider_value(s, val)
            else:
                self._set_slider_value(s, self._slider_val_from_point(s, pt))
            self.update()
            return

        self._hover_btn = self._hit_button(pt)
        self._hover_slider = self._hit_slider(pt)
        self.update()

    def mousePressEvent(self, event: QMouseEvent):
        pt = event.position().toPoint()

        # Right-click on the waveform: beatgrid / key menu of that deck
        r_ = self.skin.rhythm
        if (event.button() == Qt.MouseButton.RightButton and self.waveform_style == "modern"
                and self.wave_view.in_wave(r_, pt.x(), pt.y())):
            lanes = self.wave_view.lanes(r_)
            self.wave_menu(1 if pt.y() < lanes[2].y() else 2, event.globalPosition().toPoint())
            return

        # Right-click actions (EQ cut, auto-gain, momentary "bend")
        if event.button() == Qt.MouseButton.RightButton:
            # rightclick="bend" = momentary: acts while held, springs back on release
            b = self._hit_button(pt)
            if b and b.action == "magic":
                self.engine.magic_sync(b.chan, align=False)   # right click: BPM only
                self.update()
                return
            if b and b.rightclick == "bend" and b.action.startswith("loop"):
                d = self.engine.decks.get(b.chan)
                if d and d.samples is not None:
                    beats = int(b.action[4:])
                    if d.loop_beats != beats:
                        d.set_loop(beats)
                    self._bend_btn = (b, beats)
                self.update()
                return
            s = self._hit_slider(pt)
            if s and s.rightclick == "bend":
                self._bend_slider = s
                self._bend_restore = self._get_slider_value(s)
                self._drag_slider = s
                self._drag_start_y = pt.y()
                self._drag_start_val = self._bend_restore
                if s.orientation != "round":
                    self._set_slider_value(s, self._slider_val_from_point(s, pt))
                self.update()
                return
            if s:
                d = self.engine.decks.get(s.chan)
                if s.rightclick == "cut" and d:
                    if s.action == "bass":
                        d.kill_bass = not d.kill_bass
                    elif s.action == "medium":
                        d.kill_medium = not d.kill_medium
                    elif s.action == "high":
                        d.kill_high = not d.kill_high
                    d._eq_dirty = True
                elif s.rightclick == "auto" and d and s.action == "gain":
                    d.gain = float(np.clip(0.5 + math.log2(max(d.auto_gain, 0.25)) * 0.25, 0.0, 1.0))
                self.update()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        # 1. Button press
        b = self._hit_button(pt)
        if b:
            self._down_btn = b
            self.update()
            return

        # 2. Slider press
        s = self._hit_slider(pt)
        if s:
            self._drag_slider = s
            self._drag_start_y = pt.y()
            self._drag_start_val = self._get_slider_value(s)
            if s.orientation != "round":
                self._set_slider_value(s, self._slider_val_from_point(s, pt))
            self.update()
            return

        # 3. Rhythm display: scratch (modern view: upper half = deck A, lower half = deck B)
        r = self.skin.rhythm
        if r.x <= pt.x() < r.x + r.w and r.y <= pt.y() < r.y + r.h:
            if self.waveform_style == "modern":
                if not self.wave_view.in_wave(r, pt.x(), pt.y()):
                    return
                lanes = self.wave_view.lanes(r)
                chan = 1 if pt.y() < lanes[2].y() else 2
                d = self.engine.decks[chan]
                if self.panels.opt_scratch == "Disabled" or d.samples is None:
                    return
                if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                    # Ctrl + drag: move the beat grid instead of the song
                    self._grid_grab = (chan, d.first_beat_sec, pt.x())
                    return
                # grab the waveform: the deck holds still while dragged, then carries on
                self._wave_grab = (chan, d.pos, pt.x(), d.scratch_hold)
                d.scratch_hold = True          # hold still while grabbed, even when playing
                d.scratching = True
                d.scratch_vel = 0.0
                return
            else:
                self._scratch_chan = self.active_deck
            if self.panels.opt_scratch == "Disabled":
                return
            self._drag_rhythm = True
            self._drag_rhythm_x = pt.x()
            return

        # 3b. Jog wheel of a skin (<dropzone jog="true">): turn it to move the song like a record
        for dz in self.skin.dropzones:
            if dz.jog and dz.mousecircle and dz.chan in ("1", "2"):
                cx, cy, rr = dz.mousecircle
                if (pt.x() - cx) ** 2 + (pt.y() - cy) ** 2 <= rr * rr:
                    d = self.engine.decks[int(dz.chan)]
                    if d.samples is not None and self.panels.opt_scratch != "Disabled":
                        self._jog_grab = (int(dz.chan), math.atan2(pt.y() - cy, pt.x() - cx), (cx, cy),
                                          d.scratch_hold)
                        d.scratch_hold = True
                        d.scratching = True
                        d.scratch_vel = 0.0
                    return

        # 4. TextZone toggle (<text> <-> <text2>)
        for idx, tz in enumerate(self.skin.textzones):
            if tz.x <= pt.x() < tz.x + tz.w and tz.y <= pt.y() < tz.y + tz.h:
                if tz.text2 is not None:
                    self.textzone_alt[idx] = not self.textzone_alt.get(idx, False)
                    self.update()
                    return

        # 5. Window drag
        self._drag_window_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    @property
    def waveform_style(self) -> str:
        return getattr(self.panels, "opt_waveform", "modern")

    def wheelEvent(self, event):
        """Mouse wheel over the waveforms zooms them in/out."""
        pt = event.position().toPoint()
        r = self.skin.rhythm
        if self.waveform_style == "modern" and self.wave_view.in_wave(r, pt.x(), pt.y()):
            self.wave_view.zoom(event.angleDelta().y() / 120.0)
            self.update()
            event.accept()
            return
        super().wheelEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        pt = event.position().toPoint()
        s = self._hit_slider(pt) if event.button() == Qt.MouseButton.LeftButton else None
        if s and s.dblclick == "reset" and self._hit_button(pt) is None:
            self._set_slider_value(s, 1.0 if s.action == "level" else 0.5)
            self.update()
            return
        # Qt replaces the 2nd press of a fast double click with this event:
        # treat it as a normal press so quick clicks on buttons aren't lost.
        self.mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        pt = event.position().toPoint()
        if event.button() == Qt.MouseButton.RightButton:
            self._end_bend()
            self.update()
            return
        self._drag_window_pos = None
        if self._grid_grab is not None:
            d = self.engine.decks[self._grid_grab[0]]
            self._grid_grab = None
            if d.path and not is_stream_path(d.path):
                self.panels.bpm.set(d.path, d.bpm, manual=True)
            self.trackdb.remember(d)
        if self._jog_grab is not None:
            d = self.engine.decks[self._jog_grab[0]]
            d.scratching = False
            d.scratch_vel = 0.0
            d.scratch_hold = self._jog_grab[3]
            self._jog_grab = None
        if self._wave_grab is not None:
            d = self.engine.decks[self._wave_grab[0]]
            d.scratching = False
            d.scratch_vel = 0.0
            d.scratch_hold = self._wave_grab[3]
            self._wave_grab = None
        if self._drag_rhythm:
            self._drag_rhythm = False
            self.engine.decks[self._scratch_chan].scratching = False
            self.engine.decks[self._scratch_chan].scratch_vel = 0.0
        self._drag_slider = None

        if self._down_btn is not None:
            b = self._down_btn
            self._down_btn = None
            if self._hit_button(pt) is b:
                self._trigger_button(b)
        self.update()

    def _end_bend(self):
        """Releases a momentary right-click 'bend': restore the slider / stop the loop."""
        if self._bend_slider is not None:
            s = self._bend_slider
            self._bend_slider = None
            if self._drag_slider is s:
                self._drag_slider = None
            self._set_slider_value(s, self._bend_restore)
        if self._bend_btn is not None:
            b, beats = self._bend_btn
            self._bend_btn = None
            d = self.engine.decks.get(b.chan)
            if d and d.loop_beats == beats:
                d.set_loop(beats)  # toggles the loop off

    def _trigger_button(self, b: ButtonSpec):
        act = b.action
        if act == "close":
            self.close()
        elif act == "minimize":
            self.showMinimized()
        elif act == "maximize":
            self.showNormal() if self.isMaximized() else self.showMaximized()
        elif act == "mix":
            self.engine.trigger_automix()
        elif act.startswith("menu_"):
            self.show_panel(act)
        else:
            d = self.engine.decks.get(b.chan)
            if not d:
                return
            if act == "play_pause":
                if d.samples is not None:
                    d.playing = not d.playing
            elif act == "stop":
                d.playing = False
                with d.lock:
                    d.pos = d.cue_pos
            elif act == "cue":
                with d.lock:
                    if d.playing:
                        d.playing = False
                        d.pos = d.cue_pos
                    else:
                        d.set_cue_here()
            elif act == "magic":
                # left click: BPM + beat phase, and a paused deck starts right on the beat
                self.engine.magic_sync(b.chan, align=True, start=True)
            elif act == "pitch_reset":
                d.pitch = 0.5
            elif act == "select":
                self.active_deck = b.chan
            elif act.startswith("loop"):
                try:
                    d.set_loop(int(act[4:]))
                except Exception:
                    pass
            elif act in ACTIONS:
                self.execute_action(act, {1: "left", 2: "right"}.get(b.chan, "default"))
            return
        if act in ACTIONS:                      # app-wide actions placed on a skin
            self.execute_action(act)

    # ---------- Drag & Drop (from Browser or Windows Explorer onto Deck 1 / Deck 2) ----------
    def dragEnterEvent(self, event: QDragEnterEvent):
        md = event.mimeData()
        if md.hasUrls() or (md.hasText() and is_stream_path(md.text())):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        md = event.mimeData()
        if md.hasText() and is_stream_path(md.text()):
            path = md.text()                 # a YouTube result
        else:
            urls = md.urls()
            if not urls:
                return
            path = urls[0].toLocalFile()
            if not path.lower().endswith(AUDIO_EXTS):
                return
        pt = event.position().toPoint()
        for dz in self.skin.dropzones:
            hit = False
            if dz.mousecircle:
                cx, cy, r = dz.mousecircle
                hit = (pt.x() - cx) ** 2 + (pt.y() - cy) ** 2 <= r * r
            else:
                hit = dz.x <= pt.x() < dz.x + dz.w and dz.y <= pt.y() < dz.y + dz.h
            if hit:
                if dz.chan == "1":
                    self.load_track_to_deck(path, 1)
                elif dz.chan == "2":
                    self.load_track_to_deck(path, 2)
                elif dz.chan == "playlist" and not is_stream_path(path):
                    self.panels.add_to_playlist(path)
                event.acceptProposedAction()
                return
        # Fallback: left half -> Deck 1, right half -> Deck 2
        self.load_track_to_deck(path, 1 if pt.x() < self.width() // 2 else 2)
        event.acceptProposedAction()

    # ---------- Keyboard Shortcuts (configurable, see shortcuts.py) ----------
    def event(self, ev):
        # 'Info-Burbujas': tooltips for the skin's buttons and sliders, from the language file
        if ev.type() == QEvent.Type.ToolTip:
            if not self.panels.opt_tooltips:
                ev.ignore()
                return True
            pt = ev.pos()
            text = ""
            b = self._hit_button(pt)
            if b and b.action in BUTTON_TOOLTIPS:
                text = self.lang.tooltip("Buttons", BUTTON_TOOLTIPS[b.action], "")
            else:
                s = self._hit_slider(pt)
                if s and s.action in SLIDER_TOOLTIPS:
                    text = self.lang.tooltip("Sliders", SLIDER_TOOLTIPS[s.action], "")
            if text:
                QToolTip.showText(ev.globalPos(), text, self)
            else:
                QToolTip.hideText()
                ev.ignore()
            return True
        return super().event(ev)

    def eventFilter(self, obj, event):
        et = event.type()
        if (et == QEvent.Type.ToolTip and not self.panels.opt_tooltips
                and isinstance(obj, QWidget) and obj.window() is self):
            return True  # 'Info-Burbujas' off: swallow every tooltip in the window
        # Child widgets (track tables, folder tree) take keyboard focus and would
        # otherwise swallow Space/letters/arrows/Tab, so intercept the configured
        # shortcuts application-wide while this window is the active one.
        if et in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) and isinstance(obj, QWidget) and obj.window() is self:
            fw = QApplication.focusWidget()
            if isinstance(fw, (QLineEdit, QAbstractSpinBox)):
                return super().eventFilter(obj, event)
            # Enter loads the selected song only from a song list (or with nothing focused): on a
            # button or any other control it must keep its own meaning.
            if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and fw is not None and fw is not self
                    and not isinstance(fw, QAbstractItemView)):
                return super().eventFilter(obj, event)
            # A held momentary key (e.g. Ctrl+Right bend) must be released by its key alone,
            # even if the modifier was let go first and "Right" now means something else
            b = self._held.get(event.key()) if et == QEvent.Type.KeyRelease else None
            if b is None:
                b = self.shortcuts.lookup(event.key(), event.modifiers())
            if b is not None:
                if not event.isAutoRepeat():
                    self._run_binding(b, pressed=(et == QEvent.Type.KeyPress), key=event.key())
                elif et == QEvent.Type.KeyPress and b.action in ("nudge_back", "nudge_fwd"):
                    self.execute_action(b.action, b.deck, True)   # held arrow keeps nudging
                    self.update()
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event: QKeyEvent):
        if not self._handle_shortcut(event.key(), event.modifiers()):
            super().keyPressEvent(event)

    def _handle_shortcut(self, key, mods=Qt.KeyboardModifier.NoModifier) -> bool:
        b = self.shortcuts.lookup(key, mods)
        if b is None:
            return False
        self._run_binding(b, pressed=True, key=key)
        return True

    def _run_binding(self, b, pressed: bool, key: int):
        if is_momentary(b.action):
            if pressed:
                self._held[key] = b
            else:
                self._held.pop(key, None)
        elif not pressed:
            return
        self.execute_action(b.action, b.deck, pressed)
        self.update()

    def _target_deck(self, target: str) -> int:
        if target == "left":
            return 1
        if target == "right":
            return 2
        if target == "playing":
            d1, d2 = self.engine.decks[1].playing, self.engine.decks[2].playing
            if d1 != d2:
                return 1 if d1 else 2
            return 1 if self.engine.crossfader < 0.5 else 2  # both/none playing: the one on air
        return self.active_deck

    def show_panel(self, menu_action: str):
        idx_map = {"menu_files": 0, "menu_search": 1, "menu_samples": 2,
                   "menu_effects": 3, "menu_record": 4, "menu_config": 5}
        if menu_action in idx_map:
            self.active_menu = menu_action
            t = time.perf_counter()
            self.panels.setCurrentIndex(idx_map[menu_action])
            if _PROFILE:
                _perf(f"show_panel {menu_action}: {(time.perf_counter() - t) * 1000:.0f} ms")

    def execute_action(self, action: str, target: str = "default", pressed: bool = True):
        """Runs one shortcut action (see shortcuts.ACTIONS) on the targeted deck."""
        e = self.engine
        chan = self._target_deck(target)
        d = e.decks[chan]
        beat = 60.0 / max(d.bpm, 40.0) * SAMPLE_RATE
        if action == "pitch_bend_up":
            d.pitch_bend = 0.04 if pressed else 0.0
        elif action == "pitch_bend_down":
            d.pitch_bend = -0.04 if pressed else 0.0
        elif action == "play_pause":
            if d.samples is not None:
                d.playing = not d.playing
        elif action == "play":
            if d.samples is not None:
                d.playing = True
        elif action == "pause":
            d.playing = False
        elif action == "stop":
            d.playing = False
            with d.lock:
                d.pos = d.cue_pos
        elif action == "cue":
            with d.lock:
                if d.playing:
                    d.playing = False
                    d.pos = d.cue_pos
                else:
                    d.set_cue_here()
        elif action == "set_cue":
            d.set_cue_here()
        elif action == "goto_cue":
            with d.lock:
                d.pos = d.cue_pos
        elif action in ("seek_back", "seek_forward") and d.samples is not None:
            with d.lock:
                step = beat if action == "seek_forward" else -beat
                d.pos = float(np.clip(d.pos + step, 0, len(d.samples) - 1))
        elif action == "magic":
            e.magic_sync(chan, align=True, start=True)
        elif action == "siren":
            (e.siren.press if pressed else e.siren.release)()
        elif action.startswith("fxsound_"):
            # a key per sound: picks that mode and plays it while held
            if pressed:
                e.siren.mode = action[8:]
                e.siren.press()
            else:
                e.siren.release()
        elif action == "magic_bpm":
            e.magic_sync(chan, align=False)
        elif action == "sync":
            e.magic_sync(chan, align=True)                    # controller SYNC: BPM + phase
        elif action in ("hotcue1", "hotcue2", "hotcue3", "hotcue4"):
            d.hotcue(int(action[-1]) - 1)
        elif action in ("hotcue_clear1", "hotcue_clear2", "hotcue_clear3", "hotcue_clear4"):
            d.clear_hotcue(int(action[-1]) - 1)
        elif action == "reloop":
            d.reloop()
        elif action in GRID_ACTIONS and d.samples is not None:
            self._grid_action(d, action)
        elif action in ("key_up", "key_down", "key_reset", "key_match") and d.samples is not None:
            if action == "key_match":
                d.key_shift = self._key_match_shift(chan)
            else:
                d.key_shift = 0 if action == "key_reset" else int(max(-6, min(6, d.key_shift + (1 if action == "key_up" else -1))))
        elif action in ("filter_down", "filter_up", "filter_off"):
            # one-knob DJ filter from the keyboard: down = towards low-pass, up = towards high-pass
            cur = d.fx_filter_cutoff if d.fx_filter else 0.5
            v = 0.5 if action == "filter_off" else min(1.0, max(0.0, cur + (0.05 if action == "filter_up" else -0.05)))
            if abs(v - 0.5) < 0.03:
                if d.fx_filter:
                    d.set_effect("filter", False)
            else:
                d.fx_filter_cutoff = v
                if not d.fx_filter:
                    d.set_effect("filter", True)
        elif action == "quantize_toggle":
            self.panels._cyc_quantize()
        elif action in ("pad1", "pad2", "pad3", "pad4"):
            self._pad(chan, int(action[-1]) - 1)
        elif action.startswith("padmode_") and action[8:] in PAD_MODES:
            self.pad_mode[chan] = action[8:]
        elif action == "pfl":
            e.pfl_chan = None if e.pfl_chan == chan else chan  # headphone pre-listen of this deck
        elif action in ("nudge_back", "nudge_fwd"):
            # fine adjustment: playing = slight bend while held; paused = move 10 ms per press
            sign = 1.0 if action == "nudge_fwd" else -1.0
            if not pressed:
                d.pitch_bend = 0.0
            elif d.playing:
                d.pitch_bend = sign * NUDGE_BEND
            elif d.samples is not None:
                with d.lock:
                    d.pos = float(np.clip(d.pos + sign * NUDGE_STEP_SEC * SAMPLE_RATE, 0.0, len(d.samples) - 1))
        elif action == "pitch_up":
            d.pitch = min(1.0, d.pitch + 0.0125)
        elif action == "pitch_down":
            d.pitch = max(0.0, d.pitch - 0.0125)
        elif action == "pitch_reset":
            d.pitch = 0.5
        elif action in ("loop1", "loop2", "loop4", "loop8"):
            d.set_loop(int(action[4:]))
        elif action == "loop_off":
            d.loop_beats = 0
        elif action == "beat_jump_back":
            d.beat_jump(-1)
        elif action == "beat_jump_fwd":
            d.beat_jump(1)
        elif action == "beat_jump_back4":
            d.beat_jump(-4)
        elif action == "beat_jump_fwd4":
            d.beat_jump(4)
        elif action == "slip_toggle":
            d.slip = not d.slip
        elif action in ("effect1", "effect2", "effect3"):
            col = self.panels.fx_cols[(chan - 1) * 3 + int(action[-1]) - 1]
            col._toggle()
        elif action in ("kill_bass", "kill_medium", "kill_high"):
            attr = action
            setattr(d, attr, not getattr(d, attr))
            d._eq_dirty = True
        elif action == "eq_reset":
            d.bass = d.medium = d.high = 0.5
            d.kill_bass = d.kill_medium = d.kill_high = False
            d._eq_dirty = True
        elif action in ("stem_vocals", "stem_drums", "stem_bass", "stem_other"):
            d.toggle_stem(action[5:])
        elif action in ("stem_acapella", "stem_instrumental", "stem_reset"):
            for k in d.stem_on:
                d.set_stem(k, action == "stem_reset" or (k == "vocals") == (action == "stem_acapella"))
        elif action == "level_up":
            d.level = min(1.0, d.level + 0.05)
        elif action == "level_down":
            d.level = max(0.0, d.level - 0.05)
        elif action == "crossfader_left":
            e.automix_active = False
            e.crossfader = max(0.0, e.crossfader - 0.05)
        elif action == "crossfader_right":
            e.automix_active = False
            e.crossfader = min(1.0, e.crossfader + 0.05)
        elif action == "crossfader_center":
            e.automix_active = False
            e.crossfader = 0.5
        elif action == "mix_now":
            e.trigger_automix()
        elif action == "mic_toggle":
            self.panels.toggle_mic()
        elif action == "automix_playlist":
            self.set_automix(not self.automix_on)
        elif action == "select_toggle":
            self.active_deck = 2 if self.active_deck == 1 else 1
        elif action == "select_left":
            self.active_deck = 1
        elif action == "select_right":
            self.active_deck = 2
        elif action == "load_selected":
            path = self.panels.selected_track()
            if path:
                self.load_track_to_deck(path, chan)
        elif action == "add_playlist":
            path = self.panels.selected_track()
            if path:
                self.panels.add_to_playlist(path)
        elif action.startswith("sample"):
            idx = int(action[6:]) - 1
            strip = self.panels.sample_strips[idx]
            self.panels._play_sample(idx, strip.volume)
        elif action == "record":
            if e.recording or e.rec_waiting:
                self.panels._stop_rec()
            else:
                self.panels._start_rec()
        elif action == "record_split":
            e.split_recording()
        elif action.startswith("panel_"):
            self.show_panel("menu_" + action[6:])
        elif action == "minimize":
            self.showMinimized()
        elif action == "close":
            self.close()


def _another_instance_running() -> bool:
    """Single-instance guard ('Multi Instancia' off): wakes the running window instead."""
    if QSettings(SETTINGS_ORG, SETTINGS_APP).value("multi_instance", False, bool):
        return False
    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_SERVER)
    if not sock.waitForConnected(300):
        return False
    sock.write(b"raise")
    sock.waitForBytesWritten(300)
    sock.disconnectFromServer()
    return True


def _selftest(app) -> int:
    """`AITOMIX.exe --selftest`: headless smoke test of a build (used by installer/build.ps1).

    Opens the main window off-screen with the real sound card, plays the demo
    tracks muted for a moment and writes a report to %TEMP%\\aitomix_selftest.txt.
    """
    report = []
    code = 1
    try:
        win = AtomixMP3Window(assets_dir(), selftest=True)
        e = win.engine
        mix = e.mix_block
        frames = [0]

        def muted(n):
            frames[0] += n
            return mix(n) * 0.0
        e.mix_block = muted
        for d in e.decks.values():
            d.playing = d.samples is not None
        t0 = time.time()
        while time.time() - t0 < 2.0:
            app.processEvents()
            time.sleep(0.01)
        # AI stems in the worker process (proves onnxruntime + model + freeze_support in the build)
        from stems import demucs_available
        ai_ok = None
        if demucs_available():
            t1 = time.time()
            while time.time() - t1 < 180 and e.decks[1].stem_source != "ai":
                app.processEvents()
                time.sleep(0.05)
            ai_ok = e.decks[1].stem_source == "ai"
            slow = ""
            if not ai_ok and win.stems.provider and not win.stems.last_error:
                # onnxruntime + model + worker process all came up; the song is just slow to separate
                # (e.g. DirectML on an integrated GPU). That proves the build; don't fail on speed.
                ai_ok = True
                slow = f", still separating ({max(e.decks[1].stem_progress, 0.0):.0%})"
            stems_info = (f"{e.decks[1].stem_source} in {time.time() - t1:.1f} s "
                          f"({win.stems.provider}, {win.stems.device}){slow}")
        else:
            stems_info = f"{e.decks[1].stem_source} (no AI model)"
        checks = {
            "version": __version__,
            "assets": os.path.isdir(assets_dir()),
            "decks_loaded": all(d.samples is not None for d in e.decks.values()),
            "bpm": [round(d.bpm, 2) for d in e.decks.values()],
            "audio_frames_2s": frames[0],
            "audio_running": frames[0] > 44100,
            "latency_ms": round(e.output_latency_ms, 1),
            "shortcuts": len(win.shortcuts.bindings),
            "languages": len(win.panels.language_files()),
            "last_error": e.last_error,
            "stems": stems_info,
            "stems_error": win.stems.last_error,
            "icon": not app.windowIcon().isNull(),
        }
        # YouTube source: yt-dlp and its YouTube extractor must be in the bundle (no network needed)
        try:
            ytm = youtube._ytdlp()
            importlib.import_module("yt_dlp.extractor.youtube")
            checks["youtube"] = f"yt-dlp {ytm.version.__version__}"
            yt_ok = True
        except Exception as ex:
            checks["youtube"] = f"missing ({ex})"
            yt_ok = False
        report = [f"{k}: {v}" for k, v in checks.items()]
        code = 0 if (checks["assets"] and checks["decks_loaded"] and checks["audio_running"] and ai_ok is not False
                     and yt_ok) else 1
        win.panels.opt_security = "None"
        win.close()
    except Exception:  # report, never hang
        import traceback
        report.append(traceback.format_exc())
    report.insert(0, "OK" if code == 0 else "FAILED")
    with open(os.path.join(os.environ.get("TEMP", "."), "aitomix_selftest.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")
    return code


def _set_app_icon(app):
    """AITOMIX icon on the window and in the Windows taskbar (its own taskbar group, also
    when run from source, where Windows would otherwise show it as 'python')."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AITOMIX.DJ")
        except (AttributeError, OSError):
            pass
    ico = os.path.join(assets_dir(), "aitomix.ico")
    if os.path.isfile(ico):
        from PySide6.QtGui import QIcon
        app.setWindowIcon(QIcon(ico))


def _fit_to_screen():
    """The skins are fixed-size bitmaps (up to 1000x732): on a small / low-resolution screen the
    window would be cut off at the bottom. Scale the whole UI down (before QApplication exists)
    so the biggest skin fits the screen's work area. Windows only; a user-set QT_SCALE_FACTOR wins."""
    if sys.platform != "win32" or os.environ.get("QT_SCALE_FACTOR"):
        return
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        rc = wintypes.RECT()
        if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0):   # SPI_GETWORKAREA
            return
        try:
            scale = max(1.0, user32.GetDpiForSystem() / 96.0)   # 96 when the process is DPI-unaware
        except (AttributeError, OSError):
            scale = 1.0
        avail_w = (rc.right - rc.left) / scale - 16             # window borders
        avail_h = (rc.bottom - rc.top) / scale - 40             # title bar + borders
        sw = sh = 0
        skins = os.path.join(assets_dir(), "Skins")
        for name in os.listdir(skins):
            if name.lower().endswith(".xml"):
                with open(os.path.join(skins, name), encoding="utf-8", errors="ignore") as f:
                    m = re.search(r'<AtomixSkin[^>]*\bwidth="(\d+)"[^>]*\bheight="(\d+)"', f.read(600))
                if m:
                    sw, sh = max(sw, int(m.group(1))), max(sh, int(m.group(2)))
        if sw and sh:
            f = min(1.0, avail_w / sw, avail_h / sh)
            if f < 0.99:
                os.environ["QT_SCALE_FACTOR"] = f"{max(f, 0.5):.3f}"
    except Exception:
        pass


def main():
    if "--selftest" in sys.argv:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        app = QApplication(sys.argv)
        _set_app_icon(app)
        sys.exit(_selftest(app))
    _fit_to_screen()
    # scipy.signal es lo mas pesado de importar (~0,4 s): lo cargamos en segundo plano
    # para que la ventana salga antes; estara listo mucho antes de que suene nada.
    threading.Thread(target=preload_scipy, name="preload-scipy", daemon=True).start()
    _perf("imports done, creating QApplication")
    app = QApplication(sys.argv)
    _set_app_icon(app)
    _perf("QApplication ready")
    if _another_instance_running():
        lang_path = QSettings(SETTINGS_ORG, SETTINGS_APP).value("language", "", str)
        if lang_path and not os.path.isabs(lang_path):
            lang_path = os.path.join(assets_dir(), lang_path)
        lang = LanguagePack(lang_path if lang_path and os.path.isfile(lang_path)
                            else os.path.join(assets_dir(), "Languages", "Spanish.xml"))
        QMessageBox.information(None, "AtomixMP3", lang.get(
            "Others", "MultiInstance",
            "Es necesario activar la opción Multi-Instancia en el panel de opciones de atomixmp3 "
            "si se desean abrir varias ventanas de AtomixMP3 a la vez"))
        return
    win = AtomixMP3Window(assets_dir())
    win.async_loads = True            # the real app never freezes while a song loads
    _perf("window built")
    win.show()
    QTimer.singleShot(0, lambda: _perf("window visible, event loop running"))

    # Let a second launch bring this window to the front
    server = QLocalServer(win)
    QLocalServer.removeServer(INSTANCE_SERVER)
    server.listen(INSTANCE_SERVER)

    def _raise():
        conn = server.nextPendingConnection()
        if conn is not None:
            conn.deleteLater()
        win.showNormal()
        win.raise_()
        win.activateWindow()

    server.newConnection.connect(_raise)
    if updates_enabled():
        QTimer.singleShot(4000, lambda: win.check_updates(manual=False))
    sys.exit(app.exec())


if __name__ == "__main__":
    # The AI-stems worker is a child process: in the frozen .exe this runs it and exits
    import multiprocessing
    multiprocessing.freeze_support()
    main()
