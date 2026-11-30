"""Keyboard shortcuts: action catalogue, bindings model, .scu import and the editor dialogs.

A binding is (key combination, action id, deck target). Deck targets follow the
original AtomixMP3 "Atajo de teclado" dialog: default deck (the one selected
with Tab), playing deck (the one on air), left deck, right deck.
"""

import json
import struct
from dataclasses import dataclass

from PySide6.QtCore import Qt, QKeyCombination
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

DECK_TARGETS = ("default", "playing", "left", "right")

# (action id, category, Spanish label, English label, applies to a deck, momentary)
_ACTIONS = [
    ("play_pause", "Play", "Play / Pause", "Play / Pause", True, False),
    ("play", "Play", "Play", "Play", True, False),
    ("pause", "Play", "Pause", "Pause", True, False),
    ("stop", "Play", "Stop (volver al Cue)", "Stop (back to cue)", True, False),
    ("cue", "Play", "Cue", "Cue", True, False),
    ("set_cue", "Play", "Fijar Cue aquí", "Set cue here", True, False),
    ("goto_cue", "Play", "Ir al Cue", "Go to cue", True, False),
    ("seek_back", "Play", "Retroceder 1 beat", "Back 1 beat", True, False),
    ("seek_forward", "Play", "Avanzar 1 beat", "Forward 1 beat", True, False),
    ("magic", "Pitch", "Beatmix ! (sincronizar y arrancar en el beat)", "Beatmix ! (sync and start on the beat)", True, False),
    ("magic_bpm", "Pitch", "Igualar BPM", "Match BPM", True, False),
    ("nudge_back", "Pitch", "Mover la onda a la derecha (retrasar)", "Move waveform right (back)", True, True),
    ("nudge_fwd", "Pitch", "Mover la onda a la izquierda (adelantar)", "Move waveform left (forward)", True, True),
    ("pitch_up", "Pitch", "Pitch +", "Pitch +", True, False),
    ("pitch_down", "Pitch", "Pitch -", "Pitch -", True, False),
    ("pitch_bend_up", "Pitch", "Acelerar (mientras se pulsa)", "Bend up (while held)", True, True),
    ("pitch_bend_down", "Pitch", "Frenar (mientras se pulsa)", "Bend down (while held)", True, True),
    ("pitch_reset", "Pitch", "Resetear Pitch", "Reset pitch", True, False),
    ("sync", "Pitch", "Sincronizar (BPM y fase)", "Sync (BPM and phase)", True, False),
    *[(f"hotcue{i}", "Play", f"Hot cue {i}", f"Hot cue {i}", True, False) for i in range(1, 5)],
    *[(f"hotcue_clear{i}", "Play", f"Borrar hot cue {i}", f"Delete hot cue {i}", True, False) for i in range(1, 5)],
    ("reloop", "Loop", "Reloop (último loop de la canción)", "Reloop (song's last loop)", True, False),
    ("quantize_toggle", "Loop", "Quantize sí/no", "Quantize on/off", False, False),
    ("grid_here", "Grid", "Rejilla: fijar un beat aquí", "Grid: a beat here", True, False),
    ("grid_left", "Grid", "Rejilla: mover 5 ms a la izquierda", "Grid: 5 ms left", True, False),
    ("grid_right", "Grid", "Rejilla: mover 5 ms a la derecha", "Grid: 5 ms right", True, False),
    ("bpm_up", "Grid", "BPM +0,05", "BPM +0.05", True, False),
    ("bpm_down", "Grid", "BPM -0,05", "BPM -0.05", True, False),
    ("bpm_double", "Grid", "BPM ×2", "BPM ×2", True, False),
    ("bpm_half", "Grid", "BPM ÷2", "BPM ÷2", True, False),
    ("grid_reset", "Grid", "Rejilla: volver a la detectada", "Grid: back to detected", True, False),
    ("key_up", "Grid", "Tono +1 semitono", "Key +1 semitone", True, False),
    ("key_down", "Grid", "Tono -1 semitono", "Key -1 semitone", True, False),
    ("key_match", "Grid", "Igualar tono con el otro plato", "Match key to the other deck", True, False),
    ("key_reset", "Grid", "Tono original", "Original key", True, False),
    *[(f"pad{i}", "Deck", f"Pad {i} (según el modo)", f"Pad {i} (by pad mode)", True, False) for i in range(1, 5)],
    *[(f"padmode_{m}", "Deck", f"Modo de pads: {t}", f"Pad mode: {t}", True, False)
      for m, t in (("hotcue", "Hot Cue"), ("loop", "Loop"), ("sample", "Sample"), ("effect", "Effect"))],
    ("pfl", "Mix", "Escuchar por auriculares", "Headphone pre-listen", True, False),
    ("loop1", "Loop", "Loop de 1 beat", "1 beat loop", True, False),
    ("loop2", "Loop", "Loop de 2 beats", "2 beat loop", True, False),
    ("loop4", "Loop", "Loop de 4 beats", "4 beat loop", True, False),
    ("loop8", "Loop", "Loop de 8 beats", "8 beat loop", True, False),
    ("loop_off", "Loop", "Quitar loop", "Loop off", True, False),
    ("beat_jump_back", "Loop", "Saltar 1 beat atrás", "Beat jump back 1", True, False),
    ("beat_jump_fwd", "Loop", "Saltar 1 beat adelante", "Beat jump forward 1", True, False),
    ("beat_jump_back4", "Loop", "Saltar 4 beats atrás", "Beat jump back 4", True, False),
    ("beat_jump_fwd4", "Loop", "Saltar 4 beats adelante", "Beat jump forward 4", True, False),
    ("slip_toggle", "Loop", "Modo Slip sí/no", "Slip mode on/off", True, False),
    ("effect1", "FX", "Efecto 1", "Effect 1", True, False),
    ("effect2", "FX", "Efecto 2", "Effect 2", True, False),
    ("effect3", "FX", "Efecto 3", "Effect 3", True, False),
    ("filter_down", "EQ", "Filtro: hacia paso bajo", "Filter: towards low-pass", True, False),
    ("filter_up", "EQ", "Filtro: hacia paso alto", "Filter: towards high-pass", True, False),
    ("filter_off", "EQ", "Filtro: quitar", "Filter: off", True, False),
    ("kill_bass", "EQ", "Kill Bass", "Kill Bass", True, False),
    ("kill_medium", "EQ", "Kill Medium", "Kill Medium", True, False),
    ("kill_high", "EQ", "Kill High", "Kill High", True, False),
    ("eq_reset", "EQ", "Resetear Ecualizadores", "Reset EQ", True, False),
    ("stem_vocals", "Stems", "Stem Voz (on/off)", "Vocals stem (on/off)", True, False),
    ("stem_drums", "Stems", "Stem Batería (on/off)", "Drums stem (on/off)", True, False),
    ("stem_bass", "Stems", "Stem Bajo (on/off)", "Bass stem (on/off)", True, False),
    ("stem_other", "Stems", "Stem Resto (on/off)", "Other stem (on/off)", True, False),
    ("stem_acapella", "Stems", "Solo voz (acapella)", "Vocals only (acapella)", True, False),
    ("stem_instrumental", "Stems", "Sin voz (instrumental)", "No vocals (instrumental)", True, False),
    ("stem_reset", "Stems", "Todos los stems", "All stems on", True, False),
    ("level_up", "Mix", "Volumen +", "Volume +", True, False),
    ("level_down", "Mix", "Volumen -", "Volume -", True, False),
    ("crossfader_left", "Mix", "Crossfader a la izquierda", "Crossfader left", False, False),
    ("crossfader_right", "Mix", "Crossfader a la derecha", "Crossfader right", False, False),
    ("crossfader_center", "Mix", "Crossfader al centro", "Crossfader centre", False, False),
    ("mix_now", "Mix", "Mix Automático (ahora)", "Automatic mix (now)", False, False),
    ("automix_playlist", "Mix", "AutoMix de la Playlist", "Playlist AutoMix", False, False),
    ("mic_toggle", "Mix", "Micrófono sí/no (talkover)", "Microphone on/off (talkover)", False, False),
    ("select_toggle", "Deck", "Cambiar plato activo", "Switch active deck", False, False),
    ("select_left", "Deck", "Seleccionar plato izquierdo", "Select left deck", False, False),
    ("select_right", "Deck", "Seleccionar plato derecho", "Select right deck", False, False),
    ("load_selected", "Deck", "Cargar la canción seleccionada", "Load selected song", True, False),
    ("add_playlist", "Browser", "Añadir la selección a la Playlist", "Add selection to playlist", False, False),
    *[(f"sample{i}", "Samples", f"Sample {i}", f"Sample {i}", False, False) for i in range(1, 13)],
    ("siren", "Samples", "Sirena / FX (mientras se pulsa)", "Siren / FX (while held)", False, True),
    *[(f"fxsound_{m}", "Samples", f"{t} (mientras se pulsa)", f"{te} (while held)", False, True)
      for m, t, te in (("horn", "Bocina de aire", "Air horn"), ("laser", "Láser", "Laser"), ("riser", "Riser", "Riser"),
                       ("raid", "Sirena antiaérea", "Air-raid siren"))],
    ("record", "Record", "Iniciar/Parar la grabación", "Start/stop recording", False, False),
    ("record_split", "Record", "Partir a otra pista", "Split to a new track", False, False),
    ("panel_files", "Window", "Panel: Lista de Canciones", "Panel: Song list", False, False),
    ("panel_search", "Window", "Panel: Buscar", "Panel: Search", False, False),
    ("panel_samples", "Window", "Panel: Samples", "Panel: Samples", False, False),
    ("panel_effects", "Window", "Panel: Efectos", "Panel: Effects", False, False),
    ("panel_record", "Window", "Panel: Grabar", "Panel: Record", False, False),
    ("panel_config", "Window", "Panel: Opciones", "Panel: Options", False, False),
    ("minimize", "Window", "Minimizar", "Minimize", False, False),
    ("close", "Window", "Cerrar AITOMIX", "Close AITOMIX", False, False),
]
ACTIONS = {a[0]: a for a in _ACTIONS}

