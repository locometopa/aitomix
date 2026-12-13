import math
import os
import sys
import threading
import time
import wave
import av
import numpy as np
import sounddevice as sd
from pylibrb import RubberBandStretcher, Option as RBOption
lfilter = None   # scipy.signal.lfilter; se carga en segundo plano al arrancar (preload_scipy)

import fxdsp
from PySide6.QtCore import QObject, Signal


def _ensure_lfilter():
    """Devuelve scipy.signal.lfilter; lo importa al momento si el precalentado no termino aun."""
    global lfilter
    if lfilter is None:
        from scipy.signal import lfilter as _lf
        lfilter = _lf
    return lfilter


def preload_scipy():
    """Carga scipy.signal (unos 0,4 s) en segundo plano al arrancar: la ventana sale antes
    y el hilo de audio no se para la primera vez que aplica el filtro o el ecualizador."""
    _ensure_lfilter()
    fxdsp._ensure_lfilter()

SAMPLE_RATE = 44100
BLOCK_FRAMES = 512        # audio callback block (11.6 ms)
OUTPUT_LATENCY = 0.03     # requested device latency in seconds
GIL_SWITCH_INTERVAL = 0.0005


# In-memory sources ("scheme:id" paths, e.g. youtube:<id>): scheme -> resolver(path)
# returning (encoded audio bytes, {"title", "author"}) or None when not in memory.
_STREAM_RESOLVERS: dict = {}


def register_stream_source(scheme: str, resolver):
    _STREAM_RESOLVERS[scheme] = resolver


def is_stream_path(path: str) -> bool:
    """True for an in-memory source path ('youtube:...'), never for a file (C:\\...)."""
    scheme, sep, _ = (path or "").partition(":")
    return bool(sep) and len(scheme) > 1 and scheme in _STREAM_RESOLVERS


def decode_audio_file(path: str, excerpt_sec: float | None = None) -> tuple[np.ndarray, dict]:
    """
    Decodes any FFmpeg-supported audio (MP3/WAV/WMA/FLAC/OGG/M4A...) with PyAV into
    a float32 stereo numpy array of shape (N, 2) in [-1, 1] at SAMPLE_RATE.
    Corrupt packets are skipped; a file with no decodable audio raises RuntimeError.
    With excerpt_sec, only about that many seconds around the middle are decoded
    (fast path for background BPM analysis).
    Also decodes in-memory sources (see register_stream_source).
    Returns (samples, metadata_dict).
    """
    meta = {"title": "", "author": "", "path": path}
    if is_stream_path(path):
        res = _STREAM_RESOLVERS[path.partition(":")[0]](path)
        if res is None:
            raise RuntimeError(f"Not in memory: {path}")
        import io
        data, smeta = res
        meta["title"], meta["author"] = smeta.get("title", ""), smeta.get("author", "")
        source = io.BytesIO(data)
    else:
        base = os.path.splitext(os.path.basename(path))[0]
        if " - " in base:
            parts = base.split(" - ", 1)
            meta["author"] = parts[0].strip()
            meta["title"] = parts[1].strip()
        else:
            meta["title"] = base
        if not os.path.isfile(path):
            raise RuntimeError(f"File not found: {path}")
        source = path

    chunks: list[np.ndarray] = []
    try:
        with av.open(source) as container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if stream is None:
                raise RuntimeError(f"No audio stream in {path}")
            # Use ID3/Vorbis tags only when the filename gives no "Author - Title"
            if not meta["author"]:
                tags = {k.lower(): v for k, v in (container.metadata or {}).items()}
                tags.update({k.lower(): v for k, v in (stream.metadata or {}).items()})
                if tags.get("artist"):
                    meta["author"] = tags["artist"].strip()
                    if tags.get("title"):
                        meta["title"] = tags["title"].strip()
            resampler = av.AudioResampler(format="flt", layout="stereo", rate=SAMPLE_RATE)
            try:   # MP3/AAC already come out as planar float, stereo, at our rate: no resampling needed
                cc = stream.codec_context
                fast = cc.format.name == "fltp" and cc.sample_rate == SAMPLE_RATE and cc.layout.nb_channels == 2
            except Exception:
                fast = False
            limit = None
            if excerpt_sec is not None:
                limit = int(excerpt_sec * SAMPLE_RATE)
                dur = (container.duration or 0) / av.time_base
                start = max(0.0, dur / 2.0 - excerpt_sec / 2.0)
                if start > 1.0:
                    try:
                        container.seek(int(start * av.time_base))
                    except av.error.FFmpegError:
                        pass
            got = 0
            for packet in container.demux(stream):
                if limit is not None and got >= limit:
                    break
                try:
                    frames = packet.decode()
                except av.error.FFmpegError:
                    continue  # skip corrupt packet, keep the rest of the song
                for frame in frames:
                    if fast and frame.sample_rate == SAMPLE_RATE and frame.format.name == "fltp":
                        chunks.append(frame.to_ndarray().T)      # (2, n) planes -> (n, 2)
                        got += len(chunks[-1])
                        continue
                    for rf in resampler.resample(frame):
                        chunks.append(rf.to_ndarray().reshape(-1, 2))
                        got += len(chunks[-1])
            for rf in resampler.resample(None):
                chunks.append(rf.to_ndarray().reshape(-1, 2))
    except av.error.FFmpegError as e:
        raise RuntimeError(f"Could not decode {os.path.basename(path)}: {e}") from e

    if not chunks:
        raise RuntimeError(f"Could not decode {os.path.basename(path)}")
    arr = np.concatenate(chunks, axis=0)
    return np.ascontiguousarray(arr, dtype=np.float32), meta


class LoadCancelled(Exception):
    """A newer load for the same deck made this one pointless."""


class _Overflow(Exception):
    """The song turned out longer than the analysis said (should never happen for an unchanged file)."""


def _name_meta(path: str) -> dict:
    meta = {"title": "", "author": "", "path": path}
    base = os.path.splitext(os.path.basename(path))[0]
    if " - " in base:
        author, title = base.split(" - ", 1)
        meta["author"], meta["title"] = author.strip(), title.strip()
    else:
        meta["title"] = base
    return meta


def decode_progressive(path: str, expected: int, on_ready, first_sec: float = 6.0, cancelled=None):
    """Like decode_audio_file, but decodes into ONE preallocated buffer and calls
    on_ready(view, meta) as soon as `first_sec` seconds are in it, so the deck can start while the
    rest is still being written (in place; the not-yet-decoded part is silence).
    `expected` is the song length in samples (known from the analysis index).
    Returns (samples, meta, ready_was_called); samples is a view of the buffer with the exact length."""
    meta = _name_meta(path)
    if not os.path.isfile(path):
        raise RuntimeError(f"File not found: {path}")
    buf = np.zeros((expected + 4 * SAMPLE_RATE, 2), dtype=np.float32)
    filled, called = 0, False
    first = int(first_sec * SAMPLE_RATE)

    def put(arr):
        nonlocal buf, filled, called
        n = len(arr)
        if filled + n > len(buf):
            if called:                       # the deck already holds a view of the old buffer
                raise _Overflow()
            buf = np.concatenate([buf, np.zeros((max(n, 30 * SAMPLE_RATE), 2), dtype=np.float32)])
        buf[filled:filled + n] = arr
        filled += n
        if not called and filled >= first:
            called = True
            on_ready(buf[:expected], meta)

    try:
        with av.open(path) as container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if stream is None:
                raise RuntimeError(f"No audio stream in {path}")
            if not meta["author"]:
                tags = {k.lower(): v for k, v in (container.metadata or {}).items()}
                tags.update({k.lower(): v for k, v in (stream.metadata or {}).items()})
                if tags.get("artist"):
                    meta["author"] = tags["artist"].strip()
                    if tags.get("title"):
                        meta["title"] = tags["title"].strip()
            resampler = av.AudioResampler(format="flt", layout="stereo", rate=SAMPLE_RATE)
            try:
                cc = stream.codec_context
                fast = cc.format.name == "fltp" and cc.sample_rate == SAMPLE_RATE and cc.layout.nb_channels == 2
            except Exception:
                fast = False
            for packet in container.demux(stream):
                if cancelled is not None and cancelled():
                    raise LoadCancelled()
                try:
                    frames = packet.decode()
                except av.error.FFmpegError:
                    continue
                for frame in frames:
                    if fast and frame.sample_rate == SAMPLE_RATE and frame.format.name == "fltp":
                        put(frame.to_ndarray().T)
                        continue
                    for rf in resampler.resample(frame):
                        put(rf.to_ndarray().reshape(-1, 2))
            for rf in resampler.resample(None):
                put(rf.to_ndarray().reshape(-1, 2))
    except av.error.FFmpegError as e:
        raise RuntimeError(f"Could not decode {os.path.basename(path)}: {e}") from e
    if filled == 0:
        raise RuntimeError(f"Could not decode {os.path.basename(path)}")
    return buf[:filled], meta, called


