"""Full-screen visuals that move with the music (Opciones -> Visuales...), for a projector.

Opens on the second screen when there is one. Reads the master output through an
engine tap (a copy of each block; nothing else runs in the audio thread) and draws at
~60 fps with QPainter:
  Espectro      frequency bars, bass in the deck colours
  Túnel         rings that pulse on the beat of the song on air
  Osciloscopio  the waveform itself
  Estrellas     a star field that speeds up with the bass
Keys: Esc close · Space next effect · A auto change (30 s) · T title · F full screen / window.
"""
import math
import random
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QApplication, QWidget

MODES = ("spectrum", "tunnel", "scope", "stars")
NAMES = {"spectrum": "Espectro", "tunnel": "Túnel", "scope": "Osciloscopio", "stars": "Estrellas"}
SR = 44100
N = 2048
BARS = 48
AUTO_SEC = 30.0


class VisualsWindow(QWidget):
    def __init__(self, engine, title_fn=None, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.engine = engine
        self.title_fn = title_fn or (lambda: "")
        self.setWindowTitle("AITOMIX · Visuales")
        self.setStyleSheet("background: black;")
        self.mode = "spectrum"
        self.auto = False
        self.show_title = True
        self._auto_t = time.monotonic()
        self._buf = np.zeros(N, dtype=np.float32)
        self._bars = np.zeros(BARS)
        self._peak = np.zeros(BARS)
        self._bass = 0.0
        self._hint_until = time.monotonic() + 4.0
        self._stars = [(random.uniform(-1, 1), random.uniform(-1, 1), random.uniform(0.05, 1.0)) for _ in range(260)]
        self._win_freq = np.hanning(N).astype(np.float32)
        engine.taps.append(self._tap)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._frame)
        self._timer.start(16)

    # ----- audio (audio thread: only keeps the latest samples) -----
    def _tap(self, block: np.ndarray):
        m = block.mean(axis=1)
        n = len(m)
        if n >= N:
            self._buf = m[-N:].copy()
        else:
            self._buf = np.concatenate([self._buf[n:], m])

    # ----- open / close -----
    def open_on_best_screen(self):
        screens = QApplication.screens()
        target = screens[1] if len(screens) > 1 else QApplication.primaryScreen()
        self.setGeometry(target.geometry())
        self.showFullScreen()

    def closeEvent(self, e):
        self._timer.stop()
        if self._tap in self.engine.taps:
            self.engine.taps.remove(self._tap)
        super().closeEvent(e)

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key.Key_Escape:
            self.close()
        elif k in (Qt.Key.Key_Space, Qt.Key.Key_Right):
            self.next_mode()
        elif k == Qt.Key.Key_A:
            self.auto = not self.auto
            self._hint_until = time.monotonic() + 1.5
        elif k == Qt.Key.Key_T:
            self.show_title = not self.show_title
        elif k == Qt.Key.Key_F:
            self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def mouseDoubleClickEvent(self, e):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.next_mode()

    def next_mode(self):
        self.mode = MODES[(MODES.index(self.mode) + 1) % len(MODES)]
        self._auto_t = time.monotonic()
        self._hint_until = time.monotonic() + 1.5

    # ----- analysis -----
    def _analyse(self):
        x = self._buf
        sp = np.abs(np.fft.rfft(x * self._win_freq)) / (N / 4)
        f = np.fft.rfftfreq(N, 1.0 / SR)
        edges = np.geomspace(35.0, 16000.0, BARS + 1)
        bars = np.array([sp[(f >= lo) & (f < hi)].max() if np.any((f >= lo) & (f < hi))
                         else sp[min(len(sp) - 1, int(round(math.sqrt(lo * hi) / (SR / N))))]   # band narrower than a bin
                         for lo, hi in zip(edges[:-1], edges[1:])])
        bars = np.clip(np.log10(1.0 + 9.0 * bars * 3.0), 0.0, 1.0)
        self._bars = np.maximum(bars, self._bars * 0.86)                 # smooth fall
        self._peak = np.maximum(self._bars, self._peak - 0.012)
        bass = float(sp[(f >= 35) & (f < 160)].mean()) if np.any((f >= 35) & (f < 160)) else 0.0
        self._bass = max(min(1.0, bass * 6.0), self._bass * 0.85)

    def _beat(self) -> float:
        """0..1 position in the beat of the song on air (1 right on the beat)."""
        e = self.engine
        d1, d2 = e.decks[1], e.decks[2]
        d = d1 if (d1.playing and (not d2.playing or e.crossfader < 0.5)) else (d2 if d2.playing else None)
        if d is None or d.bpm <= 0:
            return 0.0
        return 1.0 - d.beat_phase()

    def _frame(self):
        if self.auto and time.monotonic() - self._auto_t > AUTO_SEC:
            self.next_mode()
        self._analyse()
        self.update()

    # ----- drawing -----
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(0, 0, 0))
        getattr(self, "_draw_" + self.mode)(p, w, h)
        if self.show_title:
            t = self.title_fn()
            if t:
                f = QFont("Segoe UI"); f.setPixelSize(max(16, h // 30)); f.setBold(True)
                p.setFont(f)
                p.setPen(QColor(255, 255, 255, 200))
                p.drawText(QRectF(0, h - h / 10, w, h / 14), Qt.AlignmentFlag.AlignCenter, t)
        if time.monotonic() < self._hint_until:
            f = QFont("Segoe UI"); f.setPixelSize(max(12, h // 55))
            p.setFont(f)
            p.setPen(QColor(255, 255, 255, 150))
            auto = "  ·  cambio automático: " + ("sí" if self.auto else "no")
            p.drawText(QRectF(0, h * 0.03, w, h / 20), Qt.AlignmentFlag.AlignCenter,
                       f"{NAMES[self.mode]}  —  Esc salir · Espacio cambiar · A automático · T título · F pantalla{auto}")
        p.end()

    def _draw_spectrum(self, p, w, h):
        bw = w / BARS
        for i, v in enumerate(self._bars):
            bh = v * h * 0.8
            hue = 0.62 - 0.62 * i / BARS
            col = QColor.fromHsvF(max(0.0, hue), 0.85, 1.0)
            g = QLinearGradient(0, h, 0, h - bh)
            g.setColorAt(0, col.darker(160))
            g.setColorAt(1, col)
            p.fillRect(QRectF(i * bw + 2, h - bh, bw - 4, bh), g)
            py = h - self._peak[i] * h * 0.8
            p.fillRect(QRectF(i * bw + 2, py - 4, bw - 4, 3), QColor(255, 255, 255, 200))

    def _draw_tunnel(self, p, w, h):
        cx, cy = w / 2, h / 2
        beat = self._beat()
        t = time.monotonic()
        for k in range(14):
            r = ((k / 14.0 + t * 0.25) % 1.0) ** 1.8 * math.hypot(w, h) * 0.6
            col = QColor.fromHsvF((k / 14.0 + t * 0.05) % 1.0, 0.8, 1.0)
            col.setAlpha(int(60 + 180 * beat * (1 - k / 14.0)))
            p.setPen(QPen(col, 2 + 10 * self._bass))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy), r, r * 0.62)
        g = QRadialGradient(QPointF(cx, cy), h * 0.25 * (0.4 + beat))
        g.setColorAt(0, QColor(255, 255, 255, int(160 * beat)))
        g.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(g)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), h * 0.3, h * 0.3)

    def _draw_scope(self, p, w, h):
        x = self._buf[-1024:]
        pts = [QPointF(i * w / (len(x) - 1), h / 2 - float(v) * h * 0.42) for i, v in enumerate(x)]
        col = QColor.fromHsvF((time.monotonic() * 0.07) % 1.0, 0.7, 1.0)
        p.setPen(QPen(col, 3))
        for a, b in zip(pts[:-1], pts[1:]):
            p.drawLine(a, b)

    def _draw_stars(self, p, w, h):
        cx, cy = w / 2, h / 2
        speed = 0.004 + 0.05 * self._bass
        new = []
        p.setPen(Qt.PenStyle.NoPen)
        for (x, y, z) in self._stars:
            z -= speed
            if z <= 0.02:
                x, y, z = random.uniform(-1, 1), random.uniform(-1, 1), 1.0
            sx, sy = cx + x / z * cx * 0.5, cy + y / z * cy * 0.5
            size = max(1.0, (1.0 - z) * 5)
            c = int(255 * (1.0 - z))
            p.setBrush(QColor(c, c, 255))
            p.drawEllipse(QPointF(sx, sy), size, size)
            new.append((x, y, z))
        self._stars = new
