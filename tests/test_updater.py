"""Updater against a fake GitHub API served locally. Run from the repo root: python tests/test_updater.py"""
import hashlib
import http.server
import json
import os
import sys
import tempfile
import threading

os.environ["APPDATA"] = tempfile.mkdtemp(prefix="aitomix_test_")
sys.path.insert(0, os.path.join(os.getcwd(), "app"))
import updater  # noqa: E402

ok = lambda c, m: print(("PASS " if c else "FAIL ") + m, flush=True)

PAYLOAD = os.urandom(300_000)  # stands in for the Setup.exe
GOOD = hashlib.sha256(PAYLOAD).hexdigest()
state = {"sha": GOOD, "tag": "v1.2.0", "with_sha_asset": True}


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        base = f"http://127.0.0.1:{self.server.server_port}"
        if self.path.startswith("/repos/"):
            assets = [{"name": f"AITOMIX-Setup-{state['tag'][1:]}.exe", "browser_download_url": base + "/setup.exe"}]
            if state["with_sha_asset"]:
                assets.append({"name": f"AITOMIX-Setup-{state['tag'][1:]}.exe.sha256", "browser_download_url": base + "/setup.sha256"})
            body = json.dumps({"tag_name": state["tag"], "body": "Notas", "html_url": base, "assets": assets}).encode()
        elif self.path == "/setup.exe":
            body = PAYLOAD
        elif self.path == "/setup.sha256":
            body = f"{state['sha']}  AITOMIX-Setup.exe\n".encode()
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


srv = http.server.HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
real_get = updater._get
updater._get = lambda url, timeout=10.0: real_get(
    url.replace("https://api.github.com", f"http://127.0.0.1:{srv.server_port}"), timeout)

ok(updater.parse_version("v1.10.0") > updater.parse_version("1.9.9"), "version compare is numeric (1.10 > 1.9)")
ok(updater.check_latest("me/repo", "1.2.0") is None, "same version -> up to date")
ok(updater.check_latest("me/repo", "1.3.0") is None, "older release -> up to date")
ok(updater.check_latest("", "1.0.0") is None, "no repo configured -> disabled")
info = updater.check_latest("me/repo", "1.0.0")
ok(info is not None and info.version == "1.2.0", "newer release detected")
state["with_sha_asset"] = False
ok(updater.check_latest("me/repo", "1.0.0") is None, "release without .sha256 is ignored (never run unverified)")
state["with_sha_asset"] = True

seen = []
path = updater.download_installer(info, lambda d, t: seen.append((d, t)))
ok(open(path, "rb").read() == PAYLOAD and seen and seen[-1][0] == len(PAYLOAD), "download + SHA-256 verified, progress reported")
state["sha"] = "0" * 64
try:
    updater.download_installer(info)
    ok(False, "tampered download must be rejected")
except RuntimeError as e:
    ok("Checksum" in str(e) and not os.path.exists(path + ".part"), "tampered download rejected and removed")
srv.shutdown()