CATEGORY_LABELS = {
    "Play": ("Reproducción", "Playback"), "Pitch": ("Pitch", "Pitch"), "Loop": ("Loops", "Loops"),
    "FX": ("Efectos", "Effects"), "EQ": ("Ecualizador", "Equalizer"), "Stems": ("Stems", "Stems"),
    "Mix": ("Mezcla", "Mixing"), "Grid": ("Rejilla y tono", "Beatgrid and key"),
    "Deck": ("Platos", "Decks"), "Browser": ("Navegador", "Browser"), "Samples": ("Samples", "Samples"),
    "Record": ("Grabación", "Recording"), "Window": ("Ventana", "Window"),
}


def action_label(action: str, lang=None) -> str:
    a = ACTIONS.get(action)
    if not a:
        return action
    english = lang is not None and lang.lang_name != "Español"
    return a[3] if english else a[2]


def is_deck_action(action: str) -> bool:
    return bool(ACTIONS.get(action, (0, 0, 0, 0, False))[4])


def is_momentary(action: str) -> bool:
    return bool(ACTIONS.get(action, (0, 0, 0, 0, False, False))[5])


@dataclass
class Binding:
    keys: str        # QKeySequence portable text of ONE combination, e.g. "Ctrl+Left"
    action: str
    deck: str = "default"

    def to_dict(self) -> dict:
        return {"keys": self.keys, "action": self.action, "deck": self.deck}


