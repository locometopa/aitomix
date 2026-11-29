"""Backup of the user's AITOMIX data in one .zip (Opciones -> Copia de seguridad...).

Saved: the settings (QSettings: options, shortcuts, skin, language, sound...), the song
memory (tracks.json: hot cues, beat grids, keys), the BPM cache, the scanned library,
"Mis listas" and learnt MIDI controls. Left out: the stems cache, the AI model and the
yt-dlp copy (big, and rebuilt on their own).
"""
import base64
import json
import os
import time
import zipfile

from PySide6.QtCore import QByteArray, QSettings

from paths import user_data_dir

FILES = ("tracks.json", "bpm_cache.json", "library.json")
FOLDERS = ("lists", "controllers")
SETTINGS_ENTRY = "settings.json"
INFO_ENTRY = "aitomix-backup.json"


def _encode(v):
    if isinstance(v, QByteArray):
        return {"__bytes__": base64.b64encode(bytes(v)).decode()}
    if isinstance(v, (bytes, bytearray)):
        return {"__bytes__": base64.b64encode(bytes(v)).decode()}
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if isinstance(v, (list, tuple)):
        return [_encode(x) for x in v]
    return str(v)


def _decode(v):
    if isinstance(v, dict) and "__bytes__" in v:
        return QByteArray(base64.b64decode(v["__bytes__"]))
    if isinstance(v, list):
        return [_decode(x) for x in v]
    return v


def export_backup(zip_path: str, org: str, app: str, version: str = "") -> dict:
    root = user_data_dir()
    st = QSettings(org, app)
    settings = {k: _encode(st.value(k)) for k in st.allKeys()}
    count = 0
    tmp = zip_path + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(INFO_ENTRY, json.dumps({"app": "AITOMIX", "version": version, "created": time.strftime("%Y-%m-%d %H:%M"),
                                           "settings_keys": len(settings)}, ensure_ascii=False, indent=1))
        z.writestr(SETTINGS_ENTRY, json.dumps(settings, ensure_ascii=False, indent=1))
        for name in FILES:
            p = os.path.join(root, name)
            if os.path.isfile(p):
                z.write(p, name)
                count += 1
        for folder in FOLDERS:
            d = os.path.join(root, folder)
            if os.path.isdir(d):
                for f in os.listdir(d):
                    p = os.path.join(d, f)
                    if os.path.isfile(p):
                        z.write(p, f"{folder}/{f}")
                        count += 1
    os.replace(tmp, zip_path)
    return {"files": count, "settings": len(settings)}


def import_backup(zip_path: str, org: str, app: str) -> dict:
    root = user_data_dir()
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        if INFO_ENTRY not in names:
            raise ValueError("not an AITOMIX backup")
        count = 0
        for n in names:
            top = n.split("/", 1)[0]
            safe = (n in FILES) or (top in FOLDERS and "/" in n and ".." not in n and not os.path.isabs(n))
            if not safe or n.endswith("/"):
                continue
            dest = os.path.join(root, *n.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with z.open(n) as src, open(dest + ".tmp", "wb") as dst:
                dst.write(src.read())
            os.replace(dest + ".tmp", dest)
            count += 1
        settings = json.loads(z.read(SETTINGS_ENTRY).decode("utf-8")) if SETTINGS_ENTRY in names else {}
    st = QSettings(org, app)
    for k, v in settings.items():
        st.setValue(k, _decode(v))
    st.sync()
    return {"files": count, "settings": len(settings)}
