"""Generates installer/aitomix.ico (multi-size) — a vinyl disc with the AITOMIX colours."""
import os
import sys

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))


def disc(size: int) -> Image.Image:
    s = size * 4  # supersample, then downscale for smooth edges
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((0, 0, s - 1, s - 1), fill=(24, 24, 58, 255), outline=(149, 157, 201, 255), width=max(4, s // 40))
    for r in range(int(s * 0.46), int(s * 0.2), -max(2, s // 28)):  # grooves
        c = s // 2
        d.ellipse((c - r, c - r, c + r, c + r), outline=(53, 53, 147, 255), width=max(1, s // 160))
    c, r = s // 2, int(s * 0.2)
    d.ellipse((c - r, c - r, c + r, c + r), fill=(255, 214, 0, 255))  # label
    try:
        font = ImageFont.truetype("arialbd.ttf", int(s * 0.17))
    except OSError:
        font = ImageFont.load_default()
    d.text((c, c), "AX", fill=(24, 24, 58, 255), font=font, anchor="mm")
    return im.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "aitomix.ico")
    big = disc(256)
    big.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(out)
