"""Draws the 'Party' skin (assets/Skins/Party.bmp + .xml), made to sit next to a
Numark Party Mix controller: same arrangement as the hardware (platters at the sides,
mixer in the middle, crossfader below), black body, platters with a silver rim and red
LED progress like the jog lights, SYNC / CUE / PLAY in the controller's colours and the
loop buttons as red pads. No brand logo.

    python tools/make_party_skin.py

Reuses tools/make_modern_skin.py (same layout as the AtomixMP3 default skin, so every
control works as in any skin); only the artwork changes.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_modern_skin as mm  # noqa: E402
from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QRadialGradient, QConicalGradient  # noqa: E402

mm.NAME = "Party"
mm.SUBTITLE = "PARTY"
mm.BG = QColor("#0A0A0B")
mm.PANEL = QColor("#131315")
mm.PANEL2 = QColor("#18181B")
mm.EDGE = QColor("#2C2C31")
mm.TEXT = QColor("#F1F1F3")
mm.MUTED = QColor("#8C8C94")
LED_RED = QColor("#FF2D2D")
SYNC_BLUE = QColor("#2E9BFF")
CUE_RED = QColor("#FF4A2E")
PLAY_GREEN = QColor("#2EE06A")
PAD_RED = QColor("#FF3030")
mm.DECK = {1: LED_RED, 2: LED_RED}     # lit platter ring = red jog lights, like the hardware
mm.GREEN = QColor("#FF5A3C")           # pitch arc / pads lit: warm red-orange

rrect = mm.rrect


def draw_background(p):
    p.fillRect(0, 0, mm.W, mm.H, mm.BG)
    g = QLinearGradient(0, 0, 0, 600)
    g.setColorAt(0, QColor("#141416"))
    g.setColorAt(1, QColor("#08080A"))
    p.fillRect(0, 0, mm.W, 600, g)
    rrect(p, 2, 2, mm.W - 4, 596, 14, QColor(0, 0, 0, 0), mm.EDGE)
    p.setFont(mm.font(10, True))
    p.setPen(mm.MUTED)
    p.drawText(QRectF(14, 0, 300, 14), Qt.AlignmentFlag.AlignVCenter, "AITOMIX")
    rrect(p, 23, 12, 754, 104, 8, QColor("#060607"), mm.EDGE)
    # deck plates with a faint brushed sheen, mixer plate slightly lighter (as on the controller)
    for x in (8, 532):
        sheen = QLinearGradient(x, 118, x + 260, 328)
        sheen.setColorAt(0, QColor("#19191C"))
        sheen.setColorAt(0.5, QColor("#121214"))
        sheen.setColorAt(1, QColor("#17171A"))
        rrect(p, x, 118, 260, 210, 10, sheen, mm.EDGE)
    rrect(p, 272, 118, 256, 210, 10, QColor("#1A1A1D"), mm.EDGE)
    for x in (272, 527):          # separating grooves between decks and mixer
        p.setPen(QPen(QColor("#050506"), 2))
        p.drawLine(QPointF(x, 124), QPointF(x, 322))
    rrect(p, 23, 327, 754, 255, 10, QColor("#0E0E10"), mm.EDGE)
    p.setFont(mm.font(9))
    p.setPen(QColor("#3A3A42"))
    p.drawText(QRectF(0, 584, mm.W, 14), Qt.AlignmentFlag.AlignCenter, "AITOMIX  ·  Party")


def draw_platter(p, chan):
    cx, cy = mm.DECK_CENTER[chan]
    c = QPointF(cx, cy)
    # outer silver rim
    rim = QConicalGradient(c, 45)
    for t, col in ((0, "#D8D8DE"), (0.25, "#6E6E76"), (0.5, "#E6E6EC"), (0.75, "#5E5E66"), (1, "#D8D8DE")):
        rim.setColorAt(t, QColor(col))
    p.setBrush(rim)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(c, 88, 88)
    p.setBrush(QColor("#0B0B0D"))
    p.drawEllipse(c, 85.5, 85.5)
    # unlit LED ring (the lit one is the song position)
    mm.ring_path(p, cx, cy, mm.RING, QColor("#2A1012"))
    # platter top: black with fine grooves and an inner silver ring
    top = QRadialGradient(c, 74)
    top.setColorAt(0, QColor("#1D1D21"))
    top.setColorAt(1, QColor("#0E0E10"))
    p.setBrush(top)
    p.drawEllipse(c, 74, 74)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for r in range(24, 70, 3):
        p.setPen(QPen(QColor(255, 255, 255, 6), 1))
        p.drawEllipse(c, r, r)
    p.setPen(QPen(QColor(191, 192, 198, 70), 1.6))   # faint: the song texts sit on the platter
    p.drawEllipse(c, 66, 66)
    # centre hub (plain, no logo) and a position line
    hub = QRadialGradient(c, 18)
    hub.setColorAt(0, QColor("#242428"))
    hub.setColorAt(1, QColor("#141417"))
    p.setBrush(hub)
    p.setPen(QPen(QColor(154, 154, 162, 90), 1.2))
    p.drawEllipse(c, 18, 18)
    p.setPen(QPen(QColor(191, 192, 198, 60), 2))
    p.drawLine(QPointF(cx, cy + 58), QPointF(cx, cy + 72))
    # pitch arc track (unlit) + centre tick
    mm.pitch_band(p, chan, QColor("#1C1C20"))
    a0, a1 = mm.pitch_angles(chan)
    rad = math.radians((a0 + a1) / 2)
    p.setPen(QPen(mm.MUTED, 2))
    p.drawLine(QPointF(cx + (mm.PITCH[1] + 2) * math.sin(rad), cy - (mm.PITCH[1] + 2) * math.cos(rad)),
               QPointF(cx + (mm.PITCH[1] + 9) * math.sin(rad), cy - (mm.PITCH[1] + 9) * math.cos(rad)))


TRANSPORT = {"magic": ("SYNC", SYNC_BLUE), "cue": ("", CUE_RED), "play_pause": ("", PLAY_GREEN),
             "stop": ("", QColor("#B9B9C2"))}
_orig_draw_button = mm.draw_button


def draw_button(p, b, x, y, state):
    sel = state.startswith(("sel", "oversel", "downsel"))
    over = state in ("over", "oversel")
    down = state in ("down", "downsel")
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if b.action.startswith("loop"):                      # red performance pads
        fill = PAD_RED if sel else (QColor("#3A1214") if over or down else QColor("#220B0C"))
        rrect(p, x, y, b.w, b.h, 2.5, fill, PAD_RED if not sel else PAD_RED.lighter(130), 1.0)
        p.setFont(mm.font(8, True))
        p.setPen(QColor("#160606") if sel else (QColor("#FFB0A8") if over else PAD_RED))
        p.drawText(QRectF(x, y, b.w, b.h), Qt.AlignmentFlag.AlignCenter, b.action[4:])
        return
    if b.action in TRANSPORT:                            # framed LED buttons
        label, col = TRANSPORT[b.action]
        lit = sel or (b.action == "magic" and down)
        r = QRectF(x + 1, y + 1, b.w - 2, b.h - 2)
        if b.action == "magic":
            r = r.adjusted(4, 10, -4, -10)
        if lit:
            glow = QColor(col)
            glow.setAlpha(80)
            rrect(p, r.x() - 1, r.y() - 1, r.width() + 2, r.height() + 2, 5, glow)
        fill = QColor(col) if lit else (QColor("#202024") if over else (QColor("#0E0E10") if down else QColor("#151518")))
        edge = col.lighter(125) if over else col
        p.setBrush(fill)
        p.setPen(QPen(edge, 2.0 if b.w > 20 else 1.4))
        p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 4, 4)
        ink = QColor("#0B0B0D") if lit else col
        if b.action == "play_pause":
            mm.icon(p, "play_pause", b.chan, r, ink, selected=False)
        elif b.action == "stop":
            mm.icon(p, "stop", b.chan, r, ink)
        elif label:
            p.setFont(mm.font(12, True))
            p.setPen(ink)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, label)
        return
    _orig_draw_button(p, b, x, y, state)


def button_mask(p, b, x, y):
    if b.action in TRANSPORT or b.action.startswith("loop"):
        mm.mask_area(p, x, y, b.w, b.h)
        p.setBrush(QColor("black"))
        p.setPen(Qt.PenStyle.NoPen)
        r = QRectF(x, y, b.w, b.h)
        if b.action == "magic":
            r = r.adjusted(4, 10, -4, -10)
        p.drawRoundedRect(r, 4, 4)
    else:
        mm.mask_circle(p, x, y, b.w)


mm.draw_background = draw_background
mm.draw_platter = draw_platter
mm.draw_button = draw_button
mm.button_mask = button_mask

BROWSER = (
    '\t\t<text font="Segoe UI" size="13" color="#F1F1F3" over="#FF5A3C" selected="#4A1A1C"/>\n'
    '\t\t<options font="Segoe UI" size="13" weight="bold" color="#F1F1F3" over="#FF5A3C"/>\n'
    '\t\t<widgets \n'
    '\t\t\tfacecolor="transparent" \n'
    '\t\t\tcolor="#3A3A42" \n'
    '\t\t\tsize="11" \n'
    '\t\t\tlightcolor="#2C2C31" \n'
    '\t\t\tshadowcolor="#2C2C31" \n'
    '\t\t\tdarkshadowcolor="transparent" \n'
    '\t\t\thighlightcolor="transparent" \n'
    '\t\t\ttrackcolor1="transparent" \n'
    '\t\t\ttrackcolor2="#1A1A1D"/>\n'
    '\t\t<panel background="rgba(14, 14, 16, 235)" header="#8C8C94" border="#2C2C31"/>\n'
    '\t\t<recolor huemin="190" huemax="300" saturation="0.15" value="0.55"/>\n'
)

if __name__ == "__main__":
    mm.main(browser=BROWSER, title="AITOMIX Party")
