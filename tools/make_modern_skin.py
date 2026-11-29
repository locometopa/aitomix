"""Draws the 'Moderna' skin (assets/Skins/Moderna.bmp + .xml) from code.

    python tools/make_modern_skin.py

It keeps the original Default.xml layout (every control at the same place, same sprite
coordinates), so the app treats it like any AtomixMP3 skin, but the artwork is new: flat
dark panels, vinyl-style platters with progress rings, flat round buttons with icons.
Masks (clipmask/mousemask) are drawn too: black = active pixel, white = transparent.
"""
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
# Not "offscreen": that platform has no system fonts and the labels would come out as boxes

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter,  # noqa: E402
                           QPainterPath, QPen, QPolygonF, QRadialGradient)
from skin_parser import parse_atomix_skin  # noqa: E402

SKINS = os.path.join(ROOT, "assets", "Skins")
W, H = 800, 1667
# FILTER knob per deck (one knob: left = low-pass, right = high-pass), below each volume fader.
# Frame strips go below the original sprite area (y >= 1627). Only for this generator's skins.
FILTER_KNOBS = {1: (300, 224), 2: (482, 224)}
FILTER_SIZE, FILTER_NB = 18, 19
FILTER_STRIPS = {"pos": (0, 1627), "over": (0, 1647)}
WITH_FILTER = True
NAME = "Moderna"      # skin file name / footer (make_party_skin.py reuses this generator)
SUBTITLE = "DJ MIXER"

# ---- palette ----
BG = QColor("#0D0F13")
PANEL = QColor("#161920")
PANEL2 = QColor("#1C2029")
EDGE = QColor("#2A303C")
TEXT = QColor("#E8EBF2")
MUTED = QColor("#8A93A6")
DECK = {1: QColor("#4D8DFF"), 2: QColor("#FF9F1C")}
GREEN = QColor("#38D39F")
RED = QColor("#FF4D5E")

DECK_CENTER = {1: (102, 208), 2: (697, 208)}
RING = (77, 85)       # song position ring radii (inside the 88 px mousecircle)
PITCH = (94, 108)     # pitch arc band radii


def font(px, bold=False):
    f = QFont("Segoe UI")
    f.setPixelSize(px)
    f.setBold(bold)
    return f


def rrect(p, x, y, w, h, r, fill, edge=None, width=1.0):
    p.setBrush(fill)
    p.setPen(QPen(edge, width) if edge is not None else Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(x + 0.5, y + 0.5, w - 1, h - 1), r, r)


# ---------------------------------------------------------------- base layout
def draw_background(p):
    p.fillRect(0, 0, W, H, BG)
    g = QLinearGradient(0, 0, 0, 600)
    g.setColorAt(0, QColor("#12151B"))
    g.setColorAt(1, QColor("#0B0D10"))
    p.fillRect(0, 0, W, 600, g)
    # outer frame
    rrect(p, 2, 2, W - 4, 596, 14, QColor(0, 0, 0, 0), EDGE)
    # title strip
    p.setFont(font(10, True))
    p.setPen(MUTED)
    p.drawText(QRectF(14, 0, 300, 14), Qt.AlignmentFlag.AlignVCenter, "AITOMIX")
    # waveform panel
    rrect(p, 23, 12, 754, 104, 8, QColor("#08090C"), EDGE)
    # deck panels
    for x in (8, 532):
        rrect(p, x, 118, 260, 210, 12, PANEL, EDGE)
    # mixer panel
    rrect(p, 272, 118, 256, 210, 12, PANEL2, EDGE)
    # browser panel
    rrect(p, 23, 327, 754, 255, 10, QColor("#101217"), EDGE)
    p.setFont(font(9))
    p.setPen(QColor("#3A4150"))
    p.drawText(QRectF(0, 584, W, 14), Qt.AlignmentFlag.AlignCenter, f"AITOMIX  ·  {NAME}")


