"""Waveform display for mixing (replaces the classic AtomixMP3 <rhythm> energy curve).

Two lanes (deck A on top, deck B below) scroll past a fixed centre playhead on the same
real-time scale, so when the decks are in sync their beat lines line up vertically:
  - 3-band colouring: low (kick/bass) blue, mids amber, highs white
  - beat grid (bar lines brighter), cue point, active loop, played part dimmed
  - phase meter between the lanes: how far deck B's beat is from deck A's
  - per-lane stem buttons (vocals / drums / bass / other) with the separation status
"""
import math

import numpy as np
from PySide6.QtCore import QRect, QRectF, Qt, QPointF
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF

from audio_engine import SAMPLE_RATE, STEM_KEYS, WAVE_RATE

TILE = 2048                    # waveform columns per cached image tile
SIDE_W = 66                    # left control column (deck letter, BPM, stem buttons)
GAP_H = 6                      # phase meter strip between the lanes

# Stem buttons: key, label, colour (2 x 2 grid per lane)
STEM_BUTTONS = [("vocals", "VOZ", "#38D39F"), ("drums", "BAT", "#FF9F1C"),
                ("bass", "BAJ", "#4D8DFF"), ("other", "RES", "#C77DFF")]

BAND_COLORS = ((0x2D, 0x6B, 0xFF), (0xFF, 0xA7, 0x26), (0xF2, 0xF2, 0xF2))  # low, mid, high
BAND_SCALE = (1.0, 0.5, 0.2)     # relative height of each band (normalised per band in the data)
BAND_GAMMA = 0.8
DECK_COLORS = {1: QColor("#4D8DFF"), 2: QColor("#FF9F1C")}


