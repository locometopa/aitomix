"""Waveform display for mixing (replaces the classic AtomixMP3 <rhythm> energy curve).

One row: decks A and B are drawn on top of each other around the same centre line, on
the same real-time scale and past a fixed centre playhead, so beat matching is visual:
  - each deck in its own colour (A blue, B orange), shaded by band (lows darker and
    stronger, highs lighter); drawn additively, so where both kicks coincide the
    waveform turns bright white
  - beat grids: deck A's lines in the upper half, deck B's in the lower half; when the
    decks are in sync they join into one continuous line through the centre
  - cue point and active loop on each deck's half, played part dimmed
  - phase meter under the row: how far deck B's beat is from deck A's
The stem buttons are the 'Stems' effect in the Effects panel (fxrack.FxUnit).
"""
import math

import numpy as np
from PySide6.QtCore import QRect, QRectF, Qt, QPointF
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF

from audio_engine import SAMPLE_RATE, WAVE_RATE

TILE = 2048                    # waveform columns per cached image tile
SIDE_W = 0                     # no info column: the waveform uses the whole width
GAP_H = 6                      # phase meter strip under the row

BAND_SCALE = (1.0, 0.5, 0.2)     # relative height of each band (normalised per band in the data)
BAND_GAMMA = 0.8
DECK_COLORS = {1: QColor("#4D8DFF"), 2: QColor("#FF9F1C")}
# Per deck: colour of the low / mid / high band (kept below full brightness so the
# additive overlap of both decks lights up)
DECK_BANDS = {
    1: ((0x1E, 0x5C, 0xE6), (0x4C, 0x9A, 0xF0), (0xA8, 0xCC, 0xF5)),
    2: ((0xE6, 0x6E, 0x0A), (0xF0, 0xA4, 0x40), (0xF5, 0xD8, 0xA8)),
}
WAVE_GAIN = 0.78
WAVE_SIZES = {"small": 0.55, "medium": 0.8, "large": 1.0}     # wave height (Opciones -> Ondas: tamaño)
WAVE_SHAPES = ("filled", "bars", "outline", "halves")           # Opciones -> Ondas: forma
BAR_W, BAR_GAP = 3, 1


