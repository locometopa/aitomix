import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from PySide6.QtCore import QRect, QPoint
from PySide6.QtGui import QImage, QPixmap, QBitmap, QColor


@dataclass
class RectSpec:
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0


@dataclass
class FaderSpec:
    w: int = 0
    h: int = 0
    pos: tuple[int, int] | None = None
    over: tuple[int, int] | None = None
    nb: int = 1
    sensibility: int = 100


@dataclass
class CircleSpec:
    cx: int = 0
    cy: int = 0
    r: int = 0
    anglemin: float = 0.0
    anglemax: float = 360.0
    direction: str = "cw"


@dataclass
class ButtonSpec:
    action: str
    chan: int = 0
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0
    over: tuple[int, int] | None = None
    down: tuple[int, int] | None = None
    selected: tuple[int, int] | None = None
    overselected: tuple[int, int] | None = None
    downselected: tuple[int, int] | None = None
    clipmask: tuple[int, int] | None = None
    rightclick: str = ""


@dataclass
class SliderSpec:
    action: str
    chan: int = 0
    orientation: str = "horizontal"  # horizontal, vertical, round, circle
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0
    selected: tuple[int, int] | None = None
    clipmask: tuple[int, int] | None = None
    mousemask: tuple[int, int] | None = None
    fader: FaderSpec | None = None
    circle: CircleSpec | None = None
    dblclick: str = ""
    rightclick: str = ""


@dataclass
class TextStyleSpec:
    font: str = "Tahoma"
    size: int = 12
    weight: str = "normal"
    color: str = "#F0F0FF"
    align: str = "left"
    fmt: str = ""


@dataclass
class TextZoneSpec:
    chan: int = 0
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0
    resetcounter: bool = False
    geterrormessage: bool = False
    text1: TextStyleSpec | None = None
    text2: TextStyleSpec | None = None


@dataclass
class DropZoneSpec:
    chan: str = "1"
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0
    mousecircle: tuple[int, int, int] | None = None
    jog: bool = False       # jog="true": dragging round it moves the song like a record


@dataclass
class BeatTapSpec:
    chan: str = "1"
    transparent: bool = False
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0
    down: tuple[int, int] | None = None
    clipmask: tuple[int, int] | None = None


@dataclass
class RhythmSpec:
    x: int = 25
    y: int = 14
    w: int = 750
    h: int = 100
    chan1: tuple[int, int] = (25, 1425)
    chan2: tuple[int, int] = (25, 614)
    both: tuple[int, int] = (25, 1525)


@dataclass
class BrowserSpec:
    x: int = 25
    y: int = 329
    w: int = 750
    h: int = 251
    font: str = "Tahoma"
    font_size: int = 12
    text_color: str = "#F0F0FF"
    over_color: str = "#FFFF00"
    selected_color: str = "#535393"
    widget_color: str = "#959DC9"
    track_color: str = "#373760"
    # AITOMIX extensions (optional <panel> / <recolor> inside <browser>); defaults = original look
    panel_color: str = "rgba(24, 24, 58, 195)"   # background of the Folders / Playlist drawers
    header_color: str = "#B8B8E0"                # table headers and secondary labels
    border_color: str = "#535393"                # frames around tables, strips, effect columns
    recolor: "RecolorSpec | None" = None         # applied to the browser's button sprites (bmp_198)


@dataclass
class RecolorSpec:
    """Pixels whose hue is in [hue_min, hue_max] get their saturation and value scaled.

    Used to derive a skin from the original artwork (e.g. the black skin turns the
    blue/purple chrome dark grey while keeping the yellow accents)."""
    hue_min: float = 190.0
    hue_max: float = 300.0
    saturation: float = 0.1
    value: float = 0.4