def combo_text(key: int, mods: Qt.KeyboardModifier) -> str:
    """Portable text for a key event (keypad keys keep their 'Num+' prefix)."""
    mods = mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
                   | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier
                   | Qt.KeyboardModifier.KeypadModifier)
    if key == Qt.Key.Key_Backtab:  # Shift+Tab arrives as Backtab
        key = Qt.Key.Key_Tab
        mods |= Qt.KeyboardModifier.ShiftModifier
    return QKeySequence(QKeyCombination(mods, Qt.Key(key))).toString(QKeySequence.SequenceFormat.PortableText)


def display_text(keys: str) -> str:
    return QKeySequence(keys, QKeySequence.SequenceFormat.PortableText).toString(QKeySequence.SequenceFormat.NativeText)


DEFAULT_BINDINGS = [
    Binding("Tab", "select_toggle"),
    Binding("Space", "play_pause"),
    Binding("P", "play_pause"),
    Binding("S", "stop"),
    Binding("C", "cue"),
    Binding("Shift+C", "set_cue"),
    Binding("M", "magic"),
    Binding("Left", "nudge_fwd"),      # the waveform moves the way the arrow points
    Binding("Right", "nudge_back"),
    Binding("Shift+Left", "crossfader_left"),
    Binding("Shift+Right", "crossfader_right"),
    Binding("Down", "crossfader_center"),
    Binding("A", "mix_now"),
    Binding("PgUp", "pitch_up"),
    Binding("PgDown", "pitch_down"),
    Binding("Ctrl+Right", "pitch_bend_up"),
    Binding("Ctrl+Left", "pitch_bend_down"),
    Binding("Backspace", "pitch_reset"),
    Binding("1", "loop1"),
    Binding("2", "loop2"),
    Binding("3", "loop4"),
    Binding("4", "loop8"),
    Binding("0", "loop_off"),
    Binding(",", "beat_jump_back"),
    Binding(".", "beat_jump_fwd"),
    Binding("Ctrl+,", "beat_jump_back4"),
    Binding("Ctrl+.", "beat_jump_fwd4"),
    Binding("Y", "slip_toggle"),
    Binding("G", "mic_toggle"),
    Binding("Q", "effect1"),
    Binding("W", "effect2"),
    Binding("E", "effect3"),
    Binding("Ctrl+B", "kill_bass"),
    Binding("Ctrl+M", "kill_medium"),
    Binding("Ctrl+H", "kill_high"),
    Binding("Num++", "level_up"),
    Binding("Num+-", "level_down"),
    Binding("Return", "load_selected"),
    Binding("Ctrl+1", "load_selected", "left"),
    Binding("Ctrl+2", "load_selected", "right"),
    Binding("Shift+Return", "add_playlist"),
    Binding("R", "record"),
    *[Binding(f"F{i}", f"sample{i}") for i in range(1, 13)],
    Binding("Esc", "close"),
]


