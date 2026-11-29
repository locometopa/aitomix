"""User song lists ("Mis listas"): plain M3U8 files in %APPDATA%\\AITOMIX\\lists, so
other players can open them too."""
import os
import re

from paths import user_data_dir


def lists_dir() -> str:
    d = os.path.join(user_data_dir(), "lists")
    os.makedirs(d, exist_ok=True)
    return d


def _file(name: str) -> str:
    return os.path.join(lists_dir(), safe_name(name) + ".m3u8")


def safe_name(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (name or "").strip()).strip(". ") or "Lista"


def names() -> list[str]:
    return sorted((os.path.splitext(f)[0] for f in os.listdir(lists_dir()) if f.lower().endswith(".m3u8")),
                  key=str.lower)


def load(name: str) -> list[str]:
    try:
        with open(_file(name), encoding="utf-8-sig") as f:
            return [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    except OSError:
        return []


def save(name: str, paths: list[str]):
    tmp = _file(name) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for p in paths:
            f.write(p + "\n")
    os.replace(tmp, _file(name))


def create(name: str) -> str:
    name = safe_name(name)
    if not os.path.exists(_file(name)):
        save(name, [])
    return name


def add(name: str, path: str) -> bool:
    items = load(name)
    if any(os.path.normcase(p) == os.path.normcase(path) for p in items):
        return False
    items.append(path)
    save(name, items)
    return True


def remove(name: str, path: str):
    save(name, [p for p in load(name) if os.path.normcase(p) != os.path.normcase(path)])


def delete(name: str):
    try:
        os.remove(_file(name))
    except OSError:
        pass