def recolor_qimage(img: QImage, rc: RecolorSpec) -> QImage:
    import numpy as np

    src = img.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = src.width(), src.height()
    if w == 0 or h == 0:
        return src
    buf = np.frombuffer(src.constBits(), np.uint8).reshape(h, src.bytesPerLine())[:, : w * 4].reshape(h, w, 4)
    rgb = buf[..., 2::-1].astype(np.float32) / 255.0  # BGRA -> RGB
    mx = rgb.max(axis=2)
    mn = rgb.min(axis=2)
    d = mx - mn
    sat = np.where(mx > 0, d / np.maximum(mx, 1e-6), 0.0)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    dd = np.maximum(d, 1e-6)
    hue = np.where(mx == r, ((g - b) / dd) % 6, np.where(mx == g, (b - r) / dd + 2, (r - g) / dd + 4)) * 60.0
    # Soft selection: 15 degree feather on the hue window, fade in between 4% and 15% saturation
    feather = 15.0
    wh = np.clip(np.minimum(hue - (rc.hue_min - feather), (rc.hue_max + feather) - hue) / feather, 0, 1)
    ws = np.clip((sat - 0.04) / 0.11, 0, 1)
    wgt = (wh * ws)[..., None]
    # Same hue, scaled saturation/value: rgb = v' * (1 - s') + shape * v' * s'
    shape = (rgb - mn[..., None]) / dd[..., None]
    v2 = (mx * rc.value)[..., None]
    s2 = (sat * rc.saturation)[..., None]
    new = v2 * (1 - s2) + shape * v2 * s2
    out_rgb = rgb * (1 - wgt) + new * wgt
    out = buf.copy()
    out[..., 2::-1] = np.clip(out_rgb * 255.0 + 0.5, 0, 255).astype(np.uint8)
    res = QImage(out.tobytes(), w, h, w * 4, QImage.Format.Format_ARGB32)
    return res.copy()  # own the pixel data


@dataclass
class AtomixSkin:
    name: str = "Atomix Default Skin"
    width: int = 800
    height: int = 600
    bmp_path: str = ""
    xml_path: str = ""
    image: QImage = field(default_factory=QImage)
    pixmap: QPixmap = field(default_factory=QPixmap)
    browser: BrowserSpec = field(default_factory=BrowserSpec)
    rhythm: RhythmSpec = field(default_factory=RhythmSpec)
    beattaps: list[BeatTapSpec] = field(default_factory=list)
    dropzones: list[DropZoneSpec] = field(default_factory=list)
    textzones: list[TextZoneSpec] = field(default_factory=list)
    sliders: list[SliderSpec] = field(default_factory=list)
    buttons: list[ButtonSpec] = field(default_factory=list)

    def is_mask_opaque(self, mask_origin: tuple[int, int] | None, local_x: int, local_y: int) -> bool:
        """In AtomixMP3 BMP clipmasks/mousemasks, dark pixels (r < 128) are active/opaque."""
        if mask_origin is None or self.image.isNull():
            return True
        mx = mask_origin[0] + local_x
        my = mask_origin[1] + local_y
        if mx < 0 or my < 0 or mx >= self.image.width() or my >= self.image.height():
            return False
        c = self.image.pixelColor(mx, my)
        return c.red() < 128

    def extract_masked_pixmap(self, src_x: int, src_y: int, w: int, h: int, mask_origin: tuple[int, int] | None = None) -> QPixmap:
        sub = self.image.copy(src_x, src_y, w, h).convertToFormat(QImage.Format.Format_ARGB32)
        if mask_origin is not None:
            mx, my = mask_origin
            mask_img = self.image.copy(mx, my, w, h)
            for py in range(h):
                for px in range(w):
                    if mask_img.pixelColor(px, py).red() >= 128:
                        sub.setPixelColor(px, py, QColor(0, 0, 0, 0))
        return QPixmap.fromImage(sub)


def _int(el, attr, default=0) -> int:
    if el is None:
        return default
    try:
        return int(float(el.attrib.get(attr, default)))
    except Exception:
        return default


def _xy(el) -> tuple[int, int] | None:
    if el is None:
        return None
    return (_int(el, "x"), _int(el, "y"))