class ShortcutMap:
    def __init__(self):
        self.bindings: list[Binding] = [Binding(**b.to_dict()) for b in DEFAULT_BINDINGS]
        self._index: dict[str, Binding] = {}
        self._reindex()

    def _reindex(self):
        self._index = {b.keys: b for b in self.bindings}

    def set_bindings(self, bindings: list[Binding]):
        self.bindings = [Binding(**b.to_dict()) for b in bindings]
        self._reindex()

    def reset_defaults(self):
        self.set_bindings(DEFAULT_BINDINGS)

    def lookup(self, key: int, mods) -> Binding | None:
        return self._index.get(combo_text(key, mods))

    def migrate_arrows(self):
        """Settings from before 1.0.4: Left/Right moved the crossfader; now they nudge the
        waveform and the crossfader goes to Shift+Left/Right (if those keys are free)."""
        changed = False
        for b in self.bindings:
            if b.keys == "Left" and b.action == "crossfader_left":
                b.action, changed = "nudge_fwd", True
            elif b.keys == "Right" and b.action == "crossfader_right":
                b.action, changed = "nudge_back", True
        if changed:
            used = {b.keys for b in self.bindings}
            for keys, act in (("Shift+Left", "crossfader_left"), ("Shift+Right", "crossfader_right")):
                if keys not in used:
                    self.bindings.append(Binding(keys, act))
            self._reindex()

    def migrate_nudge_direction(self):
        """1.0.4 / 1.0.5 had Left = nudge back: the waveform moved against the arrow. Swap them."""
        for b in self.bindings:
            if b.keys == "Left" and b.action == "nudge_back":
                b.action = "nudge_fwd"
            elif b.keys == "Right" and b.action == "nudge_fwd":
                b.action = "nudge_back"
        self._reindex()

    # ----- persistence (our format) -----
    def to_json(self) -> str:
        return json.dumps([b.to_dict() for b in self.bindings])

    def from_json(self, text: str):
        if not text:
            return
        data = json.loads(text)
        out = []
        for d in data:
            if d.get("action") in ACTIONS and d.get("deck", "default") in DECK_TARGETS and d.get("keys"):
                out.append(Binding(d["keys"], d["action"], d.get("deck", "default")))
        if out:
            self.set_bindings(out)


