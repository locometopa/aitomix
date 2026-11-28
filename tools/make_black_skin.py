"""Builds assets/Skins/Negro.bmp + Negro.xml from the original Default skin.

    python tools/make_black_skin.py

The blue/purple chrome becomes near-black grey; yellow accents, the LEDs and the
masks are kept, so every control stays exactly where it is in the original.
Re-run it after changing the colours below.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication, QImage, QPainter  # noqa: E402
from skin_parser import RecolorSpec, recolor_qimage  # noqa: E402

SKINS = os.path.join(ROOT, "assets", "Skins")
RHYTHM_STRIPS_Y = 1425  # <rhythm><chan1 y=1425/> and <both y=1525/> live below this row
RECOLOR = RecolorSpec(hue_min=190, hue_max=300, saturation=0.08, value=0.42)

# <browser> colours of the black skin (text, lists, drawers)
BROWSER = (
    '\t\t<text font="tahoma" size="13" color="#EDEDED" over="yellow" selected="#5A5A5A"/>\n'
    '\t\t<options font="tahoma" size="13" weight="bold" color="#EDEDED" over="yellow"/>\n'
    '\t\t<widgets \n'
    '\t\t\tfacecolor="transparent" \n'
    '\t\t\tcolor="#9A9A9A" \n'
    '\t\t\tsize="11" \n'
    '\t\t\tlightcolor="#4A4A4A" \n'
    '\t\t\tshadowcolor="#4A4A4A" \n'
    '\t\t\tdarkshadowcolor="transparent" \n'
    '\t\t\thighlightcolor="transparent" \n'
    '\t\t\ttrackcolor1="transparent" \n'
    '\t\t\ttrackcolor2="#2A2A2A"/>\n'
    '\t\t<panel background="rgba(12, 12, 12, 215)" header="#C8C8C8" border="#4A4A4A"/>\n'
    f'\t\t<recolor huemin="{RECOLOR.hue_min:g}" huemax="{RECOLOR.hue_max:g}" '
    f'saturation="{RECOLOR.saturation:g}" value="{RECOLOR.value:g}"/>\n'
)


def main():
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)  # noqa: F841 (QImage needs it for BMP)
    src = QImage(os.path.join(SKINS, "Default.bmp"))
    if src.isNull():
        sys.exit("Default.bmp not found")
    out = recolor_qimage(src, RECOLOR).convertToFormat(QImage.Format.Format_RGB888)
    # Keep the waveform textures (<rhythm> chan1 / both strips at the bottom) in their original
    # colours, so deck 1 (blue), deck 2 (orange) and the overlap (pink) still stand apart.
    p = QPainter(out)
    p.drawImage(0, RHYTHM_STRIPS_Y, src, 0, RHYTHM_STRIPS_Y, src.width(), src.height() - RHYTHM_STRIPS_Y)
    p.end()
    out.save(os.path.join(SKINS, "Negro.bmp"), "BMP")

    with open(os.path.join(SKINS, "Default.xml"), "rb") as f:
        xml = f.read().decode("cp1252")
    xml = xml.replace('name="Atomix Default Skin"', 'name="AITOMIX Negro"', 1)
    # replace the <text>..<colormatrix> block of <browser> with the black colours
    xml, n = re.subn(r"(<browser>.*?<pos [^>]*/>\s*\n)(.*?)(\t\t<colormatrix)", lambda m: m.group(1) + BROWSER + m.group(3),
                     xml, count=1, flags=re.S)
    if n != 1:
        sys.exit("could not find the <browser> block in Default.xml")
    xml = xml.replace('color="blue"', 'color="#FFC400"')  # clock / counter LCD text
    xml = xml.replace('color="#CCCCFF"', 'color="#D8D8D8"').replace('color="#F0F0FF"', 'color="#F2F2F2"')
    with open(os.path.join(SKINS, "Negro.xml"), "wb") as f:
        f.write(xml.encode("cp1252"))
    print("OK:", os.path.join(SKINS, "Negro.bmp"), "+ Negro.xml")


if __name__ == "__main__":
    main()
