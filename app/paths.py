"""Filesystem locations, valid both from source and from the PyInstaller build.

- Read-only resources (skins, languages, samples...) live next to the code
  (repo root when run from source, the bundle dir when frozen).
- Anything the app writes (BPM cache, downloaded updates) goes to
  %APPDATA%\\AITOMIX, because Program Files is not writable for the user.
"""

import os
import sys

from version import APP_NAME


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> str:
    if is_frozen():
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def assets_dir() -> str:
    return os.path.join(resource_dir(), "assets")


def user_data_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path
