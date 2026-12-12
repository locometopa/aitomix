"""Child process that runs Demucs (stems_demucs) for the app.

Why a process: creating the DirectML/ONNX session and parts of the inference hold
Python's GIL for up to a second, which would starve the audio callback (audible drop-out).
In its own process the separation can never block the audio.

Protocol over a multiprocessing Pipe:
  parent -> child: ("job", in_shm_name, n_frames, out_shm_name)   |   ("quit",)
  child  -> parent: ("ready", provider) | ("progress", f) | ("done", ok, error_text)
Input: float32 (n, 2) in shared memory. Output: float16 (3, n, 2) = drums, bass, vocals.
Cancelling: the parent sets the shared Event; separate() stops at the next segment.
Imports only numpy + onnxruntime (via stems_demucs) so it starts quickly.
"""
import os
import sys


def _lower_process_priority():
    """Baja la prioridad de este proceso separador para que la reproduccion nunca se corte:
    aunque Demucs use varios nucleos, el audio (en el proceso padre) gana el reparto de CPU."""
    try:
        if os.name == "nt":
            import ctypes
            # BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
        else:
            os.nice(10)
    except (OSError, AttributeError, ValueError):
        pass


def run(conn, cancel, prefer_gpu: bool, num_threads: int | None, app_dir: str):
    if app_dir and app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    _lower_process_priority()
    from multiprocessing import shared_memory

    import numpy as np

    try:
        import stems_demucs
        sep = stems_demucs.DemucsSeparator(prefer_gpu=prefer_gpu, num_threads=num_threads)
        conn.send(("ready", getattr(sep, "provider", ""), getattr(sep, "device", "")))
    except Exception as e:  # model missing / onnxruntime broken
        conn.send(("error", f"{type(e).__name__}: {e}"))
        return
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            return
        if not msg or msg[0] == "quit":
            return
        _, in_name, n, out_name = msg
        shm_in = shm_out = None
        try:
            shm_in = shared_memory.SharedMemory(name=in_name)
            shm_out = shared_memory.SharedMemory(name=out_name)
            x = np.ndarray((n, 2), dtype=np.float32, buffer=shm_in.buf)
            res = sep.separate(x, progress=lambda f: conn.send(("progress", float(f))), cancel=cancel)
            if res is None:
                conn.send(("done", False, "cancelled"))
                continue
            out = np.ndarray((3, n, 2), dtype=np.float16, buffer=shm_out.buf)
            out[0] = res[0]
            out[1] = res[1]
            out[2] = res[3]
            del res, out, x
            # provider/device again: a GPU that fails its first check falls back to the CPU
            conn.send(("done", True, "", getattr(sep, "provider", ""), getattr(sep, "device", "")))
        except Exception as e:
            conn.send(("done", False, f"{type(e).__name__}: {e}"))
        finally:
            for s in (shm_in, shm_out):
                if s is not None:
                    s.close()


def app_dir() -> str:
    return os.path.dirname(os.path.abspath(__file__))
