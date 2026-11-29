"""Effects panel: one rack per deck (A left, B right) with the stems column in between.

Every element shares one look (theme colours from the skin, deck colour as accent):
  - FxUnit: effect selector (menu grouped by category) / power pad / 1-3 knobs
  - FxRack: deck header + its effect units
  - the "Stems" effect: VOZ BAT / BAJ RES of that deck, in any slot
Effects come from effects.EFFECTS, so a new effect appears here without UI code.
"""
import math
import time

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QMenu, QToolTip, QWidget

from effects import CATEGORIES, EFFECTS, _t, tr

DECK_COLORS = {1: "#4D8DFF", 2: "#FF9F1C"}
STEM_PAD = [("vocals", "VOZ", "#38D39F"), ("drums", "BATERÍA", "#FF9F1C"),
            ("bass", "BAJO", "#4D8DFF"), ("other", "MELODÍA", "#C77DFF")]

UI_TEXT = {
    "effects": _t("EFECTOS", "EFFECTS", "EFFETS", "EFFEKTE"),
    "on": _t("ON", "ON"), "off": _t("OFF", "OFF"),
    "choose": _t("Elegir efecto", "Choose effect", "Choisir l'effet", "Effekt wählen"),
    "knob_tip": _t("Arrastra arriba/abajo (Mayús = fino) · rueda · doble clic = valor inicial",
                   "Drag up/down (Shift = fine) · wheel · double-click = default",
                   "Glisser haut/bas (Maj = fin) · molette · double-clic = défaut",
                   "Ziehen hoch/runter (Umschalt = fein) · Rad · Doppelklick = Standard"),
    "pad_tip": _t("Activar / desactivar el efecto", "Switch the effect on / off",
                  "Activer / désactiver l'effet", "Effekt ein / aus"),
    "used": _t("en uso en otro hueco", "used in another slot", "utilisé ailleurs", "in anderem Slot"),
}


def _css_color(s: str, fallback: str) -> QColor:
    s = (s or "").strip()
    if s.startswith("rgba(") and s.endswith(")"):
        try:
            r, g, b, a = (float(x) for x in s[5:-1].split(","))
            return QColor(int(r), int(g), int(b), int(a if a > 1 else a * 255))
        except ValueError:
            pass
    c = QColor(s)
    return c if c.isValid() and s.lower() != "transparent" else QColor(fallback)


class FxTheme:
    """Colours shared by every widget of the panel (updated when the skin changes)."""

    def __init__(self):
        self.text = QColor("#F0F0FF")
        self.dim = QColor("#B8B8E0")
        self.border = QColor("#535393")
        self.over = QColor("#FFFF00")
        self.card = QColor(8, 8, 18, 165)
        self.inset = QColor(0, 0, 0, 120)
        self.font = "Segoe UI"
        # stems effect: labels in the app language, status texts, AI model download progress
        self.stem_labels = {k: lbl for k, lbl, _ in STEM_PAD}
        self.status_text = {"eq": "EQ", "ai": "IA"}
        self.model_progress = lambda: -1.0

    def from_spec(self, spec):
        self.text = _css_color(spec.text_color, "#F0F0FF")
        self.dim = _css_color(getattr(spec, "header_color", "#B8B8E0"), "#B8B8E0")
        self.border = _css_color(getattr(spec, "border_color", spec.selected_color), "#535393")
        self.over = _css_color(spec.over_color, "#FFFF00")


def _font(theme: FxTheme, px: int, bold: bool = False) -> QFont:
    f = QFont(theme.font)
    f.setPixelSize(px)
    f.setBold(bold)
    return f


def paint_card(p: QPainter, theme: FxTheme, rect: QRectF, border: QColor | None = None, radius: float = 6):
    p.setBrush(theme.card)
    p.setPen(QPen(border or theme.border, 1))
    p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


