"""Export Meta's Demucs ``htdemucs`` to ONNX for AITOMIX stem separation.

The STFT / iSTFT are kept OUT of the graph (torch.stft/istft export poorly);
``app/stems_demucs.py`` re-implements them in numpy. The exported graph takes

    mix  float32 (1, 2, 343980)        time-domain segment (already normalised
                                        the way demucs.api does it)
    mag  float32 (1, 4, 2048, 336)     the "cac" spectrogram, i.e. exactly what
                                        HTDemucs._magnitude(HTDemucs._spec(mix))
                                        returns (real/imag as channels)

and returns

    freq float32 (1, 4, 4, 2048, 336)  frequency-branch output, before iSTFT
                                        (sources, channel*2+re/im, freq, frame)
    time float32 (1, 4, 2, 343980)     time-branch output

The final waveform of a source is ``time + ispec(freq)``.

Run it with the dedicated export venv (never the app's runtime venv):

    py -3.12 -m venv .venv-export
    .venv-export\\Scripts\\python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
    .venv-export\\Scripts\\python -m pip install demucs --no-deps
    .venv-export\\Scripts\\python -m pip install einops julius openunmix omegaconf pyyaml dora-search tqdm onnx onnxscript onnxruntime-directml av numpy scipy
    .venv-export\\Scripts\\python tools\\export_demucs_onnx.py

The pretrained weights are downloaded from Meta's public URL on first use.
"""

import argparse
import os
import sys

import numpy as np
import torch
from torch import nn

from demucs.pretrained import get_model
from einops import rearrange

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(ROOT, "assets", "models", "htdemucs.onnx")


class HTDemucsCore(nn.Module):
    """HTDemucs.forward without _spec/_ispec (eval mode, fixed segment)."""

    def __init__(self, m):
        super().__init__()
        self.m = m

    def forward(self, mix, mag):
        m = self.m
        x = mag
        B, C, Fq, T = x.shape

        mean = x.mean(dim=(1, 2, 3), keepdim=True)
        std = x.std(dim=(1, 2, 3), keepdim=True)
        x = (x - mean) / (1e-5 + std)

        xt = mix
        meant = xt.mean(dim=(1, 2), keepdim=True)
        stdt = xt.std(dim=(1, 2), keepdim=True)
        xt = (xt - meant) / (1e-5 + stdt)

        saved, saved_t, lengths, lengths_t = [], [], [], []
        for idx, encode in enumerate(m.encoder):
            lengths.append(x.shape[-1])
            inject = None
            if idx < len(m.tencoder):
                lengths_t.append(xt.shape[-1])
                tenc = m.tencoder[idx]
                xt = tenc(xt)
                if not tenc.empty:
                    saved_t.append(xt)
                else:
                    inject = xt
            x = encode(x, inject)
            if idx == 0 and m.freq_emb is not None:
                frs = torch.arange(x.shape[-2], device=x.device)
                emb = m.freq_emb(frs).t()[None, :, :, None].expand_as(x)
                x = x + m.freq_emb_scale * emb
            saved.append(x)

        if m.crosstransformer:
            if m.bottom_channels:
                b, c, f, t = x.shape
                x = rearrange(x, "b c f t-> b c (f t)")
                x = m.channel_upsampler(x)
                x = rearrange(x, "b c (f t)-> b c f t", f=f)
                xt = m.channel_upsampler_t(xt)
            x, xt = m.crosstransformer(x, xt)
            if m.bottom_channels:
                x = rearrange(x, "b c f t-> b c (f t)")
                x = m.channel_downsampler(x)
                x = rearrange(x, "b c (f t)-> b c f t", f=f)
                xt = m.channel_downsampler_t(xt)

        for idx, decode in enumerate(m.decoder):
            skip = saved.pop(-1)
            x, pre = decode(x, skip, lengths.pop(-1))
            offset = m.depth - len(m.tdecoder)
            if idx >= offset:
                tdec = m.tdecoder[idx - offset]
                length_t = lengths_t.pop(-1)
                if tdec.empty:
                    pre = pre[:, :, 0]
                    xt, _ = tdec(pre, None, length_t)
                else:
                    skip = saved_t.pop(-1)
                    xt, _ = tdec(xt, skip, length_t)

        S = len(m.sources)
        x = x.view(B, S, -1, Fq, T)
        x = x * std[:, None] + mean[:, None]
        xt = xt.view(B, S, -1, mix.shape[-1])
        xt = xt * stdt[:, None] + meant[:, None]
        return x, xt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="htdemucs")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--opset", type=int, default=17)
    args = ap.parse_args()

    # nn.MultiheadAttention's eval fast path emits aten::_native_multi_head_attention,
    # which has no ONNX symbolic; the regular path exports fine and is numerically equal.
    torch.backends.mha.set_fastpath_enabled(False)

    bag = get_model(args.model)
    model = bag.models[0] if hasattr(bag, "models") else bag
    if hasattr(bag, "models") and len(bag.models) != 1:
        sys.exit("bags of several models are not supported by this exporter")
    model.eval()

    seg = int(model.segment * model.samplerate)
    torch.manual_seed(0)
    mix = torch.randn(1, model.audio_channels, seg)
    with torch.no_grad():
        z = model._spec(mix)
        mag = model._magnitude(z)
    print(f"segment={seg} samples, mag shape={tuple(mag.shape)}")

    core = HTDemucsCore(model).eval()
    with torch.no_grad():
        ref_f, ref_t = core(mix, mag)

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    tmp = args.out + ".tmp"
    with torch.no_grad():
        torch.onnx.export(
            core, (mix, mag), tmp,
            input_names=["mix", "mag"], output_names=["freq", "time"],
            opset_version=args.opset, do_constant_folding=True, dynamo=False,
        )

    import onnx
    m = onnx.load(tmp)
    m.doc_string = (f"demucs {args.model}; sources={','.join(model.sources)}; "
                    f"samplerate={model.samplerate}; segment={seg}; "
                    f"nfft={model.nfft}; hop={model.hop_length}")
    for k, v in (("sources", ",".join(model.sources)),
                 ("samplerate", str(model.samplerate)),
                 ("segment", str(seg)), ("nfft", str(model.nfft)),
                 ("hop_length", str(model.hop_length))):
        p = m.metadata_props.add()
        p.key, p.value = k, v
    onnx.save(m, args.out)
    os.remove(tmp)
    print(f"wrote {args.out} ({os.path.getsize(args.out) / 1e6:.1f} MB)")

    import onnxruntime as ort
    sess = ort.InferenceSession(args.out, providers=["CPUExecutionProvider"])
    of, ot = sess.run(None, {"mix": mix.numpy(), "mag": mag.numpy()})
    for name, a, b in (("freq", of, ref_f.numpy()), ("time", ot, ref_t.numpy())):
        err = np.abs(a - b).max()
        snr = 10 * np.log10((b ** 2).sum() / max(((a - b) ** 2).sum(), 1e-20))
        print(f"{name}: max abs err {err:.2e}, SNR {snr:.1f} dB")


if __name__ == "__main__":
    main()
