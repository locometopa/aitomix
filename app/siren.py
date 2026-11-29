"""Dub siren, synthesised in real time (the classic DJ/sound-system siren box).

An oscillator (square / saw / sine) whose pitch is swept by a slow LFO, then a feedback
echo. It sounds while the button is held; on release the echo keeps bouncing.
Rendered in the audio callback (vectorised numpy, ~0.1 ms per block) and mixed into the
master, so it is heard, recorded and broadcast like the samples.

  rate    LFO speed 0.3 .. 12 Hz            mode   rise / fall / wave / twotone
  pitch   centre 150 .. 1500 Hz             wave   square / saw / sine
  depth   sweep 0 .. ±2 octaves             echo   feedback 0 .. 85 %, time 80 .. 750 ms
"""
import math

import numpy as np

SR = 44100
MODES = ("rise", "fall", "wave", "twotone")
WAVES = ("square", "saw", "sine")


def rate_hz(v):
    return 0.3 * 40.0 ** v


def pitch_hz(v):
    return 150.0 * 10.0 ** v


def echo_sec(v):
    return 0.08 * (0.75 / 0.08) ** v


class DubSiren:
    def __init__(self):
        self.rate, self.pitch, self.depth = 0.45, 0.45, 0.5
        self.echo, self.echo_time, self.volume = 0.55, 0.5, 0.7
        self.mode, self.wave = "rise", "square"
        self.on = False                    # button held
        self._env = 0.0
        self._lfo = 0.0
        self._phase = 0.0
        self._buf = np.zeros(SR * 2, dtype=np.float32)
        self._w = 0
        self._tail = 0                     # frames of echo left after the release

    # ----- settings -----
    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("rate", "pitch", "depth", "echo", "echo_time", "volume", "mode", "wave")}

    def from_dict(self, d: dict):
        if not isinstance(d, dict):
            return
        for k in ("rate", "pitch", "depth", "echo", "echo_time", "volume"):
            if isinstance(d.get(k), (int, float)):
                setattr(self, k, float(min(max(d[k], 0.0), 1.0)))
        if d.get("mode") in MODES:
            self.mode = d["mode"]
        if d.get("wave") in WAVES:
            self.wave = d["wave"]

    # ----- control -----
    def press(self):
        if not self.on:
            self._lfo = 0.0                # every press starts the sweep from the bottom
        self.on = True

    def release(self):
        self.on = False

    @property
    def sounding(self) -> bool:
        return self.on or self._env > 1e-4 or self._tail > 0

    # ----- audio -----
    def _lfo_shape(self, ph: np.ndarray) -> np.ndarray:
        f = ph - np.floor(ph)
        if self.mode == "rise":
            return f
        if self.mode == "fall":
            return 1.0 - f
        if self.mode == "wave":
            return 0.5 - 0.5 * np.cos(2.0 * np.pi * f)
        return (f >= 0.5).astype(np.float64)          # two tones

    def render(self, frames: int) -> np.ndarray | None:
        """(frames, 2) float32, or None when silent."""
        if not self.sounding:
            return None
        n = np.arange(frames, dtype=np.float64)
        # envelope: 3 ms attack, 40 ms release (no clicks)
        target = 1.0 if self.on else 0.0
        step = 1.0 / (0.003 * SR) if self.on else 1.0 / (0.04 * SR)
        env = np.clip(self._env + (n + 1) * (step if target > self._env else -step),
                      min(self._env, target), max(self._env, target))
        self._env = float(env[-1])
        # pitch sweep
        lfo_ph = self._lfo + n * rate_hz(self.rate) / SR
        self._lfo = float((self._lfo + frames * rate_hz(self.rate) / SR) % 1.0)
        l = self._lfo_shape(lfo_ph)
        freq = pitch_hz(self.pitch) * 2.0 ** (self.depth * 2.0 * (2.0 * l - 1.0))
        ph = self._phase + np.cumsum(freq) / SR
        self._phase = float(ph[-1] % 1.0)
        if self.wave == "square":
            x = np.tanh(6.0 * np.sin(2.0 * np.pi * ph)) * 0.6
        elif self.wave == "saw":
            x = (2.0 * (ph - np.floor(ph)) - 1.0) * 0.55
        else:
            x = np.sin(2.0 * np.pi * ph) * 0.8
        dry = (x * env).astype(np.float32)
        # feedback echo (delay >= block, so all reads are past samples)
        L = len(self._buf)
        d = int(np.clip(echo_sec(self.echo_time) * SR, frames + 1, L - frames - 1))
        fb = 0.85 * self.echo
        w = (self._w + np.arange(frames)) % L
        y = dry + fb * self._buf[(w - d) % L]
        self._buf[w] = y
        self._w = int((self._w + frames) % L)
        if self.on or self._env > 1e-4:
            self._tail = int(SR * (0.5 + 6.0 * self.echo))
        else:
            self._tail = max(0, self._tail - frames)
            if self._tail == 0:
                self._buf[:] = 0.0
        out = (y * (0.6 * self.volume)).astype(np.float32)
        return np.stack([out, out], axis=1)
