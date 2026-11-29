"""Song requests from phones (Opciones -> Peticiones por móvil).

A tiny web page on the local network: people search the DJ's library and request songs;
the requests show up in AITOMIX (Buscar -> Peticiones). Only titles and artists are
shown, never folders or file paths. At most RATE_MAX requests per phone every
RATE_WINDOW seconds.

  GET  /                 the mobile page
  GET  /api/search?q=    up to 30 matching songs [{id, title, author}]
  POST /api/request      {"id": n, "name": "..."} -> {"ok": true}
  GET  /api/requests     current requests [{title, author, count}]
"""
import html
import json
import os
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PySide6.QtCore import QObject, Signal

PORT = 8765
RATE_MAX = 5
RATE_WINDOW = 600.0
MAX_RESULTS = 30


def local_ip() -> str:
    """This PC's address on the local network (a UDP 'connect' sends nothing)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def split_name(path: str) -> tuple[str, str]:
    base = os.path.splitext(os.path.basename(path))[0]
    if " - " in base:
        a, t = base.split(" - ", 1)
        return t.strip(), a.strip()
    return base, ""


PAGE = """<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pide tu canción · AITOMIX</title>
<style>
body{margin:0;font-family:system-ui,Segoe UI,sans-serif;background:#0d0f13;color:#eef}
header{padding:18px 16px 8px;font-weight:800;font-size:22px}header small{display:block;color:#8a93a6;font-weight:400;font-size:13px}
.box{padding:0 16px 12px}input{width:100%;box-sizing:border-box;padding:12px;border-radius:10px;border:1px solid #2a303c;
background:#161920;color:#fff;font-size:16px;margin-top:8px}
ul{list-style:none;margin:0;padding:0 16px}li{display:flex;align-items:center;gap:10px;padding:10px 0;border-bottom:1px solid #1c2029}
li div{flex:1;min-width:0}li b{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
li span{color:#8a93a6;font-size:13px}button{background:#ff3b30;color:#fff;border:0;border-radius:8px;padding:10px 14px;font-weight:700}
button[disabled]{background:#2a303c;color:#8a93a6}h3{padding:14px 16px 0;margin:0;color:#8a93a6;font-size:14px}
#msg{padding:0 16px;color:#38d39f;min-height:20px}
</style></head><body>
<header>🎧 Pide tu canción<small>__NAME__</small></header>
<div class="box"><input id="q" placeholder="Busca un artista o una canción" autocomplete="off">
<input id="who" placeholder="Tu nombre (opcional)" maxlength="30"></div>
<div id="msg"></div><ul id="res"></ul><h3>Ya pedidas</h3><ul id="req"></ul>
<script>
const q=document.getElementById('q'),res=document.getElementById('res'),req=document.getElementById('req'),msg=document.getElementById('msg');
let t=null;q.addEventListener('input',()=>{clearTimeout(t);t=setTimeout(search,250)});
function esc(s){const d=document.createElement('div');d.textContent=s;return d.innerHTML}
async function search(){const v=q.value.trim();if(v.length<2){res.innerHTML='';return}
const r=await fetch('/api/search?q='+encodeURIComponent(v));const items=await r.json();
res.innerHTML=items.map(i=>`<li><div><b>${esc(i.title)}</b><span>${esc(i.author)}</span></div><button onclick="ask(${i.id},this)">Pedir</button></li>`).join('')||'<li><div><span>Nada encontrado</span></div></li>'}
async function ask(id,b){b.disabled=true;const r=await fetch('/api/request',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({id:id,name:document.getElementById('who').value})});const j=await r.json();
msg.textContent=j.ok?'¡Pedida! Gracias 🙌':(j.error||'No se pudo pedir');b.textContent=j.ok?'Pedida':'Pedir';load()}
async function load(){const r=await fetch('/api/requests');const items=await r.json();
req.innerHTML=items.map(i=>`<li><div><b>${esc(i.title)}</b><span>${esc(i.author)}</span></div><span>×${i.count}</span></li>`).join('')||'<li><div><span>Todavía nada</span></div></li>'}
load();setInterval(load,10000);
</script></body></html>"""


class RequestServer(QObject):
    """Runs the web page in a background thread; `requested` fires (in the GUI thread)
    when a song is asked for."""

    requested = Signal(str)                  # path

    def __init__(self, library_fn, name: str = "AITOMIX", port: int = PORT, parent=None):
        super().__init__(parent)
        self.library_fn = library_fn         # -> list of song paths
        self.name = name
        self.port = port
        self.requests: dict[str, dict] = {}  # path -> {"count", "names", "first"}
        self._lock = threading.Lock()
        self._rate: dict[str, list] = {}
        self._ids: list[str] = []
        self._httpd = None
        self._thread = None
        self.error = ""

    @property
    def running(self) -> bool:
        return self._httpd is not None

    @property
    def url(self) -> str:
        return f"http://{local_ip()}:{self.port}"

    def start(self) -> bool:
        if self._httpd is not None:
            return True
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, ctype="application/json; charset=utf-8"):
                data = body.encode("utf-8") if isinstance(body, str) else body
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                u = urllib.parse.urlparse(self.path)
                if u.path == "/":
                    self._send(200, PAGE.replace("__NAME__", html.escape(srv.name)), "text/html; charset=utf-8")
                elif u.path == "/api/search":
                    q = urllib.parse.parse_qs(u.query).get("q", [""])[0]
                    self._send(200, json.dumps(srv.search(q), ensure_ascii=False))
                elif u.path == "/api/requests":
                    self._send(200, json.dumps(srv.list_requests(), ensure_ascii=False))
                else:
                    self._send(404, json.dumps({"error": "not found"}))

            def do_POST(self):
                if urllib.parse.urlparse(self.path).path != "/api/request":
                    self._send(404, json.dumps({"error": "not found"}))
                    return
                try:
                    n = min(int(self.headers.get("Content-Length", "0") or 0), 2000)
                    data = json.loads(self.rfile.read(n) or b"{}")
                except (ValueError, OSError):
                    self._send(400, json.dumps({"ok": False, "error": "petición no válida"}))
                    return
                ok, err = srv.add_request(data.get("id"), str(data.get("name", ""))[:30], self.client_address[0])
                self._send(200, json.dumps({"ok": ok, "error": err}, ensure_ascii=False))

        try:
            self._httpd = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        except OSError as e:
            self.error = str(e)
            self._httpd = None
            return False
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]          # port 0 = any free port (tests)
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="requests", daemon=True)
        self._thread.start()
        self.error = ""
        return True

    def stop(self):
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
        self._httpd = None

    # ----- data -----
    def search(self, q: str) -> list[dict]:
        words = q.lower().split()
        if not words:
            return []
        lib = list(self.library_fn())
        with self._lock:
            self._ids = lib
        out = []
        for i, p in enumerate(lib):
            name = os.path.basename(p).lower()
            if all(w in name for w in words):
                title, author = split_name(p)
                out.append({"id": i, "title": title, "author": author})
                if len(out) >= MAX_RESULTS:
                    break
        return out

    def add_request(self, song_id, name: str, ip: str) -> tuple[bool, str]:
        now = time.time()
        with self._lock:
            hits = [t for t in self._rate.get(ip, []) if now - t < RATE_WINDOW]
            if len(hits) >= RATE_MAX:
                return False, "Has pedido muchas seguidas; prueba dentro de un rato"
            if not isinstance(song_id, int) or not 0 <= song_id < len(self._ids):
                return False, "Esa canción ya no está"
            path = self._ids[song_id]
            hits.append(now)
            self._rate[ip] = hits
            r = self.requests.setdefault(path, {"count": 0, "names": [], "first": now})
            r["count"] += 1
            if name.strip() and name.strip() not in r["names"]:
                r["names"].append(name.strip())
        self.requested.emit(path)
        return True, ""

    def list_requests(self) -> list[dict]:
        with self._lock:
            items = sorted(self.requests.items(), key=lambda kv: (-kv[1]["count"], kv[1]["first"]))
        return [{"title": split_name(p)[0], "author": split_name(p)[1], "count": r["count"]} for p, r in items]

    def remove(self, path: str):
        with self._lock:
            self.requests.pop(path, None)
