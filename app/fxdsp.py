"""DSP of the newer deck effects (all block-based numpy, called from Deck.render with the
deck lock held). Parameters are normalised 0..1 like the older effects in audio_engine.

  Gate     beat-synced volume chop ("trans"): rhythm 1/8..1 beat, depth
  Roll     loop roll: a 1/16..1/2 beat slice repeats while held; the song runs on
           underneath, so letting go lands where the song would be
  Crush    bitcrusher: bit depth 16 -> 4 and sample rate reduction
  Phaser   4 all-pass stages swept by a slow LFO
  Reverb   Schroeder/Freeverb-style: 4 combs + 2 all-pass, rings out when switched off
"""
import math

import numpy as np

lfilter = None   # scipy.signal.lfilter; lo carga audio_engine.preload_scipy() en segundo plano


def _ensure_lfilter():
    global lfilter
    if lfilter is None:
        from scipy.signal import lfilter as _lf
        lfilter = _lf
    return lfilter

SR = 44100

GATE_DIVS = (8, 4, 2, 1)              # chops per beat: 1/8, 1/4, 1/2, 1 beat
ROLL_BEATS = (1 / 16, 1 / 8, 1 / 4, 1 / 2)


def pick(seq, v: float):
    return seq[min(len(seq) - 1, int(min(v, 0.999) * len(seq)))]


def gate(out: np.ndarray, frames: int, phase0: float, beats_per_frame: float, rate_v: float, depth: float):
    """phase0 = beat phase at the block start, beats_per_frame = beats the song moves per output frame."""
    div = pick(GATE_DIVS, rate_v)
    ph = (phase0 + np.arange(frames, dtype=np.float64) * beats_per_frame) * div
    # smooth square: open on the first half of each chop, closed (1 - depth) on the second
    sq = 0.5 + 0.5 * np.tanh(14.0 * np.sin(2.0 * np.pi * ph))
    g = (1.0 - depth) + depth * sq
    return out * g[:, None].astype(np.float32)


class Roll:
    def __init__(self):
        self.buf = None
        self.pos = 0.0

    def capture(self, deck_mix_fn, start: int, n_total: int, beat_frames: float, len_v: float):
        n = int(max(512, beat_frames * pick(ROLL_BEATS, len_v)))
        end = min(n_total, start + n)
        if end - start < 256:
            self.buf = None
            return
        buf = np.array(deck_mix_fn(slice(start, end)), dtype=np.float32)
        fade = min(64, len(buf) // 8)
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)[:, None]
        buf[:fade] *= ramp
        buf[-fade:] *= ramp[::-1]
        self.buf, self.pos = buf, 0.0

    def process(self, frames: int, rate: float) -> np.ndarray | None:
        b = self.buf
        if b is None or len(b) == 0:
            return None
        n = len(b)
        step = abs(rate) if abs(rate) > 1e-4 else 1.0
        idx = (self.pos + np.arange(frames, dtype=np.float64) * step) % n
        i0 = np.floor(idx).astype(np.int32)
        i1 = (i0 + 1) % n
        frac = (idx - i0)[:, None]
        self.pos = float((self.pos + frames * step) % n)
        return (b[i0] * (1.0 - frac) + b[i1] * frac).astype(np.float32)


