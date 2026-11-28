"""Update check against GitHub Releases + download/verify/launch of the new installer.

A release is expected to carry two assets built by installer/build.ps1:
    AITOMIX-Setup-<version>.exe
    AITOMIX-Setup-<version>.exe.sha256   (hex digest, verified before running)
The installer upgrades the installed copy in place (same Inno Setup AppId) and
relaunches the app; user settings (registry) and data (%APPDATA%) are kept.
"""

import hashlib
import json
import os
import re
import subprocess
import threading
import urllib.request
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from paths import is_frozen, user_data_dir
from version import APP_NAME, UPDATE_REPO, __version__

_UA = f"{APP_NAME}-updater/{__version__}"


def parse_version(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v or "")
    return tuple(int(n) for n in nums[:4]) or (0,)


@dataclass
class UpdateInfo:
    version: str
    installer_url: str
    sha256_url: str
    notes: str
    page_url: str


def _get(url: str, timeout: float = 10.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def check_latest(repo: str = UPDATE_REPO, current: str = __version__) -> UpdateInfo | None:
    """Returns the newer release, or None when up to date. Raises on network/API errors."""
    if not repo:
        return None
    data = json.loads(_get(f"https://api.github.com/repos/{repo}/releases/latest"))
    tag = data.get("tag_name", "")
    if parse_version(tag) <= parse_version(current):
        return None
    assets = {a.get("name", ""): a.get("browser_download_url") for a in data.get("assets", [])}
    exe_name = next((n for n in assets if n.lower().endswith(".exe") and "setup" in n.lower()), None)
    if not exe_name or f"{exe_name}.sha256" not in assets:
        return None  # incomplete release: never run an unverifiable installer
    exe, sha = assets[exe_name], assets[f"{exe_name}.sha256"]
    return UpdateInfo(tag.lstrip("vV"), exe, sha, data.get("body") or "", data.get("html_url") or "")


def download_installer(info: UpdateInfo, progress=None) -> str:
    """Downloads and SHA-256-verifies the installer; returns its local path."""
    expected = _get(info.sha256_url).decode("ascii", "replace").split()[0].strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise RuntimeError("Invalid checksum file in the release")
    folder = os.path.join(user_data_dir(), "updates")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{APP_NAME}-Setup-{info.version}.exe")
    req = urllib.request.Request(info.installer_url, headers={"User-Agent": _UA})
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=30) as r, open(path + ".part", "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    if h.hexdigest() != expected:
        os.remove(path + ".part")
        raise RuntimeError("Checksum mismatch: the download is corrupt or was altered")
    os.replace(path + ".part", path)
    return path


def launch_installer(path: str):
    """Runs the new installer silently; it closes this app, upgrades it and relaunches it."""
    flags = ["/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/SP-"]
    subprocess.Popen([path, *flags], close_fds=True,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))


class UpdateChecker(QObject):
    """Runs check_latest() off the GUI thread and reports back with signals."""

    found = Signal(object)      # UpdateInfo
    up_to_date = Signal()
    failed = Signal(str)

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            info = check_latest()
        except Exception as e:  # network down, rate limit, private repo...
            self.failed.emit(str(e))
            return
        if info:
            self.found.emit(info)
        else:
            self.up_to_date.emit()


def updates_enabled() -> bool:
    return bool(UPDATE_REPO) and is_frozen()
