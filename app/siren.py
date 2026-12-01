"""Dub siren, synthesised in real time (the classic DJ/sound-system siren box).

An oscillator (square / saw / sine) whose pitch is swept by a slow LFO, then a feedback
echo. It sounds while the button is held; on release the echo keeps bouncing.
Rendered in the audio callback (vectorised numpy, ~0.1 ms per block) and mixed into the
master, so it is heard, recorded and broadcast like the samples.

  rate    LFO speed 0.3 .. 12 Hz            mode   rise / fall / wave / twotone / raid
  pitch   centre 150 .. 1500 Hz             wave   square / saw / sine
  depth   sweep 0 .. ±2 octaves             echo   feedback 0 .. 85 %, time 80 .. 750 ms

"raid" = World War II air-raid siren: a motor that spins up while the button is held
(pitch and volume rise to the top note), holds with the slow swell of the rotating horn,
and spins down slowly when released. Timbre from a reference recording: strong 2nd
harmonic, then 3rd and 4th. In this mode rate = spin-up time (0.5 .. 12 s; spin-down
takes 1.5 x longer), pitch = top note, depth = swell of the rotating horn.

Party sounds, same block, each with its own knob values:
  "horn"   air horn: brassy bursts ("PAAAP-PAP-PAP") while held
           rate = burst speed (0.12 .. 0.6 s), pitch = note, depth = pitch drop at each burst end
  "laser"  the 90s "piuuu" zap, repeated while held
           rate = repeat time (0.1 .. 1 s), pitch = start note, depth = zap length (50 .. 500 ms)
  "riser"  tension build: noise + rising tone while held, holds at the top
           rate = build time (2 .. 16 s), pitch = top note, depth = noise amount
"""
import math

import numpy as np

SR = 44100
MODES = ("rise", "fall", "wave", "twotone", "raid", "horn", "laser", "riser")
OWN_KNOBS = ("raid", "horn", "laser", "riser")          # modes whose rate/pitch/depth are their own
MODE_DEFAULTS = {"raid": (0.654, 0.633, 0.6), "horn": (0.5, 0.342, 0.4),
                 "laser": (0.5, 0.6, 0.4), "riser": (0.5, 0.7, 0.6)}
VOLUME_GAIN = 1.0     # Vol. 70 % = about 6 dB over a song at its normal level; 100 % = +3 dB more
RAID_HARMONICS = (1.0, 0.85, 0.42, 0.28, 0.12, 0.06)   # fundamental, 2nd ... 6th
RAID_SWELL_HZ = 0.25                                    # the horn turning: louder every ~4 s
WAVES = ("square", "saw", "sine")


def rate_hz(v):
    return 0.3 * 40.0 ** v


def pitch_hz(v):
    return 150.0 * 10.0 ** v


def echo_sec(v):
    return 0.08 * (0.75 / 0.08) ** v


def spinup_sec(v):
    return 0.5 * 24.0 ** v


def burst_sec(v):
    return 0.12 * 5.0 ** v


def repeat_sec(v):
    return 0.1 * 10.0 ** v


def zap_sec(v):
    return 0.05 * 10.0 ** v


def build_sec(v):
    return 2.0 * 8.0 ** v