def _clean_skin_xml(raw_text: str) -> str:
    """AtomixMP3 skins often contain bare comment lines like '***** Channel 1 *****'."""
    lines = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("<") and not any(c in stripped for c in ("=", ">")):
            continue
        lines.append(line)
    txt = "\n".join(lines)
    # Remove any bare unescaped ampersands
    txt = re.sub(r"&(?!(amp|lt|gt|quot|apos|#\d+);)", "&amp;", txt)
    return txt


def parse_atomix_skin(xml_path: str) -> AtomixSkin:
    with open(xml_path, "rb") as f:
        raw = f.read().decode("cp1252", errors="replace")
    cleaned = _clean_skin_xml(raw)
    root = ET.fromstring(cleaned)

    bmp_path = os.path.splitext(xml_path)[0] + ".bmp"
    img = QImage(bmp_path)
    skin = AtomixSkin(
        name=root.attrib.get("name", os.path.basename(xml_path)),
        width=int(root.attrib.get("width", 800)),
        height=int(root.attrib.get("height", 600)),
        bmp_path=bmp_path,
        xml_path=xml_path,
        image=img,
        pixmap=QPixmap.fromImage(img),
    )

    for el in root:
        tag = el.tag.lower()
        if tag == "browser":
            sz = el.find("size")
            ps = el.find("pos")
            tx = el.find("text")
            wg = el.find("widgets")
            skin.browser = BrowserSpec(
                x=_int(ps, "x", 25),
                y=_int(ps, "y", 329),
                w=_int(sz, "width", 750),
                h=_int(sz, "height", 251),
                font=tx.attrib.get("font", "Tahoma") if tx is not None else "Tahoma",
                font_size=_int(tx, "size", 12),
                text_color=tx.attrib.get("color", "#F0F0FF") if tx is not None else "#F0F0FF",
                over_color=tx.attrib.get("over", "#FFFF00") if tx is not None else "#FFFF00",
                selected_color=tx.attrib.get("selected", "#535393") if tx is not None else "#535393",
                widget_color=wg.attrib.get("color", "#959DC9") if wg is not None else "#959DC9",
                track_color=wg.attrib.get("trackcolor2", "#373760") if wg is not None else "#373760",
            )
            pn = el.find("panel")
            if pn is not None:
                b = skin.browser
                b.panel_color = pn.attrib.get("background", b.panel_color)
                b.header_color = pn.attrib.get("header", b.header_color)
                b.border_color = pn.attrib.get("border", b.border_color)
            else:
                skin.browser.border_color = skin.browser.selected_color
            rc = el.find("recolor")
            if rc is not None:
                def _f(attr, default):
                    try:
                        return float(rc.attrib.get(attr, default))
                    except ValueError:
                        return default
                skin.browser.recolor = RecolorSpec(_f("huemin", 190.0), _f("huemax", 300.0),
                                                   _f("saturation", 0.1), _f("value", 0.4))
        elif tag == "rhythm":
            sz = el.find("size")
            ps = el.find("pos")
            c1 = el.find("chan1")
            c2 = el.find("chan2")
            bt = el.find("both")
            skin.rhythm = RhythmSpec(
                x=_int(ps, "x", 25),
                y=_int(ps, "y", 14),
                w=_int(sz, "width", 750),
                h=_int(sz, "height", 100),
                chan1=_xy(c1) or (25, 1425),
                chan2=_xy(c2) or (25, 614),
                both=_xy(bt) or (25, 1525),
            )
        elif tag == "beattap":
            sz = el.find("size")
            ps = el.find("pos")
            skin.beattaps.append(
                BeatTapSpec(
                    chan=el.attrib.get("chan", "1"),
                    transparent=el.attrib.get("transparent", "false").lower() == "true",
                    x=_int(ps, "x"),
                    y=_int(ps, "y"),
                    w=_int(sz, "width"),
                    h=_int(sz, "height"),
                    down=_xy(el.find("down")),
                    clipmask=_xy(el.find("clipmask")),
                )
            )
        elif tag == "dropzone":
            sz = el.find("size")
            ps = el.find("pos")
            mc = el.find("mousecircle")
            skin.dropzones.append(
                DropZoneSpec(
                    chan=el.attrib.get("chan", "1"),
                    x=_int(ps, "x"),
                    y=_int(ps, "y"),
                    w=_int(sz, "width"),
                    h=_int(sz, "height"),
                    mousecircle=(_int(mc, "x"), _int(mc, "y"), _int(mc, "r")) if mc is not None else None,
                    jog=el.attrib.get("jog", "").lower() in ("true", "1", "yes"),
                )
            )
        elif tag == "textzone":
            sz = el.find("size")
            ps = el.find("pos")

            def _parse_ts(node):
                if node is None:
                    return None
                return TextStyleSpec(
                    font=node.attrib.get("font", "Tahoma"),
                    size=_int(node, "size", 12),
                    weight=node.attrib.get("weight", "normal"),
                    color=node.attrib.get("color", "#F0F0FF"),
                    align=node.attrib.get("align", "left"),
                    fmt=node.attrib.get("format", ""),
                )

            skin.textzones.append(
                TextZoneSpec(
                    chan=_int(el, "chan", 0),
                    x=_int(ps, "x"),
                    y=_int(ps, "y"),
                    w=_int(sz, "width"),
                    h=_int(sz, "height"),
                    resetcounter=el.attrib.get("resetcounter", "false").lower() == "true",
                    geterrormessage=el.attrib.get("geterrormessage", "false").lower() == "true",
                    text1=_parse_ts(el.find("text")),
                    text2=_parse_ts(el.find("text2")),
                )
            )
        elif tag == "button":
            sz = el.find("size")
            ps = el.find("pos")
            skin.buttons.append(
                ButtonSpec(
                    action=el.attrib.get("action", ""),
                    chan=_int(el, "chan", 0),
                    x=_int(ps, "x"),
                    y=_int(ps, "y"),
                    w=_int(sz, "width"),
                    h=_int(sz, "height"),
                    over=_xy(el.find("over")),
                    down=_xy(el.find("down")),
                    selected=_xy(el.find("selected")),
                    overselected=_xy(el.find("overselected")),
                    downselected=_xy(el.find("downselected")),
                    clipmask=_xy(el.find("clipmask")),
                    rightclick=el.attrib.get("rightclick", ""),
                )
            )
        elif tag == "slider":
            sz = el.find("size")
            ps = el.find("pos")
            fd = el.find("fader")
            ci = el.find("circle")
            fader_spec = None
            if fd is not None:
                fsz = fd.find("size")
                fps = fd.find("pos")
                fov = fd.find("over")
                fader_spec = FaderSpec(
                    w=_int(fsz, "width", _int(sz, "width")),
                    h=_int(fsz, "height", _int(sz, "height")),
                    pos=_xy(fps),
                    over=_xy(fov),
                    nb=_int(fps, "nb", 1),
                    sensibility=_int(fd, "sensibility", 100),
                )
            circle_spec = None
            if ci is not None:
                circle_spec = CircleSpec(
                    cx=_int(ci, "x"),
                    cy=_int(ci, "y"),
                    r=_int(ci, "r"),
                    anglemin=float(ci.attrib.get("anglemin", 0)),
                    anglemax=float(ci.attrib.get("anglemax", 360)),
                    direction=ci.attrib.get("direction", "cw").lower(),
                )
            skin.sliders.append(
                SliderSpec(
                    action=el.attrib.get("action", ""),
                    chan=_int(el, "chan", 0),
                    orientation=el.attrib.get("orientation", "horizontal").lower(),
                    x=_int(ps, "x"),
                    y=_int(ps, "y"),
                    w=_int(sz, "width"),
                    h=_int(sz, "height"),
                    selected=_xy(el.find("selected")),
                    clipmask=_xy(el.find("clipmask")),
                    mousemask=_xy(el.find("mousemask")),
                    fader=fader_spec,
                    circle=circle_spec,
                    dblclick=el.attrib.get("dblclick", ""),
                    rightclick=el.attrib.get("rightclick", ""),
                )
            )

    return skin