def draw_platter(p, chan):
    cx, cy = DECK_CENTER[chan]
    # vinyl disc
    g = QRadialGradient(QPointF(cx, cy), 88)
    g.setColorAt(0, QColor("#1B1F27"))
    g.setColorAt(0.75, QColor("#121419"))
    g.setColorAt(1, QColor("#0C0E12"))
    p.setBrush(g)
    p.setPen(QPen(EDGE, 1))
    p.drawEllipse(QPointF(cx, cy), 88, 88)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for r in range(30, 74, 4):  # grooves
        p.setPen(QPen(QColor(255, 255, 255, 7), 1))
        p.drawEllipse(QPointF(cx, cy), r, r)
    # unlit progress ring
    ring_path(p, cx, cy, RING, QColor("#20242D"))
    # pitch arc track (unlit)
    pitch_band(p, chan, QColor("#1F232C"))
    # tick marks on the pitch arc: centre (0 %)
    a0, a1 = pitch_angles(chan)
    mid = (a0 + a1) / 2
    for ang, ln in ((mid, 7),):
        rad = math.radians(ang)
        x0, y0 = cx + (PITCH[1] + 2) * math.sin(rad), cy - (PITCH[1] + 2) * math.cos(rad)
        x1, y1 = cx + (PITCH[1] + 2 + ln) * math.sin(rad), cy - (PITCH[1] + 2 + ln) * math.cos(rad)
        p.setPen(QPen(MUTED, 2))
        p.drawLine(QPointF(x0, y0), QPointF(x1, y1))


def pitch_angles(chan):
    return (42.0, 139.0) if chan == 1 else (221.0, 318.0)


def ring_path(p, cx, cy, radii, color):
    path = QPainterPath()
    path.addEllipse(QPointF(cx, cy), radii[1], radii[1])
    inner = QPainterPath()
    inner.addEllipse(QPointF(cx, cy), radii[0], radii[0])
    p.setBrush(color)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPath(path.subtracted(inner))