def paint_header(p: QPainter, theme: FxTheme, rect: QRect, letter: str, title: str, accent: QColor, status=None):
    """Rack / pad header: deck letter in its colour + title (+ status on the right)."""
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(accent)
    p.drawRoundedRect(QRectF(rect.x(), rect.y() + 3, 3, rect.height() - 6), 1.5, 1.5)
    x = rect.x() + 8
    if letter:
        p.setFont(_font(theme, 12, True))
        p.setPen(accent)
        p.drawText(QRect(x, rect.y(), 14, rect.height()), Qt.AlignmentFlag.AlignVCenter, letter)
        x += 14
    p.setFont(_font(theme, 10, True))
    p.setPen(theme.dim)
    p.drawText(QRect(x, rect.y(), rect.right() - x, rect.height()), Qt.AlignmentFlag.AlignVCenter, title)
    if status:
        text, col = status
        p.setFont(_font(theme, 9, True))
        p.setPen(col)
        p.drawText(rect.adjusted(0, 0, -2, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, text)


def paint_knob(p: QPainter, theme: FxTheme, c: QPointF, radius: float, value: float, accent: QColor,
               active: bool, hover: bool):
    """270° arc knob: dark track, value arc in the accent colour, pointer."""
    start, span = 225.0, -270.0
    ring = QRectF(c.x() - radius, c.y() - radius, 2 * radius, 2 * radius)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 30), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawArc(ring, int(start * 16), int(span * 16))
    col = QColor(accent) if active else QColor(theme.dim)
    if not active:
        col.setAlpha(150)
    if value > 0.005:
        p.setPen(QPen(col, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(ring, int(start * 16), int(span * value * 16))
    inner = radius - 5
    p.setBrush(QColor(38, 38, 52) if not hover else QColor(54, 54, 72))
    p.setPen(QPen(QColor(0, 0, 0, 160), 1))
    p.drawEllipse(c, inner, inner)
    a = math.radians(start + span * value)
    tip = QPointF(c.x() + math.cos(a) * (inner - 2), c.y() - math.sin(a) * (inner - 2))
    mid = QPointF(c.x() + math.cos(a) * inner * 0.35, c.y() - math.sin(a) * inner * 0.35)
    p.setPen(QPen(theme.text, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(mid, tip)


class FxUnit(QWidget):
    """One effect slot of a deck: selector, power pad, knobs. Keeps the old column API
    (effect, deck, _toggle, _bind, set_effect, tick) used by shortcuts and settings."""

    changed = Signal()

    def __init__(self, deck, chan: int, effect: str, theme: FxTheme, lang, siblings: list, parent=None):
        super().__init__(parent)
        self.deck, self.chan, self.effect = deck, chan, effect
        self.theme, self.lang, self.siblings = theme, lang, siblings
        self.accent = QColor(DECK_COLORS.get(chan, "#4D8DFF"))
        self.active = False
        self._hover = None
        self._drag = None          # (param index, start y, start value)
        self._solo_restore = None  # stems: parts to bring back when the right button is let go
        self._stem_state = None
        self.setMouseTracking(True)
        self.setMinimumSize(92, 150)

    @property
    def edef(self):
        return EFFECTS[self.effect]

    def _lang(self):
        return getattr(self.lang, "lang_name", "Español")

    @property
    def is_stems(self) -> bool:
        return self.edef.ui == "stems"

    # ---------- geometry ----------
    def sel_rect(self) -> QRect:
        return QRect(5, 5, self.width() - 10, 20)

    def knob_area(self) -> QRect:
        h = 66
        return QRect(4, self.height() - h - 4, self.width() - 8, h)

    def pad_rect(self) -> QRect:
        top = self.sel_rect().bottom() + 6
        return QRect(8, top, self.width() - 16, self.knob_area().top() - top - 4)

    def knob_geoms(self) -> list[tuple[QPointF, float, QRect]]:
        """Per parameter: centre, radius, hit rect."""
        n = len(self.edef.params)
        area = self.knob_area()
        cell = area.width() / max(1, n)
        radius = max(11.0, min(17.0, cell / 2 - 6))
        out = []
        for i in range(n):
            cx = area.x() + cell * (i + 0.5)
            cy = area.y() + 12 + radius
            out.append((QPointF(cx, cy), radius, QRect(int(area.x() + cell * i), area.y(), int(cell), area.height())))
        return out

    def status_rect(self) -> QRect:
        return QRect(8, self.sel_rect().bottom() + 4, self.width() - 16, 16)

    def stem_rects(self) -> dict[str, QRect]:
        """Stems effect: 2 x 2 buttons VOZ BAT / BAJ RES under the status line."""
        top = self.status_rect().bottom() + 4
        area = QRect(6, top, self.width() - 12, self.height() - top - 6)
        bw, bh = (area.width() - 6) // 2, (area.height() - 6) // 2
        return {key: QRect(area.x() + (j % 2) * (bw + 6), area.y() + (j // 2) * (bh + 6), bw, bh)
                for j, (key, _, _) in enumerate(STEM_PAD)}

    def _hit(self, pos) -> tuple | None:
        x, y = int(pos.x()), int(pos.y())
        if self.sel_rect().contains(x, y):
            return ("sel", None)
        if self.is_stems:
            for key, r in self.stem_rects().items():
                if r.contains(x, y):
                    return ("stem", key)
            return None
        if self.pad_rect().contains(x, y):
            return ("pad", None)
        for i, (_, _, rect) in enumerate(self.knob_geoms()):
            if rect.contains(x, y):
                return ("knob", i)
        return None

    # ---------- state ----------
    def is_on(self) -> bool:
        if self.is_stems:
            return not all(self.deck.stem_on.values())     # "on" = some part muted
        return bool(getattr(self.deck, f"fx_{self.effect}", False))

    def _stems_all_on(self):
        for k in self.deck.stem_on:
            self.deck.set_stem(k, True)

    def value(self, i: int) -> float:
        return float(getattr(self.deck, self.edef.params[i].attr))

    def set_value(self, i: int, v: float):
        setattr(self.deck, self.edef.params[i].attr, max(0.0, min(1.0, v)))
        self.update()

    def _bind(self):
        self.setToolTip(tr(self.edef.help, self._lang()) if self.edef.help else "")
        self.update()

    def set_effect(self, effect: str):
        if effect == self.effect or effect not in EFFECTS:
            return
        if self.is_stems:
            self._solo_restore = None
            self._stems_all_on()            # taking the stems out of the slot = whole song again
        elif self.is_on():
            self.deck.set_effect(self.effect, False)
        self.effect = effect
        self._bind()
        self.tick()
        self.changed.emit()

    def _toggle(self):
        if self.is_stems:                   # shortcut 'Efecto n': instrumental <-> whole song
            if self.is_on():
                self._stems_all_on()
            else:
                self.deck.set_stem("vocals", False)
        else:
            self.deck.set_effect(self.effect, not self.is_on())
        self.tick()

    def _stem_status(self):
        d, th = self.deck, self.theme
        if d.samples is None:
            return "", th.dim
        if d.stem_progress >= 0:
            return f"IA {int(d.stem_progress * 100)}%", QColor("#FFD400")
        mp = th.model_progress()
        if mp >= 0 and d.stem_source != "ai":
            return f"IA ↓{int(mp * 100)}%", QColor("#FFD400")
        if d.stem_source:
            return (th.status_text.get(d.stem_source, ""),
                    QColor("#38D39F") if d.stem_source == "ai" else QColor(th.dim))
        return "…", QColor(th.dim)

    def tick(self):
        if self.is_stems:
            d = self.deck
            state = (d.stems is not None, d.stem_source, round(d.stem_progress, 2), tuple(d.stem_on.values()),
                     round(self.theme.model_progress(), 2))
            if state != self._stem_state:
                self._stem_state = state
                self.active = self.is_on()
                self.update()
            return
        on = self.is_on()
        if on or on != self.active:   # animate while on
            self.active = on
            self.update()

    # ---------- interaction ----------
    def build_menu(self) -> QMenu:
        lang = self._lang()
        used = {s.effect for s in self.siblings if s is not self}
        menu = QMenu(self)
        # own style: the browser panel's "background: transparent" would otherwise make it unreadable
        th = self.theme
        menu.setStyleSheet(
            f"QMenu {{ background: #15151F; color: {th.text.name()}; border: 1px solid {th.border.name()};"
            f" padding: 4px; font-family: '{th.font}'; font-size: 12px; }}"
            f"QMenu::item {{ padding: 4px 18px 4px 22px; border-radius: 3px; background: transparent; }}"
            f"QMenu::item:selected {{ background: {self.accent.name()}; color: #0C0C12; }}"
            f"QMenu::item:disabled {{ color: #6A6A78; }}"
            f"QMenu::separator {{ height: 1px; background: {th.border.name()}; margin: 4px 6px; }}"
            f"QMenu::indicator {{ width: 8px; height: 8px; left: 8px; }}"
            f"QMenu::indicator:checked {{ background: {self.accent.name()}; border-radius: 4px; }}")
        head_font = _font(th, 10, True)
        for cat, names in CATEGORIES.items():
            items = [e for e in EFFECTS.values() if e.category == cat]
            if not items:
                continue
            if menu.actions():
                menu.addSeparator()
            head = menu.addAction(tr(names, lang).upper())
            head.setEnabled(False)
            head.setFont(head_font)
            for e in items:
                a = menu.addAction(e.name if e.key not in used else f"{e.name}  ({tr(UI_TEXT['used'], lang)})")
                a.setCheckable(True)
                a.setChecked(e.key == self.effect)
                a.setEnabled(e.key not in used)
                a.setData(e.key)
                if e.help:
                    a.setToolTip(tr(e.help, lang))
        menu.setToolTipsVisible(True)
        return menu

    def _choose_effect(self):
        menu = self.build_menu()
        act = menu.exec(self.mapToGlobal(self.sel_rect().bottomLeft()))
        if act is not None:
            self.set_effect(act.data())

    def mousePressEvent(self, e):
        hit = self._hit(e.position())
        if hit and hit[0] == "stem":
            d = self.deck
            if e.button() == Qt.MouseButton.RightButton:
                # solo while the right button is held; letting go brings the parts back
                if self._solo_restore is None:
                    self._solo_restore = dict(d.stem_on)
                for k in d.stem_on:
                    d.set_stem(k, k == hit[1])
            elif e.button() == Qt.MouseButton.LeftButton:
                d.toggle_stem(hit[1])
                if self._solo_restore is not None:   # a left click during a solo sticks
                    self._solo_restore = None
            self.tick()
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if not hit:
            return
        if hit[0] == "sel":
            self._choose_effect()
        elif hit[0] == "pad":
            self._toggle()
        else:
            self._drag = (hit[1], e.position().y(), self.value(hit[1]))

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            i, y0, v0 = self._drag
            scale = 600.0 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 150.0
            self.set_value(i, v0 + (y0 - e.position().y()) / scale)
            self._show_value_tip(i)
            return
        hit = self._hit(e.position())
        if hit != self._hover:
            self._hover = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit and hit[0] != "knob"
                           else Qt.CursorShape.SizeVerCursor if hit else Qt.CursorShape.ArrowCursor)
            if hit and hit[0] == "knob":
                self.setToolTip(tr(UI_TEXT["knob_tip"], self._lang()))
            elif hit and hit[0] == "pad":
                self.setToolTip(tr(UI_TEXT["pad_tip"], self._lang()))
            elif hit and hit[0] == "sel":
                self.setToolTip(tr(UI_TEXT["choose"], self._lang()))
            elif hit and hit[0] == "stem":
                self.setToolTip(tr(self.edef.help, self._lang()))
            else:
                self._bind()
            self.update()

    def _show_value_tip(self, i: int):
        prm = self.edef.params[i]
        c, r, _ = self.knob_geoms()[i]
        QToolTip.showText(self.mapToGlobal(QPointF(c.x(), c.y() - r - 18).toPoint()),
                          f"{tr(prm.label, self._lang())}: {prm.fmt(self.value(i))}", self)

    def mouseReleaseEvent(self, e):
        self._drag = None
        if e.button() == Qt.MouseButton.RightButton and self._solo_restore is not None:
            for k, on in self._solo_restore.items():
                self.deck.set_stem(k, on)
            self._solo_restore = None
            self.tick()

    def leaveEvent(self, e):
        self._hover = None
        self.update()

    def mouseDoubleClickEvent(self, e):
        hit = self._hit(e.position())
        if hit and hit[0] == "stem":
            self.mousePressEvent(e)          # a fast second click is just another click
            return
        if hit and hit[0] == "knob":
            self.set_value(hit[1], self.edef.params[hit[1]].default)
        elif hit and hit[0] == "pad":
            self._toggle()

    def wheelEvent(self, e):
        hit = self._hit(e.position())
        if hit and hit[0] == "knob":
            step = 0.01 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0.04
            self.set_value(hit[1], self.value(hit[1]) + step * (e.angleDelta().y() / 120.0))
            self._show_value_tip(hit[1])
            e.accept()
        else:
            e.ignore()

    # ---------- painting ----------
    def paintEvent(self, event):
        th, lang = self.theme, self._lang()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        on = self.is_on()
        border = QColor(self.accent) if on else None
        paint_card(p, th, QRectF(self.rect()), border)

        # selector
        sr = self.sel_rect()
        hov = self._hover and self._hover[0] == "sel"
        p.setBrush(th.inset)
        p.setPen(QPen(th.over if hov else QColor(255, 255, 255, 25), 1))
        p.drawRoundedRect(QRectF(sr).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        p.setFont(_font(th, 11, True))
        p.setPen(th.text)
        p.drawText(sr.adjusted(7, 0, -16, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(self.edef.name, Qt.TextElideMode.ElideRight, sr.width() - 23))
        cx, cy = sr.right() - 9, sr.center().y() + 1
        p.setBrush(th.over if hov else th.dim)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(cx - 3.5, cy - 2), QPointF(cx + 3.5, cy - 2), QPointF(cx, cy + 2.5)]))
        if self.is_stems:
            self._paint_stems(p, th)
            p.end()
            return

        # power pad
        pr = QRectF(self.pad_rect())
        hov = self._hover and self._hover[0] == "pad"
        if on:
            pulse = 0.75 + 0.25 * math.sin(time.monotonic() * 2 * math.pi * 1.2)
            glow = QColor(self.accent)
            glow.setAlpha(int(70 * pulse))
            p.setBrush(glow)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(pr.adjusted(-2, -2, 2, 2), 8, 8)
            p.setBrush(self.accent)
            p.drawRoundedRect(pr, 6, 6)
            icon_col = QColor(12, 12, 18)
        else:
            p.setBrush(th.inset)
            p.setPen(QPen(th.over if hov else QColor(self.accent.red(), self.accent.green(), self.accent.blue(), 110), 1))
            p.drawRoundedRect(pr.adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
            icon_col = QColor(th.dim)
        # power symbol + state
        size = max(8.0, min(pr.width(), pr.height()) * 0.24)
        c = QPointF(pr.center().x(), pr.center().y() - 6)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(icon_col, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(c.x() - size, c.y() - size, 2 * size, 2 * size), 120 * 16, 300 * 16)
        p.drawLine(QPointF(c.x(), c.y() - size - 2), QPointF(c.x(), c.y() - 1))
        p.setFont(_font(th, 10, True))
        p.setPen(icon_col)
        p.drawText(QRectF(pr.x(), c.y() + size + 2, pr.width(), 14), Qt.AlignmentFlag.AlignCenter,
                   tr(UI_TEXT["on" if on else "off"], lang))

        # knobs
        for i, (kc, radius, _) in enumerate(self.knob_geoms()):
            prm = self.edef.params[i]
            khov = self._hover == ("knob", i) or (self._drag is not None and self._drag[0] == i)
            p.setFont(_font(th, 9, True))
            p.setPen(th.dim)
            p.drawText(QRectF(kc.x() - 30, kc.y() - radius - 13, 60, 11), Qt.AlignmentFlag.AlignCenter,
                       tr(prm.label, lang))
            paint_knob(p, th, kc, radius, self.value(i), self.accent, on, khov)
            p.setFont(_font(th, 9))
            p.setPen(th.text)
            p.drawText(QRectF(kc.x() - 30, kc.y() + radius + 1, 60, 12), Qt.AlignmentFlag.AlignCenter,
                       prm.fmt(self.value(i)))
        p.end()


    def _paint_stems(self, p: QPainter, th: FxTheme):
        st, stc = self._stem_status()
        p.setFont(_font(th, 9, True))
        p.setPen(stc)
        p.drawText(self.status_rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, st)
        d = self.deck
        ready = d.stems is not None
        for key, rect in self.stem_rects().items():
            text = th.stem_labels.get(key, key[:3].upper())
            px = 11
            while px > 7:                     # shrink long names (BATERÍA, MELODÍA) to fit the button
                p.setFont(_font(th, px, True))
                if p.fontMetrics().horizontalAdvance(text) <= rect.width() - 6:
                    break
                px -= 1
            colour = QColor(next(c for k, _, c in STEM_PAD if k == key))
            rf = QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5)
            hov = self._hover == ("stem", key)
            if d.stem_on[key]:
                bg = QColor(colour)
                bg.setAlpha(235 if ready else 90)
                p.setBrush(bg)
                p.setPen(QPen(th.over, 1) if hov else Qt.PenStyle.NoPen)
                p.drawRoundedRect(rf, 6, 6)
                p.setPen(QColor(10, 10, 14))
            else:
                p.setBrush(th.inset)
                p.setPen(QPen(th.over if hov else colour, 1))
                p.drawRoundedRect(rf, 6, 6)
                p.setPen(QColor(colour.red(), colour.green(), colour.blue(), 210))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


class FxRack(QWidget):
    """Deck header + its effect units side by side."""

    HEADER_H = 18

    def __init__(self, engine, chan: int, slots, theme: FxTheme, lang, parent=None):
        super().__init__(parent)
        self.chan, self.theme, self.lang = chan, theme, lang
        self.units: list[FxUnit] = []
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, self.HEADER_H + 2, 0, 0)
        lay.setSpacing(4)
        for eff in slots:
            u = FxUnit(engine.decks[chan], chan, eff, theme, lang, self.units)
            u._bind()
            self.units.append(u)
            lay.addWidget(u, 1)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        paint_header(p, self.theme, QRect(0, 0, self.width(), self.HEADER_H), "A" if self.chan == 1 else "B",
                     tr(UI_TEXT["effects"], getattr(self.lang, "lang_name", "Español")),
                     QColor(DECK_COLORS[self.chan]))
        p.end()


# ---------------------------------------------------------------- dub siren (Samples panel)
SIREN_TEXT = {
    "title": _t("SIRENAS Y FX", "SIRENS & FX", "SIRÈNES & FX", "SIRENEN & FX"),
    "button": _t("SIRENA", "SIREN", "SIRÈNE", "SIRENE"),
    "btn_horn": _t("BOCINA", "AIR HORN", "CORNE", "HUPE"), "btn_laser": _t("LÁSER", "LASER", "LASER", "LASER"),
    "btn_riser": _t("RISER", "RISER", "RISER", "RISER"),
    "horn": _t("BOCINA", "AIR HORN", "CORNE", "HUPE"), "laser": _t("LÁSER", "LASER", "LASER", "LASER"),
    "riser": _t("RISER", "RISER", "RISER", "RISER"),
    "bursts": _t("Ráfagas", "Bursts", "Rafales", "Stöße"), "note": _t("Nota", "Note", "Note", "Note"),
    "drop": _t("Caída", "Drop", "Chute", "Fall"), "repeat": _t("Repetir", "Repeat", "Répét.", "Wiederh."),
    "length": _t("Largo", "Length", "Durée", "Länge"), "build": _t("Duración", "Build", "Montée", "Aufbau"),
    "top": _t("Final", "Top", "Final", "Ziel"), "noise": _t("Ruido", "Noise", "Bruit", "Rauschen"),
    "hold": _t("mantener", "hold", "maintenir", "halten"),
    "rate": _t("Veloc.", "Rate", "Vitesse", "Tempo"), "pitch": _t("Tono", "Pitch", "Ton", "Ton"),
    "depth": _t("Prof.", "Depth", "Prof.", "Tiefe"), "echo": _t("Eco", "Echo", "Écho", "Echo"),
    "echo_time": _t("T. eco", "Echo t.", "T. écho", "Echo-Z."), "volume": _t("Vol.", "Vol.", "Vol.", "Lautst."),
    "rise": _t("SUBE", "RISE", "MONTE", "HOCH"), "fall": _t("BAJA", "FALL", "DESC.", "RUNTER"),
    "wave": _t("OLA", "WAVE", "VAGUE", "WELLE"), "twotone": _t("2 TONOS", "2 TONES", "2 TONS", "2 TÖNE"),
    "raid": _t("ANTIAÉREA", "AIR RAID", "ALERTE", "LUFTALARM"),
    "spinup": _t("Arranque", "Spin-up", "Démarrage", "Anlauf"), "swell": _t("Giro", "Swell", "Rotation", "Drehung"),
    "square": _t("CUADR.", "SQUARE", "CARRÉ", "RECHT."), "saw": _t("SIERRA", "SAW", "SCIE", "SÄGE"),
    "sine": _t("SENO", "SINE", "SINUS", "SINUS"),
    "tip": _t("Mantén pulsado SIRENA para que suene; al soltar, el eco sigue rebotando. "
              "Arriba: forma de la onda y modo (sube, baja, ola, dos tonos). Ruletas: arrastrar, doble clic = inicial.",
              "Hold SIREN to play it; on release the echo keeps bouncing. Top: waveform and mode. "
              "Knobs: drag, double-click = default.",
              "Maintenez SIRÈNE ; au relâché, l'écho continue.", "SIRENE gedrückt halten; das Echo klingt nach."),
}
SIREN_KNOBS = (("rate", 0.45), ("pitch", 0.45), ("depth", 0.5), ("echo", 0.55), ("echo_time", 0.5), ("volume", 0.7))
OWN_SOUND = ("raid", "horn", "laser", "riser")          # these have their own timbre: no wave selector


KNOB_NAMES = {"raid": {"rate": "spinup", "depth": "swell"},
              "horn": {"rate": "bursts", "pitch": "note", "depth": "drop"},
              "laser": {"rate": "repeat", "depth": "length"},
              "riser": {"rate": "build", "pitch": "top", "depth": "noise"}}


def _siren_value_text(key, v, mode=""):
    from siren import rate_hz, pitch_hz, echo_sec, spinup_sec, burst_sec, repeat_sec, zap_sec, build_sec
    if mode == "horn" and key == "rate":
        return f"{burst_sec(v):.2f} s"
    if mode == "laser" and key == "rate":
        return f"{repeat_sec(v):.2f} s"
    if mode == "laser" and key == "depth":
        return f"{zap_sec(v) * 1000:.0f} ms"
    if mode == "riser" and key == "rate":
        return f"{build_sec(v):.1f} s"
    if mode in ("horn", "riser") and key == "depth":
        return f"{int(round(v * 100))}%"
    if mode == "raid" and key == "rate":
        return f"{spinup_sec(v):.1f} s"
    if mode == "raid" and key == "depth":
        return f"{int(round(v * 100))}%"
    if key == "rate":
        return f"{rate_hz(v):.1f} Hz"
    if key == "pitch":
        return f"{pitch_hz(v):.0f} Hz"
    if key == "depth":
        return f"±{2 * v:.1f} oct"
    if key == "echo_time":
        return f"{echo_sec(v) * 1000:.0f} ms"
    return f"{int(round(v * 100))}%"


class SirenWidget(QWidget):
    """Dub siren: wave / mode selectors, a big hold-to-play button and 6 knobs."""

    changed = Signal()
    W = 196

    def __init__(self, siren, theme: FxTheme, lang, parent=None):
        super().__init__(parent)
        self.siren, self.theme, self.lang = siren, theme, lang
        self.accent = QColor("#FF3B30")
        self._hover = None
        self._drag = None
        self._lit = False
        self.setFixedWidth(self.W)
        self.setMouseTracking(True)
        self.setToolTip(tr(SIREN_TEXT["tip"], self._lang()))

    def _lang(self):
        return getattr(self.lang, "lang_name", "Español")

    # ----- geometry -----
    def sel_rects(self):
        w = (self.width() - 16) // 2
        return {"wave": QRect(6, 22, w, 18), "mode": QRect(10 + w, 22, w, 18)}

    def button_rect(self) -> QRect:
        return QRect(8, 46, self.width() - 16, max(36, self.height() - 46 - 2 * 50 - 8))

    def knob_geoms(self):
        top = self.button_rect().bottom() + 6
        cell = (self.width() - 8) / 3.0
        out = []
        for i, (key, _) in enumerate(SIREN_KNOBS):
            row, col = divmod(i, 3)
            cx = 4 + cell * (col + 0.5)
            cy = top + 12 + 13 + row * 50
            out.append((key, QPointF(cx, cy), 13.0, QRect(int(4 + cell * col), int(top + row * 50), int(cell), 50)))
        return out

    def _hit(self, pos):
        x, y = int(pos.x()), int(pos.y())
        for k, r in self.sel_rects().items():
            if r.contains(x, y):
                return ("sel", k)
        if self.button_rect().contains(x, y):
            return ("btn", None)
        for key, _c, _r, rect in self.knob_geoms():
            if rect.contains(x, y):
                return ("knob", key)
        return None

    # ----- interaction -----
    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        hit = self._hit(e.position())
        if not hit:
            return
        if hit[0] == "btn":
            self.siren.press()
        elif hit[0] == "sel":
            from siren import MODES, WAVES
            if hit[1] == "wave":
                if self.siren.mode not in OWN_SOUND:
                    self.siren.wave = WAVES[(WAVES.index(self.siren.wave) + 1) % len(WAVES)]
            else:
                self.siren.mode = MODES[(MODES.index(self.siren.mode) + 1) % len(MODES)]
            self.changed.emit()
        else:
            self._drag = (hit[1], e.position().y(), getattr(self.siren, self.siren.knob_attr(hit[1])))
        self.update()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            key, y0, v0 = self._drag
            scale = 600.0 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 150.0
            setattr(self.siren, self.siren.knob_attr(key), max(0.0, min(1.0, v0 + (y0 - e.position().y()) / scale)))
            self.update()
            return
        hit = self._hit(e.position())
        if hit != self._hover:
            self._hover = hit
            self.setCursor(Qt.CursorShape.SizeVerCursor if hit and hit[0] == "knob"
                           else Qt.CursorShape.PointingHandCursor if hit else Qt.CursorShape.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            if self._drag is not None:
                self._drag = None
                self.changed.emit()
            self.siren.release()
            self.update()

    def mouseDoubleClickEvent(self, e):
        hit = self._hit(e.position())
        if hit and hit[0] == "knob":
            attr = self.siren.knob_attr(hit[1])
            from siren import DubSiren
            setattr(self.siren, attr, getattr(DubSiren(), attr))
            self.changed.emit()
            self.update()
        else:
            self.mousePressEvent(e)

    def wheelEvent(self, e):
        hit = self._hit(e.position())
        if hit and hit[0] == "knob":
            step = 0.01 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0.04
            attr = self.siren.knob_attr(hit[1])
            v = getattr(self.siren, attr) + step * (e.angleDelta().y() / 120.0)
            setattr(self.siren, attr, max(0.0, min(1.0, v)))
            self.changed.emit()
            self.update()
            e.accept()

    def leaveEvent(self, e):
        self._hover = None
        self.update()

    def tick(self):
        lit = self.siren.on or self.siren._motor > 0.02      # air raid: lit while it spins down
        if lit or lit != self._lit:
            self._lit = lit
            self.update()

    # ----- painting -----
    def paintEvent(self, event):
        th, lang = self.theme, self._lang()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        on = self.siren.on or self.siren._motor > 0.02
        paint_card(p, th, QRectF(self.rect()), QColor(self.accent) if on else None)
        p.setFont(_font(th, 10, True))
        p.setPen(self.accent)
        p.drawText(QRect(8, 3, self.width() - 16, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   tr(SIREN_TEXT["title"], lang))
        for k, r in self.sel_rects().items():
            hov = self._hover == ("sel", k)
            p.setBrush(th.inset)
            p.setPen(QPen(th.over if hov else QColor(255, 255, 255, 30), 1))
            p.drawRoundedRect(QRectF(r).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
            p.setFont(_font(th, 9, True))
            p.setPen(th.text)
            val = self.siren.wave if k == "wave" else self.siren.mode
            if k == "wave" and self.siren.mode in OWN_SOUND:
                p.setPen(th.dim)              # the air-raid siren has its own sound
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, "—")
                continue
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, tr(SIREN_TEXT[val], lang) + "  ▾")
        br = QRectF(self.button_rect())
        hov = self._hover == ("btn", None)
        if on:
            pulse = 0.6 + 0.4 * math.sin(time.monotonic() * 2 * math.pi * 4)
            glow = QColor(self.accent)
            glow.setAlpha(int(90 * pulse))
            p.setBrush(glow)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(br.adjusted(-2, -2, 2, 2), 9, 9)
            p.setBrush(self.accent)
            p.drawRoundedRect(br, 7, 7)
            ink = QColor(14, 8, 8)
        else:
            p.setBrush(th.inset)
            p.setPen(QPen(th.over if hov else self.accent, 1.5))
            p.drawRoundedRect(br.adjusted(0.5, 0.5, -0.5, -0.5), 7, 7)
            ink = QColor(self.accent)
        p.setFont(_font(th, 15, True))
        p.setPen(ink)
        btn = SIREN_TEXT.get("btn_" + self.siren.mode, SIREN_TEXT["button"])
        p.drawText(br.adjusted(0, -6, 0, -6), Qt.AlignmentFlag.AlignCenter, tr(btn, lang))
        p.setFont(_font(th, 8, True))
        p.drawText(br.adjusted(0, 18, 0, 0), Qt.AlignmentFlag.AlignCenter, tr(SIREN_TEXT["hold"], lang))
        names = KNOB_NAMES.get(self.siren.mode, {})
        for key, c, rad, _rect in self.knob_geoms():
            v = getattr(self.siren, self.siren.knob_attr(key))
            khov = self._hover == ("knob", key) or (self._drag is not None and self._drag[0] == key)
            p.setFont(_font(th, 8, True))
            p.setPen(th.dim)
            name = names.get(key, key)
            p.drawText(QRectF(c.x() - 30, c.y() - rad - 12, 60, 10), Qt.AlignmentFlag.AlignCenter, tr(SIREN_TEXT[name], lang))
            paint_knob(p, th, c, rad, v, self.accent, True, khov)
            p.setFont(_font(th, 8))
            p.setPen(th.text)
            p.drawText(QRectF(c.x() - 32, c.y() + rad, 64, 11), Qt.AlignmentFlag.AlignCenter,
                       _siren_value_text(key, v, self.siren.mode))
        p.end()