class WaveformView:
    def __init__(self, engine):
        self.engine = engine
        self.sec_window = 8.0      # real-time seconds across the waveform (mouse wheel zooms)
        self._tiles: dict[int, tuple] = {}   # chan -> (key, {tile index: QImage})
        self.status_text = {"eq": "EQ", "ai": "IA"}
        self.model_progress = lambda: -1.0    # AI model download (set by the main window)
        self.size = "large"
        self.shape = "filled"

    # ---------- geometry ----------
    @staticmethod
    def row(r) -> QRect:
        """The waveform row (both decks), without the info column and the phase strip."""
        return QRect(r.x + SIDE_W, r.y, r.w - SIDE_W, r.h - GAP_H)

    @staticmethod
    def lanes(r) -> dict[int, QRect]:
        """Upper half = deck A, lower half = deck B (beat grid, cue, loop and scratching)."""
        top = (r.h - GAP_H) // 2
        return {1: QRect(r.x, r.y, r.w, top), 2: QRect(r.x, r.y + top, r.w, r.h - GAP_H - top)}

    def in_wave(self, r, x: int, y: int) -> bool:
        return r.x + SIDE_W <= x < r.x + r.w and r.y <= y < r.y + r.h

    def sec_per_px(self, r, d) -> float:
        """Seconds of the song per screen pixel for deck d (dragging the waveform)."""
        row = self.row(r)
        speed = max(0.05, d.speed_ratio(self.engine.pitch_range))
        return speed * self.sec_window / max(1, row.width())

    def zoom(self, steps: float):
        self.sec_window = float(np.clip(self.sec_window * (0.85 ** steps), 3.0, 24.0))

    # ---------- waveform tiles ----------
    def _tile(self, chan: int, deck, idx: int, h: int) -> QImage | None:
        key = (deck.load_id, h, self.shape, self.size)
        cached = self._tiles.get(chan)
        if cached is None or cached[0] != key:
            cached = (key, {})
            self._tiles[chan] = cached
        img = cached[1].get(idx)
        if img is None:
            img = self._build_tile(deck.wave, idx, h, chan, self.shape, WAVE_SIZES.get(self.size, 1.0))
            cached[1][idx] = img
        return img

    @staticmethod
    def _build_tile(wave: np.ndarray, idx: int, h: int, chan: int = 1, shape: str = "filled",
                    size: float = 1.0) -> QImage | None:
        seg = wave[idx * TILE:(idx + 1) * TILE]
        if len(seg) == 0:
            return None
        w = len(seg)
        half = (h - 2) / 2.0
        if shape == "halves":                 # A grows up from the centre line, B down: no overlap
            half = h - 2.0
        # Each band at its own height, drawn low -> mid -> high on top of each other:
        # kicks stand out as tall dark-coloured peaks, mids/highs as lighter shades.
        heights = [np.clip(seg[:, i], 0.0, 1.0) ** BAND_GAMMA * scale * half * size
                   for i, scale in enumerate(BAND_SCALE)]
        if shape == "bars":                   # same height across each bar, 1 px gap between bars
            n = (w + BAR_W - 1) // BAR_W
            pad = n * BAR_W - w
            heights = [np.repeat(np.pad(hh, (0, pad)).reshape(n, BAR_W).max(axis=1), BAR_W)[:w] for hh in heights]
        ys = np.arange(h, dtype=np.float32)
        if shape == "halves":
            dist = ((h - 1) - ys if chan == 1 else ys)[:, None]   # tile is placed on its half
        else:
            dist = np.abs(ys - (h - 1) / 2.0)[:, None]
        img = np.zeros((h, w, 4), dtype=np.uint8)  # BGRA, black = nothing (additive drawing)
        bands = DECK_BANDS.get(chan, DECK_BANDS[1])
        if shape == "outline":                # only the edge of the waveform + a faint fill
            hh = np.maximum.reduce(heights)
            hh = np.convolve(np.pad(hh, 2, mode="edge"), np.ones(5) / 5.0, mode="valid")   # smooth the line
            prev = np.concatenate([hh[:1], hh[:-1]])
            lo = np.minimum(hh, prev)[None, :] - 0.8      # join each column to the previous one:
            hi = np.maximum(hh, prev)[None, :] + 0.8      # a continuous line, not loose dots
            r_, g_, b_ = bands[1]
            edge = (dist >= lo) & (dist <= hi)
            inside = dist < hh[None, :]
            for c, v in ((0, b_), (1, g_), (2, r_)):
                img[..., c] = np.where(edge, int(v * WAVE_GAIN * 1.2) if v * 1.2 < 255 else 255,
                                       np.where(inside, int(v * 0.18), 0))
        else:
            for hh, (r_, g_, b_) in zip(heights, bands):
                m = dist <= hh[None, :]
                # brighter towards the centre line, a bit darker at the tips
                shade = WAVE_GAIN * (1.0 - 0.35 * np.clip(dist / (hh[None, :] + 1e-3), 0, 1))
                for c, v in ((0, b_), (1, g_), (2, r_)):
                    img[..., c] = np.where(m, (v * shade).astype(np.uint8), img[..., c])
        if shape == "bars":
            gap = (np.arange(w) % BAR_W) == BAR_W - 1
            img[:, gap, :3] = 0
        img[..., 3] = 255
        qimg = QImage(img.tobytes(), w, h, w * 4, QImage.Format.Format_ARGB32_Premultiplied)
        return qimg.copy()

    # ---------- painting ----------
    def paint(self, p: QPainter, r):
        p.save()
        p.setClipRect(r.x, r.y, r.w, r.h)
        p.fillRect(QRect(r.x, r.y, r.w, r.h), QColor(6, 6, 10, 215))
        row = self.row(r)
        wave_x, wave_w = row.x(), row.width()
        mid_x = wave_x + wave_w // 2
        px_per_sec = wave_w / self.sec_window
        lanes = self.lanes(r)
        p.fillRect(row, QColor(10, 10, 16))
        cy = row.y() + row.height() // 2

        # both waveforms, added on top of each other
        p.save()
        p.setClipRect(row)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        for chan in (1, 2):
            d = self.engine.decks[chan]
            if d.samples is not None and len(d.wave):
                self._paint_wave(p, chan, d, row, mid_x, px_per_sec)
        p.restore()

        p.setPen(QPen(QColor(255, 255, 255, 34), 1))
        p.drawLine(wave_x, cy, wave_x + wave_w, cy)
        p.save()
        p.setClipRect(row)
        for chan in (1, 2):
            d = self.engine.decks[chan]
            if d.samples is not None and len(d.wave):
                half = QRect(wave_x, lanes[chan].y(), wave_w, lanes[chan].height())
                self._paint_marks(p, chan, d, half, row, mid_x, px_per_sec)
        # already played: dimmed
        p.fillRect(QRect(wave_x, row.y(), mid_x - wave_x, row.height()), QColor(0, 0, 0, 90))
        p.restore()

        self._paint_phase(p, r, row, mid_x)
        # centre playhead
        p.setPen(QPen(QColor(255, 255, 255, 235), 1))
        p.drawLine(mid_x, r.y, mid_x, r.y + r.h)
        tri = QPolygonF([QPointF(mid_x - 4, r.y), QPointF(mid_x + 4, r.y), QPointF(mid_x, r.y + 5)])
        p.setBrush(QColor(255, 255, 255))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(tri)
        p.restore()

    def _view(self, d, row: QRect, mid_x: int, pps: float):
        """(track position, track seconds per pixel, visible span t0..t1)."""
        speed = max(0.05, d.speed_ratio(self.engine.pitch_range))
        pos = d.position_sec()
        tps = speed / pps
        return pos, tps, pos - (mid_x - row.x()) * tps, pos + (row.right() + 1 - mid_x) * tps

    def _paint_wave(self, p: QPainter, chan: int, d, row: QRect, mid_x: int, pps: float):
        pos, tps, t0, t1 = self._view(d, row, mid_x, pps)
        c0, c1 = int(math.floor(t0 * WAVE_RATE)), int(math.ceil(t1 * WAVE_RATE))
        if self.shape == "halves":
            th = row.height() // 2
            y0 = row.y() if chan == 1 else row.y() + row.height() - th
        else:
            th, y0 = row.height(), row.y()
        for ti in range(max(0, c0 // TILE), max(0, c1 // TILE) + 1):
            img = self._tile(chan, d, ti, th)
            if img is None:
                continue
            col0 = ti * TILE
            x0 = mid_x + ((col0 / WAVE_RATE) - pos) / tps
            x1 = mid_x + (((col0 + img.width()) / WAVE_RATE) - pos) / tps
            p.drawImage(QRectF(x0, y0, x1 - x0, th), img, QRectF(0, 0, img.width(), img.height()))

    def _paint_marks(self, p: QPainter, chan: int, d, half: QRect, row: QRect, mid_x: int, pps: float):
        """Loop, beat grid and cue of one deck, on its half of the row."""
        pos, tps, t0, t1 = self._view(d, row, mid_x, pps)
        col = DECK_COLORS[chan]
        top, bot = half.y(), half.y() + half.height()
        edge = top if chan == 1 else bot          # outer edge: marker triangles point inwards
        inward = 1 if chan == 1 else -1
        # loop region
        if d.loop_beats and d.loop_end > d.loop_start:
            lx0 = mid_x + (d.loop_start / SAMPLE_RATE - pos) / tps
            lx1 = mid_x + (d.loop_end / SAMPLE_RATE - pos) / tps
            p.fillRect(QRectF(lx0, top, lx1 - lx0, half.height()), QColor(56, 211, 159, 55))
            p.setPen(QPen(QColor(56, 211, 159, 220), 1))
            p.drawLine(QPointF(lx0, top), QPointF(lx0, bot))
            p.drawLine(QPointF(lx1, top), QPointF(lx1, bot))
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
                    lc = QColor(col)
                    lc.setAlpha(210 if bar else 95)
                    p.setPen(QPen(lc, 1))
                    p.drawLine(QPointF(bx, top), QPointF(bx, bot))
                    if bar:
                        p.setBrush(col)
                        p.setPen(Qt.PenStyle.NoPen)
                        p.drawPolygon(QPolygonF([QPointF(bx - 3, edge), QPointF(bx + 3, edge),
                                                 QPointF(bx, edge + 4 * inward)]))
        # hot cues (controller pads): numbered red flags on this deck's half
        hot = QColor("#FF3B30")
        for i, hc in enumerate(getattr(d, "hotcues", ()) or ()):
            if hc is None:
                continue
            hx = mid_x + (hc / SAMPLE_RATE - pos) / tps
            if row.x() - 10 <= hx <= row.right():
                p.setPen(QPen(hot, 1))
                p.drawLine(QPointF(hx, top), QPointF(hx, bot))
                fy = top if chan == 1 else bot - 11
                p.setBrush(hot)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRect(QRectF(hx, fy, 9, 11))
                f = QFont("Segoe UI")
                f.setPixelSize(9)
                f.setBold(True)
                p.setFont(f)
                p.setPen(QColor(12, 12, 14))
                p.drawText(QRectF(hx, fy, 9, 11), Qt.AlignmentFlag.AlignCenter, str(i + 1))
        # cue point
        cx = mid_x + (d.cue_pos / SAMPLE_RATE - pos) / tps
        if row.x() <= cx <= row.right():
            p.setPen(QPen(QColor("#FFD400"), 1))
            p.drawLine(QPointF(cx, top), QPointF(cx, bot))
            p.setBrush(QColor("#FFD400"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRect(QRectF(cx - 3, edge if chan == 1 else edge - 5, 6, 5))

    def _paint_side(self, p: QPainter, chan: int, d, lane: QRect):
        side = QRect(lane.x(), lane.y(), SIDE_W, lane.height())
        p.fillRect(side.adjusted(0, 0, -1, 0), QColor(20, 20, 28, 235))
        col = DECK_COLORS[chan]
        p.fillRect(QRect(side.x(), side.y() + 2, 3, side.height() - 4), col)
        f = QFont("Segoe UI")
        f.setPixelSize(13)
        f.setBold(True)
        p.setFont(f)
        p.setPen(col)
        line_h = 14
        y0 = side.y() + max(0, (side.height() - 3 * line_h) // 2)
        p.drawText(QRect(side.x() + 6, y0, SIDE_W - 8, line_h), Qt.AlignmentFlag.AlignVCenter, "A" if chan == 1 else "B")
        if d.samples is None:
            return
        f.setBold(False)
        f.setPixelSize(10)
        p.setFont(f)
        p.setPen(QColor(235, 235, 240))
        bpm = d.effective_bpm(self.engine.pitch_range)
        p.drawText(QRect(side.x() + 6, y0 + line_h, SIDE_W - 8, line_h), Qt.AlignmentFlag.AlignVCenter, f"{bpm:.1f}")
        mp = self.model_progress()
        if d.stem_progress >= 0:
            st, stc = f"{int(d.stem_progress * 100)}%", QColor("#FFD400")
        elif mp >= 0 and d.stem_source != "ai":
            st, stc = f"IA ↓{int(mp * 100)}%", QColor("#FFD400")
        elif d.stem_source:
            st = self.status_text.get(d.stem_source, "")
            stc = QColor("#38D39F") if d.stem_source == "ai" else QColor(170, 170, 180)
        else:
            st, stc = "…", QColor(170, 170, 180)
        p.setPen(stc)
        p.drawText(QRect(side.x() + 6, y0 + 2 * line_h, SIDE_W - 8, line_h), Qt.AlignmentFlag.AlignVCenter, st)

    def _paint_phase(self, p: QPainter, r, row: QRect, mid_x: int):
        y = row.bottom() + 1
        strip = QRect(row.x(), y, row.width(), GAP_H)
        p.fillRect(strip, QColor(0, 0, 0, 200))
        d1, d2 = self.engine.decks[1], self.engine.decks[2]
        if d1.samples is None or d2.samples is None or d1.bpm <= 0 or d2.bpm <= 0:
            return
        # beat offset of B relative to A, in beats, wrapped to -0.5..0.5
        diff = d2.beat_phase() - d1.beat_phase()
        diff -= round(diff)
        span = row.width() * 0.25
        x = mid_x + diff * 2 * span
        ok = abs(diff) < 0.025
        col = QColor("#38D39F") if ok else (QColor("#FFD400") if abs(diff) < 0.08 else QColor("#FF4D4D"))
        p.fillRect(QRectF(min(mid_x, x), y + 1, max(2.0, abs(x - mid_x)), GAP_H - 2), col)
        p.setPen(QPen(QColor(255, 255, 255, 120), 1))
        for k in (-1, 1):
            p.drawLine(int(mid_x + k * span), y, int(mid_x + k * span), y + GAP_H)
