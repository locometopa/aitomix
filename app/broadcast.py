"""Live broadcast of the master mix to an Icecast server (internet radio).

The audio thread only copies each master block into a queue (engine tap); a worker
thread encodes MP3 (LAME through PyAV) and sends it to the server with an HTTP PUT
(Icecast >= 2.4; older servers get the legacy SOURCE request). If the network is too
slow the oldest audio is dropped rather than ever blocking the audio thread.
"""
import base64
import queue
import socket
import threading
import time

import numpy as np

SR = 44100
QUEUE_BLOCKS = 400          # ~4.6 s of 512-frame blocks before old audio is dropped


class Broadcaster:
    def __init__(self, engine):
        self.engine = engine
        self.host = ""
        self.port = 8000
        self.mount = "/live"
        self.user = "source"
        self.password = ""
        self.name = "AITOMIX"
        self.bitrate = 192
        self.status = "off"            # off / connecting / live / error
        self.error = ""
        self.bytes_sent = 0
        self.started_at = 0.0
        self._q: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=QUEUE_BLOCKS)
        self._stop = threading.Event()
        self._thread = None

    # ----- settings -----
    def to_dict(self) -> dict:
        return {"host": self.host, "port": self.port, "mount": self.mount, "user": self.user,
                "password": self.password, "name": self.name, "bitrate": self.bitrate}

    def from_dict(self, d: dict):
        if not isinstance(d, dict):
            return
        self.host = str(d.get("host", self.host))
        self.port = int(d.get("port", self.port) or 8000)
        m = str(d.get("mount", self.mount) or "/live")
        self.mount = m if m.startswith("/") else "/" + m
        self.user = str(d.get("user", self.user) or "source")
        self.password = str(d.get("password", self.password))
        self.name = str(d.get("name", self.name) or "AITOMIX")
        self.bitrate = int(d.get("bitrate", self.bitrate)) if int(d.get("bitrate", self.bitrate) or 0) in (128, 192, 320) else 192

    @property
    def active(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ----- audio side (called from the audio callback) -----
    def _tap(self, block: np.ndarray):
        try:
            self._q.put_nowait(block.copy())
        except queue.Full:            # network too slow: drop the oldest audio, never wait
            try:
                self._q.get_nowait()
                self._q.put_nowait(block.copy())
            except (queue.Empty, queue.Full):
                pass

    # ----- control -----
    def start(self):
        if self.active or not self.host:
            return
        self._stop.clear()
        self.status, self.error, self.bytes_sent = "connecting", "", 0
        while not self._q.empty():
            self._q.get_nowait()
        self._thread = threading.Thread(target=self._run, name="broadcast", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._tap in self.engine.taps:
            self.engine.taps.remove(self._tap)
        t = self._thread
        if t is not None:
            t.join(3)
        self._thread = None
        if self.status != "error":
            self.status = "off"

    # ----- network -----
    def _connect(self) -> socket.socket:
        auth = base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        common = (f"Authorization: Basic {auth}\r\nContent-Type: audio/mpeg\r\n"
                  f"Ice-Name: {self.name}\r\nIce-Public: 0\r\nIce-Bitrate: {self.bitrate}\r\n"
                  f"Ice-Audio-Info: samplerate={SR};channels=2;bitrate={self.bitrate}\r\n"
                  "User-Agent: AITOMIX\r\n")
        for request in (f"PUT {self.mount} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\n{common}"
                        "Expect: 100-continue\r\n\r\n",
                        f"SOURCE {self.mount} HTTP/1.0\r\n{common}\r\n"):
            sock = socket.create_connection((self.host, self.port), timeout=10)
            sock.sendall(request.encode())
            reply = sock.recv(1024).decode("latin-1", "replace")
            first = reply.split("\r\n", 1)[0]
            if " 100" in first or " 200" in first or first.startswith("OK"):
                sock.settimeout(15)
                return sock
            sock.close()
            if " 401" in first or " 403" in first:
                raise ConnectionError("auth")
            if " 405" not in first and " 400" not in first and " 501" not in first:
                raise ConnectionError(first or "no answer")
        raise ConnectionError("server refused PUT and SOURCE")

    def _run(self):
        import av
        try:
            sock = self._connect()
        except (OSError, ConnectionError) as e:
            self.status, self.error = "error", "auth" if str(e) == "auth" else str(e)
            return
        ctx = av.CodecContext.create("libmp3lame", "w")
        ctx.sample_rate = SR
        ctx.layout = "stereo"
        ctx.format = "fltp"
        ctx.bit_rate = self.bitrate * 1000
        self.engine.taps.append(self._tap)
        self.status, self.started_at = "live", time.time()
        pts = 0
        try:
            while not self._stop.is_set():
                try:
                    block = self._q.get(timeout=0.25)
                except queue.Empty:
                    continue
                frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(block.T, dtype=np.float32),
                                                   format="fltp", layout="stereo")
                frame.sample_rate = SR
                frame.pts = pts
                pts += block.shape[0]
                for pkt in ctx.encode(frame):
                    data = bytes(pkt)
                    sock.sendall(data)
                    self.bytes_sent += len(data)
        except OSError as e:
            self.status, self.error = "error", str(e)
        finally:
            if self._tap in self.engine.taps:
                self.engine.taps.remove(self._tap)
            try:
                sock.close()
            except OSError:
                pass
        if self.status == "live":
            self.status = "off"