class DubSiren:
    def __init__(self):
        self.rate, self.pitch, self.depth = 0.45, 0.45, 0.5
        self.echo, self.echo_time, self.volume = 0.55, 0.5, 0.7
        self.mode, self.wave = "rise", "square"
        # air-raid siren keeps its own knob values (defaults from the reference recording:
        # top note 645 Hz, 4 s to spin up)
        for m, (r_, p_, d_) in MODE_DEFAULTS.items():
            setattr(self, f"{m}_rate", r_)
            setattr(self, f"{m}_pitch", p_)
            setattr(self, f"{m}_depth", d_)
        self._t = 0                        # frames since the button was pressed
        self.on = False                    # button held
        self._env = 0.0
        self._lfo = 0.0
        self._phase = 0.0
        self._buf = np.zeros(SR * 2, dtype=np.float32)
        self._w = 0
        self._tail = 0                     # frames of echo left after the release
        self._tail_total = 0               # the tail length at release (for the fade-out)
        self._motor = 0.0                  # raid siren: rotor speed 0..1
        self._swell = 0.0
        self._rng = np.random.default_rng(7)

    # ----- settings -----
    def to_dict(self) -> dict:
        keys = ["rate", "pitch", "depth", "echo", "echo_time", "volume", "mode", "wave"]
        keys += [f"{m}_{k}" for m in OWN_KNOBS for k in ("rate", "pitch", "depth")]
        return {k: getattr(self, k) for k in keys}

    def from_dict(self, d: dict):
        if not isinstance(d, dict):
            return
        for k in ["rate", "pitch", "depth", "echo", "echo_time", "volume"] + \
                [f"{m}_{k}" for m in OWN_KNOBS for k in ("rate", "pitch", "depth")]:
            if isinstance(d.get(k), (int, float)):
                setattr(self, k, float(min(max(d[k], 0.0), 1.0)))
        if d.get("mode") in MODES:
            self.mode = d["mode"]
        if d.get("wave") in WAVES:
            self.wave = d["wave"]

    # ----- control -----
    def knob_attr(self, key: str) -> str:
        """Attribute a knob drives: the air-raid siren has its own spin-up, top note and swell."""
        if self.mode in OWN_KNOBS and key in ("rate", "pitch", "depth"):
            return f"{self.mode}_{key}"
        return key

    def press(self):
        if not self.on:
            self._lfo = 0.0                # every press starts the sweep from the bottom
            self._t = 0
        self.on = True

    def release(self):
        self.on = False

    @property
    def sounding(self) -> bool:
        return self.on or self._env > 1e-4 or self._tail > 0 or self._motor > 1e-3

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

    def _raid(self, n: np.ndarray, frames: int) -> np.ndarray:
        """Air-raid siren: motor speed eases towards 1 while held, back to 0 when released."""
        up = spinup_sec(self.raid_rate)
        tau = (up if self.on else up * 1.5) * SR / 3.0          # ~95 % of the way in 'up' seconds
        target = 1.0 if self.on else 0.0
        s = target + (self._motor - target) * np.exp(-(n + 1) / tau)
        self._motor = float(s[-1])
        if not self.on and self._motor < 1e-3:
            self._motor = 0.0
        freq = pitch_hz(self.raid_pitch) * (0.08 + 0.92 * s ** 0.85)
        ph = self._phase + np.cumsum(freq) / SR
        self._phase = float(ph[-1] % 1.0)
        tone = sum(a * np.sin(2.0 * np.pi * (k + 1) * ph) for k, a in enumerate(RAID_HARMONICS))
        sw_ph = self._swell + n * RAID_SWELL_HZ / SR
        self._swell = float((self._swell + frames * RAID_SWELL_HZ / SR) % 1.0)
        swell = 1.0 - self.raid_depth * 0.6 * (0.5 - 0.5 * np.cos(2.0 * np.pi * sw_ph))
        air = self._rng.standard_normal(frames) * 0.08                   # the rush of air
        return (tone * 0.6 + air) * (s ** 1.4) * swell

    def _horn(self, t: np.ndarray) -> np.ndarray:
        """Air horn: saw chord (root, fifth, octave) in bursts, the pitch dropping at each burst end."""
        period = burst_sec(self.horn_rate)
        bp = (t / SR / period) % 1.0
        gate = np.clip((0.72 - bp) * 40.0, 0.0, 1.0) * np.clip(bp * 200.0, 0.0, 1.0)   # 72 % on, soft edges
        f = pitch_hz(self.horn_pitch) * (1.0 - 0.3 * self.horn_depth * np.clip((bp - 0.45) / 0.27, 0, 1) ** 2)
        ph = self._phase + np.cumsum(f) / SR
        self._phase = float(ph[-1] % 1.0)
        saw = lambda m: 2.0 * ((ph * m) % 1.0) - 1.0
        x = saw(1.0) + 0.7 * saw(1.498) + 0.5 * saw(2.003)
        return np.tanh(1.6 * x) * 0.75 * gate

    def _laser(self, t: np.ndarray) -> np.ndarray:
        """Laser zap: a fast exponential pitch dive, repeated while held."""
        rep = repeat_sec(self.laser_rate) * SR
        zl = zap_sec(self.laser_depth) * SR
        local = t % rep
        u = np.clip(local / zl, 0.0, 1.0)
        f = pitch_hz(self.laser_pitch) * 4.0 * (1.0 / 16.0) ** u          # two octaves above -> two below
        ph = self._phase + np.cumsum(f) / SR
        self._phase = float(ph[-1] % 1.0)
        amp = np.where(local < zl, (1.0 - u) ** 1.5, 0.0) * np.clip(local / 40.0, 0.0, 1.0)
        return np.tanh(4.0 * np.sin(2.0 * np.pi * ph)) * 1.0 * amp

    def _riser(self, t: np.ndarray, frames: int) -> np.ndarray:
        """Riser: noise and a saw rising together for the build time, then holding at the top."""
        u = np.clip(t / (build_sec(self.riser_rate) * SR), 0.0, 1.0)
        f = pitch_hz(self.riser_pitch) * (1.0 / 8.0) * 8.0 ** u           # three octaves up
        ph = self._phase + np.cumsum(f) / SR
        self._phase = float(ph[-1] % 1.0)
        tone = 2.0 * (ph % 1.0) - 1.0
        noise = self._rng.standard_normal(frames)
        # brighter as it rises: a one-pole high-pass whose cutoff follows the build
        from scipy.signal import lfilter
        zi = getattr(self, "_hp_zi", None)
        if zi is None:
            zi = np.zeros(1)
        hp = np.empty(frames)
        for i in range(0, frames, 128):                  # coefficient per 128 samples
            ai = float(0.6 + 0.38 * u[i])
            hp[i:i + 128], zi = lfilter([ai, -ai], [1.0, -ai], noise[i:i + 128], zi=zi)
        self._hp_zi = zi
        mix = self.riser_depth
        return (tone * (1.0 - 0.7 * mix) * 0.65 + hp * mix * 0.55) * (0.25 + 0.75 * u ** 1.5)

    def render(self, frames: int) -> np.ndarray | None:
        """(frames, 2) float32, or None when silent."""
        if not self.sounding:
            return None
        n = np.arange(frames, dtype=np.float64)
        if self.mode in ("horn", "laser", "riser"):
            target = 1.0 if self.on else 0.0
            rel = 0.3 if self.mode == "riser" else 0.03
            step = 1.0 / (0.003 * SR) if self.on else 1.0 / (rel * SR)
            env = np.clip(self._env + (n + 1) * (step if target > self._env else -step),
                          min(self._env, target), max(self._env, target))
            self._env = float(env[-1])
            t = self._t + n
            self._t += frames
            x = self._horn(t) if self.mode == "horn" else (self._laser(t) if self.mode == "laser" else self._riser(t, frames))
            return self._echo_out((x * env).astype(np.float32), frames, self.on or self._env > 1e-4)
        if self.mode == "raid":
            dry = self._raid(n, frames).astype(np.float32)
            self._env = 0.0
            return self._echo_out(dry, frames, self.on or self._motor > 1e-3)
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
        return self._echo_out(dry, frames, self.on or self._env > 1e-4)

    def _echo_out(self, dry: np.ndarray, frames: int, active: bool) -> np.ndarray:
        # feedback echo (delay >= block, so all reads are past samples)
        L = len(self._buf)
        d = int(np.clip(echo_sec(self.echo_time) * SR, frames + 1, L - frames - 1))
        fb = 0.85 * self.echo
        w = (self._w + np.arange(frames)) % L
        y = dry + fb * self._buf[(w - d) % L]
        self._buf[w] = y
        self._w = int((self._w + frames) % L)
        if active:
            # Ring-out after the button is released: give it a longer tail so it fades away
            # instead of cutting off (more tail the more echo is dialled in).
            self._tail = int(SR * (0.9 + 9.0 * self.echo))
            self._tail_total = self._tail
        else:
            prev = self._tail
            self._tail = max(0, self._tail - frames)
            # Fade the last stretch smoothly down to silence (no abrupt stop / click).
            fade = min(int(0.6 * SR), getattr(self, "_tail_total", prev) or 1)
            if prev <= fade:
                g0, g1 = prev / fade, self._tail / fade
                y = y * np.linspace(g0, g1, frames, endpoint=False)
            if self._tail == 0:
                self._buf[:] = 0.0
        out = (y * (VOLUME_GAIN * self.volume)).astype(np.float32)
        return np.stack([out, out], axis=1)