# ---------- Original AtomixMP3 .scu import (partial) ----------
# Record = 4 bytes: scancode, flags, 0, action id. Flags: high nibble = modifiers
# (0x10 Shift, 0x20 Ctrl, 0x40 Alt), low nibble = deck target (0 default, 1 playing,
# 2 left, 3 right). The original action table isn't documented, so only the IDs
# whose meaning is unambiguous from the shipped Default.scu are mapped.
_SCU_ACTIONS = {
    0x01: "close", 0x02: "play", 0x03: "cue", 0x04: "stop", 0x05: "play_pause",
    0x33: "select_toggle",
    **{0x3F + i: f"sample{i + 1}" for i in range(12)},
}
_SCANCODES = {
    1: "Esc", 14: "Backspace", 15: "Tab", 28: "Return", 57: "Space",
    **{2 + i: str((i + 1) % 10) for i in range(10)},
    **dict(zip(range(16, 26), "QWERTYUIOP")), **dict(zip(range(30, 39), "ASDFGHJKL")),
    **dict(zip(range(44, 51), "ZXCVBNM")),
    **{59 + i: f"F{i + 1}" for i in range(10)}, 87: "F11", 88: "F12",
    71: "Home", 72: "Up", 73: "PgUp", 75: "Left", 77: "Right", 79: "End", 80: "Down", 81: "PgDown",
    82: "Ins", 83: "Del", 74: "Num+-", 78: "Num++", 55: "Num+*",
}


def import_scu(path: str) -> tuple[list[Binding], int]:
    """Returns (recognised bindings, total entries in the file)."""
    with open(path, "rb") as f:
        raw = f.read()
    out, total = [], 0
    for i in range(0, len(raw) - 3, 4):
        scan, flags, _zero, act = struct.unpack_from("<BBBB", raw, i)
        total += 1
        action = _SCU_ACTIONS.get(act)
        key = _SCANCODES.get(scan)
        if not action or not key:
            continue
        mods = []
        if flags & 0x20:
            mods.append("Ctrl")
        if flags & 0x40:
            mods.append("Alt")
        if flags & 0x10:
            mods.append("Shift")
        keys = "+".join(mods + [key])
        deck = DECK_TARGETS[flags & 0x03] if is_deck_action(action) else "default"
        if all(b.keys != keys for b in out):
            out.append(Binding(keys, action, deck))
    return out, total


# ---------- Dialogs ----------

class KeyCaptureEdit(QLineEdit):
    """Read-only field that records the next key combination pressed (Tab included)."""

    def __init__(self, keys: str = "", parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.keys = keys
        self.setPlaceholderText("Pulse una tecla…")
        self.setText(display_text(keys) if keys else "")

    def event(self, e):
        if e.type() == e.Type.KeyPress and e.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.keyPressEvent(e)
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta,
                 Qt.Key.Key_AltGr, Qt.Key.Key_unknown):
            return
        self.keys = combo_text(k, e.modifiers())
        self.setText(display_text(self.keys))


