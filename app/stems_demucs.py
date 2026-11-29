"""Stem separation (drums / bass / other / vocals) with Demucs ``htdemucs`` on ONNX Runtime.

No PyTorch at runtime: the network body runs in ONNX Runtime
(``assets/models/htdemucs.onnx``, made by ``tools/export_demucs_onnx.py``) and the
STFT / iSTFT around it are re-implemented here in numpy, matching
``demucs.spec.spectro/ispectro`` and ``HTDemucs._spec/_ispec`` exactly.

Chunking, overlap-add weights and input normalisation follow
``demucs.apply.apply_model(split=True, overlap=0.25, shifts=0)`` and
``demucs.api.Separator``, so results match the reference implementation.
"""

from __future__ import annotations

import json
import os
import threading
from typing import Callable

import numpy as np
import scipy.fft as sfft

STEM_NAMES = ("drums", "bass", "other", "vocals")

SAMPLE_RATE = 44100
SEGMENT = 343980  # int(44100 * 39/5): htdemucs training segment (7.8 s)
NFFT = 4096
HOP = 1024
OVERLAP = 0.25

_DML = "DmlExecutionProvider"
_CPU = "CPUExecutionProvider"


MODEL_FILE = "htdemucs.onnx"


def bundled_model_path() -> str:
    from paths import assets_dir
    return os.path.join(assets_dir(), "models", MODEL_FILE)


def user_model_path() -> str:
    """Where the app downloads the model on first use (the installer doesn't ship it)."""
    from paths import user_data_dir
    return os.path.join(user_data_dir(), "models", MODEL_FILE)


def model_path() -> str:
    b = bundled_model_path()
    return b if os.path.isfile(b) else user_model_path()


def is_available() -> bool:
    try:
        import onnxruntime  # noqa: F401
    except Exception:
        return False
    return os.path.isfile(model_path())


# --------------------------------------------------------------------------- STFT

