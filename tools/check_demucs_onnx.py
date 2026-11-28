"""Compare app/stems_demucs.py (ONNX Runtime) against the original torch htdemucs.

Run with the export venv (see tools/export_demucs_onnx.py):

    .venv-export\\Scripts\\python tools\\check_demucs_onnx.py [song] [--seconds 30] [--threads N]
"""

import argparse
import glob
import os
import sys
import threading
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

import stems_demucs  # noqa: E402
from stems_demucs import STEM_NAMES, DemucsSeparator  # noqa: E402


def decode(path, seconds, sr=44100):
    import av
    with av.open(path) as f:
        st = f.streams.audio[0]
        rs = av.AudioResampler(format="fltp", layout="stereo", rate=sr)
        parts = []
        for frame in f.decode(st):
            for fr in rs.resample(frame):
                parts.append(fr.to_ndarray())
        for fr in rs.resample(None):
            parts.append(fr.to_ndarray())
    x = np.concatenate(parts, axis=1).T.astype(np.float32)  # (N, 2)
    return np.ascontiguousarray(x[: int(seconds * sr)])


def sdr(ref, est):
    ref = ref.astype(np.float64)
    num = np.sum(ref ** 2)
    den = np.sum((ref - est) ** 2)
    return 10 * np.log10(max(num, 1e-20) / max(den, 1e-20))


def torch_ref(bag, x):
    """demucs.api.Separator-style call: normalise, apply_model, denormalise."""
    import torch
    from demucs.apply import apply_model
    wav = torch.from_numpy(x.T.copy())
    ref = wav.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    with torch.no_grad():
        out = apply_model(bag, ((wav - mean) / std)[None], shifts=0, split=True,
                          overlap=0.25, progress=False, device="cpu")[0]
    return (out * std + mean).numpy().transpose(0, 2, 1)  # (4, N, 2)


def check_stft(model):
    import torch
    x = torch.randn(2, stems_demucs.SEGMENT, dtype=torch.float64)
    err = np.abs(model._spec(x).numpy() - stems_demucs._spec(x.numpy())).max()
    print(f"numpy _spec  vs torch: max abs err {err:.2e}")
    zc = torch.randn(4, 2, 2048, 336, dtype=torch.complex128)
    err = np.abs(model._ispec(zc, stems_demucs.SEGMENT).numpy()
                 - stems_demucs._ispec(zc.numpy(), stems_demucs.SEGMENT)).max()
    print(f"numpy _ispec vs torch: max abs err {err:.2e}")


def report(tag, tref, est):
    for i, name in enumerate(STEM_NAMES):
        print(f"  SDR {name:7s} {tag} vs torch: {sdr(tref[i], est[i]):6.1f} dB")


def main():
    songs = sorted(glob.glob(os.path.join(ROOT, "assets", "Sample Songs", "*.mp3")))
    ap = argparse.ArgumentParser()
    ap.add_argument("song", nargs="?", default=songs[-1] if songs else None)
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--threads", type=int, default=None)
    args = ap.parse_args()

    import onnxruntime as ort
    import torch
    from demucs.pretrained import get_model

    bag = get_model("htdemucs")
    check_stft(bag.models[0])

    x = decode(args.song, args.seconds)
    print(f"song: {os.path.basename(args.song)}  {x.shape[0] / 44100:.1f} s")
    print(f"onnxruntime {ort.__version__}, providers {ort.get_available_providers()}")

    t0 = time.perf_counter()
    tref = torch_ref(bag, x)
    print(f"torch CPU ({torch.get_num_threads()} threads): {time.perf_counter() - t0:.1f} s")

    sep = DemucsSeparator(prefer_gpu=False, num_threads=args.threads)
    t0 = time.perf_counter()
    est = sep.separate(x)
    print(f"onnx {sep.provider} (threads={args.threads or 'default'}): "
          f"{time.perf_counter() - t0:.1f} s")
    report("onnx-cpu", tref, est)

    if "DmlExecutionProvider" in ort.get_available_providers():
        t0 = time.perf_counter()
        gsep = DemucsSeparator(prefer_gpu=True)
        print(f"GPU separator provider: {gsep.provider} "
              f"(session create {time.perf_counter() - t0:.1f} s)")
        t0 = time.perf_counter()
        gsep.separate(x[: 44100 * 2])  # warm-up: first run compiles / may fall back
        print(f"  first (warm-up) run: {time.perf_counter() - t0:.1f} s, provider now {gsep.provider}")
        t0 = time.perf_counter()
        est_g = gsep.separate(x)
        print(f"onnx {gsep.provider}: {time.perf_counter() - t0:.1f} s")
        report("onnx-gpu", tref, est_g)
    else:
        print("DmlExecutionProvider not available")

    short = x[: 44100 * 3]
    e = sep.separate(short)
    o = torch_ref(bag, short)
    print(f"short 3 s input -> {e.shape}")
    report("short", o, e)

    fr = []
    sep.separate(x[: 44100 * 20], progress=fr.append)
    print("progress calls:", [round(f, 2) for f in fr])
    ev = threading.Event()
    ev.set()
    print("cancelled ->", sep.separate(x, cancel=ev))


if __name__ == "__main__":
    main()
