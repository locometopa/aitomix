"""Draws the 'Party' skin (assets/Skins/Party.bmp + .xml): a layout of its own, made to
sit next to a Numark Party Mix controller and follow its panel, not the AtomixMP3 one.

    python tools/make_party_skin.py

Window 1000 x 732:
  - full-width waveform on top (taller than in the classic layout)
  - per deck: display (artist, title, time, BPM), song progress bar, jog wheel (drop a
    song on it; turn it to move the song like a record), 4 red pads = hot cues, loops
    1/2/4/8, SYNC / CUE / PLAY in the controller's colours, stop, vertical pitch fader
  - mixer: LEVEL / TREBLE / BASS / FILTER per channel, LOAD 1 / 2, HEADPHONE, MAIN,
    headphone (pre-listen) buttons, AUTO MIX, channel faders, crossfader
  - named tabs above the browser panel
No brand logo. Sprites (button states, fader caps, knob frames) go below the 732 px
base image; each sprite starts from a copy of the background, so no masks are needed.
"""
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (QColor, QConicalGradient, QFont, QGuiApplication, QImage, QLinearGradient,  # noqa: E402
                           QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient)

SKINS = os.path.join(ROOT, "assets", "Skins")
W, HB = 1000, 732                    # window size (base image height)

BG = QColor("#09090A")
PLATE = QColor("#151517")
PLATE2 = QColor("#1B1B1E")
EDGE = QColor("#2C2C31")
TEXT = QColor("#F1F1F3")
MUTED = QColor("#8C8C94")
DIM = QColor("#55555D")
RED = QColor("#FF3030")
SYNC_BLUE = QColor("#2E9BFF")
CUE_RED = QColor("#FF4A2E")
PLAY_GREEN = QColor("#2EE06A")
AMBER = QColor("#FFB020")
DECK = {1: QColor("#4D8DFF"), 2: QColor("#FF9F1C")}

# ---------------------------------------------------------------- layout
RHYTHM = (12, 20, 976, 128)
BODY_Y, BODY_H = 154, 298
BROWSER = (12, 492, 976, 232)
TAB_Y, TAB_H = 460, 26