class ShortcutEditDialog(QDialog):
    def __init__(self, binding: Binding | None, lang=None, parent=None):
        super().__init__(parent)
        w = (lambda k, d: lang.win("ShortcutEdit", k, d)) if lang else (lambda k, d: d)
        self.setWindowTitle(w("Title", "Atajo de teclado"))
        self.setMinimumWidth(380)
        lay = QVBoxLayout(self)

        lay.addWidget(QLabel("Tecla:" if not lang or lang.lang_name == "Español" else "Key:"))
        self.key_edit = KeyCaptureEdit(binding.keys if binding else "")
        lay.addWidget(self.key_edit)

        lay.addWidget(QLabel("Acción:" if not lang or lang.lang_name == "Español" else "Action:"))
        self.cmb = QComboBox()
        english = lang is not None and lang.lang_name != "Español"
        for cat, labels in CATEGORY_LABELS.items():
            self.cmb.addItem(f"— {labels[1 if english else 0]} —")
            self.cmb.model().item(self.cmb.count() - 1).setEnabled(False)
            for a in _ACTIONS:
                if a[1] == cat:
                    self.cmb.addItem("    " + action_label(a[0], lang), a[0])
        lay.addWidget(self.cmb)

        self.deck_group = QButtonGroup(self)
        deck_row = QHBoxLayout()
        for i, (target, default) in enumerate(zip(DECK_TARGETS, ("Plato por defecto", "Plato activo", "Plato izquierdo", "Plato derecho"))):
            rb = QRadioButton(w(f"Label{i + 1}", default))
            self.deck_group.addButton(rb, i)
            deck_row.addWidget(rb)
        lay.addLayout(deck_row)

        btns = QHBoxLayout()
        btns.addStretch()
        ok = QPushButton(w("OK", "OK"))
        cancel = QPushButton(w("Cancel", "Cancelar"))
        ok.clicked.connect(self._ok)
        cancel.clicked.connect(self.reject)
        btns.addWidget(ok)
        btns.addWidget(cancel)
        lay.addLayout(btns)

        action = binding.action if binding else "play_pause"
        self.cmb.setCurrentIndex(max(1, self.cmb.findData(action)))
        self.deck_group.button(DECK_TARGETS.index(binding.deck) if binding else 0).setChecked(True)
        self.cmb.currentIndexChanged.connect(self._sync_deck)
        self._sync_deck()
        self.key_edit.setFocus()
        self.result_binding: Binding | None = None

    def _sync_deck(self):
        enabled = is_deck_action(self.cmb.currentData() or "")
        for b in self.deck_group.buttons():
            b.setEnabled(enabled)

    def _ok(self):
        if not self.key_edit.keys:
            QMessageBox.warning(self, self.windowTitle(), "Pulse primero la tecla del atajo.")
            return
        action = self.cmb.currentData()
        deck = DECK_TARGETS[self.deck_group.checkedId()] if is_deck_action(action) else "default"
        self.result_binding = Binding(self.key_edit.keys, action, deck)
        self.accept()