def crush(out: np.ndarray, bits_v: float, down_v: float) -> np.ndarray:
    bits = 16.0 - 12.0 * bits_v                     # 16 .. 4 bits
    k = 1 + int(round(down_v * 15))                 # keep 1 sample in k (sample and hold)
    y = out
    if k > 1:
        idx = (np.arange(len(out)) // k) * k
        y = out[idx]
    q = 2.0 ** (bits - 1)
    return (np.round(y * q) / q).astype(np.float32)


class Phaser:
    STAGES = 4

    def __init__(self):
        self.zi = np.zeros((self.STAGES, 2, 1), dtype=np.float64)
        self.phase = 0.0

    def process(self, out: np.ndarray, frames: int, rate_v: float, depth_v: float) -> np.ndarray:
        lfo_hz = 0.05 + 1.95 * rate_v
        lfo = 0.5 + 0.5 * math.sin(self.phase)
        self.phase = (self.phase + 2 * math.pi * lfo_hz * frames / SR) % (2 * math.pi)
        f = 300.0 * (2500.0 / 300.0) ** lfo                 # sweep 300 Hz .. 2.5 kHz
        t = math.tan(math.pi * f / SR)
        a = (t - 1.0) / (t + 1.0)
        b, aa = np.array([a, 1.0]), np.array([1.0, a])
        lf = lfilter
        if lf is None:
            return out   # scipy aun cargando: un instante sin faser (inaudible)
        y = out.astype(np.float64)
        for s in range(self.STAGES):
            for ch in range(2):
                y[:, ch], self.zi[s, ch] = lf(b, aa, y[:, ch], zi=self.zi[s, ch])
        mix = 0.5 * depth_v + 0.2
        return (out * (1.0 - mix) + y.astype(np.float32) * mix).astype(np.float32)


class Reverb:
    COMBS = (1557, 1617, 1491, 1422)
    ALLPASS = (601, 701)
    SPREAD = 23                                       # right channel delays a bit longer: width

    def __init__(self):
        self.comb = [[np.zeros(d + c * self.SPREAD, np.float32) for d in self.COMBS] for c in range(2)]
        self.cidx = [[0] * len(self.COMBS) for _ in range(2)]
        self.ap = [[np.zeros(d + c * self.SPREAD, np.float32) for d in self.ALLPASS] for c in range(2)]
        self.aidx = [[0] * len(self.ALLPASS) for _ in range(2)]
        self.tail = 0

    def reset(self):
        for c in range(2):
            for b in self.comb[c] + self.ap[c]:
                b[:] = 0.0

    @staticmethod
    def _ring(buf, idx, x, fn):
        """Process x (len <= len(buf)) through a ring buffer delay; fn(x, delayed) -> (y, write)."""
        n, L = len(x), len(buf)
        pos = (idx + np.arange(n)) % L
        delayed = buf[pos]
        y, write = fn(x, delayed)
        buf[pos] = write
        return y, (idx + n) % L

    def _chunk(self, x2: np.ndarray, g: float) -> np.ndarray:
        wet = np.zeros_like(x2)
        for c in range(2):
            x = x2[:, c]
            acc = np.zeros_like(x)
            for i, buf in enumerate(self.comb[c]):
                y, self.cidx[c][i] = self._ring(buf, self.cidx[c][i], x,
                                                lambda xx, d: (xx + g * d, xx + g * d))
                acc += y
            y = acc * 0.25
            for i, buf in enumerate(self.ap[c]):
                # Schroeder all-pass: v = y + 0.5 v[n-D]; out = -0.5 v + v[n-D]
                y, self.aidx[c][i] = self._ring(buf, self.aidx[c][i], y,
                                                lambda xx, d: (-0.5 * (xx + 0.5 * d) + d, xx + 0.5 * d))
            wet[:, c] = y
        return wet

    def process(self, out: np.ndarray, size_v: float, mix_v: float, feed_input: bool = True) -> np.ndarray:
        g = 0.70 + 0.27 * size_v
        x2 = out if feed_input else np.zeros_like(out)
        step = min(self.ALLPASS)                       # chunks shorter than every delay: all reads are past
        wet = np.concatenate([self._chunk(x2[i:i + step], g) for i in range(0, len(x2), step)]) \
            if len(x2) else x2
        mix = 0.6 * mix_v
        if not feed_input:
            self.tail = max(0, self.tail - len(out))
            if self.tail == 0:
                self.reset()
            return out + wet * mix
        return (out * (1.0 - 0.5 * mix) + wet * mix).astype(np.float32)