def deck_layout(chan):
    """Element boxes of one deck. Deck 2 mirrors deck 1 around the window centre."""
    def mx(x, w=0):
        return x if chan == 1 else W - x - w
    L = {}
    px0 = 12
    L["plate"] = (mx(px0, 376), BODY_Y, 376, BODY_H)
    L["display"] = (mx(22, 356), 162, 356, 50)
    L["select"] = (mx(28, 26), 168, 26, 26)
    L["author"] = (mx(60, 200), 166, 200, 16)
    L["title"] = (mx(60, 200), 184, 200, 20)
    L["info"] = (mx(266, 106), 165, 106, 44)
    L["songpos"] = (mx(22, 356), 218, 356, 8)
    L["jog"] = (mx(28 + 88), 330, 88)                       # centre x, centre y, radius
    if chan == 2:
        L["jog"] = (W - (28 + 88), 330, 88)
    col = 218
    blk_w = 118

    def mb(x, w):
        """Mirror the block (pads, loops, transport) but keep its order: 1-2 / 3-4, SYNC CUE PLAY."""
        return x if chan == 1 else (W - col - blk_w) + (x - col)
    pads = {}
    for i in range(4):
        x = col + (i % 2) * 62
        y = 240 + (i // 2) * 40
        pads[f"pad{i + 1}"] = (mb(x, 56), y, 56, 34)
    L["pads"] = pads
    modes = {}
    for i, m in enumerate(("hotcue", "loop", "sample", "effect")):
        modes[f"padmode_{m}"] = (mb(col + i * 30, 28), 225, 28, 12)
    L["padmodes"] = modes
    loops = {}
    for i, n in enumerate((1, 2, 4, 8)):
        loops[f"loop{n}"] = (mb(col + i * 30, 28), 322, 28, 16)
    L["loops"] = loops
    L["transport"] = {"magic": (mb(col, 38), 350, 38, 34), "cue": (mb(col + 41, 38), 350, 38, 34),
                      "play_pause": (mb(col + 82, 36), 350, 36, 34)}
    L["stop"] = (mx(col, 118), 392, 118, 18)
    L["pitch"] = (mx(348, 26), 238, 26, 176)
    L["pitch_reset"] = (mx(353, 16), 420, 16, 12)
    return L


def mixer_layout():
    M = {}
    cx = {1: 422, 2: 578}
    for chan in (1, 2):
        for i, act in enumerate(("gain", "high", "bass", "filter")):
            M[(act, chan)] = (cx[chan] - 14, 166 + i * 40, 28, 28)
        M[("level", chan)] = (cx[chan] - 13, 330, 26, 112)
        M[("pfl", chan)] = (500 + (-34 if chan == 1 else 8), 302, 26, 20)
        M[("load_selected", chan)] = (500 + (-38 if chan == 1 else 4), 190, 34, 20)
    M["clock"] = (460, 164, 80, 16)
    M["head_gain"] = (487, 222, 26, 26)
    M["master"] = (487, 262, 26, 26)
    M["mix"] = (466, 336, 68, 22)
    M["crossfader"] = (446, 404, 108, 30)
    return M


TABS = [("menu_files", "CANCIONES"), ("menu_search", "BUSCAR"), ("menu_samples", "SAMPLES"),
        ("menu_effects", "EFECTOS"), ("menu_record", "GRABAR"), ("menu_config", "OPCIONES")]


def tab_boxes():
    w = (W - 24 - 5 * 6) // 6
    return {act: (12 + i * (w + 6), TAB_Y, w, TAB_H) for i, (act, _) in enumerate(TABS)}


# ---------------------------------------------------------------- drawing helpers
def font(px, bold=False):
    f = QFont("Segoe UI")
    f.setPixelSize(px)
    f.setBold(bold)
    return f


def rrect(p, x, y, w, h, r, fill, edge=None, width=1.0):
    p.setBrush(fill)
    p.setPen(QPen(edge, width) if edge is not None else Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(x + 0.5, y + 0.5, w - 1, h - 1), r, r)


def label(p, x, y, w, h, text, color=MUTED, px=8, bold=True, align=Qt.AlignmentFlag.AlignCenter):
    p.setFont(font(px, bold))
    p.setPen(color)
    p.drawText(QRectF(x, y, w, h), align, text)


def draw_background(p):
    p.fillRect(0, 0, W, HB, BG)
    g = QLinearGradient(0, 0, 0, HB)
    g.setColorAt(0, QColor("#121214"))
    g.setColorAt(1, QColor("#070708"))
    p.fillRect(0, 0, W, HB, g)
    rrect(p, 1, 1, W - 2, HB - 2, 12, QColor(0, 0, 0, 0), EDGE)
    label(p, 14, 2, 300, 14, "AITOMIX  ·  PARTY", MUTED, 9, True, Qt.AlignmentFlag.AlignVCenter)
    x, y, w, h = RHYTHM
    rrect(p, x - 2, y - 2, w + 4, h + 4, 8, QColor("#050506"), EDGE)
    for chan in (1, 2):
        L = deck_layout(chan)
        px, py, pw, ph = L["plate"]
        sheen = QLinearGradient(px, py, px + pw, py + ph)
        sheen.setColorAt(0, QColor("#1A1A1D"))
        sheen.setColorAt(0.5, QColor("#121214"))
        sheen.setColorAt(1, QColor("#18181B"))
        rrect(p, px, py, pw, ph, 10, sheen, EDGE)
    rrect(p, 394, BODY_Y, 212, BODY_H, 10, PLATE2, EDGE)
    x, y, w, h = BROWSER
    rrect(p, x - 2, y - 2, w + 4, h + 4, 10, QColor("#0D0D0F"), EDGE)
    label(p, 0, HB - 9, W, 9, "", DIM)


def draw_deck_static(p, chan):
    L = deck_layout(chan)
    col = DECK[chan]
    # display
    x, y, w, h = L["display"]
    rrect(p, x, y, w, h, 6, QColor("#060607"), EDGE)
    # progress bar track
    x, y, w, h = L["songpos"]
    rrect(p, x, y, w, h, 3, QColor("#1E1E22"))
    # jog wheel
    cx, cy, r = L["jog"]
    c = QPointF(cx, cy)
    rim = QConicalGradient(c, 45)
    for t, cc in ((0, "#D8D8DE"), (0.25, "#6E6E76"), (0.5, "#E6E6EC"), (0.75, "#5E5E66"), (1, "#D8D8DE")):
        rim.setColorAt(t, QColor(cc))
    p.setBrush(rim)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(c, r, r)
    p.setBrush(QColor("#0B0B0D"))
    p.drawEllipse(c, r - 3, r - 3)
    # red LED ring (as the controller's jog lights), lower half brighter
    for k in range(48):
        a = math.radians(k * 7.5)
        rr = r - 9
        lit = 0.35 + 0.65 * max(0.0, math.sin(a))
        led = QColor(RED)
        led.setAlpha(int(60 + 150 * lit))
        p.setBrush(led)
        p.drawEllipse(QPointF(cx + rr * math.cos(a), cy + rr * math.sin(a)), 2.2, 2.2)
    top = QRadialGradient(c, r - 14)
    top.setColorAt(0, QColor("#202024"))
    top.setColorAt(1, QColor("#0F0F11"))
    p.setBrush(top)
    p.drawEllipse(c, r - 15, r - 15)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for k in range(18, int(r - 18), 3):
        p.setPen(QPen(QColor(255, 255, 255, 7), 1))
        p.drawEllipse(c, k, k)
    p.setPen(QPen(QColor("#BFC0C6"), 2))
    p.drawEllipse(c, r - 24, r - 24)
    hub = QRadialGradient(c, 20)
    hub.setColorAt(0, QColor("#3A3A40"))
    hub.setColorAt(1, QColor("#18181B"))
    p.setBrush(hub)
    p.setPen(QPen(QColor("#9A9AA2"), 1.5))
    p.drawEllipse(c, 20, 20)
    p.setPen(QPen(QColor("#C9C9CF"), 2.5))
    p.drawLine(QPointF(cx, cy - 20), QPointF(cx, cy - r + 26))
    label(p, cx - 20, cy - 8, 40, 16, "A" if chan == 1 else "B", col, 14, True)
    # pad section caption
    px_ = min(b[0] for b in L["pads"].values())
    label(p, px_, 340, 118, 10, "", DIM, 8)
    # pitch fader slot
    x, y, w, h = L["pitch"]
    rrect(p, x + w // 2 - 3, y + 6, 6, h - 12, 3, QColor("#050506"), EDGE)
    p.setPen(QPen(EDGE, 1))
    for i in range(11):
        yy = y + 10 + i * (h - 20) / 10
        p.drawLine(QPointF(x - 2, yy), QPointF(x + 3, yy))
        p.drawLine(QPointF(x + w - 3, yy), QPointF(x + w + 2, yy))
    label(p, x - 4, y - 12, w + 8, 10, "+%", MUTED, 8)
    label(p, x - 4, y + h + 1, w + 8, 10, "-%", MUTED, 8)


KNOB_LABELS = {"gain": "LEVEL", "high": "TREBLE", "bass": "BASS", "filter": "FILTER",
               "head_gain": "HEADPHONE", "master": "MAIN"}


def draw_mixer_static(p):
    M = mixer_layout()
    for (key), box in M.items():
        if isinstance(key, tuple) and key[0] in KNOB_LABELS:
            x, y, w, h = box
            p.setBrush(QColor("#0A0A0C"))
            p.setPen(QPen(EDGE, 1))
            p.drawEllipse(QRectF(x - 2, y - 2, w + 4, h + 4))
            inner = key[1] == 1
            label(p, x + (w + 2 if inner else -44), y + 8, 42, 12, KNOB_LABELS[key[0]], MUTED, 8,
                  True, Qt.AlignmentFlag.AlignLeft if inner else Qt.AlignmentFlag.AlignRight)
        elif isinstance(key, tuple) and key[0] == "level":
            x, y, w, h = box
            rrect(p, x + w // 2 - 3, y + 6, 6, h - 12, 3, QColor("#050506"), EDGE)
            p.setPen(QPen(EDGE, 1))
            for i in range(9):
                yy = y + 10 + i * (h - 20) / 8
                p.drawLine(QPointF(x - 3, yy), QPointF(x + 2, yy))
    for key in ("head_gain", "master"):
        x, y, w, h = M[key]
        p.setBrush(QColor("#0A0A0C"))
        p.setPen(QPen(EDGE, 1))
        p.drawEllipse(QRectF(x - 2, y - 2, w + 4, h + 4))
        label(p, x - 30, y + h + 1, w + 60, 10, KNOB_LABELS[key], MUTED, 7)
    x, y, w, h = M["clock"]
    rrect(p, x - 2, y - 2, w + 4, h + 4, 4, QColor("#060607"), EDGE)
    label(p, 440, 178, 120, 10, "", DIM, 7)
    x, y, w, h = M["crossfader"]
    rrect(p, x + 6, y + h // 2 - 3, w - 12, 6, 3, QColor("#050506"), EDGE)
    label(p, x - 16, y, 14, h, "1", DECK[1], 10)
    label(p, x + w + 2, y, 14, h, "2", DECK[2], 10)
    p.setPen(QPen(MUTED, 1))
    p.drawLine(QPointF(x + w / 2, y + 1), QPointF(x + w / 2, y + 5))


# ---------------------------------------------------------------- buttons
def icon_play(p, r: QRectF, color):
    cx, cy = r.center().x(), r.center().y()
    s = min(r.width(), r.height()) * 0.22
    p.setBrush(color)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPolygon(QPolygonF([QPointF(cx - s * 1.6, cy - s), QPointF(cx - s * 1.6, cy + s), QPointF(cx - s * 0.1, cy)]))
    p.drawRect(QRectF(cx + s * 0.35, cy - s, s * 0.45, 2 * s))
    p.drawRect(QRectF(cx + s * 1.1, cy - s, s * 0.45, 2 * s))


def icon_stop(p, r: QRectF, color):
    s = min(r.width(), r.height()) * 0.28
    p.setBrush(color)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRect(QRectF(r.center().x() - s, r.center().y() - s, 2 * s, 2 * s))


def icon_headphones(p, r: QRectF, color):
    cx, cy = r.center().x(), r.center().y() + 1
    s = min(r.width(), r.height()) * 0.32
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(color, 1.6))
    p.drawArc(QRectF(cx - s, cy - s, 2 * s, 2 * s), 0, 180 * 16)
    p.setBrush(color)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(cx - s - 1, cy - 1, 3.5, s), 1, 1)
    p.drawRoundedRect(QRectF(cx + s - 2.5, cy - 1, 3.5, s), 1, 1)


STYLE = {"magic": ("SYNC", SYNC_BLUE), "cue": ("CUE", CUE_RED), "play_pause": ("", PLAY_GREEN),
         "stop": ("", QColor("#B9B9C2")), "pfl": ("", CUE_RED), "load_selected": ("LOAD", TEXT),
         "mix": ("AUTO MIX", PLAY_GREEN), "pitch_reset": ("0", MUTED)}


def draw_button(p, act, chan, x, y, w, h, state, text=""):
    sel = state in ("sel", "oversel", "downsel")
    over = state in ("over", "oversel")
    down = state in ("down", "downsel")
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    r = QRectF(x, y, w, h)
    if act in ("close", "minimize", "maximize"):
        if over:
            rrect(p, x, y, w, h, 2, RED if act == "close" else EDGE)
        p.setPen(QPen(TEXT if over else MUTED, 1.4))
        if act == "close":
            p.drawLine(QPointF(x + 2, y + 3), QPointF(x + w - 2, y + h - 3))
            p.drawLine(QPointF(x + w - 2, y + 3), QPointF(x + 2, y + h - 3))
        elif act == "minimize":
            p.drawLine(QPointF(x + 2, y + h - 4), QPointF(x + w - 2, y + h - 4))
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(x + 2, y + 3, w - 4, h - 6))
        return
    if act.startswith("menu_"):                              # tabs
        fill = QColor("#2A1416") if sel else (QColor("#1E1E22") if over else QColor("#141416"))
        rrect(p, x, y, w, h, 5, fill, RED if sel else EDGE)
        if sel:
            p.fillRect(QRectF(x + 8, y + h - 3, w - 16, 2), RED)
        label(p, x, y, w, h, text, TEXT if (sel or over) else MUTED, 10, True)
        return
    if act == "select":                                     # deck letter badge = active deck
        col = DECK[chan]
        p.setBrush(col if sel else QColor("#151518"))
        p.setPen(QPen(col.lighter(120) if over else col, 1.5))
        p.drawEllipse(r.adjusted(1, 1, -1, -1))
        label(p, x, y, w, h, "A" if chan == 1 else "B", QColor("#0B0B0D") if sel else col, 13, True)
        return
    if act.startswith("padmode_"):                          # PAD MODE selector
        names = {"hotcue": "CUE", "loop": "LOOP", "sample": "SMPL", "effect": "FX"}
        fill = RED if sel else (QColor("#2A1214") if over else QColor("#151518"))
        rrect(p, x, y, w, h, 3, fill, RED if (sel or over) else EDGE, 1.0)
        label(p, x, y, w, h, names[act[8:]], QColor("#160606") if sel else (TEXT if over else MUTED), 7, True)
        return
    if act.startswith("hotcue") or (act.startswith("pad") and act[3:].isdigit()):   # red pads
        fill = RED if sel else (QColor("#3A1214") if over or down else QColor("#1F0A0B"))
        rrect(p, x, y, w, h, 5, fill, RED.lighter(125) if (over or sel) else RED, 1.5)
        label(p, x + 5, y + 3, 16, 14, act[-1], QColor("#160606") if sel else QColor("#FF8A80"), 11, True,
              Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        return
    if act.startswith("loop"):
        fill = AMBER if sel else (QColor("#2E240E") if over or down else QColor("#18140A"))
        rrect(p, x, y, w, h, 3, fill, AMBER if not sel else AMBER.lighter(120), 1.0)
        label(p, x, y, w, h, act[4:], QColor("#140F04") if sel else AMBER, 9, True)
        return
    txt, col = STYLE.get(act, ("", TEXT))
    lit = sel or (act in ("magic", "load_selected", "stop") and down)
    if lit:
        glow = QColor(col)
        glow.setAlpha(70)
        rrect(p, x - 1, y - 1, w + 2, h + 2, 6, glow)
    fill = QColor(col) if lit else (QColor("#202024") if over else (QColor("#0E0E10") if down else QColor("#151518")))
    rrect(p, x + 1, y + 1, w - 2, h - 2, 5, fill, col.lighter(125) if over else col, 1.8 if w > 24 else 1.2)
    ink = QColor("#0B0B0D") if lit else col
    if act == "play_pause":
        icon_play(p, r, ink)
    elif act == "stop":
        icon_stop(p, r, ink)
    elif act == "pfl":
        icon_headphones(p, r, ink)
    else:
        label(p, x, y, w, h, txt + (f" {chan}" if act == "load_selected" else ""), ink,
              11 if h >= 30 else (9 if h >= 18 else 8), True)


def draw_fader_cap(p, x, y, w, h, horizontal, over):
    g = QLinearGradient(x, y, x if horizontal else x + w, y + h if horizontal else y)
    top = QColor("#EDEEF2") if over else QColor("#C9CAD0")
    g.setColorAt(0, top)
    g.setColorAt(1, top.darker(140))
    p.setBrush(g)
    p.setPen(QPen(QColor("#0B0B0D"), 1))
    p.drawRoundedRect(QRectF(x + 1.5, y + 1.5, w - 3, h - 3), 3, 3)
    p.setPen(QPen(RED if over else QColor("#0B0B0D"), 2))
    if horizontal:
        p.drawLine(QPointF(x + w / 2, y + 4), QPointF(x + w / 2, y + h - 4))
    else:
        p.drawLine(QPointF(x + 4, y + h / 2), QPointF(x + w - 4, y + h / 2))


def draw_knob(p, x, y, size, val, over, centred):
    c = QPointF(x + size / 2, y + size / 2)
    rad = size / 2 - 1
    # value arc
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor("#2A2A30"), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    ring = QRectF(c.x() - rad, c.y() - rad, 2 * rad, 2 * rad)
    p.drawArc(ring, 225 * 16, -270 * 16)
    p.setPen(QPen(RED if over else QColor("#E04040"), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    if centred:
        p.drawArc(ring, 90 * 16, int(-(val - 0.5) * 270 * 16))
    elif val > 0.01:
        p.drawArc(ring, 225 * 16, int(-val * 270 * 16))
    g = QRadialGradient(c, rad - 4)
    g.setColorAt(0, QColor("#3C3C44") if over else QColor("#303036"))
    g.setColorAt(1, QColor("#16161A"))
    p.setBrush(g)
    p.setPen(QPen(QColor("#050506"), 1))
    p.drawEllipse(c, rad - 4, rad - 4)
    ang = math.radians(-135 + 270 * val)
    p.setPen(QPen(QColor("#F2F2F4"), max(1.5, size / 14)))
    p.drawLine(QPointF(c.x() + (rad - 4) * 0.2 * math.sin(ang), c.y() - (rad - 4) * 0.2 * math.cos(ang)),
               QPointF(c.x() + (rad - 4) * 0.85 * math.sin(ang), c.y() - (rad - 4) * 0.85 * math.cos(ang)))


# ---------------------------------------------------------------- sprite packing
class Shelf:
    def __init__(self, y0):
        self.x, self.y, self.row_h = 0, y0, 0

    def take(self, w, h):
        if self.x + w > W:
            self.x, self.y, self.row_h = 0, self.y + self.row_h + 2, 0
        pos = (self.x, self.y)
        self.x += w + 2
        self.row_h = max(self.row_h, h)
        return pos

    @property
    def bottom(self):
        return self.y + self.row_h + 2


# ---------------------------------------------------------------- main
NB = 31          # knob frames


def main():
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)  # noqa: F841
    buttons = []          # (act, chan, x, y, w, h, text)
    for chan in (1, 2):
        L = deck_layout(chan)
        buttons.append(("select", chan, *L["select"], ""))
        for act, box in L["pads"].items():
            buttons.append((act, chan, *box, ""))
        for act, box in L["padmodes"].items():
            buttons.append((act, chan, *box, ""))
        for act, box in L["loops"].items():
            buttons.append((act, chan, *box, ""))
        for act, box in L["transport"].items():
            buttons.append((act, chan, *box, ""))
        buttons.append(("stop", chan, *L["stop"], ""))
        buttons.append(("pitch_reset", chan, *L["pitch_reset"], ""))
    M = mixer_layout()
    for chan in (1, 2):
        buttons.append(("pfl", chan, *M[("pfl", chan)], ""))
        buttons.append(("load_selected", chan, *M[("load_selected", chan)], ""))
    buttons.append(("mix", 0, *M["mix"], ""))
    for act, txt in TABS:
        buttons.append((act, 0, *tab_boxes()[act], txt))
    for i, act in enumerate(("minimize", "maximize", "close")):
        buttons.append((act, 0, W - 46 + i * 13, 3, 10, 12, ""))

    # base image
    shelf = Shelf(HB + 2)
    states = {}            # (button index, state) -> (x, y)
    for i, b in enumerate(buttons):
        st_list = ("over", "down") if b[0] in ("close", "minimize", "maximize") else \
            ("over", "down", "sel", "oversel", "downsel")
        for st in st_list:
            states[(i, st)] = shelf.take(b[4], b[5])
    vcap = (26, 14)
    hcap = (18, 30)
    caps = {k: shelf.take(*(vcap if k[0] == "v" else hcap)) for k in ("v", "vo", "h", "ho")}
    knob_strips = {}
    for size in (28, 26):
        for kind in ("plain", "centred"):
            knob_strips[(size, kind, False)] = shelf.take(size * NB, size)
            knob_strips[(size, kind, True)] = shelf.take(size * NB, size)
    bars = {chan: shelf.take(deck_layout(chan)["songpos"][2], 8) for chan in (1, 2)}
    rx, ry, rw, rh = RHYTHM
    rhythm_tex = {}
    shelf.x, shelf.y, shelf.row_h = 0, shelf.bottom, 0
    for k in ("chan1", "chan2", "both"):
        rhythm_tex[k] = (0, shelf.y)
        shelf.y += rh + 2
    total_h = shelf.y + 2

    img = QImage(W, total_h, QImage.Format.Format_RGB32)
    img.fill(BG)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    draw_background(p)
    for chan in (1, 2):
        draw_deck_static(p, chan)
    draw_mixer_static(p)
    for b in buttons:
        draw_button(p, b[0], b[1], b[2], b[3], b[4], b[5], "normal", b[6])
    p.end()
    base = img.copy(0, 0, W, HB)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    def base_copy(sx, sy, w, h, dx, dy):
        p.drawImage(dx, dy, base, sx, sy, w, h)

    for (i, st), (dx, dy) in states.items():
        b = buttons[i]
        base_copy(b[2], b[3], b[4], b[5], dx, dy)
        draw_button(p, b[0], b[1], dx, dy, b[4], b[5], st, b[6])
    # fader caps: drawn over the plate colour
    for k, (dx, dy) in caps.items():
        w, h = vcap if k[0] == "v" else hcap
        p.fillRect(dx, dy, w, h, PLATE2 if k[0] == "h" else PLATE)
        draw_fader_cap(p, dx, dy, w, h, k[0] == "h", k.endswith("o"))
    # knob frame strips (background = the mixer plate)
    for (size, kind, over), (dx, dy) in knob_strips.items():
        for f in range(NB):
            p.fillRect(dx + f * size, dy, size, size, PLATE2)
            draw_knob(p, dx + f * size, dy, size, f / (NB - 1), over, kind == "centred")
    # progress bars (lit)
    for chan, (dx, dy) in bars.items():
        w = deck_layout(chan)["songpos"][2]
        g = QLinearGradient(dx, 0, dx + w, 0)
        g.setColorAt(0, DECK[chan].darker(140))
        g.setColorAt(1, DECK[chan])
        p.fillRect(dx, dy, w, 8, BG)
        rrect(p, dx, dy, w, 8, 3, g)
    # classic rhythm textures
    for k, (dx, dy) in rhythm_tex.items():
        c = {"chan1": DECK[1], "chan2": DECK[2], "both": QColor("#F2F2F2")}[k]
        g = QLinearGradient(0, dy, 0, dy + rh)
        g.setColorAt(0, c.darker(160))
        g.setColorAt(0.5, c)
        g.setColorAt(1, c.darker(160))
        p.fillRect(dx, dy, rw, rh, g)
    p.end()
    img.convertToFormat(QImage.Format.Format_RGB888).save(os.path.join(SKINS, "Party.bmp"), "BMP")
    write_xml(buttons, states, caps, knob_strips, bars, rhythm_tex)
    print("OK:", os.path.join(SKINS, "Party.bmp"), "+ Party.xml", f"({W}x{HB}, sprites to y={total_h})")


def write_xml(buttons, states, caps, knob_strips, bars, rhythm_tex):
    o = []
    a = o.append
    a(f'<AtomixSkin name="AITOMIX Party" version="1" width="{W}" height="{HB}">')
    a("\t<copyright>AITOMIX Party - layout made to match a two-deck party DJ controller</copyright>")
    bx, by, bw, bh = BROWSER
    a("\t<browser>")
    a(f'\t\t<size width="{bw}" height="{bh}"/>')
    a(f'\t\t<pos x="{bx}" y="{by}"/>')
    a('\t\t<text font="Segoe UI" size="13" color="#F1F1F3" over="#FF5A3C" selected="#4A1A1C"/>')
    a('\t\t<options font="Segoe UI" size="13" weight="bold" color="#F1F1F3" over="#FF5A3C"/>')
    a('\t\t<widgets facecolor="transparent" color="#3A3A42" size="11" lightcolor="#2C2C31" shadowcolor="#2C2C31" '
      'darkshadowcolor="transparent" highlightcolor="transparent" trackcolor1="transparent" trackcolor2="#1A1A1D"/>')
    a('\t\t<panel background="rgba(14, 14, 16, 235)" header="#8C8C94" border="#2C2C31"/>')
    a('\t\t<recolor huemin="190" huemax="300" saturation="0.15" value="0.55"/>')
    a('\t\t<colormatrix rr="255" rg="0" rb="0" gr="0" gg="255" gb="0" br="0" bg="0" bb="255"/>')
    a("\t</browser>")
    rx, ry, rw, rh = RHYTHM
    a("\t<rhythm>")
    a(f'\t\t<size width="{rw}" height="{rh}"/>')
    a(f'\t\t<pos x="{rx}" y="{ry}"/>')
    for k, (dx, dy) in rhythm_tex.items():
        a(f'\t\t<{k} x="{dx}" y="{dy}"/>')
    a("\t</rhythm>")
    # buttons
    names = {"over": "over", "down": "down", "sel": "selected", "oversel": "overselected", "downsel": "downselected"}
    for i, b in enumerate(buttons):
        act, chan, x, y, w, h, _ = b
        ch = f' chan="{chan}"' if chan else ""
        a(f'\t<button action="{act}"{ch}>')
        a(f'\t\t<size width="{w}" height="{h}"/>')
        a(f'\t\t<pos x="{x}" y="{y}"/>')
        for st, tag in names.items():
            if (i, st) in states:
                sx, sy = states[(i, st)]
                a(f'\t\t<{tag} x="{sx}" y="{sy}"/>')
        a("\t</button>")
    # sliders
    M = mixer_layout()

    def fader_xml(action, chan, orient, box, cap, extra=""):
        x, y, w, h = box
        ch = f' chan="{chan}"' if chan else ""
        cw, chh = (26, 14) if cap[0] == "v" else (18, 30)
        a(f'\t<slider action="{action}"{ch} orientation="{orient}" dblclick="reset"{extra}>')
        a(f'\t\t<size width="{w}" height="{h}"/>')
        a(f'\t\t<pos x="{x}" y="{y}"/>')
        a(f'\t\t<fader><size width="{cw}" height="{chh}"/><pos x="{caps[cap][0]}" y="{caps[cap][1]}"/>'
          f'<over x="{caps[cap + "o"][0]}" y="{caps[cap + "o"][1]}"/></fader>')
        a("\t</slider>")

    def knob_xml(action, chan, box, centred):
        x, y, w, h = box
        ch = f' chan="{chan}"' if chan else ""
        kind = "centred" if centred else "plain"
        n = knob_strips[(w, kind, False)]
        ov = knob_strips[(w, kind, True)]
        a(f'\t<slider action="{action}"{ch} orientation="round" dblclick="reset">')
        a(f'\t\t<size width="{w}" height="{h}"/>')
        a(f'\t\t<pos x="{x}" y="{y}"/>')
        a(f'\t\t<fader sensibility="200"><pos x="{n[0]}" y="{n[1]}" nb="{NB}"/><over x="{ov[0]}" y="{ov[1]}" nb="{NB}"/></fader>')
        a("\t</slider>")

    for chan in (1, 2):
        L = deck_layout(chan)
        x, y, w, h = L["songpos"]
        a(f'\t<slider action="song_pos" chan="{chan}" orientation="bar">')
        a(f'\t\t<size width="{w}" height="{h}"/>')
        a(f'\t\t<pos x="{x}" y="{y}"/>')
        a(f'\t\t<selected x="{bars[chan][0]}" y="{bars[chan][1]}"/>')
        a("\t</slider>")
        fader_xml("pitch", chan, "vertical", L["pitch"], "v")
        fader_xml("level", chan, "vertical", M[("level", chan)], "v")
        for act in ("gain", "high", "bass", "filter"):
            knob_xml(act, chan, M[(act, chan)], centred=act != "gain" or True)
    knob_xml("head_gain", 0, M["head_gain"], False)
    knob_xml("master", 0, M["master"], False)
    fader_xml("crossfader", 0, "horizontal", M["crossfader"], "h")
    # text zones
    a(f'\t<textzone resetcounter="true"><size width="{M["clock"][2]}" height="{M["clock"][3]}"/>'
      f'<pos x="{M["clock"][0]}" y="{M["clock"][1]}"/>'
      '<text font="Segoe UI" size="12" weight="bold" color="#FF5A3C" align="center" format="%hour"/>'
      '<text2 font="Segoe UI" size="12" weight="bold" color="#FF5A3C" align="center" format="%counter"/></textzone>')
    for chan in (1, 2):
        L = deck_layout(chan)
        for key, size, color, fmt in (("author", 12, "#9A9AA4", "%author"), ("title", 15, "#F1F1F3", "%title")):
            x, y, w, h = L[key]
            a(f'\t<textzone chan="{chan}"><size width="{w}" height="{h}"/><pos x="{x}" y="{y}"/>'
              f'<text font="Segoe UI" size="{size}" weight="bold" color="{color}" align="left" format="{fmt}"/></textzone>')
        x, y, w, h = L["info"]
        a(f'\t<textzone chan="{chan}" geterrormessage="true"><size width="{w}" height="{h}"/><pos x="{x}" y="{y}"/>'
          '<text font="Segoe UI" size="11" weight="bold" color="#C9C9D2" '
          'format="%0,0Spent:\\nLeft:%44,0%spent\\n%left%0,29BPM:%44,29%Lbpm  %key"/></textzone>')
        cx, cy, r = L["jog"]
        a(f'\t<dropzone chan="{chan}" jog="true"><size width="{2 * r}" height="{2 * r}"/>'
          f'<pos x="{cx - r}" y="{cy - r}"/><mousecircle x="{cx}" y="{cy}" r="{r}"/></dropzone>')
        x, y, w, h = L["display"]
        a(f'\t<dropzone chan="{chan}"><size width="{w}" height="{h}"/><pos x="{x}" y="{y}"/></dropzone>')
    a("</AtomixSkin>")
    with open(os.path.join(SKINS, "Party.xml"), "wb") as f:
        f.write(("\n".join(o) + "\n").encode("cp1252"))


if __name__ == "__main__":
    main()