class WaveformView:
    def __init__(self, engine):
        self.engine = engine
        self.sec_window = 8.0      # real-time seconds across the waveform (mouse wheel zooms)
        self._tiles: dict[int, tuple] = {}   # chan -> (key, {tile index: QImage})
        self.labels = {"vocals": "VOZ", "drums": "BAT", "bass": "BAJ", "other": "RES"}
        self.status_text = {"eq": "EQ", "ai": "IA"}

    # ---------- geometry ----------
    @staticmethod
    def lanes(r) -> dict[int, QRect]:
        lane_h = (r.h - GAP_H) // 2
        return {1: QRect(r.x, r.y, r.w, lane_h), 2: QRect(r.x, r.y + lane_h + GAP_H, r.w, r.h - lane_h - GAP_H)}

    @staticmethod
    def stem_rects(lane: QRect) -> dict[str, QRect]:
        bw, bh = (SIDE_W - 6) // 2, max(10, (lane.height() - 17) // 2)
        out = {}
        for i, (key, _, _) in enumerate(STEM_BUTTONS):
            cx = lane.x() + 2 + (i % 2) * (bw + 2)
            cy = lane.y() + 14 + (i // 2) * (bh + 2)
            out[key] = QRect(cx, cy, bw, bh)
        return out

    def hit_stem(self, r, x: int, y: int) -> tuple[int, str] | None:
        for chan, lane in self.lanes(r).items():
            for key, rect in self.stem_rects(lane).items():
                if rect.contains(x, y):
                    return chan, key
        return None

    def in_wave(self, r, x: int, y: int) -> bool:
        return r.x + SIDE_W <= x < r.x + r.w and r.y <= y < r.y + r.h

    def zoom(self, steps: float):
        self.sec_window = float(np.clip(self.sec_window * (0.85 ** steps), 3.0, 24.0))

    # ---------- waveform tiles ----------
    def _tile(self, chan: int, deck, idx: int, h: int) -> QImage | None:
        key = (deck.load_id, h)
        cached = self._tiles.get(chan)
        if cached is None or cached[0] != key:
            cached = (key, {})
            self._tiles[chan] = cached
        img = cached[1].get(idx)
        if img is None:
            img = self._build_tile(deck.wave, idx, h)
            cached[1][idx] = img
        return img

    @staticmethod
    def _build_tile(wave: np.ndarray, idx: int, h: int) -> QImage | None:
        seg = wave[idx * TILE:(idx + 1) * TILE]
        if len(seg) == 0:
            return None
        w = len(seg)
        half = (h - 2) / 2.0
        # Each band at its own height, drawn low -> mid -> high on top of each other:
        # kicks stand out as tall blue peaks, vocals/synths as amber, hi-hats as white.
        heights = [np.clip(seg[:, i], 0.0, 1.0) ** BAND_GAMMA * scale * half
                   for i, scale in enumerate(BAND_SCALE)]
        dist = np.abs(np.arange(h, dtype=np.float32) - (h - 1) / 2.0)[:, None]
        img = np.zeros((h, w, 4), dtype=np.uint8)  # BGRA
        for hh, (r_, g_, b_) in zip(heights, BAND_COLORS):
            m = dist <= hh[None, :]
            # brighter towards the centre line, a bit darker at the tips
            shade = (1.0 - 0.35 * np.clip(dist / (hh[None, :] + 1e-3), 0, 1))
            for c, v in ((0, b_), (1, g_), (2, r_)):
                img[..., c] = np.where(m, (v * shade).astype(np.uint8), img[..., c])
            img[..., 3] = np.where(m, 255, img[..., 3])
        qimg = QImage(img.tobytes(), w, h, w * 4, QImage.Format.Format_ARGB32)
        return qimg.copy()

    # ---------- painting ----------
    def paint(self, p: QPainter, r):
        p.save()
        p.setClipRect(r.x, r.y, r.w, r.h)
        p.fillRect(QRect(r.x, r.y, r.w, r.h), QColor(6, 6, 10, 215))
        lanes = self.lanes(r)
        wave_x = r.x + SIDE_W
        wave_w = r.w - SIDE_W
        mid_x = wave_x + wave_w // 2
        px_per_sec = wave_w / self.sec_window
        for chan, lane in lanes.items():
            self._paint_lane(p, chan, lane, wave_x, wave_w, mid_x, px_per_sec)
        self._paint_phase(p, r, lanes, wave_x, wave_w, mid_x)
        # centre playhead
        p.setPen(QPen(QColor(255, 255, 255, 235), 1))
        p.drawLine(mid_x, r.y, mid_x, r.y + r.h)
        tri = QPolygonF([QPointF(mid_x - 4, r.y), QPointF(mid_x + 4, r.y), QPointF(mid_x, r.y + 5)])
        p.setBrush(QColor(255, 255, 255))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(tri)
        p.restore()

    def _paint_lane(self, p: QPainter, chan: int, lane: QRect, wave_x: int, wave_w: int, mid_x: int, pps: float):
        d = self.engine.decks[chan]
        pr = self.engine.pitch_range
        wl = QRect(wave_x, lane.y(), wave_w, lane.height())
        p.fillRect(wl, QColor(14, 14, 22, 230))
        cy = lane.y() + lane.height() // 2
        p.setPen(QPen(QColor(255, 255, 255, 28), 1))
        p.drawLine(wave_x, cy, wave_x + wave_w, cy)
        self._paint_side(p, chan, d, lane)
        if d.samples is None or len(d.wave) == 0:
            return
        p.save()
        p.setClipRect(wl)
        self._paint_wave(p, chan, d, lane, wave_x, wave_w, mid_x, pps)
        p.restore()

    def _paint_wave(self, p: QPainter, chan: int, d, lane: QRect, wave_x: int, wave_w: int, mid_x: int, pps: float):
        pr = self.engine.pitch_range
        speed = max(0.05, d.speed_ratio(pr))
        pos = d.position_sec()
        # track seconds per screen pixel
        tps = speed / pps
        # visible track span
        t0 = pos - (mid_x - wave_x) * tps
        t1 = pos + (wave_x + wave_w - mid_x) * tps
        c0, c1 = int(math.floor(t0 * WAVE_RATE)), int(math.ceil(t1 * WAVE_RATE))
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        for ti in range(max(0, c0 // TILE), max(0, c1 // TILE) + 1):
            img = self._tile(chan, d, ti, lane.height())
            if img is None:
                continue
            col0 = ti * TILE
            x0 = mid_x + ((col0 / WAVE_RATE) - pos) / tps
            x1 = mid_x + (((col0 + img.width()) / WAVE_RATE) - pos) / tps
            p.drawImage(QRectF(x0, lane.y(), x1 - x0, lane.height()), img, QRectF(0, 0, img.width(), img.height()))
        # loop region
        if d.loop_beats and d.loop_end > d.loop_start:
            lx0 = mid_x + (d.loop_start / SAMPLE_RATE - pos) / tps
            lx1 = mid_x + (d.loop_end / SAMPLE_RATE - pos) / tps
            p.fillRect(QRectF(lx0, lane.y(), lx1 - lx0, lane.height()), QColor(56, 211, 159, 60))
            p.setPen(QPen(QColor(56, 211, 159, 220), 1))
            p.drawLine(QPointF(lx0, lane.y()), QPointF(lx0, lane.y() + lane.height()))
            p.drawLine(QPointF(lx1, lane.y()), QPointF(lx1, lane.y() + lane.height()))
        # beat grid
        if d.bpm > 0:
            beat = 60.0 / d.bpm
            k0 = int(math.floor((t0 - d.first_beat_sec) / beat))
            k1 = int(math.ceil((t1 - d.first_beat_sec) / beat))
            if k1 - k0 < 400:
                for k in range(k0, k1 + 1):
                    tb = d.first_beat_sec + k * beat
                    if tb < 0:
                        continue
                    bx = mid_x + (tb - pos) / tps
                    bar = k % 4 == 0
                    p.setPen(QPen(QColor(255, 255, 255, 150 if bar else 55), 1))
                    p.drawLine(QPointF(bx, lane.y()), QPointF(bx, lane.y() + lane.height()))
                    if bar:
                        p.setBrush(DECK_COLORS[chan])
                        p.setPen(Qt.PenStyle.NoPen)
                        p.drawPolygon(QPolygonF([QPointF(bx - 3, lane.y()), QPointF(bx + 3, lane.y()),
                                                 QPointF(bx, lane.y() + 4)]))
        # cue point
        cx = mid_x + (d.cue_pos / SAMPLE_RATE - pos) / tps
        if wave_x <= cx <= wave_x + wave_w:
            p.setPen(QPen(QColor("#FFD400"), 1))
            p.drawLine(QPointF(cx, lane.y()), QPointF(cx, lane.y() + lane.height()))
            p.setBrush(QColor("#FFD400"))
            p.setPen(Qt.PenStyle.NoPen)
            yb = lane.y() + lane.height()
            p.drawPolygon(QPolygonF([QPointF(cx - 4, yb), QPointF(cx + 4, yb), QPointF(cx, yb - 5)]))
        # already played: dimmed
        p.fillRect(QRect(wave_x, lane.y(), mid_x - wave_x, lane.height()), QColor(0, 0, 0, 95))

    def _paint_side(self, p: QPainter, chan: int, d, lane: QRect):
        side = QRect(lane.x(), lane.y(), SIDE_W, lane.height())
        p.fillRect(side, QColor(20, 20, 28, 235))
        col = DECK_COLORS[chan]
        f = QFont("Segoe UI")
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        p.setPen(col)
        p.drawText(QRect(side.x() + 3, side.y(), 14, 13), Qt.AlignmentFlag.AlignVCenter, "A" if chan == 1 else "B")
        p.setPen(QColor(235, 235, 240))
        f.setBold(False)
        f.setPixelSize(10)
        p.setFont(f)
        if d.samples is not None:
            bpm = d.effective_bpm(self.engine.pitch_range)
            p.drawText(QRect(side.x() + 14, side.y(), SIDE_W - 16, 13), Qt.AlignmentFlag.AlignVCenter, f"{bpm:.1f}")
            if d.stem_progress >= 0:
                st, stc = f"{int(d.stem_progress * 100)}%", QColor("#FFD400")
            elif d.stem_source:
                st, stc = self.status_text.get(d.stem_source, ""), QColor("#38D39F") if d.stem_source == "ai" else QColor(170, 170, 180)
            else:
                st, stc = "…", QColor(170, 170, 180)
            p.setPen(stc)
            p.drawText(QRect(side.x(), side.y(), SIDE_W - 3, 13),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, st)
        f.setPixelSize(9)
        f.setBold(True)
        p.setFont(f)
        ready = d.stems is not None
        for key, rect in self.stem_rects(lane).items():
            colour = QColor(next(c for k, _, c in STEM_BUTTONS if k == key))
            on = d.stem_on[key]
            if on:
                bg = QColor(colour)
                bg.setAlpha(230 if ready else 90)
                p.setBrush(bg)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(QRectF(rect), 3, 3)
                p.setPen(QColor(10, 10, 14))
            else:
                p.setBrush(QColor(30, 30, 38))
                p.setPen(QPen(colour, 1))
                p.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
                p.setPen(QColor(colour.red(), colour.green(), colour.blue(), 200))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.labels.get(key, key[:3].upper()))

    def _paint_phase(self, p: QPainter, r, lanes, wave_x: int, wave_w: int, mid_x: int):
        y = lanes[1].bottom() + 1
        strip = QRect(wave_x, y, wave_w, GAP_H)
        p.fillRect(strip, QColor(0, 0, 0, 200))
        d1, d2 = self.engine.decks[1], self.engine.decks[2]
        if d1.samples is None or d2.samples is None or d1.bpm <= 0 or d2.bpm <= 0:
            return
        # beat offset of B relative to A, in beats, wrapped to -0.5..0.5
        diff = d2.beat_phase() - d1.beat_phase()
        diff -= round(diff)
        span = wave_w * 0.25
        x = mid_x + diff * 2 * span
        ok = abs(diff) < 0.025
        col = QColor("#38D39F") if ok else (QColor("#FFD400") if abs(diff) < 0.08 else QColor("#FF4D4D"))
        p.fillRect(QRectF(min(mid_x, x), y + 1, max(2.0, abs(x - mid_x)), GAP_H - 2), col)
        p.setPen(QPen(QColor(255, 255, 255, 120), 1))
        for k in (-1, 1):
            p.drawLine(int(mid_x + k * span), y, int(mid_x + k * span), y + GAP_H)