# float32 + multithreaded FFT (scipy): in float64 numpy the STFT/iSTFT on the CPU took
# longer than the network on the GPU; float32 stays far above 60 dB SNR of that.
_WINDOW = (0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(NFFT) / NFFT)).astype(np.float32)  # periodic hann
_FFT_WORKERS = max(1, (os.cpu_count() or 2) // 2)


def _spectro(x: np.ndarray) -> np.ndarray:
    """torch.stft(n_fft=4096, hop=1024, hann, normalized=True, center=True, reflect).

    x: (..., L) float -> (..., 2049, frames) complex128
    """
    x = np.pad(x, [(0, 0)] * (x.ndim - 1) + [(NFFT // 2, NFFT // 2)], mode="reflect")
    n_frames = 1 + (x.shape[-1] - NFFT) // HOP
    frames = np.lib.stride_tricks.sliding_window_view(x, NFFT, axis=-1)[..., ::HOP, :][..., :n_frames, :]
    z = sfft.rfft(frames * _WINDOW, axis=-1, workers=_FFT_WORKERS) * np.float32(1.0 / np.sqrt(NFFT))
    return np.swapaxes(z, -1, -2)


def _ispectro(z: np.ndarray, length: int) -> np.ndarray:
    """torch.istft(n_fft=4096, hop=1024, hann, normalized=True, center=True, length).

    z: (..., 2049, frames) complex -> (..., length) float32
    """
    n_frames = z.shape[-1]
    frames = sfft.irfft(np.swapaxes(z, -1, -2).astype(np.complex64), n=NFFT, axis=-1, workers=_FFT_WORKERS)
    frames *= _WINDOW * np.float32(np.sqrt(NFFT))
    # Overlap-add. hop == NFFT / 4, so split each frame into 4 hop-sized blocks.
    k = NFFT // HOP
    blocks = frames.reshape(frames.shape[:-1] + (k, HOP))
    lead = frames.shape[:-2]
    out = np.zeros(lead + (n_frames + k - 1, HOP), dtype=np.float32)
    wsq = (_WINDOW ** 2).reshape(k, HOP)
    env = np.zeros((n_frames + k - 1, HOP), dtype=np.float32)
    for j in range(k):
        out[..., j:j + n_frames, :] += blocks[..., :, j, :]
        env[j:j + n_frames, :] += wsq[j]
    out = out.reshape(lead + (-1,))
    env = env.reshape(-1)
    start = NFFT // 2
    out = out[..., start:start + length]
    env = env[start:start + length]
    out = out / np.where(env > 1e-11, env, 1.0)
    if out.shape[-1] < length:
        out = np.pad(out, [(0, 0)] * (out.ndim - 1) + [(0, length - out.shape[-1])])
    return out


def _spec(x: np.ndarray) -> np.ndarray:
    """HTDemucs._spec: x (C, L) -> (C, 2048, ceil(L/HOP)) complex."""
    le = int(np.ceil(x.shape[-1] / HOP))
    pad = HOP // 2 * 3
    x = np.pad(x, [(0, 0), (pad, pad + le * HOP - x.shape[-1])], mode="reflect")
    z = _spectro(x)[..., :-1, :]
    return z[..., 2:2 + le]


def _ispec(z: np.ndarray, length: int) -> np.ndarray:
    """HTDemucs._ispec: z (..., 2048, T) complex -> (..., length) float."""
    pad_cfg = [(0, 0)] * (z.ndim - 2)
    z = np.pad(z, pad_cfg + [(0, 1), (2, 2)])
    pad = HOP // 2 * 3
    le = HOP * int(np.ceil(length / HOP)) + 2 * pad
    x = _ispectro(z, le)
    return x[..., pad:pad + length]


def _magnitude(z: np.ndarray) -> np.ndarray:
    """HTDemucs._magnitude with cac=True: (C, F, T) complex -> (1, 2C, F, T) float32."""
    C, F, T = z.shape
    m = np.stack([z.real, z.imag], axis=1).reshape(C * 2, F, T)
    return m[None].astype(np.float32)


# ------------------------------------------------------------------- GPU info

def list_gpus() -> list[dict]:
    """DirectX adapters from the registry (instant, no DLLs): name, driver, VRAM.
    Software adapters (Microsoft Basic Render Driver) are left out."""
    out = []
    try:
        import winreg
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\DirectX")
    except (ImportError, OSError):
        return out
    i = 0
    while True:
        try:
            sub = winreg.EnumKey(root, i)
        except OSError:
            break
        i += 1
        info = {}
        try:
            k = winreg.OpenKey(root, sub)
            for name in ("Description", "DriverVersion", "DedicatedVideoMemory"):
                try:
                    info[name] = winreg.QueryValueEx(k, name)[0]
                except OSError:
                    pass
        except OSError:
            continue
        if info.get("Description") and int(info.get("DedicatedVideoMemory", 0) or 0) > 0:
            out.append({"name": str(info["Description"]), "driver": str(info.get("DriverVersion", "")),
                        "vram": int(info["DedicatedVideoMemory"])})
    return sorted(out, key=lambda g: -g["vram"])


def gpu_name() -> str:
    """The GPU DirectML is asked for (high performance: the one with most VRAM)."""
    gpus = list_gpus()
    return gpus[0]["name"] if gpus else ""


def _gpu_check_key(model: str) -> str:
    try:
        import onnxruntime
        ver = onnxruntime.__version__
    except Exception:
        ver = "?"
    try:
        size = os.path.getsize(model)
    except OSError:
        size = 0
    gpus = "|".join(f"{g['name']}/{g['driver']}" for g in list_gpus())
    return f"{ver}|{size}|{gpus}"


def _gpu_check_file() -> str:
    from paths import user_data_dir
    return os.path.join(user_data_dir(), "models", "gpu_check.json")


def _gpu_verified(key: str) -> bool:
    try:
        with open(_gpu_check_file(), encoding="utf-8") as f:
            return json.load(f).get(key) is True
    except (OSError, ValueError, AttributeError):
        return False


def _remember_gpu(key: str):
    try:
        path = _gpu_check_file()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({key: True}, f)
    except OSError:
        pass


# ------------------------------------------------------------------- separator

class DemucsSeparator:
    def __init__(self, path: str | None = None, prefer_gpu: bool = True,
                 num_threads: int | None = None):
        import onnxruntime as ort

        self._ort = ort
        self.path = path or model_path()
        self.num_threads = num_threads
        self._sess = None
        self._verified = False  # first run on a GPU session not yet done
        self.provider = _CPU
        self.device = "CPU"
        self._check_key = ""
        if num_threads:
            global _FFT_WORKERS
            _FFT_WORKERS = max(1, int(num_threads))
        if prefer_gpu and _DML in ort.get_available_providers():
            try:
                # high_performance: on laptops with integrated + dedicated graphics DirectML
                # would otherwise take adapter 0, usually the slow integrated one.
                self._sess = self._make_session([(_DML, {"performance_preference": "high_performance",
                                                         "device_filter": "gpu"}), _CPU])
                self.provider = self._sess.get_providers()[0]
            except Exception:
                self._sess = None
        if self._sess is None:
            self._use_cpu()
        else:
            self.device = gpu_name() or "GPU"
            # a GPU + driver already checked against the CPU is trusted (saves ~4 s per start)
            self._check_key = _gpu_check_key(self.path)
            self._verified = self.provider == _CPU or _gpu_verified(self._check_key)

    def _make_session(self, providers):
        so = self._ort.SessionOptions()
        so.graph_optimization_level = self._ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        if self.num_threads:
            so.intra_op_num_threads = int(self.num_threads)
            so.inter_op_num_threads = 1
        if any((p[0] if isinstance(p, tuple) else p) == _DML for p in providers):
            # Required by the DirectML provider.
            so.enable_mem_pattern = False
            so.execution_mode = self._ort.ExecutionMode.ORT_SEQUENTIAL
            # DML graph fusion silently produces garbage for this model (seen on
            # onnxruntime-directml 1.24.4 / RX 7800 XT); per-op execution is correct
            # and still fast.
            so.add_session_config_entry("ep.dml.disable_graph_fusion", "1")
        return self._ort.InferenceSession(self.path, sess_options=so, providers=providers)

    def _use_cpu(self):
        self._sess = None
        self._sess = self._make_session([_CPU])
        self.provider = _CPU
        self.device = "CPU"
        self._verified = True

    def _run(self, mix: np.ndarray, mag: np.ndarray):
        feeds = {"mix": mix, "mag": mag}
        if self._verified:
            return self._sess.run(None, feeds)
        # First run on the GPU: check it against the CPU on the same segment, since
        # GPU drivers can return wrong numbers without raising. On any failure or
        # mismatch, switch to the CPU for good.
        try:
            out = self._sess.run(None, feeds)
        except Exception:
            self._use_cpu()
            return self._sess.run(None, feeds)
        gpu_sess = self._sess
        self._use_cpu()
        ref = self._sess.run(None, feeds)
        num = sum(float(np.sum(r.astype(np.float64) ** 2)) for r in ref)
        den = sum(float(np.sum((r.astype(np.float64) - o) ** 2)) for r, o in zip(ref, out))
        if np.isfinite(den) and den <= num * 1e-4:  # SNR >= 40 dB
            self._sess = gpu_sess
            self.provider = gpu_sess.get_providers()[0]
            self.device = gpu_name() or "GPU"
            self._verified = True
            _remember_gpu(self._check_key)
            return out
        return ref

    def _segment(self, chunk: np.ndarray) -> np.ndarray:
        """One fixed-size segment: chunk (2, SEGMENT) normalised -> (4, 2, SEGMENT)."""
        chunk = chunk.astype(np.float32)
        z = _spec(chunk)
        mag = _magnitude(z)
        freq, time = self._run(chunk[None], mag)
        S = freq.shape[1]
        f = freq[0].reshape(S, -1, 2, freq.shape[3], freq.shape[4])
        zout = f[:, :, 0] + 1j * f[:, :, 1]  # (S, C, F, T)
        x = _ispec(zout, SEGMENT)
        return (time[0] + x).astype(np.float32)

    def separate(self, samples: np.ndarray,
                 progress: Callable[[float], None] | None = None,
                 cancel: threading.Event | None = None) -> np.ndarray | None:
        samples = np.asarray(samples, dtype=np.float32)
        if samples.ndim == 1:
            samples = samples[:, None]
        if samples.shape[1] == 1:
            samples = np.repeat(samples, 2, axis=1)
        elif samples.shape[1] > 2:
            samples = samples[:, :2]
        n = samples.shape[0]
        out = np.zeros((len(STEM_NAMES), n, 2), dtype=np.float32)
        if n == 0:
            return out

        mix = samples.T.astype(np.float64)  # (2, N)
        ref = mix.mean(axis=0)
        mean = float(ref.mean())
        std = float(ref.std(ddof=1)) + 1e-8 if n > 1 else 1.0
        mix = (mix - mean) / std

        stride = int((1 - OVERLAP) * SEGMENT)
        offsets = list(range(0, n, stride))
        weight = np.concatenate([np.arange(1, SEGMENT // 2 + 1),
                                 np.arange(SEGMENT - SEGMENT // 2, 0, -1)]).astype(np.float32)
        weight /= weight.max()
        sum_w = np.zeros(n, dtype=np.float32)

        if progress:
            progress(0.0)
        for i, offset in enumerate(offsets):
            if cancel is not None and cancel.is_set():
                return None
            length = min(SEGMENT, n - offset)
            # TensorChunk.padded: centre the chunk, use real neighbours, zero outside.
            delta = SEGMENT - length
            start = offset - delta // 2
            end = start + SEGMENT
            cs, ce = max(0, start), min(n, end)
            chunk = np.zeros((2, SEGMENT), dtype=np.float64)
            chunk[:, cs - start:cs - start + (ce - cs)] = mix[:, cs:ce]

            res = self._segment(chunk)
            res = res[..., delta // 2:delta // 2 + length]  # center_trim
            w = weight[:length]
            out[:, offset:offset + length, :] += np.transpose(res * w, (0, 2, 1))
            sum_w[offset:offset + length] += w
            if progress:
                progress((i + 1) / len(offsets))

        if cancel is not None and cancel.is_set():
            return None
        out /= sum_w[None, :, None]
        out *= std
        out += mean
        return out