def analyse_progressive(path: str, on_ready, cancelled=None) -> dict:
    """Deck.analyse, but a song already in the analysis index starts playing early:
    on_ready(partial_dict) is called with the first seconds in place (same keys as analyse(), the
    'samples' still being filled in); the returned dict is the final one. Unknown songs need the
    whole decode to be analysed, so they go the normal way (no early call). Any thread."""
    hit = None
    if not is_stream_path(path):
        try:
            import analysis_cache
            hit = analysis_cache.get().load(path)
        except Exception:
            hit = None
    if hit is None or len(hit["wave"]) < 10:
        return Deck.analyse(path)
    hop = SAMPLE_RATE // WAVE_RATE
    expected = len(hit["wave"]) * hop

    def ready(view, meta):
        on_ready({"path": path, "samples": view, "meta": meta, **hit})
    try:
        samples, meta, called = decode_progressive(path, expected, ready, cancelled=cancelled)
    except _Overflow:
        return Deck.analyse(path)
    if abs(len(hit["wave"]) - len(samples) // hop) > 1 and not called:
        return Deck.analyse(path)           # the stored analysis does not belong to this audio
    return {"path": path, "samples": samples, "meta": meta, **hit}


def wav_to_mp3(src: str, dst: str, bitrate: int = 320_000):
    """Encodes a recorded WAV to MP3 (LAME through PyAV), then deletes the WAV."""
    with av.open(src) as inp, av.open(dst, "w") as out:
        st = out.add_stream("libmp3lame", rate=SAMPLE_RATE)
        st.bit_rate = bitrate
        st.layout = "stereo"
        res = av.AudioResampler(format=st.codec_context.format.name, layout="stereo", rate=SAMPLE_RATE)
        for frame in inp.decode(audio=0):
            frame.pts = None
            for f2 in res.resample(frame):
                for pkt in st.encode(f2):
                    out.mux(pkt)
        for f2 in res.resample(None):
            for pkt in st.encode(f2):
                out.mux(pkt)
        for pkt in st.encode(None):
            out.mux(pkt)
    os.remove(src)


# ---------- Tempo analysis ----------

_ONSET_HOP = 256          # 172.3 onset frames per second
_ONSET_WIN = 1024
_BPM_MIN, _BPM_MAX = 75.0, 170.0


def _onset_strength(mono: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Log-magnitude spectral flux (half-wave rectified), one value per hop.

    Returns (full_band, low_band). The low band (~40-200 Hz, kick drum) is used
    to place the beat grid, so off-beat hi-hats don't shift it by half a beat.
    """
    n_frames = 1 + (len(mono) - _ONSET_WIN) // _ONSET_HOP
    if n_frames < 8:
        z = np.zeros(0, dtype=np.float32)
        return z, z
    window = np.hanning(_ONSET_WIN).astype(np.float32)
    frames = np.lib.stride_tricks.as_strided(
        mono, shape=(n_frames, _ONSET_WIN), strides=(mono.strides[0] * _ONSET_HOP, mono.strides[0])
    )
    flux = np.zeros(n_frames, dtype=np.float32)
    low = np.zeros(n_frames, dtype=np.float32)
    lo_bins = slice(1, 5)  # 43..215 Hz with a 1024-point FFT at 44.1 kHz
    prev = None
    batch = 256  # small FFT batches: never hold the GIL long enough to starve audio
    for s in range(0, n_frames, batch):
        mag = np.abs(np.fft.rfft(frames[s : s + batch] * window, axis=1))
        logmag = np.log1p(100.0 * mag).astype(np.float32)
        if prev is not None:
            logmag_full = np.vstack([prev[None, :], logmag])
        else:
            logmag_full = np.vstack([logmag[:1], logmag])
        d = np.maximum(0.0, np.diff(logmag_full, axis=0))
        flux[s : s + len(logmag)] = d.sum(axis=1)
        low[s : s + len(logmag)] = d[:, lo_bins].sum(axis=1)
        prev = logmag[-1]
    kernel = np.ones(16) / 16.0
    flux -= np.convolve(flux, kernel, mode="same")  # remove slow trend
    low -= np.convolve(low, kernel, mode="same")
    return np.maximum(flux, 0.0), np.maximum(low, 0.0)


def _interp(a: np.ndarray, x: np.ndarray) -> np.ndarray:
    i0 = np.floor(x).astype(np.int64)
    frac = x - i0
    return a[i0] * (1.0 - frac) + a[np.minimum(i0 + 1, len(a) - 1)] * frac


def detect_bpm(mono: np.ndarray) -> tuple[float, float]:
    """Returns (bpm, first_beat_sec). Precise to ~0.05 BPM on steady dance music."""
    # Analyse up to 2 minutes from the middle of the track (skips quiet intros)
    max_len = SAMPLE_RATE * 120
    off = max(0, (len(mono) - max_len) // 2)
    seg = np.ascontiguousarray(mono[off : off + max_len], dtype=np.float32)
    onset, low_onset = _onset_strength(seg)
    if len(onset) < 400 or np.std(onset) < 1e-6:
        return 120.0, 0.0
    fps = SAMPLE_RATE / _ONSET_HOP
    o = onset - onset.mean()
    nfft = 1 << int(math.ceil(math.log2(2 * len(o))))
    spec = np.fft.rfft(o, nfft)
    ac = np.fft.irfft(spec * np.conj(spec), nfft)[: len(o)]
    ac /= ac[0] + 1e-9

    # Coarse: comb score over a 0.1 BPM grid, summing several beat multiples
    def comb(bpms: np.ndarray, n_mult: int) -> np.ndarray:
        periods = 60.0 * fps / bpms
        score = np.zeros(len(bpms))
        for m in range(1, n_mult + 1):
            lag = periods * m
            ok = lag < len(ac) - 2
            score[ok] += _interp(ac, lag[ok])
        return score

    grid = np.arange(_BPM_MIN, _BPM_MAX, 0.1)
    weights = np.exp(-0.5 * ((grid - 125.0) / 40.0) ** 2)  # mild prior toward dance tempos
    coarse = comb(grid, 4) * (0.6 + 0.4 * weights)
    best = float(grid[int(np.argmax(coarse))])
    # Fine: long-range multiples pin the period precisely
    fine_grid = np.arange(best - 0.3, best + 0.3, 0.005)
    n_mult = max(4, int((len(ac) * 0.6) / (60.0 * fps / best)))
    fine = comb(fine_grid, min(n_mult, 64))
    bpm = float(fine_grid[int(np.argmax(fine))])

    # Beat phase: comb over candidate offsets inside one period, on the kick band
    # when it carries a clear pulse (falls back to full band for bass-less music)
    period = 60.0 * fps / bpm
    k = np.arange(int((len(onset) - period) / period))
    if len(k) == 0:
        return round(bpm, 2), 0.0
    phases = np.arange(0.0, period, 0.5)

    def phase_scores(env: np.ndarray) -> np.ndarray:
        return np.array([_interp(env, ph + k * period).mean() for ph in phases])

    scores = phase_scores(low_onset)
    if scores.max() < 1.5 * (scores.mean() + 1e-9):
        scores = phase_scores(onset)
    phase_frames = float(phases[int(np.argmax(scores))])
    # Flux peaks ~half a window + one hop before the actual attack: compensate
    latency = (_ONSET_WIN / 2 + _ONSET_HOP) / SAMPLE_RATE
    first_beat_sec = (off / SAMPLE_RATE + phase_frames / fps + latency) % (60.0 / bpm)
    return round(bpm, 2), first_beat_sec


def analyze_track(samples: np.ndarray) -> tuple[float, float, float, np.ndarray]:
    """
    Computes (bpm, first_beat_sec, auto_gain, rhythm_envelope).
    rhythm_envelope is downsampled to ~100 Hz for the classic AtomixMP3 <rhythm> display.
    """
    n = len(samples)
    if n < SAMPLE_RATE:
        return 120.0, 0.0, 1.0, np.zeros(100, dtype=np.float32)

    mono = 0.5 * (samples[:, 0] + samples[:, 1])

    # Auto-gain (target RMS ~ 0.18)
    rms = float(np.sqrt(np.mean(mono[::4] ** 2)) + 1e-6)
    auto_gain = float(np.clip(0.18 / rms, 0.4, 2.5))

    # Envelope at 100 Hz (hop = 441 samples)
    hop = 441
    n_frames = n // hop
    trimmed = mono[: n_frames * hop].reshape(n_frames, hop)
    env = np.sqrt(np.mean(trimmed * trimmed, axis=1)).astype(np.float32)
    env_max = float(np.max(env) + 1e-6)
    rhythm_env = np.clip(env / env_max, 0.0, 1.0)

    bpm, first_beat_sec = detect_bpm(mono)
    return bpm, first_beat_sec, auto_gain, rhythm_env


# ---------- Waveform display data ----------

WAVE_RATE = 150  # waveform points per second of track


def compute_wave_bands(samples: np.ndarray) -> np.ndarray:
    """(n, 3) float32 peak-ish levels of the low (<200 Hz), mid and high (>2.5 kHz) bands,
    WAVE_RATE points per second, each band scaled to ~1 at its loudest."""
    from scipy.signal import butter, sosfilt

    if samples is None or len(samples) < 2048:
        return np.zeros((0, 3), dtype=np.float32)
    mono = (0.5 * (samples[:, 0] + samples[:, 1])).astype(np.float32)
    sr = SAMPLE_RATE
    low = sosfilt(butter(2, 200.0, "low", fs=sr, output="sos"), mono).astype(np.float32)
    high = sosfilt(butter(2, 2500.0, "high", fs=sr, output="sos"), mono).astype(np.float32)
    mid = mono - low - high
    hop = sr // WAVE_RATE
    n = len(mono) // hop
    out = np.empty((n, 3), dtype=np.float32)
    for i, band in enumerate((low, mid, high)):
        frames = np.abs(band[: n * hop]).reshape(n, hop)
        # between RMS and peak: keeps kicks punchy without single-sample spikes
        out[:, i] = 0.5 * np.sqrt(np.mean(frames * frames, axis=1)) * 1.414 + 0.5 * frames.max(axis=1)
    # each band relative to its own loud parts (a bass-heavy track still shows its hi-hats)
    out /= np.percentile(out, 99.5, axis=0)[None, :] + 1e-6
    return np.clip(out, 0.0, 1.0)


# ---------- Stems ----------

STEM_KEYS = ("drums", "bass", "other", "vocals")


def compute_eq_stems(samples: np.ndarray, cancel: threading.Event | None = None) -> np.ndarray | None:
    """Instant approximate stems, (3, N, 2) float16 = drums, bass, vocals.

    STFT soft masks: harmonic/percussive split with smoothing filters (fast HPSS),
    bass = harmonic part below ~180 Hz, vocals = harmonic, centre-panned 200 Hz-5 kHz,
    drums = percussive part. Processed in 20 s chunks so memory stays small.
    """
    from scipy.ndimage import uniform_filter1d
    from scipy.signal import stft, istft

    n = len(samples)
    nfft, hop = 2048, 1024
    chunk = SAMPLE_RATE * 20
    margin = SAMPLE_RATE  # 1 s on each side, cross-faded away
    out = np.zeros((3, n, 2), dtype=np.float16)
    freqs = np.fft.rfftfreq(nfft, 1.0 / SAMPLE_RATE)
    low_w = np.clip((220.0 - freqs) / 80.0, 0.0, 1.0)[:, None]          # 1 below 140 Hz, 0 above 220 Hz
    voc_w = (np.clip((freqs - 200.0) / 150.0, 0, 1) * np.clip((5000.0 - freqs) / 2000.0, 0, 1))[:, None]
    for start in range(0, n, chunk):
        if cancel is not None and cancel.is_set():
            return None
        a, b = max(0, start - margin), min(n, start + chunk + margin)
        seg = samples[a:b]
        _, _, X = stft(seg.T, nperseg=nfft, noverlap=nfft - hop, boundary="even", padded=True)  # (2, F, T)
        mag = np.abs(X[0]) + np.abs(X[1])
        P2 = mag * mag
        harm = uniform_filter1d(P2, 9, axis=1)    # smooth along time  -> sustained
        perc = uniform_filter1d(P2, 31, axis=0)   # smooth along freq  -> transients
        hm = harm * harm / (harm * harm + perc * perc + 1e-12)
        pm = 1.0 - hm
        cross = np.abs(X[0] * np.conj(X[1]))
        coh = uniform_filter1d(2.0 * cross / (np.abs(X[0]) ** 2 + np.abs(X[1]) ** 2 + 1e-12), 5, axis=1)
        # vocals: strongly centred AND with a stable pitch (narrow harmonic peaks above the local average)
        peak = P2 / (uniform_filter1d(P2, 9, axis=0) + 1e-12)
        centre = coh ** 8 * np.clip((peak - 1.0) / 2.0, 0.0, 1.0)
        masks = (pm, hm * low_w, hm * (1.0 - low_w) * voc_w * centre)
        lo, hi = start - a, start - a + min(chunk, n - start)
        for k, m in enumerate(masks):
            _, y = istft(X * m[None], nperseg=nfft, noverlap=nfft - hop, boundary=True)
            y = y.T[: len(seg)]
            if len(y) < len(seg):
                y = np.pad(y, ((0, len(seg) - len(y)), (0, 0)))
            out[k, start:start + (hi - lo)] = y[lo:hi]
        time.sleep(0)  # let the audio thread in between chunks
    return out


def list_output_devices(with_channels: bool = False) -> list[tuple]:
    """(device index, 'Name (Host API)'[, max output channels]) for every output-capable device."""
    hostapis = sd.query_hostapis()
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] >= 2:
            label = f"{d['name']} ({hostapis[d['hostapi']]['name']})"
            out.append((i, label, int(d["max_output_channels"])) if with_channels else (i, label))
    return out


def list_input_devices() -> list[tuple]:
    """(device index, 'Name (Host API)') for every input-capable device (microphones)."""
    hostapis = sd.query_hostapis()
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] >= 1:
            out.append((i, f"{d['name']} ({hostapis[d['hostapi']]['name']})"))
    return out


def default_output_device() -> int | None:
    """Prefer the WASAPI default output (lowest shared-mode latency on Windows)."""
    for h in sd.query_hostapis():
        if "WASAPI" in h["name"] and h["default_output_device"] >= 0:
            return h["default_output_device"]
    return None


def _biquad_lowshelf(gain_db: float, fc: float = 250.0, fs: float = SAMPLE_RATE):
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * fc / fs
    cw = math.cos(w0)
    sw = math.sin(w0)
    alpha = sw / 2.0 * math.sqrt(2.0)
    sq = 2.0 * math.sqrt(A) * alpha
    b0 = A * ((A + 1) - (A - 1) * cw + sq)
    b1 = 2 * A * ((A - 1) - (A + 1) * cw)
    b2 = A * ((A + 1) - (A - 1) * cw - sq)
    a0 = (A + 1) + (A - 1) * cw + sq
    a1 = -2 * ((A - 1) + (A + 1) * cw)
    a2 = (A + 1) + (A - 1) * cw - sq
    return np.array([b0 / a0, b1 / a0, b2 / a0], dtype=np.float32), np.array([1.0, a1 / a0, a2 / a0], dtype=np.float32)


def _biquad_highshelf(gain_db: float, fc: float = 4000.0, fs: float = SAMPLE_RATE):
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * fc / fs
    cw = math.cos(w0)
    sw = math.sin(w0)
    alpha = sw / 2.0 * math.sqrt(2.0)
    sq = 2.0 * math.sqrt(A) * alpha
    b0 = A * ((A + 1) + (A - 1) * cw + sq)
    b1 = -2 * A * ((A - 1) + (A + 1) * cw)
    b2 = A * ((A + 1) + (A - 1) * cw - sq)
    a0 = (A + 1) - (A - 1) * cw + sq
    a1 = 2 * ((A - 1) - (A + 1) * cw)
    a2 = (A + 1) - (A - 1) * cw - sq
    return np.array([b0 / a0, b1 / a0, b2 / a0], dtype=np.float32), np.array([1.0, a1 / a0, a2 / a0], dtype=np.float32)


def _biquad_peaking(gain_db: float, fc: float = 1200.0, q: float = 1.0, fs: float = SAMPLE_RATE):
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * fc / fs
    cw = math.cos(w0)
    sw = math.sin(w0)
    alpha = sw / (2.0 * q)
    b0 = 1.0 + alpha * A
    b1 = -2.0 * cw
    b2 = 1.0 - alpha * A
    a0 = 1.0 + alpha / A
    a1 = -2.0 * cw
    a2 = 1.0 - alpha / A
    return np.array([b0 / a0, b1 / a0, b2 / a0], dtype=np.float32), np.array([1.0, a1 / a0, a2 / a0], dtype=np.float32)


def _biquad_pass(kind: str, fc: float, q: float, fs: float = SAMPLE_RATE):
    """RBJ low-pass ('lp') / high-pass ('hp') biquad."""
    fc = min(fc, fs * 0.45)
    w0 = 2.0 * math.pi * fc / fs
    cw = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * q)
    if kind == "lp":
        b0, b1, b2 = (1 - cw) / 2, 1 - cw, (1 - cw) / 2
    else:
        b0, b1, b2 = (1 + cw) / 2, -(1 + cw), (1 + cw) / 2
    a0, a1, a2 = 1 + alpha, -2 * cw, 1 - alpha
    return np.array([b0 / a0, b1 / a0, b2 / a0]), np.array([1.0, a1 / a0, a2 / a0])


def brake_seconds(v: float) -> float:
    """Brake knob (0..1) -> time to stop: 0.2 s .. 6 s (logarithmic)."""
    return 0.2 * 30.0 ** float(min(max(v, 0.0), 1.0))


PREROLL_SEC = 30.0   # the song can be dragged up to this far "before its start" (deck plays silence)


class Deck:
    """Single DJ Deck matching AtomixMP3 v2.3 features."""

    def __init__(self, chan: int):
        self.chan = chan
        self.lock = threading.Lock()
        self.samples: np.ndarray | None = None
        self.rhythm_env: np.ndarray = np.zeros(1, dtype=np.float32)
        self.title = ""
        self.author = ""
        self.path = ""
        self.error_msg = ""

        self.bpm = 120.0
        self.first_beat_sec = 0.0
        self.auto_gain = 1.0

        self.pos = 0.0  # float sample index
        self.cue_pos = 0.0
        self.hotcues: list[float | None] = [None] * 4   # controller pads (HOT CUE mode)
        self.saved_loop: tuple | None = None
        self.quantize = True             # hot cues / loops / cue land on the beat grid
        self.key_shift = 0               # semitones (Rubber Band pitch shift, tempo unchanged)
        self._rb_pitch = 0
        self.detected_bpm = 0.0          # what the analysis found (beatgrid "Restaurar")
        self.detected_first_beat = 0.0
        self.key = ""                    # Camelot code ("8A"), see keydetect.py
        self.key_name = ""               # "Am"
        self.playing = False

        # Controls (normalized 0.0 .. 1.0, center = 0.5)
        self.level = 1.0
        self.gain = 0.5
        self.pitch = 0.5  # 0.5 = 0%, 0.0 = -range, 1.0 = +range
        self.pitch_bend = 0.0
        self.scratch_vel = 0.0
        self.scratching = False

        # 3-band EQ (0.5 = 0dB, 0.0 = -24dB, 1.0 = +12dB)
        self.bass = 0.5
        self.medium = 0.5
        self.high = 0.5
        self.kill_bass = False
        self.eq_stems = False           # 'Modo EQ: Stems': the EQ knobs set the volume of the parts
        self.kill_medium = False
        self.kill_high = False
        self._eq_dirty = True
        self._zi_low = np.zeros((2, 2), dtype=np.float32)
        self._zi_mid = np.zeros((2, 2), dtype=np.float32)
        self._zi_high = np.zeros((2, 2), dtype=np.float32)
        self._b_low, self._a_low = _biquad_lowshelf(0.0)
        self._b_mid, self._a_mid = _biquad_peaking(0.0)
        self._b_high, self._a_high = _biquad_highshelf(0.0)

        # Beat Loops (0 = off, else 1, 2, 4, 8 beats)
        self.loop_beats = 0
        self.loop_start = 0.0
        self.loop_end = 0.0

        # Slip mode: while a loop or scratch holds the playhead, a shadow playhead keeps running
        # underneath; when you leave the loop / release, playback jumps to where the song would be.
        self.slip = False
        self.slip_pos = 0.0
        self._slip_diverged = False

        # Built-in AtomixMP3 DSP Effects (Flanger, Brake, Over-Loop)
        # All effect parameters are normalized 0..1 (they map 1:1 to the TriSliders)
        self.fx_flanger = False
        self.fx_flanger_depth = 0.6
        self.fx_flanger_rate = 0.3       # LFO 0.1 .. 2 Hz
        self._flanger_buf = np.zeros((2048, 2), dtype=np.float32)
        self._flanger_idx = 0
        self._flanger_phase = 0.0

        self.fx_brake = False
        self.fx_brake_speed = 1.0
        self.fx_brake_rate = 0.5

        self.fx_overloop = False
        self.fx_overloop_len = 0.5       # 1/4 .. 2 beats
        self.fx_overloop_mix = 0.75      # 0 = track only, 1 = loop only
        self._overloop_buf: np.ndarray | None = None
        self._overloop_pos = 0.0

        self.fx_echo = False
        self.fx_echo_feedback = 0.45     # 0 .. 0.85
        self.fx_echo_time = 0.5          # 1/4, 1/2, 3/4, 1 beat
        self._echo_buf = np.zeros((SAMPLE_RATE * 3, 2), dtype=np.float32)
        self._echo_idx = 0
        self._echo_tail = 0              # frames left to ring out after switching off

        self.fx_filter = False
        self.fx_filter_cutoff = 0.25     # <0.5 low-pass sweep, >0.5 high-pass sweep
        self.fx_filter_reso = 0.4
        # newer effects (DSP in fxdsp.py)
        self.fx_gate, self.fx_gate_rate, self.fx_gate_depth = False, 0.4, 0.8
        self.fx_roll, self.fx_roll_len = False, 0.4
        self.fx_crush, self.fx_crush_bits, self.fx_crush_down = False, 0.6, 0.3
        self.fx_phaser, self.fx_phaser_rate, self.fx_phaser_depth = False, 0.2, 0.7
        self.fx_reverb, self.fx_reverb_size, self.fx_reverb_mix = False, 0.6, 0.5
        self._roll = fxdsp.Roll()
        self._phaser = fxdsp.Phaser()
        self._reverb = fxdsp.Reverb()
        self._filter_coeffs: tuple | None = None
        self._filter_key: tuple | None = None
        self._zi_filter = np.zeros((2, 2), dtype=np.float32)
        self._zi_filter2 = np.zeros((2, 2), dtype=np.float32)

        # Scratch mode: False = 'Activo' (adds to playing speed), True = 'Sostener' (hold)
        self.scratch_hold = True

        # Master Tempo stretcher state (created lazily on first use)
        self._rb: RubberBandStretcher | None = None
        self._rb_active = False
        self._rb_expected_pos = 0.0
        self._rb_skip = 0

        # Stems: (3, N, 2) float16 = drums, bass, vocals; "other" = samples - those three,
        # so with every stem on the deck plays the untouched original.
        self.stems: np.ndarray | None = None
        self.stem_source = ""          # "" (none yet) / "eq" (instant approximation) / "ai" (Demucs)
        self.stem_progress = -1.0      # 0..1 while Demucs separates this track, -1 otherwise
        self.stem_on = {k: True for k in STEM_KEYS}
        self._stem_cur = np.ones(4, dtype=np.float32)  # gains actually applied (ramped), STEM_KEYS order
        self.load_id = 0               # bumps on every load: background jobs drop stale results

        # 3-band waveform for the display: (n, 3) low/mid/high at WAVE_RATE points per second
        self.wave: np.ndarray = np.zeros((0, 3), dtype=np.float32)

    # ---------- Stems ----------
    def stem_targets(self) -> np.ndarray:
        on = np.array([1.0 if self.stem_on[k] else 0.0 for k in STEM_KEYS], dtype=np.float32)
        if self.eq_stems:
            # 'Modo EQ: Stems': BASS knob = drums + bass, MID = melody (other), TREBLE = vocals.
            # Left of centre fades the part out, centre = as is, right = up to +3.5 dB; kill = mute.
            def g(v, killed):
                if killed:
                    return 0.0
                return v * 2.0 if v < 0.5 else 1.0 + (v - 0.5)
            low, mid, high = g(self.bass, self.kill_bass), g(self.medium, self.kill_medium), g(self.high, self.kill_high)
            on *= np.array([low, low, mid, high], dtype=np.float32)    # drums, bass, other, vocals
        return on

    def set_stem(self, key: str, on: bool):
        self.stem_on[key] = bool(on)

    # ---------- beat grid / quantize ----------
    def beat_frames(self) -> float:
        return (60.0 / max(self.bpm, 40.0)) * SAMPLE_RATE

    def snap(self, pos: float, how: str = "nearest") -> float:
        """Position on the beat grid (quantize off or no BPM: unchanged)."""
        if not self.quantize or self.bpm <= 0 or self.samples is None:
            return pos
        fb, bl = self.first_beat_sec * SAMPLE_RATE, self.beat_frames()
        k = (pos - fb) / bl
        k = math.floor(k) if how == "floor" else round(k)
        return float(min(max(fb + k * bl, 0.0), len(self.samples) - 1))

    def set_cue_here(self):
        self.cue_pos = self.snap(self.pos)

    def hotcue(self, i: int):
        """Hot cue i (0-3): sets it the first time, then jumps to it. With quantize it is set
        on the nearest beat and, while playing, the jump keeps the beat phase (no drift)."""
        with self.lock:
            if self.samples is None or not 0 <= i < len(self.hotcues):
                return
            if self.hotcues[i] is None:
                self.hotcues[i] = self.snap(float(self.pos))
            elif self.quantize and self.playing and self.bpm > 0:
                bl = self.beat_frames()
                frac = ((self.pos - self.first_beat_sec * SAMPLE_RATE) / bl) % 1.0
                hc = float(self.hotcues[i])
                hfrac = ((hc - self.first_beat_sec * SAMPLE_RATE) / bl) % 1.0
                self.pos = float(min(hc + (frac - hfrac) * bl, len(self.samples) - 1))
            else:
                self.pos = float(self.hotcues[i])

    def beat_jump(self, beats: float):
        """Jump playback by `beats` beats (negative = back), keeping the exact beat phase.
        A live loop moves with the jump; slip's shadow playhead jumps too."""
        with self.lock:
            if self.samples is None or self.bpm <= 0:
                return
            delta = beats * self.beat_frames()
            n = len(self.samples)
            if self.loop_beats > 0 and self.loop_end > self.loop_start:
                length = self.loop_end - self.loop_start
                self.loop_start = float(min(max(self.loop_start + delta, 0.0), n - 1))
                self.loop_end = min(n - 1.0, self.loop_start + length)
                self.pos = float(min(max(self.pos + delta, self.loop_start), self.loop_end))
            else:
                self.pos = float(min(max(self.pos + delta, 0.0), n - 1))
            self.slip_pos = float(min(max(self.slip_pos + delta, 0.0), n - 1))
            self._rb_active = False                  # discontinuity: restart the time-stretcher

    def grid_nudge(self, ms: float):
        self.first_beat_sec += ms / 1000.0

    def grid_set_bpm(self, bpm: float):
        """New BPM, keeping the beat under the playhead where it is."""
        if bpm <= 0:
            return
        p = self.position_sec()
        old = 60.0 / max(self.bpm, 1e-6)
        k = round((p - self.first_beat_sec) / old) if self.bpm > 0 else 0
        anchor = self.first_beat_sec + k * old
        self.bpm = float(min(max(bpm, 30.0), 300.0))
        new = 60.0 / self.bpm
        self.first_beat_sec = anchor - math.floor(anchor / new) * new

    def grid_beat_here(self):
        """The playhead is on a beat: the grid moves so a beat line falls exactly here."""
        if self.bpm <= 0:
            return
        bl = 60.0 / self.bpm
        p = self.position_sec()
        self.first_beat_sec = p - math.floor(p / bl) * bl

    def grid_reset(self):
        if self.detected_bpm > 0:
            self.bpm, self.first_beat_sec = self.detected_bpm, self.detected_first_beat

    def effective_key(self) -> str:
        """Camelot key after the key shift (each semitone = 7 steps round the wheel)."""
        from keydetect import parse
        p = parse(self.key)
        if p is None or not self.key_shift:
            return self.key
        return f"{(p[0] - 1 + 7 * self.key_shift) % 12 + 1}{p[1]}"

    def clear_hotcue(self, i: int):
        if 0 <= i < len(self.hotcues):
            self.hotcues[i] = None

    def toggle_stem(self, key: str):
        self.stem_on[key] = not self.stem_on[key]

    def set_stems(self, stems: np.ndarray | None, source: str, load_id: int) -> bool:
        """Installs separated stems for the loaded track (ignored if another track was loaded since)."""
        with self.lock:
            if load_id != self.load_id or self.samples is None:
                return False
            if stems is not None and stems.shape[1] != len(self.samples):
                return False
            self.stems = stems
            self.stem_source = source if stems is not None else ""
            return True

    def _stem_gains(self, frames: int) -> np.ndarray | None:
        """Per-frame gains (frames, 4) ramping toward the stem buttons; None = play the plain mix."""
        tgt = self.stem_targets()
        cur = self._stem_cur
        if self.stems is None:
            self._stem_cur = np.ones(4, dtype=np.float32)
            return None
        if np.all(cur == 1.0) and np.all(tgt == 1.0):
            return None
        # ~20 ms ramp: no clicks when a stem is switched
        step = frames / (0.02 * SAMPLE_RATE)
        nxt = cur + np.clip(tgt - cur, -step, step)
        g = cur[None, :] + (nxt - cur)[None, :] * (np.arange(1, frames + 1, dtype=np.float32) / frames)[:, None]
        self._stem_cur = nxt.astype(np.float32)
        return g

    def _mix(self, idx, g: np.ndarray | None) -> np.ndarray:
        """Source frames at idx (int array or slice) with the stem gains g applied."""
        x = self.samples[idx]
        if g is None:
            return x
        s = self.stems
        go = g[:, 2:3]
        out = x * go
        out += (g[:, 0:1] - go) * s[0, idx].astype(np.float32)
        out += (g[:, 1:2] - go) * s[1, idx].astype(np.float32)
        out += (g[:, 3:4] - go) * s[2, idx].astype(np.float32)
        return out

    @staticmethod
    def analyse(path: str, low_priority: bool = False) -> dict:
        """Everything a deck needs from a song (CPU work, no deck state): decode, then BPM,
        waveform and key in parallel (numpy/scipy release the GIL, so the cores are used).
        Safe to call from any thread."""
        from concurrent.futures import ThreadPoolExecutor
        samples, meta = decode_audio_file(path)

        # Analysed before? (disk index, see analysis_cache.py): only the decode is needed then.
        cache = None
        if not is_stream_path(path):
            try:
                import analysis_cache
                cache = analysis_cache.get()
                hit = cache.load(path)
            except Exception:
                hit = None
            # sanity: the stored waveform must belong to a song of this length
            if hit is not None and abs(len(hit["wave"]) - len(samples) // (SAMPLE_RATE // WAVE_RATE)) <= 1:
                return {"path": path, "samples": samples, "meta": meta, **hit}

        def key_of(x):
            try:
                from keydetect import detect_key
                return detect_key(x)
            except Exception:
                return "", ""
        def lower():                     # library-wide analysis: stay out of the audio's way
            if os.name == "nt":
                try:
                    import ctypes
                    k32 = ctypes.windll.kernel32
                    k32.SetThreadPriority(k32.GetCurrentThread(), -1)
                except (OSError, AttributeError):
                    pass
        with ThreadPoolExecutor(3, initializer=lower if low_priority else None) as ex:
            f_an = ex.submit(analyze_track, samples)
            f_wave = ex.submit(compute_wave_bands, samples)
            f_key = ex.submit(key_of, samples)
            bpm, first_beat, ag, env = f_an.result()
            wave, (key, key_name) = f_wave.result(), f_key.result()
        result = {"path": path, "samples": samples, "meta": meta, "bpm": bpm, "first_beat": first_beat,
                  "auto_gain": ag, "env": env, "wave": wave, "key": key, "key_name": key_name}
        if cache is not None:
            cache.save(path, result)
        return result

    def load(self, path: str, auto_gain_enabled: bool = True):
        self.install(self.analyse(path), auto_gain_enabled)

    def install(self, a: dict, auto_gain_enabled: bool = True):
        """Puts an analysed song on the deck (fast; GUI thread)."""
        samples, meta, path = a["samples"], a["meta"], a["path"]
        bpm, first_beat, ag, env, wave = a["bpm"], a["first_beat"], a["auto_gain"], a["env"], a["wave"]
        key, key_name = a["key"], a["key_name"]
        with self.lock:
            self.samples = samples
            self.rhythm_env = env
            self.wave = wave
            self.load_id += 1
            self.stems = None
            self.stem_source = ""
            self.stem_progress = -1.0
            self._stem_cur = np.ones(4, dtype=np.float32)
            self.title = meta["title"]
            self.author = meta["author"]
            self.path = path
            self.error_msg = ""
            self.bpm = bpm
            self.first_beat_sec = first_beat
            self.detected_bpm, self.detected_first_beat = bpm, first_beat
            self.key_shift = 0
            self.auto_gain = ag
            self.pos = 0.0
            self.cue_pos = 0.0
            self.hotcues = [None] * 4
            self.saved_loop = None        # (start sec, beats) restored from the track memory
            self.key, self.key_name = key, key_name
            self.playing = False
            self.loop_beats = 0
            self.fx_brake = False
            self.fx_brake_speed = 1.0
            self.fx_overloop = False
            self._overloop_buf = None
            self._echo_buf[:] = 0.0
            self._echo_tail = 0
            self._rb_active = False
            if auto_gain_enabled:
                # Map auto_gain to gain knob around 0.5
                self.gain = float(np.clip(0.5 + math.log2(max(ag, 0.25)) * 0.25, 0.0, 1.0))

    def duration_sec(self) -> float:
        if self.samples is None:
            return 0.0
        return len(self.samples) / float(SAMPLE_RATE)

    def position_sec(self) -> float:
        return self.pos / float(SAMPLE_RATE)

    def position_norm(self) -> float:
        if self.samples is None or len(self.samples) == 0:
            return 0.0
        return float(np.clip(self.pos / len(self.samples), 0.0, 1.0))

    def speed_ratio(self, pitch_range: float = 0.08) -> float:
        delta = (self.pitch - 0.5) * 2.0 * pitch_range + self.pitch_bend
        return max(0.25, 1.0 + delta)

    def effective_bpm(self, pitch_range: float = 0.08) -> float:
        return self.bpm * self.speed_ratio(pitch_range)

    def beat_phase(self) -> float:
        """Returns 0.0..1.0 position inside current beat."""
        if self.bpm <= 0:
            return 0.0
        beat_sec = 60.0 / self.bpm
        rel = (self.position_sec() - self.first_beat_sec) / beat_sec
        return rel - math.floor(rel)

    def set_loop(self, beats: int):
        with self.lock:
            if self.samples is None:
                return
            if self.loop_beats == beats:
                self.loop_beats = 0
                return
            beat_samples = (60.0 / max(self.bpm, 40.0)) * SAMPLE_RATE
            self.loop_beats = beats
            self.loop_start = self.snap(self.pos, "floor")       # quantize: starts on the last beat
            self.loop_end = min(len(self.samples) - 1, self.loop_start + beats * beat_samples)
            self.saved_loop = (self.loop_start / SAMPLE_RATE, beats)

    def reloop(self):
        """Brings back the last loop of this song (also one saved from a previous session)."""
        with self.lock:
            if self.samples is None:
                return
            if self.loop_beats:
                self.loop_beats = 0
                return
            if not self.saved_loop:
                return
            start_s, beats = self.saved_loop
            beat_samples = (60.0 / max(self.bpm, 40.0)) * SAMPLE_RATE
            self.loop_start = float(start_s) * SAMPLE_RATE
            self.loop_end = min(len(self.samples) - 1, self.loop_start + int(beats) * beat_samples)
            self.loop_beats = int(beats)
            self.pos = self.loop_start

    def toggle_overloop(self, enabled: bool):
        with self.lock:
            self.fx_overloop = enabled
            if enabled and self.samples is not None:
                beat_s = (60.0 / max(self.bpm, 40.0)) * SAMPLE_RATE
                n_s = int(max(2048, beat_s * (0.25 + self.fx_overloop_len * 1.75)))
                start = int(self.pos)
                end = min(len(self.samples), start + n_s)
                if end > start + 256:
                    g = None if self.stems is None else np.broadcast_to(self._stem_cur, (end - start, 4))
                    buf = np.array(self._mix(slice(start, end), g), dtype=np.float32)
                    fade = min(256, len(buf) // 4)  # de-click the loop seam
                    ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)[:, None]
                    buf[:fade] *= ramp
                    buf[-fade:] *= ramp[::-1]
                    self._overloop_buf = buf
                    self._overloop_pos = 0.0
                else:
                    self._overloop_buf = None
            else:
                self._overloop_buf = None

    def set_effect(self, name: str, on: bool):
        """Switches a built-in effect by name ('brake', 'flanger', 'overloop', 'echo', 'filter')."""
        if name == "overloop":
            self.toggle_overloop(on)
            return
        with self.lock:
            setattr(self, f"fx_{name}", on)
            if name == "roll":
                if on and self.samples is not None:
                    beat = (60.0 / max(self.bpm, 40.0)) * SAMPLE_RATE

                    def mix(sl):   # the slice as heard now (stems as they are set)
                        g = None if self.stems is None else np.broadcast_to(self._stem_cur, (sl.stop - sl.start, 4))
                        return self._mix(sl, g)
                    self._roll.capture(mix, int(self.pos), len(self.samples), beat, self.fx_roll_len)
                else:
                    self._roll.buf = None
            if name == "reverb" and not on:
                self._reverb.tail = int(SAMPLE_RATE * 3)
            if name == "echo" and not on:
                self._echo_tail = int(SAMPLE_RATE * 4)
            if name == "filter" and on:
                self._zi_filter[:] = 0.0
                self._zi_filter2[:] = 0.0

    # ---------- Effect DSP (called with self.lock held) ----------
    def _fx_overloop(self, out: np.ndarray, frames: int, rate: float) -> np.ndarray:
        ol = self._overloop_buf
        ol_len = len(ol)
        step = abs(rate) if abs(rate) > 1e-4 else 1.0
        idx = (self._overloop_pos + np.arange(frames, dtype=np.float64) * step) % ol_len
        i0 = np.floor(idx).astype(np.int32)
        i1 = (i0 + 1) % ol_len
        frac = (idx - i0)[:, None]
        loop = (ol[i0] * (1.0 - frac) + ol[i1] * frac).astype(np.float32)
        self._overloop_pos = float((self._overloop_pos + frames * step) % ol_len)
        m = float(self.fx_overloop_mix)
        return out * (1.0 - m) + loop * m

    def _fx_flanger(self, out: np.ndarray, frames: int) -> np.ndarray:
        buf_len = len(self._flanger_buf)
        lfo_hz = 0.1 + 1.9 * self.fx_flanger_rate
        t = np.arange(frames, dtype=np.float32)
        lfo = 0.5 + 0.5 * np.sin(self._flanger_phase + 2.0 * math.pi * lfo_hz * t / SAMPLE_RATE)
        self._flanger_phase = float((self._flanger_phase + 2.0 * math.pi * lfo_hz * frames / SAMPLE_RATE) % (2.0 * math.pi))
        delays = (20.0 + lfo * (280.0 * self.fx_flanger_depth)).astype(np.int32)
        write_idx = (self._flanger_idx + np.arange(frames)) % buf_len
        self._flanger_buf[write_idx] = out
        read_idx = (write_idx - delays) % buf_len
        self._flanger_idx = int((self._flanger_idx + frames) % buf_len)
        return 0.65 * out + 0.55 * self._flanger_buf[read_idx]

    def _fx_echo(self, out: np.ndarray, frames: int, feed_input: bool = True) -> np.ndarray:
        """Beat-synced feedback echo: y[n] = x[n] + fb * y[n - D]."""
        buf = self._echo_buf
        buf_len = len(buf)
        beats = (1 + int(min(self.fx_echo_time, 0.999) * 4)) / 4.0  # 1/4, 1/2, 3/4, 1 beat
        d = int(beats * 60.0 / max(self.bpm, 40.0) * SAMPLE_RATE)
        d = int(np.clip(d, frames, buf_len - frames - 1))  # >= block, so the read is all past data
        fb = 0.85 * float(self.fx_echo_feedback)
        w = (self._echo_idx + np.arange(frames)) % buf_len
        delayed = buf[(w - d) % buf_len]
        x = out if feed_input else np.zeros_like(out)
        y = x + fb * delayed
        buf[w] = y
        self._echo_idx = int((self._echo_idx + frames) % buf_len)
        if not feed_input:
            self._echo_tail = max(0, self._echo_tail - frames)
            if self._echo_tail == 0:
                buf[:] = 0.0
            return out + fb * delayed
        return y

    def _fx_filter(self, out: np.ndarray) -> np.ndarray:
        """DJ filter: knob left of centre sweeps a low-pass down, right sweeps a high-pass up."""
        c = float(self.fx_filter_cutoff)
        r = float(self.fx_filter_reso)
        q = 0.7 + 13.3 * r * r                     # resonance: a clear peak at the cutoff from mid-knob up
        key = (round(c, 3), round(q, 2))
        if key != self._filter_key:
            if c < 0.5:
                fc = 20000.0 * (200.0 / 20000.0) ** ((0.5 - c) / 0.5)  # 20 kHz -> 200 Hz
                kind = "lp"
            else:
                fc = 20.0 * (8000.0 / 20.0) ** ((c - 0.5) / 0.5)        # 20 Hz -> 8 kHz
                kind = "hp"
            # two stages = 24 dB/octave: a plain one, then the resonant one
            self._filter_coeffs = (_biquad_pass(kind, fc, 0.7071), _biquad_pass(kind, fc, q),
                                   1.0 / (1.0 + 0.09 * (q - 0.7)))
            self._filter_key = key
        (b1, a1), (b2, a2), comp = self._filter_coeffs
        lf = lfilter or _ensure_lfilter()
        for ch in range(2):
            y, self._zi_filter[:, ch] = lf(b1, a1, out[:, ch], zi=self._zi_filter[:, ch])
            out[:, ch], self._zi_filter2[:, ch] = lf(b2, a2, y, zi=self._zi_filter2[:, ch])
        out *= comp
        return out

    def _update_eq_coeffs(self):
        def to_db(v, killed):
            if killed or v <= 0.01:
                return -26.0
            return (v - 0.5) * 32.0 if v < 0.5 else (v - 0.5) * 20.0

        self._b_low, self._a_low = _biquad_lowshelf(to_db(self.bass, self.kill_bass))
        self._b_mid, self._a_mid = _biquad_peaking(to_db(self.medium, self.kill_medium))
        self._b_high, self._a_high = _biquad_highshelf(to_db(self.high, self.kill_high))
        self._eq_dirty = False

    # ---------- Master Tempo (Rubber Band real-time time-stretch) ----------
    def _read_source(self, k: int) -> np.ndarray | None:
        """Reads k source frames at 1x from self.pos (honouring loops); None at track end."""
        n_total = len(self.samples)
        start = int(self.pos)
        if self.loop_beats > 0 and self.loop_end > self.loop_start + 64:
            ls = int(self.loop_start)
            loop_len = max(1, int(self.loop_end) - ls)
            idx = ls + (start + np.arange(k) - ls) % loop_len
            self.pos = float(ls + (start + k - ls) % loop_len)
            return self._mix(idx, self._stem_gains(k))
        if start >= n_total - 1:
            return None
        end = min(n_total, start + k)
        self.pos = float(end)
        return self._mix(slice(start, end), self._stem_gains(end - start))

    def _render_stretched(self, frames: int, rate: float, n_total: int) -> np.ndarray:
        out = np.zeros((frames, 2), dtype=np.float32)
        st = self._rb
        if st is None:
            st = self._rb = RubberBandStretcher(
                SAMPLE_RATE, 2,
                # R3 engine, short window: exact pitch at ~0.3 ms per block
                RBOption.PROCESS_REALTIME | RBOption.ENGINE_FINER | RBOption.WINDOW_SHORT,
            )
        # Restart the stretcher after any discontinuity (seek, cue, mode switch)
        if not self._rb_active or abs(self.pos - self._rb_expected_pos) > 1.0:
            st.reset()
            st.time_ratio = 1.0 / rate
            st.pitch_scale = 2.0 ** (self.key_shift / 12.0)
            self._rb_pitch = self.key_shift
            pad = st.get_preferred_start_pad()
            if pad > 0:
                st.process(np.zeros((2, pad), dtype=np.float32))
            self._rb_skip = st.get_start_delay()
            self._rb_active = True
        st.time_ratio = 1.0 / max(rate, 0.25)
        if self._rb_pitch != self.key_shift:
            st.pitch_scale = 2.0 ** (self.key_shift / 12.0)
            self._rb_pitch = self.key_shift

        ended = False
        while st.available() < frames + self._rb_skip:
            k = min(max(st.get_samples_required(), 256), 4096)
            chunk = self._read_source(k)
            if chunk is None:
                ended = True
                break
            st.process(np.ascontiguousarray(chunk.T))
        if self._rb_skip > 0:
            drop = min(self._rb_skip, st.available())
            if drop > 0:
                st.retrieve(drop)
                self._rb_skip -= drop
        got = st.retrieve(min(frames, st.available()))
        if got.size:
            out[: got.shape[1]] = got.T
        if ended and got.shape[1] < frames:
            self.pos = float(n_total - 1)
            self.playing = False
            self._rb_active = False
        self._rb_expected_pos = self.pos
        return out

    def render(self, frames: int, pitch_range: float, eq_enabled: bool, master_tempo: bool = False) -> np.ndarray:
        out = np.zeros((frames, 2), dtype=np.float32)
        with self.lock:
            if self.samples is None or (not self.playing and not self.scratching):
                return out

            n_total = len(self.samples)
            normal_rate = self.speed_ratio(pitch_range)

            # Slip mode: keep a shadow playhead running at the plain playing rate while a loop or
            # scratch holds the real one; snap back to it the moment that hold ends.
            diverging = self.slip and self.playing and (self.loop_beats > 0 or self.scratching)
            if diverging and not self._slip_diverged:
                self.slip_pos = self.pos             # start the shadow where the song is now
            elif self._slip_diverged and not diverging:
                self.pos = float(min(max(self.slip_pos, 0.0), n_total - 1))
                self._rb_active = False              # jumped back: restart the time-stretcher
            if diverging:
                self.slip_pos = float(min(max(self.slip_pos + frames * normal_rate, 0.0), n_total - 1))
            else:
                self.slip_pos = self.pos
            self._slip_diverged = diverging
            if self.fx_brake:
                self.fx_brake_speed = max(0.0, self.fx_brake_speed - frames / SAMPLE_RATE / brake_seconds(self.fx_brake_rate))
            else:
                self.fx_brake_speed = min(1.0, self.fx_brake_speed + 0.08)
            normal_rate *= self.fx_brake_speed
            if self.scratching:
                # 'Sostener' (hold) or a paused deck: the platter follows the mouse only.
                # 'Activo': the mouse movement is added on top of the playing speed.
                rate = self.scratch_vel if (self.scratch_hold or not self.playing) else normal_rate + self.scratch_vel
            else:
                rate = normal_rate

            use_stretch = (
                (master_tempo or self.key_shift != 0) and not self.scratching
                and not self.fx_brake and self.fx_brake_speed >= 0.999
                and self.pos >= 0.0                 # before the song's start: plain silence
            )
            if not use_stretch:
                self._rb_active = False

            if use_stretch:
                out = self._render_stretched(frames, rate, n_total)
            elif abs(rate) >= 1e-4:
                # float64: float32 loses sub-sample precision past ~3 min (2^23 samples)
                idx = self.pos + np.arange(frames, dtype=np.float64) * rate
                if self.loop_beats > 0 and self.loop_end > self.loop_start + 64:
                    loop_len = self.loop_end - self.loop_start
                    idx = self.loop_start + np.mod(idx - self.loop_start, loop_len)
                    self.pos = float(self.loop_start + ((self.pos + frames * rate - self.loop_start) % loop_len))
                else:
                    new_pos = self.pos + frames * rate
                    if new_pos >= n_total - 1:
                        idx = np.clip(idx, 0, n_total - 1)
                        self.pos = float(n_total - 1)
                        self.playing = False
                    elif new_pos < -PREROLL_SEC * SAMPLE_RATE:
                        self.pos = -PREROLL_SEC * SAMPLE_RATE
                    else:
                        self.pos = float(new_pos)
                before = idx < 0.0                      # pre-roll: silence until the song starts
                idx = np.clip(idx, 0, n_total - 1)
                i0 = np.floor(idx).astype(np.int32)
                i1 = np.minimum(i0 + 1, n_total - 1)
                frac = (idx - i0)[:, None]
                g = self._stem_gains(frames)
                out = (self._mix(i0, g) * (1.0 - frac) + self._mix(i1, g) * frac).astype(np.float32)
                if before.any():
                    out[before] = 0.0

            # Over-Loop: a captured slice loops *over* the track, which keeps running underneath
            if self.fx_overloop and self._overloop_buf is not None and len(self._overloop_buf) > 0:
                out = self._fx_overloop(out, frames, rate)
            # Loop roll: the captured slice replaces the output while held (the song runs on)
            if self.fx_roll:
                rolled = self._roll.process(frames, rate)
                if rolled is not None:
                    out = rolled

            # 3-band EQ (in 'Modo EQ: Stems' the knobs act on the stems instead, see stem_targets)
            if eq_enabled and not self.eq_stems:
                if self._eq_dirty:
                    self._update_eq_coeffs()
                lf = lfilter or _ensure_lfilter()
                for ch in range(2):
                    y, self._zi_low[:, ch] = lf(self._b_low, self._a_low, out[:, ch], zi=self._zi_low[:, ch])
                    y, self._zi_mid[:, ch] = lf(self._b_mid, self._a_mid, y, zi=self._zi_mid[:, ch])
                    y, self._zi_high[:, ch] = lf(self._b_high, self._a_high, y, zi=self._zi_high[:, ch])
                    out[:, ch] = y

            if self.fx_filter:
                out = self._fx_filter(out)
            if self.fx_flanger:
                out = self._fx_flanger(out, frames)
            if self.fx_echo:
                out = self._fx_echo(out, frames)
            elif self._echo_tail > 0:
                out = self._fx_echo(out, frames, feed_input=False)  # let the echoes ring out
            if self.fx_gate and self.bpm > 0:
                bpf = abs(rate) * self.bpm / 60.0 / SAMPLE_RATE
                out = fxdsp.gate(out, frames, self.beat_phase(), bpf, self.fx_gate_rate, self.fx_gate_depth)
            if self.fx_crush:
                out = fxdsp.crush(out, self.fx_crush_bits, self.fx_crush_down)
            if self.fx_phaser:
                out = self._phaser.process(out, frames, self.fx_phaser_rate, self.fx_phaser_depth)
            if self.fx_reverb:
                out = self._reverb.process(out, self.fx_reverb_size, self.fx_reverb_mix)
            elif self._reverb.tail > 0:
                out = self._reverb.process(out, self.fx_reverb_size, self.fx_reverb_mix, feed_input=False)

            # Gain & Channel Level
            gain_mult = 2.0 ** ((self.gain - 0.5) * 4.0)
            out *= float(self.level * gain_mult)
            return out


class _NullStream:
    """Stand-in for sd.OutputStream when no sound card can be opened: calls the
    audio callback in real time and discards the output (decks, recording and
    the UI keep working)."""

    class _Status:
        output_underflow = False

    def __init__(self, block_frames: int, callback):
        self.block_frames = block_frames
        self.callback = callback
        self.latency = block_frames / SAMPLE_RATE
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="null-audio", daemon=True)
        self._thread.start()

    def _run(self):
        buf = np.zeros((self.block_frames, 2), dtype=np.float32)
        period = self.block_frames / SAMPLE_RATE
        nxt = time.perf_counter()
        while not self._stop.is_set():
            self.callback(buf, self.block_frames, None, self._Status())
            nxt += period
            delay = nxt - time.perf_counter()
            if delay > 0:
                self._stop.wait(delay)
            else:
                nxt = time.perf_counter()  # fell behind: resync instead of bursting

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    def close(self):
        pass


class _Ring:
    """Lock-protected stereo FIFO between the master and pre-listen card callbacks.

    The two cards run on independent clocks, so the fill level is capped
    (oldest audio dropped) to keep headphone latency low; an empty ring
    yields silence.
    """

    def __init__(self, capacity: int, max_fill: int):
        self.buf = np.zeros((capacity, 2), dtype=np.float32)
        self.max_fill = max_fill
        self.r = 0
        self.w = 0
        self.lock = threading.Lock()

    def clear(self):
        with self.lock:
            self.r = self.w = 0

    def push(self, x: np.ndarray):
        n = len(x)
        cap = len(self.buf)
        with self.lock:
            idx = (self.w + np.arange(n)) % cap
            self.buf[idx] = x
            self.w += n
            if self.w - self.r > self.max_fill:
                self.r = self.w - self.max_fill

    def pop(self, n: int) -> np.ndarray:
        cap = len(self.buf)
        out = np.zeros((n, 2), dtype=np.float32)
        with self.lock:
            avail = min(n, self.w - self.r)
            if avail > 0:
                out[:avail] = self.buf[(self.r + np.arange(avail)) % cap]
                self.r += avail
        return out


class SampleVoice:
    def __init__(self, data: np.ndarray, volume: float = 0.85, pad_idx: int = -1):
        self.data = data
        self.volume = volume
        self.pad_idx = pad_idx
        self.pos = 0


class AudioEngine(QObject):
    """Real-time 2-deck DJ audio mixer, sampler, automix, and WAV recorder."""

    record_updated = Signal(float, float)  # seconds, megabytes

    def __init__(self):
        super().__init__()
        # Python reparte la CPU entre hilos cada 5 ms; el audio necesita su turno cada ~11 ms y,
        # si la interfaz lo retiene, se oye un corte. Cada 1 ms el hilo de audio entra antes.
        sys.setswitchinterval(0.001)
        if lfilter is None:   # calienta scipy en segundo plano (no en el hilo de audio)
            threading.Thread(target=preload_scipy, name="preload-scipy", daemon=True).start()
        self.decks = {1: Deck(1), 2: Deck(2)}
        self.crossfader = 0.5  # 0.0 = Deck 1, 1.0 = Deck 2
        self.master_gain = 1.0    # master volume (controller MAIN knob)
        self.taps: list = []      # callables fed a copy of every master block (live broadcast)
        from siren import DubSiren
        self.siren = DubSiren()   # Samples panel: dub siren synthesised live
        self.pfl_chan: int | None = None   # headphone pre-listen chosen on a controller (None = auto)
        self.crossfader_mode = "Smooth"  # Smooth, Full, Cut
        self.pitch_range = 0.08  # 0.08 (±8%) or 0.34 (±34%)
        self.eq_enabled = True
        self.auto_bpm = True
        self.auto_gain = True
        self.auto_sync = True
        self.auto_pitch_reset = False
        self.mix_length_sec = 10.0

        # AutoMix state
        self.automix_active = False
        self._automix_target = 1.0
        self.automix_stems = False      # 'AutoMix con stems': mix part by part (drums, bass, melody, vocals)
        self._am_from = self._am_to = 0
        self._am_start = 0.0
        self.master_level = 0.0  # 0.0..1.0 for live VU meter

        # Sampler voices
        self._sample_lock = threading.Lock()
        self._sample_cache: dict[str, np.ndarray] = {}
        self._active_samples: list[SampleVoice] = []
        self.sample_levels = [0.0] * 12

        # WAV Recorder
        self._rec_lock = threading.Lock()
        self.recording = False
        self.rec_waiting = False
        self.rec_autostart = True
        self.rec_autocut = False
        self.rec_path = ""
        self._rec_wf: wave.Wave_write | None = None
        self.rec_frames = 0
        self.rec_total_frames = 0
        self._rec_split_idx = 0
        self._last_xf_side = 0

        # Master Tempo (time-stretch with Rubber Band: pitch changes tempo, not key)
        self.master_tempo = False

        # Audio output (PortAudio via sounddevice; callbacks run on native threads)
        self._stream: sd.OutputStream | None = None
        self._stream_channels = 2
        self.output_device: int | None = default_output_device()
        self.underflows = 0
        self.last_error = ""

        # Sound configuration, as in AtomixMP3's dialog (two rows of pictures):
        #   card_mode: "1card"  - one stereo card
        #              "4ch"    - one multichannel card ("3d"): outputs 1-2 and 3-4
        #              "2cards" - two stereo cards
        #   out_mode:  "master"    - speakers only (master)
        #              "headphones" - master + pre-listen of the deck the crossfader is away from
        #              "mixer"     - external mixer: deck 1 and deck 2 on separate outputs
        # 1card+headphones / 1card+mixer split the stereo card in two mono outputs (L / R).
        self.card_mode = "1card"
        self.out_mode = "master"
        self.cue_device: int | None = None
        self.block_frames = BLOCK_FRAMES
        self.latency = OUTPUT_LATENCY
        self.wasapi_exclusive = False
        self.cue_volume = 1.0    # pre-listen output level
        self.rec_format = "wav"        # wav / mp3 (320 kbps, encoded when each file closes)
        self.rec_converting = 0
        self.cue_mix = 0.0       # 0 = pre-listen deck only, 1 = master only (headphone "cue mix")
        self._cue_stream: sd.OutputStream | None = None
        self._cue_ring = _Ring(SAMPLE_RATE, max_fill=BLOCK_FRAMES * 6)
        self._bus: tuple | None = None   # (deck1, deck2, samples, master) of the last block
        self._tone: dict[str, int] = {}  # route -> frames of test tone left
        self._tone_phase = 0.0

        # Microphone / talkover: an input stream mixed into the master; with talkover on, the
        # music ducks while you speak. The mic itself is never ducked, and is recorded/broadcast.
        self.mic_enabled = False
        self.mic_device: int | None = None
        self.mic_gain = 1.0
        self.talkover = True
        self.talkover_depth = 0.7        # how far the music drops under the voice (0..1)
        self._mic_stream = None
        self._mic_ring = _Ring(SAMPLE_RATE, max_fill=BLOCK_FRAMES * 4)
        self._mic_env = 0.0              # smoothed voice loudness driving the ducking

    # ---------- configuration ----------
    VALID_CONFIGS = {
        ("1card", "master"), ("1card", "headphones"), ("1card", "mixer"),
        ("4ch", "master"), ("4ch", "headphones"), ("4ch", "mixer"),
        ("2cards", "headphones"), ("2cards", "mixer"),
    }

    @property
    def output_mode(self) -> str:
        """Short legacy name of the configuration (kept for settings written by older versions)."""
        return f"{self.card_mode}:{self.out_mode}"

    @property
    def cue_chan(self) -> int:
        if self.pfl_chan in (1, 2):
            return self.pfl_chan
        return 2 if self.crossfader < 0.5 else 1

    def _open_stream(self, device, callback, channels: int = 2):
        extra = None
        if device is not None:
            api = sd.query_hostapis(sd.query_devices(device)["hostapi"])["name"]
            if "WASAPI" in api:
                # Shared mode usually runs at 48 kHz: let WASAPI resample our 44.1 kHz.
                # Exclusive mode bypasses the Windows mixer (lowest latency, card must do 44.1 kHz).
                extra = (sd.WasapiSettings(exclusive=True) if self.wasapi_exclusive
                         else sd.WasapiSettings(auto_convert=True))
        return sd.OutputStream(
            samplerate=SAMPLE_RATE,
            channels=channels,
            dtype="float32",
            blocksize=self.block_frames,
            latency=self.latency,
            device=device,
            extra_settings=extra,
            callback=callback,
        )

    def start(self, device=None, card_mode: str | None = None, out_mode: str | None = None,
              cue_device=None, mode: str | None = None):
        """(Re)opens the sound card(s). `mode` accepts the legacy names stereo/split/dual."""
        self.stop()
        if mode is not None:
            card_mode, out_mode = {
                "stereo": ("1card", "master"), "split": ("1card", "headphones"), "dual": ("2cards", "headphones"),
            }.get(mode, tuple(mode.split(":", 1)) if ":" in mode else ("1card", "master"))
        if device is not None:
            self.output_device = device
        if card_mode is not None:
            self.card_mode = card_mode
        if out_mode is not None:
            self.out_mode = out_mode
        if cue_device is not None:
            self.cue_device = cue_device
        if (self.card_mode, self.out_mode) not in self.VALID_CONFIGS:
            self.card_mode, self.out_mode = "1card", "master"
        # The callback releases/re-acquires the GIL on every numpy call; with the
        # default 5 ms switch interval a busy GUI thread starves it (measured:
        # 27% of real time while repainting -> dropouts). 0.5 ms keeps it at 100%.
        sys.setswitchinterval(GIL_SWITCH_INTERVAL)
        self.last_error = ""
        self._stream_channels = 4 if self.card_mode == "4ch" else 2
        try:
            self._stream = self._open_stream(self.output_device, self._callback, self._stream_channels)
        except Exception as e:
            # Fall back to a plain stereo stream on PortAudio's default device
            self.last_error = str(e)
            self.card_mode, self.out_mode, self._stream_channels = "1card", "master", 2
            exclusive, self.wasapi_exclusive = self.wasapi_exclusive, False
            try:
                self._stream = self._open_stream(None, self._callback)
            except Exception as e2:
                # No usable sound card at all (unplugged USB card, CI server...): keep the
                # app working on a silent real-time clock instead of crashing at startup
                self.last_error = f"No sound card: {e2}"
                self._stream = _NullStream(self.block_frames, self._callback)
            finally:
                self.wasapi_exclusive = exclusive
        if self.card_mode == "2cards":
            try:
                if self.cue_device is None or self.cue_device == self.output_device:
                    raise RuntimeError("Choose a different second sound card")
                self._cue_ring.clear()
                self._cue_stream = self._open_stream(self.cue_device, self._cue_callback)
            except Exception as e:
                self.last_error = f"Sound card 2: {e}"
                self.card_mode, self.out_mode = "1card", "master"
                self._cue_stream = None
        self._stream.start()
        if self._cue_stream is not None:
            self._cue_stream.start()

    def stop(self):
        for attr in ("_stream", "_cue_stream"):
            s = getattr(self, attr)
            if s is not None:
                try:
                    s.stop()
                    s.close()
                finally:
                    setattr(self, attr, None)

    @property
    def output_latency_ms(self) -> float:
        return float(self._stream.latency) * 1000.0 if self._stream is not None else 0.0

    def play_test_tone(self, route: str, seconds: float = 1.0):
        """Beeps on one route ('a' = master/deck 1 output, 'b' = pre-listen/deck 2 output)."""
        self._tone[route] = int(seconds * SAMPLE_RATE)

    def _tone_block(self, route: str, frames: int) -> np.ndarray | None:
        left = self._tone.get(route, 0)
        if left <= 0:
            return None
        n = min(frames, left)
        t = (self._tone_phase + np.arange(frames)) / SAMPLE_RATE
        tone = (0.25 * np.sin(2 * np.pi * (880.0 if route == "b" else 440.0) * t)).astype(np.float32)
        tone[n:] = 0.0
        self._tone[route] = left - n
        return np.column_stack([tone, tone])

    def _routes(self, frames: int) -> tuple[np.ndarray, np.ndarray | None]:
        """Renders one block and returns the stereo signals of output A and output B."""
        master = self.mix_block(frames)
        bus = self._bus
        if bus is None or bus[0].shape[0] != frames:
            d1 = d2 = smp = np.zeros((frames, 2), dtype=np.float32)
        else:
            d1, d2, smp, _ = bus
        if self.out_mode == "master":
            a, b = master, None
        elif self.out_mode == "headphones":
            cue = d2 if self.cue_chan == 2 else d1
            m = float(self.cue_mix)
            b = np.tanh((cue * (1.0 - m) + master * m) * float(self.cue_volume))
            a = master
        else:  # external mixer: each deck pre-crossfader on its own output; samples on both
            a = np.tanh(d1 + smp)
            b = np.tanh(d2 + smp)
        for route, sig in (("a", a), ("b", b)):
            tone = self._tone_block(route, frames)
            if tone is not None and sig is not None:
                sig = sig + tone
                if route == "a":
                    a = sig
                else:
                    b = sig
        if self._tone:
            self._tone_phase += frames
        return a, b

    def _callback(self, outdata, frames, time_info, status):
        if status.output_underflow:
            self.underflows += 1
        try:
            a, b = self._routes(frames)
            if self.card_mode == "4ch" and outdata.shape[1] >= 4:
                outdata[:, 0:2] = a
                outdata[:, 2:4] = b if b is not None else 0.0
            elif self.card_mode == "2cards":
                outdata[:] = a
                self._cue_ring.push(b if b is not None else np.zeros_like(a))
            elif b is None:
                outdata[:] = a
            else:  # one stereo card split in two mono outputs: L = A, R = B
                outdata[:, 0] = 0.5 * (a[:, 0] + a[:, 1])
                outdata[:, 1] = 0.5 * (b[:, 0] + b[:, 1])
        except Exception as e:  # never let an exception kill the stream
            self.last_error = repr(e)
            outdata.fill(0)

    def _cue_callback(self, outdata, frames, time_info, status):
        try:
            outdata[:] = self._cue_ring.pop(frames)
        except Exception as e:
            self.last_error = repr(e)
            outdata.fill(0)

    def trigger_sample(self, path: str, volume: float = 0.85, pad_idx: int = -1):
        if not os.path.isfile(path):
            return
        data = self._sample_cache.get(path)
        if data is None:
            try:
                data, _ = decode_audio_file(path)
                self._sample_cache[path] = data
            except Exception:
                return
        with self._sample_lock:
            self._active_samples.append(SampleVoice(data, volume=volume, pad_idx=pad_idx))

    def magic_sync(self, chan: int, align: bool | None = None, start: bool = False):
        """AtomixMP3 'Magic' (Beatmix!) button: matches the BPM of the other deck.
        align: also line up the beat phase (None = the 'Auto Sincronización' option).
        start: if this deck is paused and the other one plays, start it right on the beat
        (left click on the wand); right click = BPM only."""
        other = 2 if chan == 1 else 1
        d = self.decks[chan]
        o = self.decks[other]
        if d.samples is None or o.samples is None or d.bpm <= 0 or o.bpm <= 0:
            return
        target_bpm = o.effective_bpm(self.pitch_range)
        needed_ratio = target_bpm / d.bpm
        delta = needed_ratio - 1.0
        new_pitch = 0.5 + (delta / (2.0 * self.pitch_range))
        with d.lock:
            d.pitch = float(np.clip(new_pitch, 0.0, 1.0))
            if align is None:
                align = self.auto_sync
            starting = start and not d.playing and o.playing
            # Align beat phase
            if align or starting:
                target_phase = o.beat_phase()
                cur_phase = d.beat_phase()
                diff = target_phase - cur_phase
                if diff > 0.5:
                    diff -= 1.0
                elif diff < -0.5:
                    diff += 1.0
                beat_samples = (60.0 / d.bpm) * SAMPLE_RATE
                d.pos = float(np.clip(d.pos + diff * beat_samples, 0.0, len(d.samples) - 1))
            if starting:
                d.playing = True

    @staticmethod
    def deck_analyse(path: str) -> dict:
        return Deck.analyse(path)

    def trigger_automix(self):
        """Smoothly crossfades to the opposite deck and starts it if paused."""
        if self.automix_active:
            self.automix_active = False
            return
        self._automix_target = 1.0 if self.crossfader < 0.5 else 0.0
        target_deck = 2 if self._automix_target > 0.5 else 1
        d = self.decks[target_deck]
        self._am_to, self._am_from = target_deck, (1 if target_deck == 2 else 2)
        self._am_start = self.crossfader
        if self.automix_stems:
            self._stem_transition(0.0)
        if d.samples is not None and not d.playing:
            if self.auto_bpm:
                self.magic_sync(target_deck)
            d.playing = True
        self.automix_active = True

    # Stem transition: (progress, deck, stem, on). Incoming starts with drums only.
    STEM_STEPS = ((0.30, "from", "vocals", False),   # outgoing vocals out early: no vocal clash
                  (0.35, "from", "bass", False),     # bass swap: one bassline at a time
                  (0.35, "to", "bass", True),
                  (0.50, "to", "other", True),
                  (0.60, "from", "other", False),
                  (0.70, "to", "vocals", True))

    def _stem_transition(self, p: float):
        """Sets both decks' stems for automix progress p (0..1)."""
        inc, out = self.decks.get(self._am_to), self.decks.get(self._am_from)
        if inc is None or out is None:
            return
        want = {("to", k): k == "drums" for k in inc.stem_on}
        want.update({("from", k): True for k in out.stem_on})
        for at, who, stem, on in self.STEM_STEPS:
            if p >= at:
                want[(who, stem)] = on
        for (who, stem), on in want.items():
            (inc if who == "to" else out).set_stem(stem, on)

    def _end_stem_transition(self):
        for d in (self.decks.get(self._am_to), self.decks.get(self._am_from)):
            if d is not None:
                for k in d.stem_on:
                    d.set_stem(k, True)

    def _rec_file_path(self, path: str) -> str:
        """The file actually written while recording: always WAV (MP3 is made on close)."""
        base, ext = os.path.splitext(path)
        return base + ".wav" if self.rec_format == "mp3" or ext.lower() != ".wav" else path

    def _close_wav(self):
        """Closes the current recording file; in MP3 mode converts it in the background."""
        wf, path = self._rec_wf, getattr(self, "_rec_cur_path", "")
        self._rec_wf = None
        if wf is None:
            return
        wf.close()
        if self.rec_format == "mp3" and path:
            dst = os.path.splitext(path)[0] + ".mp3"

            def run():
                try:
                    wav_to_mp3(path, dst)
                except Exception as e:
                    self.last_error = f"MP3: {e}"
                finally:
                    self.rec_converting -= 1
            self.rec_converting += 1
            threading.Thread(target=run, name="rec-mp3", daemon=True).start()

    def start_recording(self, path: str):
        path = self._rec_file_path(path)
        with self._rec_lock:
            self.rec_path = path
            self._rec_split_idx = 0
            self.rec_frames = 0
            if self.rec_autostart and not (self.decks[1].playing or self.decks[2].playing):
                self.rec_waiting = True
                self.recording = False
            else:
                self._open_wav(path)
                self.recording = True
                self.rec_waiting = False

    def _open_wav(self, path: str):
        if self._rec_wf is not None:
            self._close_wav()
        self._rec_cur_path = path
        wf = wave.open(path, "wb")
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        self._rec_wf = wf
        self.rec_frames = 0

    def split_recording(self):
        with self._rec_lock:
            if not self.recording or not self.rec_path:
                return
            self._rec_split_idx += 1
            base, ext = os.path.splitext(self.rec_path)
            new_path = f"{base}{self._rec_split_idx:03d}{ext or '.wav'}"
            self._open_wav(new_path)

    def stop_recording(self):
        with self._rec_lock:
            self.recording = False
            self.rec_waiting = False
            self._close_wav()

    def _xf_gains(self) -> tuple[float, float]:
        x = float(np.clip(self.crossfader, 0.0, 1.0))
        if self.crossfader_mode == "Cut":
            g1 = 1.0 if x < 0.92 else max(0.0, (1.0 - x) / 0.08)
            g2 = 1.0 if x > 0.08 else max(0.0, x / 0.08)
            return g1, g2
        elif self.crossfader_mode == "Full":
            g1 = 1.0 if x <= 0.5 else max(0.0, (1.0 - x) * 2.0)
            g2 = 1.0 if x >= 0.5 else max(0.0, x * 2.0)
            return g1, g2
        else:  # Smooth (equal-power)
            return math.cos(x * math.pi * 0.5), math.sin(x * math.pi * 0.5)

    # ---------- Microphone / talkover ----------
    def start_mic(self):
        self.stop_mic()
        if not self.mic_enabled:
            return
        try:
            self._mic_ring.clear()
            self._mic_env = 0.0
            self._mic_stream = sd.InputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                blocksize=self.block_frames, device=self.mic_device, callback=self._mic_callback)
            self._mic_stream.start()
        except Exception as ex:                       # no mic, busy, or wrong device
            self.last_error = f"Micrófono: {ex}"
            self._mic_stream = None
            self.mic_enabled = False

    def stop_mic(self):
        if self._mic_stream is not None:
            try:
                self._mic_stream.stop()
                self._mic_stream.close()
            except Exception:
                pass
        self._mic_stream = None
        self._mic_ring.clear()

    def _mic_callback(self, indata, frames, time_info, status):
        x = np.asarray(indata, dtype=np.float32)
        if x.ndim == 2:
            x = x[:, 0]
        self._mic_ring.push(np.repeat(x[:, None], 2, axis=1) * float(self.mic_gain))

    def set_mic(self, enabled=None, device=..., gain=None, talkover=None):
        if device is not ...:
            self.mic_device = device
        if gain is not None:
            self.mic_gain = float(gain)
        if talkover is not None:
            self.talkover = bool(talkover)
        if enabled is not None and bool(enabled) != self.mic_enabled:
            self.mic_enabled = bool(enabled)
            self.start_mic() if self.mic_enabled else self.stop_mic()
        elif self.mic_enabled and device is not ...:
            self.start_mic()                          # device changed while on: reopen

    def _apply_mic(self, mix: np.ndarray, frames: int) -> np.ndarray:
        """Ducks the music under the voice (talkover) and adds the mic in. Nothing to do when off."""
        if not self.mic_enabled:
            return mix
        m = self._mic_ring.pop(frames)
        lvl = float(np.sqrt(np.mean(m * m))) if m.size else 0.0
        target = min(1.0, lvl * 6.0)
        a = 0.6 if target > self._mic_env else 0.03   # fast attack, slow release
        self._mic_env += (target - self._mic_env) * a
        if self.talkover and self._mic_env > 0.01:
            mix *= (1.0 - self.talkover_depth * self._mic_env)
        mix += m
        return mix

    def mix_block(self, frames: int) -> np.ndarray:
        """Renders `frames` stereo frames; returns float32 array shape (frames, 2)."""
        # Advance automix crossfader if active
        if self.automix_active:
            step = (frames / float(SAMPLE_RATE)) / max(self.mix_length_sec, 1.0)
            if self._automix_target > self.crossfader:
                self.crossfader = min(self._automix_target, self.crossfader + step)
            else:
                self.crossfader = max(self._automix_target, self.crossfader - step)
            if self.automix_stems:
                self._stem_transition(min(1.0, abs(self.crossfader - self._am_start)))
            if abs(self.crossfader - self._automix_target) < 1e-4:
                self.automix_active = False
                if self.automix_stems:
                    self._end_stem_transition()

        g1, g2 = self._xf_gains()
        r1 = self.decks[1].render(frames, self.pitch_range, self.eq_enabled, self.master_tempo)
        r2 = self.decks[2].render(frames, self.pitch_range, self.eq_enabled, self.master_tempo)
        mix = r1 * g1 + r2 * g2
        smp_bus = np.zeros((frames, 2), dtype=np.float32)

        # Mix active sampler voices
        with self._sample_lock:
            for i in range(12):
                self.sample_levels[i] *= 0.72
            if self._active_samples:
                still = []
                for v in self._active_samples:
                    rem = len(v.data) - v.pos
                    take = min(frames, rem)
                    if take > 0:
                        seg = v.data[v.pos : v.pos + take] * v.volume
                        mix[:take] += seg
                        smp_bus[:take] += seg
                        if 0 <= v.pad_idx < 12:
                            lvl = float(min(1.0, np.sqrt(np.mean(seg * seg)) * 3.2))
                            if lvl > self.sample_levels[v.pad_idx]:
                                self.sample_levels[v.pad_idx] = lvl
                        v.pos += take
                    if v.pos < len(v.data):
                        still.append(v)
                self._active_samples = still

        # Dub siren (Samples panel): mixed like a sample, so it is recorded and broadcast too
        sir = self.siren.render(frames)
        if sir is not None:
            mix += sir
            smp_bus += sir

        # Microphone / talkover: ducks the music under the voice and adds the mic (recorded too)
        if self.mic_enabled:
            mix = self._apply_mic(mix, frames)

        # Soft clip & convert to int16
        if self.master_gain != 1.0:
            mix *= float(self.master_gain)
        mix = np.tanh(mix).astype(np.float32, copy=False)
        for tap in tuple(self.taps):
            tap(mix)
        self._bus = (r1, r2, smp_bus, mix)
        self.master_level = float(min(1.0, np.sqrt(np.mean(mix * mix)) * 2.8))

        # WAV Recording
        with self._rec_lock:
            if self.recording or self.rec_waiting:
                pcm = (np.clip(mix, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
            if self.rec_waiting and (self.decks[1].playing or self.decks[2].playing):
                self._open_wav(self.rec_path)
                self.recording = True
                self.rec_waiting = False
            if self.recording and self._rec_wf is not None:
                if self.rec_autocut:
                    side = 1 if self.crossfader < 0.2 else (2 if self.crossfader > 0.8 else self._last_xf_side)
                    if self._last_xf_side != 0 and side != self._last_xf_side:
                        self._rec_split_idx += 1
                        base, ext = os.path.splitext(self.rec_path)
                        self._open_wav(f"{base}{self._rec_split_idx:03d}{ext or '.wav'}")
                    self._last_xf_side = side
                self._rec_wf.writeframesraw(pcm)
                self.rec_frames += frames
                self.rec_total_frames += frames

        return mix