def band_path(cx, cy, r0, r1, a0, a1):
    """Annular sector between radii r0..r1 and AtomixMP3 angles a0..a1 (0 = 12 o'clock, clockwise)."""
    path = QPainterPath()
    steps = 48
    pts = []
    for i in range(steps + 1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        pts.append(QPointF(cx + r1 * math.sin(a), cy - r1 * math.cos(a)))
    for i in range(steps, -1, -1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        pts.append(QPointF(cx + r0 * math.sin(a), cy - r0 * math.cos(a)))
    path.addPolygon(QPolygonF(pts))
    path.closeSubpath()
    return path


def pitch_band(p, chan, color, dx=0, dy=0):
    cx, cy = DECK_CENTER[chan]
    a0, a1 = pitch_angles(chan)
    p.setBrush(color)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPath(band_path(cx + dx, cy + dy, PITCH[0], PITCH[1], a0 + 2, a1 - 2))


def draw_filter_wells(p):
    if not WITH_FILTER:
        return
    for chan, (x, y) in FILTER_KNOBS.items():
        p.setBrush(QColor("#0A0B0E"))
        p.setPen(QPen(DECK[chan], 1))
        p.drawEllipse(QRectF(x - 1, y - 1, FILTER_SIZE + 2, FILTER_SIZE + 2))


def draw_filter_strips(p):
    """Knob frames for the FILTER knobs: centre = off, the arc grows left (LP) or right (HP)."""
    if not WITH_FILTER:
        return
    for key, (sx, sy) in FILTER_STRIPS.items():
        over = key == "over"
        for i in range(FILTER_NB):
            x = sx + i * FILTER_SIZE
            p.fillRect(x, sy, FILTER_SIZE, FILTER_SIZE, PANEL2)
            c = QPointF(x + FILTER_SIZE / 2, sy + FILTER_SIZE / 2)
            rad = FILTER_SIZE / 2 - 1
            g = QRadialGradient(c, rad)
            g.setColorAt(0, QColor("#3A404D") if over else QColor("#2E333E"))
            g.setColorAt(1, QColor("#1A1D24"))
            p.setBrush(g)
            p.setPen(QPen(GREEN if over else QColor("#3A4150"), 1))
            p.drawEllipse(c, rad, rad)
            val = i / (FILTER_NB - 1)
            ang = math.radians(-135 + 270 * val)
            col = QColor("#F2F4F8") if i == (FILTER_NB - 1) // 2 else (QColor("#4D8DFF") if val < 0.5 else QColor("#FF9F1C"))
            p.setPen(QPen(col, 1.6))
            p.drawLine(QPointF(c.x() + rad * 0.2 * math.sin(ang), c.y() - rad * 0.2 * math.cos(ang)),
                       QPointF(c.x() + rad * 0.85 * math.sin(ang), c.y() - rad * 0.85 * math.cos(ang)))


def filter_xml() -> str:
    if not WITH_FILTER:
        return ""
    out = ""
    for chan, (x, y) in FILTER_KNOBS.items():
        out += (f'\t<slider action="filter" chan="{chan}" orientation="round" dblclick="reset">\n'
                f'\t\t<size width="{FILTER_SIZE}" height="{FILTER_SIZE}"/>\n\t\t<pos x="{x}" y="{y}"/>\n'
                f'\t\t<fader sensibility="200"><pos x="{FILTER_STRIPS["pos"][0]}" y="{FILTER_STRIPS["pos"][1]}" nb="{FILTER_NB}"/>'
                f'<over x="{FILTER_STRIPS["over"][0]}" y="{FILTER_STRIPS["over"][1]}" nb="{FILTER_NB}"/></fader>\n'
                f'\t</slider>\n')
    return out


def draw_mixer_static(p, skin):
    draw_filter_wells(p)
    # level fader slots
    for s in skin.sliders:
        if s.action == "level":
            cx = s.x + s.w // 2
            rrect(p, cx - 3, s.y + 6, 6, s.h - 12, 3, QColor("#07080A"), EDGE)
            p.setPen(QPen(QColor("#2A303C"), 1))
            for i in range(0, 11):
                y = s.y + 12 + i * (s.h - 24) / 10
                p.drawLine(QPointF(cx - 10, y), QPointF(cx - 6, y))
                p.drawLine(QPointF(cx + 6, y), QPointF(cx + 10, y))
        if s.action == "crossfader":
            cy = s.y + s.h // 2
            rrect(p, s.x + 6, cy - 3, s.w - 12, 6, 3, QColor("#07080A"), EDGE)
            p.setPen(QPen(MUTED, 1))
            p.drawLine(s.x + s.w // 2, s.y + 2, s.x + s.w // 2, s.y + 6)
            p.drawLine(s.x + s.w // 2, s.y + s.h - 6, s.x + s.w // 2, s.y + s.h - 2)
            p.setFont(font(9, True))
            p.setPen(DECK[1])
            p.drawText(QRectF(s.x - 14, s.y, 12, s.h), Qt.AlignmentFlag.AlignCenter, "A")
            p.setPen(DECK[2])
            p.drawText(QRectF(s.x + s.w + 2, s.y, 12, s.h), Qt.AlignmentFlag.AlignCenter, "B")
    # dark well behind each knob (no labels: the knobs sit too close to the faders)
    for s in skin.sliders:
        if s.orientation == "round":
            p.setBrush(QColor("#0A0B0E"))
            p.setPen(QPen(EDGE, 1))
            p.drawEllipse(QRectF(s.x - 1, s.y - 1, s.w + 2, s.h + 2))
    # logo + clock window
    p.setFont(font(20, True))
    p.setPen(TEXT)
    p.drawText(QRectF(330, 124, 140, 30), Qt.AlignmentFlag.AlignCenter, "AITOMIX")
    p.setFont(font(8))
    p.setPen(MUTED)
    p.drawText(QRectF(330, 150, 140, 14), Qt.AlignmentFlag.AlignCenter, SUBTITLE)
    for tz in skin.textzones:
        if tz.chan == 0:
            rrect(p, tz.x - 4, tz.y - 3, tz.w + 8, tz.h + 6, 5, QColor("#07080A"), EDGE)
    # beat lights (unlit)
    for bt in skin.beattaps:
        if bt.chan in ("1", "2"):
            beat_strip(p, bt.x, bt.y, bt.w, bt.h, QColor("#1A1D24"))


def beat_strip(p, x, y, w, h, color):
    rrect(p, x + w // 2 - 2, y + 22, 4, h - 44, 2, color)


# ---------------------------------------------------------------- icons
def icon(p, action, chan, rect: QRectF, color: QColor, selected=False):
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    cx, cy = x + w / 2, y + h / 2
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    s = min(w, h)
    if action == "play_pause":
        if selected:  # playing -> pause bars
            bw, bh = s * 0.12, s * 0.36
            p.drawRect(QRectF(cx - bw * 1.6, cy - bh / 2, bw, bh))
            p.drawRect(QRectF(cx + bw * 0.6, cy - bh / 2, bw, bh))
        else:
            t = s * 0.2
            p.drawPolygon(QPolygonF([QPointF(cx - t * 0.8, cy - t), QPointF(cx - t * 0.8, cy + t), QPointF(cx + t * 1.1, cy)]))
    elif action == "stop":
        t = s * 0.15
        p.drawRect(QRectF(cx - t, cy - t, 2 * t, 2 * t))
    elif action == "cue":
        p.setFont(font(7, True))
        p.setPen(color)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "C")
    elif action == "magic":
        p.setFont(font(12, True))
        p.setPen(color)
        p.drawText(rect.adjusted(0, -5, 0, -5), Qt.AlignmentFlag.AlignCenter, "SYNC")
        p.setFont(font(7, True))
        p.drawText(rect.adjusted(0, 13, 0, 13), Qt.AlignmentFlag.AlignCenter, "BEAT")
    elif action == "select":
        p.setFont(font(12, True))
        p.setPen(color)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "A" if chan == 1 else "B")
    elif action.startswith("loop"):
        p.setFont(font(8, True))
        p.setPen(color)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, action[4:])
    elif action == "mix":
        p.setPen(QPen(color, 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(cx - 7, cy - 3), QPointF(cx + 6, cy - 3))
        p.drawLine(QPointF(cx + 3, cy - 6), QPointF(cx + 6, cy - 3))
        p.drawLine(QPointF(cx + 7, cy + 3), QPointF(cx - 6, cy + 3))
        p.drawLine(QPointF(cx - 3, cy + 6), QPointF(cx - 6, cy + 3))
    elif action == "menu_files":
        p.setPen(QPen(color, 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 7, cy - 4, 14, 10), 1.5, 1.5)
        p.drawLine(QPointF(cx - 7, cy - 4), QPointF(cx - 5, cy - 7))
        p.drawLine(QPointF(cx - 5, cy - 7), QPointF(cx - 1, cy - 7))
        p.drawLine(QPointF(cx - 1, cy - 7), QPointF(cx + 1, cy - 4))
    elif action == "menu_search":
        p.setPen(QPen(color, 1.8))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx - 2, cy - 2), 5, 5)
        p.drawLine(QPointF(cx + 2, cy + 2), QPointF(cx + 7, cy + 7))
    elif action == "menu_samples":
        for i in range(2):
            for j in range(2):
                p.drawRoundedRect(QRectF(cx - 7 + i * 8, cy - 7 + j * 8, 6, 6), 1.2, 1.2)
    elif action == "menu_effects":
        p.drawPolygon(QPolygonF([QPointF(cx + 2, cy - 8), QPointF(cx - 5, cy + 1), QPointF(cx - 1, cy + 1),
                                 QPointF(cx - 3, cy + 8), QPointF(cx + 5, cy - 2), QPointF(cx + 1, cy - 2)]))
    elif action == "menu_record":
        p.setBrush(RED if not selected else color)
        p.drawEllipse(QPointF(cx, cy), 5, 5)
    elif action == "menu_config":
        p.setPen(QPen(color, 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), 3, 3)
        for k in range(8):
            a = math.radians(k * 45)
            p.drawLine(QPointF(cx + 4.5 * math.cos(a), cy + 4.5 * math.sin(a)),
                       QPointF(cx + 6.5 * math.cos(a), cy + 6.5 * math.sin(a)))
    elif action == "close":
        p.setPen(QPen(color, 1.3))
        p.drawLine(QPointF(cx - 3, cy - 3), QPointF(cx + 3, cy + 3))
        p.drawLine(QPointF(cx + 3, cy - 3), QPointF(cx - 3, cy + 3))
    elif action == "minimize":
        p.setPen(QPen(color, 1.3))
        p.drawLine(QPointF(cx - 3, cy + 3), QPointF(cx + 3, cy + 3))
    elif action == "maximize":
        p.setPen(QPen(color, 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(cx - 3, cy - 3, 6, 6))
    elif action == "pitch_reset":
        pass


BIG = {"magic", "play_pause", "stop", "cue", "select", "mix", "menu_files", "menu_search", "menu_samples",
       "menu_effects", "menu_record", "menu_config"}


def draw_button(p, b, x, y, state):
    """state: normal / over / down / sel / oversel / downsel."""
    sel = state.startswith(("sel", "oversel", "downsel"))
    over = state in ("over", "oversel")
    down = state in ("down", "downsel")
    rect = QRectF(x, y, b.w, b.h)
    accent = DECK.get(b.chan, GREEN)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if b.action in ("close", "minimize", "maximize"):
        if over:
            rrect(p, x, y, b.w, b.h, 2, RED if b.action == "close" else EDGE)
        icon(p, b.action, b.chan, rect, TEXT if over else MUTED)
        return
    if b.action.startswith("loop"):
        fill = GREEN if sel else (EDGE if over or down else QColor("#1A1E26"))
        rrect(p, x, y, b.w, b.h, 4, fill, QColor("#323947") if not sel else None)
        icon(p, b.action, b.chan, rect, QColor("#0B0D10") if sel else (TEXT if over else MUTED))
        return
    if b.action == "pitch_reset":
        col = GREEN if sel else (TEXT if over else MUTED)
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(rect.adjusted(1.5, 1.5, -1.5, -1.5))
        return
    # round buttons
    r = rect.adjusted(1, 1, -1, -1)
    if sel:
        fill = QColor(accent) if b.action != "menu_record" else QColor(RED)
        if b.action.startswith("menu_") or b.action == "mix":
            fill = QColor("#2B3A55") if b.action != "menu_record" else QColor("#4A1E25")
        if over:
            fill = fill.lighter(115)
        if down:
            fill = fill.darker(120)
        edge = QColor(accent).lighter(120) if not b.action.startswith("menu_") else QColor("#4D8DFF")
    else:
        fill = QColor("#232833") if over else (QColor("#14171D") if down else QColor("#1B1F27"))
        edge = QColor(accent) if over else EDGE
    if b.action == "magic":
        g = QRadialGradient(r.center(), r.width() / 2)
        g.setColorAt(0, fill.lighter(125))
        g.setColorAt(1, fill)
        p.setBrush(g)
    else:
        p.setBrush(fill)
    p.setPen(QPen(edge, 1.5))
    p.drawEllipse(r)
    on_fill = sel and not (b.action.startswith("menu_") or b.action == "mix")
    ic = QColor("#0B0D10") if on_fill else (TEXT if (over or sel) else QColor("#C9CED9"))
    if b.action == "magic" and not sel:
        ic = QColor(accent) if over else TEXT
    icon(p, b.action, b.chan, r, ic, selected=sel)


def draw_fader_cap(p, x, y, w, h, horizontal, over):
    p.fillRect(x, y, w, h, PANEL2)
    g = QLinearGradient(x, y, x if horizontal else x + w, y + h if horizontal else y)
    top = QColor("#E9ECF3") if over else QColor("#C9CED9")
    g.setColorAt(0, top)
    g.setColorAt(1, top.darker(135))
    p.setBrush(g)
    p.setPen(QPen(QColor("#0B0D10"), 1))
    p.drawRoundedRect(QRectF(x + 1.5, y + 1.5, w - 3, h - 3), 3, 3)
    p.setPen(QPen(QColor("#0B0D10"), 2))
    if horizontal:
        p.drawLine(QPointF(x + w / 2, y + 4), QPointF(x + w / 2, y + h - 4))
    else:
        p.drawLine(QPointF(x + 4, y + h / 2), QPointF(x + w - 4, y + h / 2))


def draw_knob_frames(p, sx, sy, size, nb, over, accent):
    for i in range(nb):
        x = sx + i * size
        p.fillRect(x, sy, size, size, QColor("#0A0B0E"))
        c = QPointF(x + size / 2, sy + size / 2)
        rad = size / 2 - 1
        g = QRadialGradient(c, rad)
        g.setColorAt(0, QColor("#3A404D") if over else QColor("#2E333E"))
        g.setColorAt(1, QColor("#1A1D24"))
        p.setBrush(g)
        p.setPen(QPen(accent if over else QColor("#3A4150"), 1))
        p.drawEllipse(c, rad, rad)
        val = i / max(1, nb - 1)
        ang = math.radians(-135 + 270 * val)
        p.setPen(QPen(QColor("#F2F4F8") if i != (nb - 1) // 2 else GREEN, max(1.5, size / 12)))
        p.drawLine(QPointF(c.x() + rad * 0.25 * math.sin(ang), c.y() - rad * 0.25 * math.cos(ang)),
                   QPointF(c.x() + rad * 0.85 * math.sin(ang), c.y() - rad * 0.85 * math.cos(ang)))


# ---------------------------------------------------------------- masks
def mask_area(p, x, y, w, h):
    p.fillRect(x, y, w, h, QColor("white"))


def mask_circle(p, x, y, size):
    mask_area(p, x, y, size, size)
    p.setBrush(QColor("black"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QRectF(x, y, size, size))


def button_mask(p, b, x, y):
    """Clip/mouse mask of a button (round here; other skins override it)."""
    mask_circle(p, x, y, b.w)


# ---------------------------------------------------------------- main
def main(browser=None, title=None):
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)  # noqa: F841
    skin = parse_atomix_skin(os.path.join(SKINS, "Default.xml"))
    img = QImage(W, H, QImage.Format.Format_RGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    # 1. base (normal state, rows 0..600)
    draw_background(p)
    draw_platter(p, 1)
    draw_platter(p, 2)
    draw_mixer_static(p, skin)
    for b in skin.buttons:
        draw_button(p, b, b.x, b.y, "normal")
    p.end()
    base = img.copy(0, 0, W, 600)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    def base_copy(x, y, w, h, dx, dy):
        p.drawImage(dx, dy, base, x, y, w, h)

    # 2. lit circle sliders (song position ring, pitch arc), drawn only inside their mask shapes
    for s in skin.sliders:
        if s.orientation != "circle" or s.selected is None:
            continue
        chan = s.chan
        cx, cy = DECK_CENTER[chan]
        dx, dy = s.selected[0] - s.x, s.selected[1] - s.y
        if s.action == "song_pos":
            g = QLinearGradient(cx - 88 + dx, cy + dy, cx + 88 + dx, cy + dy)
            g.setColorAt(0, DECK[chan].lighter(115))
            g.setColorAt(1, DECK[chan])
            ring_path(p, cx + dx, cy + dy, RING, g)
        elif s.action == "pitch":
            g = QLinearGradient(cx + dx, cy - 110 + dy, cx + dx, cy + 110 + dy)
            g.setColorAt(0, GREEN)
            g.setColorAt(1, DECK[chan])
            pitch_band(p, chan, g, dx, dy)

    # 3. beat lights (lit) and the centre 'both' flash
    for bt in skin.beattaps:
        if bt.down is None:
            continue
        if bt.chan in ("1", "2"):
            base_copy(bt.x, bt.y, bt.w, bt.h, bt.down[0], bt.down[1])
            c = DECK[int(bt.chan)]
            glow = QColor(c)
            glow.setAlpha(90)
            rrect(p, bt.down[0] + bt.w // 2 - 5, bt.down[1] + 18, 10, bt.h - 36, 5, glow)
            beat_strip(p, bt.down[0], bt.down[1], bt.w, bt.h, c)
        else:
            base_copy(bt.x, bt.y, bt.w, bt.h, bt.down[0], bt.down[1])
            p.setFont(font(20, True))
            p.setPen(GREEN)
            p.drawText(QRectF(330 - bt.x + bt.down[0], 124 - bt.y + bt.down[1], 140, 30),
                       Qt.AlignmentFlag.AlignCenter, "AITOMIX")

    # 4. button states
    states = (("over", "over"), ("down", "down"), ("selected", "sel"), ("overselected", "oversel"),
              ("downselected", "downsel"))
    for b in skin.buttons:
        for attr, st in states:
            pos = getattr(b, attr)
            if pos is None:
                continue
            base_copy(b.x, b.y, b.w, b.h, pos[0], pos[1])
            draw_button(p, b, pos[0], pos[1], st)

    # 5. fader caps and knob frame strips
    done = set()
    for s in skin.sliders:
        f = s.fader
        if f is None or f.pos is None:
            continue
        if s.orientation in ("vertical", "horizontal"):
            for pos, over in ((f.pos, False), (f.over, True)):
                if pos and pos not in done:
                    draw_fader_cap(p, pos[0], pos[1], f.w, f.h, s.orientation == "horizontal", over)
                    done.add(pos)
        elif s.orientation == "round":
            acc = GREEN if s.action == "gain" else QColor("#4D8DFF")
            for pos, over in ((f.pos, False), (f.over, True)):
                if pos and pos not in done:
                    draw_knob_frames(p, pos[0], pos[1], s.w, max(1, f.nb), over, acc)
                    done.add(pos)

    # 6. masks (black = visible / clickable)
    masks_done = set()
    for b in skin.buttons:
        if b.clipmask and b.clipmask not in masks_done:
            button_mask(p, b, b.clipmask[0], b.clipmask[1])
            masks_done.add(b.clipmask)
    for s in skin.sliders:
        for m in (s.clipmask, s.mousemask):
            if m is None or m in masks_done:
                continue
            masks_done.add(m)
            if s.orientation == "round":
                mask_circle(p, m[0], m[1], s.w)
            elif s.action == "song_pos":
                mask_area(p, m[0], m[1], s.w, s.h)
                cx, cy = DECK_CENTER[s.chan]
                ring_path(p, cx - s.x + m[0], cy - s.y + m[1], (RING[0] - 1, RING[1] + 1), QColor("black"))
            elif s.action == "pitch":
                mask_area(p, m[0], m[1], s.w, s.h)
                cx, cy = DECK_CENTER[s.chan]
                a0, a1 = pitch_angles(s.chan)
                p.setBrush(QColor("black"))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawPath(band_path(cx - s.x + m[0], cy - s.y + m[1], PITCH[0] - 1, PITCH[1] + 1, a0, a1))
    for bt in skin.beattaps:
        if bt.clipmask:
            mask_area(p, bt.clipmask[0], bt.clipmask[1], bt.w, bt.h)
            p.setBrush(QColor("black"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(bt.clipmask[0] + bt.w // 2 - 6, bt.clipmask[1] + 16, 12, bt.h - 32), 6, 6)

    draw_filter_strips(p)

    # 7. classic <rhythm> textures (only used with 'Ondas: Clásicas')
    r = skin.rhythm
    for (x, y), c in ((r.chan1, DECK[1]), (r.chan2, DECK[2]), (r.both, QColor("#F2F2F2"))):
        g = QLinearGradient(0, y, 0, y + r.h)
        g.setColorAt(0, c.darker(160))
        g.setColorAt(0.5, c)
        g.setColorAt(1, c.darker(160))
        p.fillRect(x, y, r.w, r.h, g)
    p.end()

    img.convertToFormat(QImage.Format.Format_RGB888).save(os.path.join(SKINS, f"{NAME}.bmp"), "BMP")
    write_xml(browser or BROWSER, title or f"AITOMIX {NAME}")
    print("OK:", os.path.join(SKINS, f"{NAME}.bmp"), f"+ {NAME}.xml")


BROWSER = (
    '\t\t<text font="Segoe UI" size="13" color="#E8EBF2" over="#38D39F" selected="#2B3A55"/>\n'
    '\t\t<options font="Segoe UI" size="13" weight="bold" color="#E8EBF2" over="#38D39F"/>\n'
    '\t\t<widgets \n'
    '\t\t\tfacecolor="transparent" \n'
    '\t\t\tcolor="#3A4150" \n'
    '\t\t\tsize="11" \n'
    '\t\t\tlightcolor="#2A303C" \n'
    '\t\t\tshadowcolor="#2A303C" \n'
    '\t\t\tdarkshadowcolor="transparent" \n'
    '\t\t\thighlightcolor="transparent" \n'
    '\t\t\ttrackcolor1="transparent" \n'
    '\t\t\ttrackcolor2="#1C2029"/>\n'
    '\t\t<panel background="rgba(16, 18, 23, 235)" header="#8A93A6" border="#2A303C"/>\n'
    '\t\t<recolor huemin="190" huemax="300" saturation="0.25" value="0.55"/>\n'
)


def write_xml(browser=None, title="AITOMIX Moderna"):
    import re
    browser = browser or BROWSER
    with open(os.path.join(SKINS, "Default.xml"), "rb") as f:
        xml = f.read().decode("cp1252")
    xml = xml.replace('name="Atomix Default Skin"', f'name="{title}"', 1)
    xml = xml.replace("- (c)2001 - Paul Teyssier - Paris - Atomix Productions - skins@atomixmp3.com -",
                      f"{title} - layout based on the AtomixMP3 default skin")
    xml, n = re.subn(r"(<browser>.*?<pos [^>]*/>\s*\n)(.*?)(\t\t<colormatrix)",
                     lambda m: m.group(1) + browser + m.group(3), xml, count=1, flags=re.S)
    if n != 1:
        sys.exit("could not find the <browser> block in Default.xml")
    xml = xml.replace('font="tahoma"', 'font="Segoe UI"')
    xml = xml.replace('color="blue"', 'color="#38D39F"')
    xml = xml.replace('color="#F0F0FF"', 'color="#F2F4F8"').replace('color="#CCCCFF"', 'color="#9AA3B5"')
    xml = xml.replace("</AtomixSkin>", filter_xml() + "</AtomixSkin>")
    with open(os.path.join(SKINS, f"{NAME}.xml"), "wb") as f:
        f.write(xml.encode("cp1252"))


if __name__ == "__main__":
    main()