class ShortcutConfigDialog(QDialog):
    """List of shortcuts with Add / Change / Delete / Load / Save, like the original."""

    def __init__(self, shortcut_map: ShortcutMap, lang=None, parent=None):
        super().__init__(parent)
        self.map = shortcut_map
        self.lang = lang
        self.bindings = [Binding(**b.to_dict()) for b in shortcut_map.bindings]
        w = (lambda k, d: lang.win("ShortcutConfig", k, d)) if lang else (lambda k, d: d)
        e = (lambda k, d: lang.win("ShortcutEdit", k, d)) if lang else (lambda k, d: d)
        self._deck_names = dict(zip(DECK_TARGETS, (e("Label1", "Plato por defecto"), e("Label2", "Plato activo"),
                                                   e("Label3", "Plato izquierdo"), e("Label4", "Plato derecho"))))
        self.setWindowTitle(w("Title", "Atajos de Teclado"))
        self.resize(640, 440)
        lay = QHBoxLayout(self)

        self.tree = QTreeWidget()
        english = lang is not None and lang.lang_name != "Español"
        self.tree.setHeaderLabels(["Key", "Action", "Deck"] if english else ["Tecla", "Acción", "Plato"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setSortingEnabled(False)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tree.itemDoubleClicked.connect(lambda *_: self._change())
        lay.addWidget(self.tree, 1)

        col = QVBoxLayout()
        self.b_add = QPushButton(w("Label1", "Añadir..."))
        self.b_change = QPushButton(w("Label2", "Cambiar..."))
        self.b_del = QPushButton(w("Label3", "Borrar"))
        self.b_load = QPushButton(w("Label4", "Cargar..."))
        self.b_save = QPushButton(w("Label5", "Guardar..."))
        self.b_reset = QPushButton("Restore defaults" if english else "Por defecto")
        for b, fn in ((self.b_add, self._add), (self.b_change, self._change), (self.b_del, self._delete),
                      (self.b_load, self._load), (self.b_save, self._save), (self.b_reset, self._reset)):
            b.clicked.connect(fn)
            col.addWidget(b)
        col.addStretch()
        ok = QPushButton(w("OK", "OK"))
        cancel = QPushButton("Cancel" if english else "Cancelar")
        ok.clicked.connect(self._ok)
        cancel.clicked.connect(self.reject)
        col.addWidget(ok)
        col.addWidget(cancel)
        lay.addLayout(col)
        self._refresh()

    def _refresh(self, select: str | None = None):
        order = {a[0]: i for i, a in enumerate(_ACTIONS)}
        self.bindings.sort(key=lambda b: (order.get(b.action, 999), b.keys))
        self.tree.clear()
        for b in self.bindings:
            deck = self._deck_names[b.deck] if is_deck_action(b.action) else ""
            it = QTreeWidgetItem([display_text(b.keys), action_label(b.action, self.lang), deck])
            it.setData(0, Qt.ItemDataRole.UserRole, b.keys)
            self.tree.addTopLevelItem(it)
            if b.keys == select:
                self.tree.setCurrentItem(it)
        for c in (0, 2):
            self.tree.resizeColumnToContents(c)
        self.b_change.setEnabled(bool(self.bindings))
        self.b_del.setEnabled(bool(self.bindings))

    def _current(self) -> Binding | None:
        it = self.tree.currentItem()
        if it is None:
            return None
        keys = it.data(0, Qt.ItemDataRole.UserRole)
        return next((b for b in self.bindings if b.keys == keys), None)

    def _put(self, new: Binding, replacing: Binding | None = None) -> bool:
        clash = next((b for b in self.bindings if b.keys == new.keys and b is not replacing), None)
        if clash is not None:
            msg = (f"«{display_text(new.keys)}» ya está asignada a «{action_label(clash.action, self.lang)}».\n"
                   "¿Reemplazar?")
            if QMessageBox.question(self, self.windowTitle(), msg) != QMessageBox.StandardButton.Yes:
                return False
            self.bindings.remove(clash)
        if replacing is not None:
            self.bindings.remove(replacing)
        self.bindings.append(new)
        self._refresh(select=new.keys)
        return True

    def _add(self):
        dlg = ShortcutEditDialog(None, self.lang, self)
        if dlg.exec() and dlg.result_binding:
            self._put(dlg.result_binding)

    def _change(self):
        cur = self._current()
        if cur is None:
            return
        dlg = ShortcutEditDialog(cur, self.lang, self)
        if dlg.exec() and dlg.result_binding:
            self._put(dlg.result_binding, replacing=cur)

    def _delete(self):
        cur = self._current()
        if cur is not None:
            self.bindings.remove(cur)
            self._refresh()

    def _reset(self):
        self.bindings = [Binding(**b.to_dict()) for b in DEFAULT_BINDINGS]
        self._refresh()

    def _load(self):
        title = self.lang.get("BrowserTitles", "LoadShortcut", "Cargar lista de Atajos de teclado") if self.lang else "Cargar"
        fn, _ = QFileDialog.getOpenFileName(self, title, "", "Atajos de teclado (*.json *.scu)")
        if not fn:
            return
        try:
            if fn.lower().endswith(".scu"):
                found, total = import_scu(fn)
                if not found:
                    raise ValueError("No se reconoció ningún atajo")
                self.bindings = found
                QMessageBox.information(
                    self, self.windowTitle(),
                    f"Importados {len(found)} de {total} atajos del fichero original.\n"
                    "El resto usa acciones del AtomixMP3 original sin equivalente documentado.")
            else:
                tmp = ShortcutMap()
                with open(fn, "r", encoding="utf-8") as f:
                    tmp.from_json(f.read())
                self.bindings = tmp.bindings
        except (OSError, ValueError, KeyError) as ex:
            QMessageBox.warning(self, self.windowTitle(), f"No se pudo cargar el fichero:\n{ex}")
            return
        self._refresh()

    def _save(self):
        title = self.lang.get("BrowserTitles", "SaveShortcut", "Guardar lista de Atajos de teclado") if self.lang else "Guardar"
        fn, _ = QFileDialog.getSaveFileName(self, title, "atajos.json", "Atajos de teclado (*.json)")
        if not fn:
            return
        try:
            with open(fn, "w", encoding="utf-8") as f:
                json.dump([b.to_dict() for b in self.bindings], f, ensure_ascii=False, indent=1)
        except OSError as ex:
            QMessageBox.warning(self, self.windowTitle(), str(ex))

    def _ok(self):
        self.map.set_bindings(self.bindings)
        self.accept()
