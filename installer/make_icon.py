"""Generates installer/aitomix.ico (multi-size) from installer/aitomix_logo.png; if that file is
missing it draws the old vinyl-disc tile. Run: python make_icon.py [out.ico]"""
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))

NAVY_TOP = (40, 40, 96)
NAVY_BOT = (18, 18, 46)
LAVENDER = (149, 157, 201)
YELLOW = (255, 214, 0)
DISC = (20, 20, 42)
GROOVE = (54, 54, 128)


def _rounded_mask(s: int, radius: int) -> Image.Image:
    m = Image.new("L", (s, s), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, s - 1, s - 1), radius=radius, fill=255)
    return m


def _vgradient(s: int, top, bot) -> Image.Image:
    t = np.linspace(0.0, 1.0, s)[:, None]
    arr = np.zeros((s, s, 3), np.uint8)
    for i in range(3):
        arr[..., i] = (top[i] + (bot[i] - top[i]) * t).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


def disc(size: int) -> Image.Image:
    s = size * 4  # supersample, then downscale for smooth edges
    # rounded tile with a vertical gradient background
    tile = _vgradient(s, NAVY_TOP, NAVY_BOT).convert("RGBA")
    tile.putalpha(_rounded_mask(s, int(s * 0.22)))
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    im.alpha_composite(tile)
    d = ImageDraw.Draw(im)
    # soft inner border highlight
    d.rounded_rectangle((int(s * 0.03), int(s * 0.03), s - int(s * 0.03), s - int(s * 0.03)),
                        radius=int(s * 0.19), outline=(*LAVENDER, 90), width=max(2, s // 128))

    c = s // 2
    rd = int(s * 0.37)
    # vinyl disc
    d.ellipse((c - rd, c - rd, c + rd, c + rd), fill=(*DISC, 255), outline=(*LAVENDER, 255), width=max(3, s // 48))
    for r in range(int(rd * 0.93), int(s * 0.19), -max(3, s // 26)):  # grooves
        d.ellipse((c - r, c - r, c + r, c + r), outline=(*GROOVE, 255), width=max(1, s // 190))
    # glossy sheen (top-left quarter), masked to the disc
    gloss = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gd = ImageDraw.Draw(gloss)
    gd.pieslice((c - rd, c - rd, c + rd, c + rd), 190, 320, fill=(255, 255, 255, 46))
    im.alpha_composite(gloss)
    # yellow label with a play triangle (inscribed so it reads as a media/DJ icon)
    rl = int(s * 0.175)
    d.ellipse((c - rl, c - rl, c + rl, c + rl), fill=(*YELLOW, 255))
    h = int(rl * 0.50)
    xl, xr = c - int(rl * 0.30), c + int(rl * 0.46)
    d.polygon([(xl, c - h), (xl, c + h), (xr, c)], fill=(*NAVY_BOT, 255))
    return im.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "aitomix.ico")
    logo = os.path.join(HERE, "aitomix_logo.png")      # the real AITOMIX logo (transparent corners)
    big = Image.open(logo).convert("RGBA").resize((256, 256), Image.LANCZOS) if os.path.isfile(logo) else disc(256)
    big.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(out)
