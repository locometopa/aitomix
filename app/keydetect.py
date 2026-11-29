"""Musical key detection and harmonic mixing (Camelot wheel).

detect_key(samples) -> "8A" style Camelot code: a chromagram (12 pitch classes, from an
STFT at 11 kHz between 65 Hz and 2 kHz) correlated with the Krumhansl-Kessler major
and minor key profiles; the best of the 24 keys wins.

Camelot: 1-12 around the wheel, A = minor, B = major. Two songs mix well when they
have the same code, the same letter and a neighbouring number (8A-9A, 12A-1A), or the
same number with the other letter (8A-8B, relative major/minor).
"""
import numpy as np
from scipy.signal import resample_poly

_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
NOTE_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_SR = 44100
_NFFT, _HOP = 8192, 4096


def camelot(pc: int, minor: bool) -> str:
    """Pitch class (0 = C) + mode -> Camelot code (C major = 8B, A minor = 8A)."""
    major_pc = (pc + 3) % 12 if minor else pc
    num = (major_pc * 7) % 12
    num = (num + 7) % 12 + 1
    return f"{num}{'A' if minor else 'B'}"


def key_name(pc: int, minor: bool) -> str:
    return NOTE_NAMES[pc] + ("m" if minor else "")


def chromagram(samples: np.ndarray, sr: int = _SR) -> np.ndarray:
    mono = samples.mean(axis=1) if samples.ndim == 2 else samples
    x = resample_poly(mono.astype(np.float32), 1, 4)              # 11025 Hz
    fs = sr / 4.0
    if len(x) < _NFFT:
        return np.zeros(12)
    n = 1 + (len(x) - _NFFT) // _HOP
    frames = np.lib.stride_tricks.sliding_window_view(x, _NFFT)[::_HOP][:n]
    win = np.hanning(_NFFT).astype(np.float32)
    mag = np.abs(np.fft.rfft(frames * win, axis=1))
    freqs = np.fft.rfftfreq(_NFFT, 1.0 / fs)
    band = (freqs >= 65.0) & (freqs <= 2000.0)
    pcs = (np.round(12.0 * np.log2(freqs[band] / 440.0)).astype(int) + 9) % 12   # 0 = C
    energy = np.log1p(mag[:, band] * 10.0).sum(axis=0)
    chroma = np.zeros(12)
    np.add.at(chroma, pcs, energy)
    return chroma


def detect_key(samples: np.ndarray, sr: int = _SR) -> tuple[str, str]:
    """-> (Camelot code, key name), e.g. ("8A", "Am"); ("", "") for silence."""
    c = chromagram(samples, sr)
    if not np.any(c > 0):
        return "", ""
    c = (c - c.mean()) / (c.std() + 1e-9)
    best = (-2.0, 0, False)
    for minor, prof in ((False, _MAJOR), (True, _MINOR)):
        p = (prof - prof.mean()) / prof.std()
        for pc in range(12):
            r = float(np.dot(c, np.roll(p, pc))) / 12.0
            if r > best[0]:
                best = (r, pc, minor)
    _, pc, minor = best
    return camelot(pc, minor), key_name(pc, minor)


def parse(code: str) -> tuple[int, str] | None:
    code = (code or "").strip().upper()
    if len(code) < 2 or code[-1] not in "AB" or not code[:-1].isdigit():
        return None
    n = int(code[:-1])
    return (n, code[-1]) if 1 <= n <= 12 else None


def compatible(a: str, b: str) -> int:
    """2 = same key, 1 = harmonic neighbour (±1 same letter, or relative major/minor), 0 = clash."""
    pa, pb = parse(a), parse(b)
    if pa is None or pb is None:
        return 0
    if pa == pb:
        return 2
    (na, la), (nb, lb) = pa, pb
    if la == lb and (na - nb) % 12 in (1, 11):
        return 1
    if na == nb and la != lb:
        return 1
    return 0


def sort_key(code: str) -> tuple:
    p = parse(code)
    return (p[0], p[1]) if p else (99, "Z")
