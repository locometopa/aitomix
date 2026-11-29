"""MIDI DJ controllers (Windows WinMM through ctypes: no extra packages).

A controller profile (assets/Controllers/*.json) lists its controls: the MIDI message
each one sends and what it does in AITOMIX. The first profile whose "match" text is in
a connected MIDI device's name is used. Controls can be re-learnt in Opciones ->
Controlador MIDI... (stored in %APPDATA%\\AITOMIX\\controllers\\<profile>.json).

Control kinds:
  button  note/CC, pressed when value > 0 (note-off = released)
  abs     absolute 0..127 (faders, knobs)
  rel     relative encoder: 1..63 forward, 65..127 backward (browse knob)
  jog     relative jog wheel (same encoding): nudge / search / scratch
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import time

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from paths import assets_dir, user_data_dir

NOTE_ON, NOTE_OFF, CC = 0x90, 0x80, 0xB0
JOG_TICKS_PER_REV = 340          # ticks per jog revolution (as in the Mixxx mapping)
JOG_REV_SEC = 1.8                # one revolution = 1.8 s of song (a 33 rpm record)
JOG_BEND_PER_TICK = 0.01         # playing, jog edge: +-1 % speed per tick of a message
JOG_BEND_MAX = 0.08
JOG_IDLE_SEC = 0.06              # no jog message for this long: bend / scratch ends
LOOP_PAD_BEATS = (1, 2, 4, 8)


def _decode_rel(value: int) -> int:
    return value if value < 0x40 else value - 0x80


def msg_text(kind: str, status: int, num: int) -> str:
    """'Nota canal 1 · 0x00' style text of a message (for the dialog)."""
    if kind == "note":
        return f"Note ch{(status & 0x0F) + 1} 0x{num:02X}"
    return f"CC ch{(status & 0x0F) + 1} 0x{num:02X}"


# ---------------------------------------------------------------- WinMM backend
class WinMMBackend:
    """Lists and opens MIDI ports through winmm.dll."""

    CALLBACK_FUNCTION = 0x00030000
    MIM_DATA = 0x3C3

    def __init__(self):
        from ctypes import wintypes
        self._w = wintypes
        self.dll = ctypes.WinDLL("winmm")

        class MIDIINCAPSW(ctypes.Structure):
            _fields_ = [("wMid", wintypes.WORD), ("wPid", wintypes.WORD), ("vDriverVersion", wintypes.UINT),
                        ("szPname", wintypes.WCHAR * 32), ("dwSupport", wintypes.DWORD)]

        class MIDIOUTCAPSW(ctypes.Structure):
            _fields_ = [("wMid", wintypes.WORD), ("wPid", wintypes.WORD), ("vDriverVersion", wintypes.UINT),
                        ("szPname", wintypes.WCHAR * 32), ("wTechnology", wintypes.WORD),
                        ("wVoices", wintypes.WORD), ("wNotes", wintypes.WORD),
                        ("wChannelMask", wintypes.WORD), ("dwSupport", wintypes.DWORD)]

        self._in_caps, self._out_caps = MIDIINCAPSW, MIDIOUTCAPSW
        self._proc_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.UINT, ctypes.c_size_t,
                                             ctypes.c_size_t, ctypes.c_size_t)
        d = self.dll
        d.midiInOpen.argtypes = [ctypes.POINTER(wintypes.HANDLE), wintypes.UINT, ctypes.c_size_t,
                                 ctypes.c_size_t, wintypes.DWORD]
        d.midiOutOpen.argtypes = [ctypes.POINTER(wintypes.HANDLE), wintypes.UINT, ctypes.c_size_t,
                                  ctypes.c_size_t, wintypes.DWORD]
        d.midiOutShortMsg.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        for fn in ("midiInStart", "midiInStop", "midiInReset", "midiInClose", "midiOutReset", "midiOutClose"):
            getattr(d, fn).argtypes = [wintypes.HANDLE]

    def list_inputs(self) -> list[str]:
        out = []
        for i in range(self.dll.midiInGetNumDevs()):
            caps = self._in_caps()
            if self.dll.midiInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                out.append(caps.szPname)
        return out

    def list_outputs(self) -> list[str]:
        out = []
        for i in range(self.dll.midiOutGetNumDevs()):
            caps = self._out_caps()
            if self.dll.midiOutGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                out.append(caps.szPname)
        return out

    def open_input(self, index: int, on_message):
        """on_message(status, data1, data2) is called on a WinMM thread: keep it short."""
        def proc(handle, msg, instance, p1, p2):
            if msg == self.MIM_DATA:
                on_message(p1 & 0xFF, (p1 >> 8) & 0x7F, (p1 >> 16) & 0x7F)

        cb = self._proc_type(proc)
        h = self._w.HANDLE()
        if self.dll.midiInOpen(ctypes.byref(h), index, ctypes.cast(cb, ctypes.c_void_p).value or 0, 0,
                               self.CALLBACK_FUNCTION) != 0:
            raise OSError(f"midiInOpen({index}) failed")
        self.dll.midiInStart(h)
        backend = self

        class _In:
            callback = cb            # keep the ctypes callback alive

            def close(self):
                backend.dll.midiInStop(h)
                backend.dll.midiInReset(h)
                backend.dll.midiInClose(h)

        return _In()

    def open_output(self, index: int):
        h = self._w.HANDLE()
        if self.dll.midiOutOpen(ctypes.byref(h), index, 0, 0, 0) != 0:
            raise OSError(f"midiOutOpen({index}) failed")
        backend = self

        class _Out:
            def send(self, status: int, d1: int, d2: int):
                backend.dll.midiOutShortMsg(h, (status & 0xFF) | ((d1 & 0x7F) << 8) | ((d2 & 0x7F) << 16))

            def close(self):
                backend.dll.midiOutReset(h)
                backend.dll.midiOutClose(h)

        return _Out()


# ---------------------------------------------------------------- profiles
def profiles_dir() -> str:
    return os.path.join(assets_dir(), "Controllers")


def overrides_dir() -> str:
    return os.path.join(user_data_dir(), "controllers")


class Profile:
    def __init__(self, data: dict, file: str = ""):
        self.file = file
        self.name = data.get("name", "MIDI")
        self.match = [m.lower() for m in data.get("match", [])]
        self.init = [tuple(m) for m in data.get("init", [])]
        self.led_on = int(data.get("led_on", 0x7F))
        self.led_off = int(data.get("led_off", 0x00))
        self.pad_modes = dict(data.get("pad_modes", {}))      # mode -> note of its button
        self.controls: list[dict] = [dict(c) for c in data.get("controls", [])]
        self.defaults = {c["id"]: (c.get("type"), c.get("status"), c.get("num")) for c in self.controls}
        self._index()

    def _index(self):
        self.by_msg = {}
        for c in self.controls:
            if c.get("type") in ("note", "cc") and c.get("status") is not None and c.get("num") is not None:
                self.by_msg[(c["type"], int(c["status"]) & 0x0F, int(c["num"]))] = c

    def control(self, cid: str) -> dict | None:
        return next((c for c in self.controls if c["id"] == cid), None)

    def assign(self, cid: str, kind: str | None, status: int | None, num: int | None):
        c = self.control(cid)
        if c is None:
            return
        # one message drives one control: learning it again moves it here
        for other in self.controls:
            if other is not c and other.get("type") == kind and other.get("num") == num and \
                    other.get("status") is not None and status is not None and \
                    (int(other["status"]) & 0x0F) == (status & 0x0F):
                other["type"] = other["status"] = other["num"] = None
        c["type"], c["status"], c["num"] = kind, status, num
        self._index()

    def overrides(self) -> dict:
        return {c["id"]: [c.get("type"), c.get("status"), c.get("num")] for c in self.controls
                if (c.get("type"), c.get("status"), c.get("num")) != self.defaults.get(c["id"])}

    def apply_overrides(self, ov: dict):
        for cid, (kind, status, num) in ov.items():
            c = self.control(cid)
            if c is not None:
                c["type"], c["status"], c["num"] = kind, status, num
        self._index()

    def reset(self):
        for c in self.controls:
            c["type"], c["status"], c["num"] = self.defaults[c["id"]]
        self._index()

    def override_file(self) -> str:
        return os.path.join(overrides_dir(), os.path.basename(self.file) or "controller.json")

    def save_overrides(self):
        try:
            os.makedirs(overrides_dir(), exist_ok=True)
            with open(self.override_file(), "w", encoding="utf-8") as f:
                json.dump({"controls": self.overrides()}, f, indent=1)
        except OSError:
            pass

    def load_overrides(self):
        try:
            with open(self.override_file(), encoding="utf-8") as f:
                self.apply_overrides(json.load(f).get("controls", {}))
        except (OSError, ValueError, TypeError):
            pass


def load_profiles(folder: str | None = None) -> list[Profile]:
    folder = folder or profiles_dir()
    out = []
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            if name.lower().endswith(".json"):
                try:
                    with open(os.path.join(folder, name), encoding="utf-8") as f:
                        p = Profile(json.load(f), os.path.join(folder, name))
                    p.load_overrides()
                    out.append(p)
                except (OSError, ValueError, KeyError):
                    pass
    return out


# ---------------------------------------------------------------- controller
class MidiController(QObject):
    """Connects to a known controller, turns its messages into AITOMIX actions and keeps
    its LEDs in step with the app. `app` is the main window (execute_action, engine...)."""

    changed = Signal()                 # connection / last message changed (dialog)
    learnt = Signal(str)               # control id that was just learnt

    def __init__(self, app, backend=None, profiles: list[Profile] | None = None, parent=None):
        super().__init__(parent)
        self.app = app
        self.engine = app.engine
        self.backend = backend
        if self.backend is None:
            try:
                self.backend = WinMMBackend()
            except (OSError, AttributeError):
                self.backend = None
        self.profiles = profiles if profiles is not None else load_profiles()
        self.profile: Profile | None = None
        self.port_name = ""
        self._in = self._out = None
        self._queue: "queue.Queue[tuple]" = queue.Queue()
        self.pad_mode = {1: "hotcue", 2: "hotcue"}
        self.scratch_mode = {1: False, 2: False}
        self._jog_last = {1: 0.0, 2: 0.0}
        self._jog_active = {1: None, 2: None}      # None / "bend" / "scratch"
        self._leds: dict[tuple, int] = {}
        self.last_message = ""
        self.learn_id: str | None = None
        self.enabled = True
        self._poll = QTimer(self)
        self._poll.timeout.connect(self.process)
        self._poll.start(5)
        self._scan = QTimer(self)
        self._scan.timeout.connect(self.scan)
        self._scan.start(3000)
        self._led_timer = QTimer(self)
        self._led_timer.timeout.connect(self.update_leds)
        self._led_timer.start(100)

    # ----- connection -----
    @property
    def connected(self) -> bool:
        return self._in is not None

    def inputs(self) -> list[str]:
        try:
            return self.backend.list_inputs() if self.backend else []
        except OSError:
            return []

    def scan(self):
        """Connects to the first known controller; notices when it is unplugged."""
        if not self.enabled or self.backend is None:
            return
        names = self.inputs()
        if self.connected:
            if self.port_name not in names:
                self.disconnect()
            return
        for i, name in enumerate(names):
            prof = next((p for p in self.profiles if any(m in name.lower() for m in p.match)), None)
            if prof is not None:
                self.connect(i, name, prof)
                return

    def connect(self, index: int, name: str, profile: Profile):
        self.disconnect()
        try:
            self._in = self.backend.open_input(index, lambda s, a, b: self._queue.put((s, a, b)))
        except OSError:
            self._in = None
            return
        self.port_name, self.profile = name, profile
        try:
            outs = self.backend.list_outputs()
            j = next((k for k, n in enumerate(outs) if n == name or any(m in n.lower() for m in profile.match)), None)
            self._out = self.backend.open_output(j) if j is not None else None
        except OSError:
            self._out = None
        for msg in profile.init:
            self._send(*msg)
        self._leds.clear()
        for chan in (1, 2):
            self._set_pad_mode(chan, self.pad_mode[chan])
        self.update_leds()
        self.changed.emit()

    def disconnect(self):
        for h in (self._in, self._out):
            if h is not None:
                try:
                    h.close()
                except OSError:
                    pass
        self._in = self._out = None
        self.port_name = ""
        self.changed.emit()

    def close(self):
        self.enabled = False
        for t in (self._poll, self._scan, self._led_timer):
            t.stop()
        if self._out is not None:          # LEDs dim when the app closes
            for (st, num), _v in list(self._leds.items()):
                self._send(st, num, 0)
        self.disconnect()

    def _send(self, status: int, d1: int, d2: int):
        if self._out is not None:
            try:
                self._out.send(status, d1, d2)
            except OSError:
                pass

    # ----- input -----
    def feed(self, status: int, d1: int, d2: int):
        """Entry point for one MIDI message (the WinMM thread queues; tests call this)."""
        self._queue.put((status, d1, d2))
        self.process()

    def process(self):
        now = time.monotonic()
        while True:
            try:
                status, d1, d2 = self._queue.get_nowait()
            except queue.Empty:
                break
            self._handle(status, d1, d2)
        for chan in (1, 2):                 # jog stopped moving
            if self._jog_active[chan] and now - self._jog_last[chan] > JOG_IDLE_SEC:
                d = self.engine.decks[chan]
                if self._jog_active[chan] == "scratch":
                    d.scratch_vel = 0.0
                    d.scratching = False
                else:
                    d.pitch_bend = 0.0
                self._jog_active[chan] = None

    def _handle(self, status: int, d1: int, d2: int):
        kind_nib = status & 0xF0
        if kind_nib in (NOTE_ON, NOTE_OFF):
            kind, value = "note", (d2 if kind_nib == NOTE_ON else 0)
            status = NOTE_ON | (status & 0x0F)
        elif kind_nib == CC:
            kind, value = "cc", d2
        else:
            return
        text = msg_text(kind, status, d1) + f" = {value}"
        if self.learn_id is not None and self.profile is not None and (kind == "cc" or value > 0):
            cid, self.learn_id = self.learn_id, None
            self.profile.assign(cid, kind, status, d1)
            self.profile.save_overrides()
            self.last_message = text
            self.learnt.emit(cid)
            self.changed.emit()
            return
        c = self.profile.by_msg.get((kind, status & 0x0F, d1)) if self.profile else None
        self.last_message = text + (f"  →  {c.get('label', c['id'])}" if c else "")
        self.changed.emit()
        if c is not None:
            self.dispatch(c, value)

    # ----- actions -----
    def dispatch(self, c: dict, value: int):
        a, chan = c.get("action", ""), int(c.get("deck", 0) or 0)
        kind = c.get("kind", "button")
        e = self.engine
        d = e.decks.get(chan) if chan else None
        if kind == "abs":
            v = value / 127.0
            if abs(value - 64) <= 1 and c.get("center", False):
                v = 0.5
            self._absolute(a, d, v, c)
        elif kind == "rel":
            step = _decode_rel(value)
            if a == "browse" and step:
                self.app.panels.move_selection(1 if step > 0 else -1)
        elif kind == "jog" and d is not None:
            self._jog(chan, d, _decode_rel(value))
        elif value > 0:                     # buttons act on press
            self._button(a, chan, c)
        self.app.update()

    def _absolute(self, a: str, d, v: float, c: dict):
        e = self.engine
        if c.get("invert"):
            v = 1.0 - v
        if d is not None:
            if a == "pitch":
                d.pitch = v
            elif a == "volume":
                d.level = v
            elif a == "gain":
                d.gain = v
            elif a in ("high", "medium", "bass"):
                setattr(d, a, v)
                setattr(d, "kill_" + a, False)
                d._eq_dirty = True
            elif a == "filter":            # centre = off, left = low-pass, right = high-pass
                if abs(v - 0.5) < 0.03:
                    if d.fx_filter:
                        d.set_effect("filter", False)
                else:
                    d.fx_filter_cutoff = v
                    if not d.fx_filter:
                        d.set_effect("filter", True)
        elif a == "crossfader":
            e.crossfader = v
        elif a == "master":
            e.master_gain = v
        elif a == "head_gain":
            e.cue_volume = v * 1.5
        elif a == "cue_mix":
            e.cue_mix = v

    def _button(self, a: str, chan: int, c: dict):
        w = self.app
        target = {1: "left", 2: "right"}.get(chan, "default")
        if a.startswith("pad") and a[3:].isdigit() and chan:
            self._pad(chan, int(a[3:]) - 1)
        elif a.startswith("padmode_") and chan:
            self._set_pad_mode(chan, a[8:])
        elif a == "scratch_toggle" and chan:
            self.scratch_mode[chan] = not self.scratch_mode[chan]
        elif a == "load":
            path = w.panels.selected_track()
            if path:
                w.load_track_to_deck(path, chan)
        elif a == "browse_load":
            path = w.panels.selected_track()
            if path:
                w.load_track_to_deck(path, 0)
        elif a:
            w.execute_action(a, target, True)

    def _pad(self, chan: int, i: int):
        w = self.app
        target = "left" if chan == 1 else "right"
        mode = self.pad_mode[chan]
        if mode == "hotcue":
            w.execute_action(f"hotcue{i + 1}", target)
        elif mode == "loop":
            w.execute_action(f"loop{LOOP_PAD_BEATS[i]}", target)
        elif mode == "sample":
            w.execute_action(f"sample{(chan - 1) * 4 + i + 1}", target)
        elif mode == "effect":
            if i < 3:
                w.execute_action(f"effect{i + 1}", target)
            else:
                w.execute_action("stem_vocals", target)

    def _set_pad_mode(self, chan: int, mode: str):
        if mode not in ("hotcue", "loop", "sample", "effect"):
            return
        self.pad_mode[chan] = mode
        self.changed.emit()

    def _jog(self, chan: int, d, ticks: int):
        if not ticks or d.samples is None:
            return
        now = time.monotonic()
        dt = min(0.05, max(0.004, now - self._jog_last[chan]))
        self._jog_last[chan] = now
        if self.scratch_mode[chan]:
            d.scratching = True
            d.scratch_vel = float(np.clip(ticks / (dt * JOG_TICKS_PER_REV / JOG_REV_SEC), -4.0, 4.0))
            self._jog_active[chan] = "scratch"
        elif d.playing:
            d.pitch_bend = float(np.clip(ticks * JOG_BEND_PER_TICK, -JOG_BEND_MAX, JOG_BEND_MAX))
            self._jog_active[chan] = "bend"
        else:                               # paused: move through the song like a record
            from audio_engine import SAMPLE_RATE
            with d.lock:
                d.pos = float(np.clip(d.pos + ticks * JOG_REV_SEC / JOG_TICKS_PER_REV * SAMPLE_RATE,
                                      0.0, len(d.samples) - 1))

    # ----- LEDs -----
    def led_states(self) -> dict[tuple, bool]:
        """(status, note) -> lit, for every control with a LED."""
        if self.profile is None:
            return {}
        e = self.engine
        out = {}
        for c in self.profile.controls:
            if not c.get("led") or c.get("type") != "note" or c.get("num") is None:
                continue
            a, chan = c.get("action", ""), int(c.get("deck", 0) or 0)
            d = e.decks.get(chan)
            lit = False
            if d is not None:
                if a == "play_pause":
                    lit = d.playing
                elif a == "cue":
                    lit = d.samples is not None and not d.playing
                elif a in ("sync", "magic"):
                    o = e.decks[2 if chan == 1 else 1]
                    lit = (d.samples is not None and o.samples is not None and d.bpm > 0 and o.bpm > 0 and
                           abs(d.effective_bpm(e.pitch_range) - o.effective_bpm(e.pitch_range)) < 0.05)
                elif a == "pfl":
                    lit = e.pfl_chan == chan
                elif a == "scratch_toggle":
                    lit = self.scratch_mode[chan]
                elif a.startswith("padmode_"):
                    lit = self.pad_mode[chan] == a[8:]
                elif a.startswith("pad") and a[3:].isdigit():
                    lit = self._pad_lit(chan, d, int(a[3:]) - 1)
            out[(int(c["status"]), int(c["num"]))] = lit
        return out

    def _pad_lit(self, chan: int, d, i: int) -> bool:
        mode = self.pad_mode[chan]
        if mode == "hotcue":
            return d.hotcues[i] is not None
        if mode == "loop":
            return d.loop_beats == LOOP_PAD_BEATS[i]
        if mode == "sample":
            return self.engine.sample_levels[(chan - 1) * 4 + i] > 0.02
        if mode == "effect":
            if i < 3:
                units = [u for u in getattr(self.app.panels, "fx_cols", []) if u.chan == chan]
                return i < len(units) and units[i].is_on()
            return not d.stem_on.get("vocals", True)
        return False

    def update_leds(self):
        if self._out is None or self.profile is None:
            return
        for (status, num), lit in self.led_states().items():
            v = self.profile.led_on if lit else self.profile.led_off
            if self._leds.get((status, num)) != v:
                self._leds[(status, num)] = v
                self._send(status, num, v)


# ---------------------------------------------------------------- dialog
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel,  # noqa: E402
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

_TXT = {
    "title": ("Controlador MIDI", "MIDI controller"),
    "none": ("Ningún controlador conocido conectado.", "No known controller connected."),
    "devices": ("Dispositivos MIDI: %s", "MIDI devices: %s"),
    "nodevices": ("No hay dispositivos MIDI.", "No MIDI devices."),
    "connected": ("Conectado: %s  (perfil %s)", "Connected: %s  (profile %s)"),
    "last": ("Último mensaje: %s", "Last message: %s"),
    "control": ("Control", "Control"), "message": ("Mensaje MIDI", "MIDI message"),
    "learn": ("Aprender", "Learn"), "clear": ("Quitar", "Clear"), "reset": ("Restablecer todo", "Reset all"),
    "close": ("Cerrar", "Close"),
    "learning": ("Mueve o pulsa en el controlador: %s", "Move or press on the controller: %s"),
    "unset": ("(sin asignar)", "(not set)"),
    "pads": ("Pads: %s", "Pads: %s"),
}


def _t(lang, key):
    es, en = _TXT[key]
    return es if getattr(lang, "lang_name", "Español") == "Español" else en


class MidiDialog(QDialog):
    def __init__(self, ctrl: MidiController, lang, parent=None):
        super().__init__(parent)
        self.ctrl, self.lang = ctrl, lang
        self.setWindowTitle(_t(lang, "title"))
        self.resize(560, 520)
        lay = QVBoxLayout(self)
        self.lbl_dev = QLabel()
        self.lbl_dev.setWordWrap(True)
        self.lbl_last = QLabel()
        self.lbl_learn = QLabel()
        self.lbl_learn.setStyleSheet("color: #C06000; font-weight: bold;")
        lay.addWidget(self.lbl_dev)
        lay.addWidget(self.lbl_last)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([_t(lang, "control"), _t(lang, "message")])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 170)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.cellDoubleClicked.connect(lambda r, c: self._learn())
        lay.addWidget(self.table, 1)
        lay.addWidget(self.lbl_learn)
        row = QHBoxLayout()
        for key, fn in (("learn", self._learn), ("clear", self._clear), ("reset", self._reset)):
            b = QPushButton(_t(lang, key))
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        b = QPushButton(_t(lang, "close"))
        b.clicked.connect(self.accept)
        row.addWidget(b)
        lay.addLayout(row)
        ctrl.changed.connect(self._refresh_status)
        ctrl.learnt.connect(self._on_learnt)
        self._fill()
        self._refresh_status()

    def _on_learnt(self, _cid: str):
        self._fill()

    def _fill(self):
        p = self.ctrl.profile or (self.ctrl.profiles[0] if self.ctrl.profiles else None)
        self._profile = p
        controls = p.controls if p else []
        self.table.setRowCount(len(controls))
        for r, c in enumerate(controls):
            it = QTableWidgetItem(c.get("label", c["id"]))
            it.setData(Qt.ItemDataRole.UserRole, c["id"])
            self.table.setItem(r, 0, it)
            if c.get("type") and c.get("num") is not None and c.get("status") is not None:
                msg = msg_text(c["type"], int(c["status"]), int(c["num"]))
            else:
                msg = _t(self.lang, "unset")
            self.table.setItem(r, 1, QTableWidgetItem(msg))
        self.lbl_learn.setText("")

    def _refresh_status(self):
        c = self.ctrl
        if c.connected and c.profile:
            txt = _t(self.lang, "connected") % (c.port_name, c.profile.name)
            modes = {"hotcue": "Hot Cue", "loop": "Loop", "sample": "Sample", "effect": "Effect"}
            txt += "\n" + _t(self.lang, "pads") % f"A {modes[c.pad_mode[1]]} / B {modes[c.pad_mode[2]]}"
        else:
            names = c.inputs()
            txt = _t(self.lang, "none") + "\n" + (_t(self.lang, "devices") % ", ".join(names) if names
                                                    else _t(self.lang, "nodevices"))
        self.lbl_dev.setText(txt)
        self.lbl_last.setText(_t(self.lang, "last") % (c.last_message or "-"))
        if c.learn_id is None and self.lbl_learn.text():
            self.lbl_learn.setText("")

    def _selected_id(self):
        r = self.table.currentRow()
        it = self.table.item(r, 0) if r >= 0 else None
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _learn(self):
        cid = self._selected_id()
        if cid is None or self._profile is None:
            return
        if self.ctrl.profile is None:            # not connected: learn into the first profile
            self.ctrl.profile = self._profile
        self.ctrl.learn_id = cid
        self.lbl_learn.setText(_t(self.lang, "learning") % self.table.item(self.table.currentRow(), 0).text())

    def _clear(self):
        cid = self._selected_id()
        if cid is not None and self._profile is not None:
            self._profile.assign(cid, None, None, None)
            self._profile.save_overrides()
            self._fill()

    def _reset(self):
        if self._profile is not None:
            self._profile.reset()
            self._profile.save_overrides()
            self._fill()

    def done(self, r):
        self.ctrl.learn_id = None
        for sig, slot in ((self.ctrl.changed, self._refresh_status), (self.ctrl.learnt, self._on_learnt)):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        super().done(r)
