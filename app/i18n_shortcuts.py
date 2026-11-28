import os
import struct
import xml.etree.ElementTree as ET


class LanguagePack:
    """Loads original AtomixMP3 LANGUAGE.XML files (cp1252/utf-8)."""

    def __init__(self, xml_path: str | None = None):
        self.lang_name = "Español"
        self.data: dict[str, dict[str, str]] = {}
        self.tooltips: dict[str, dict[str, str]] = {}
        self.nested: dict[str, dict[str, dict[str, str]]] = {}
        if xml_path and os.path.isfile(xml_path):
            self.load(xml_path)

    def load(self, xml_path: str):
        with open(xml_path, "rb") as f:
            raw = f.read()
        txt = raw.decode("cp1252", errors="replace")
        # Fix unescaped ampersands if any
        root = ET.fromstring(txt)
        self.lang_name = root.attrib.get("lang", os.path.basename(xml_path))
        self.data.clear()
        self.tooltips.clear()
        self.nested.clear()
        for child in root:
            if child.tag == "ToolTips":
                for sub in child:
                    self.tooltips[sub.tag] = {
                        item.tag: (item.text or "").replace("\\n", "\n")
                        for item in sub
                    }
            else:
                self.data[child.tag] = {
                    item.tag: (item.text or "").replace("\\n", "\n")
                    for item in child
                }
                # Nested sections such as <Windows><SoundConfig><Title>
                for item in child:
                    if len(item):
                        self.nested.setdefault(child.tag, {})[item.tag] = {
                            sub.tag: (sub.text or "").replace("\\n", "\n") for sub in item
                        }

    def get(self, section: str, key: str, default: str = "") -> str:
        return self.data.get(section, {}).get(key, default)

    def win(self, window: str, key: str, default: str = "") -> str:
        """Text from <Windows><window><key> (dialog titles and labels)."""
        return self.nested.get("Windows", {}).get(window, {}).get(key, default) or default

    def tooltip(self, category: str, key: str, default: str = "") -> str:
        return self.tooltips.get(category, {}).get(key, default)


def load_scu_shortcuts(scu_path: str) -> list[tuple[int, int, int]]:
    """Parses original AtomixMP3 .scu binary shortcut table (4 bytes per entry)."""
    if not os.path.isfile(scu_path):
        return []
    with open(scu_path, "rb") as f:
        raw = f.read()
    entries = []
    for i in range(0, len(raw) - 3, 4):
        scancode, mod, action_id = struct.unpack_from("<BBH", raw, i)
        entries.append((scancode, mod, action_id))
    return entries


def load_internal_database(db_path: str) -> dict[str, dict]:
    """Parses original AtomixMP3 binary 'atomixMP3 Internal Database'."""
    records: dict[str, dict] = {}
    if not os.path.isfile(db_path):
        return records
    with open(db_path, "rb") as f:
        data = f.read()
    pos = 0
    while pos + 20 <= len(data):
        rec_size, name_block_size, file_size = struct.unpack_from("<III", data, pos)
        if rec_size < 24 or pos + rec_size > len(data):
            break
        rec = data[pos : pos + rec_size]
        # Filename starts at +0x14, null-terminated
        end_null = rec.find(b"\x00", 20)
        if end_null == -1:
            break
        filename = rec[20:end_null].decode("cp1252", errors="replace")
        # Metadata floats after filename block (heuristic matching observed 0x70 / 0x90 records)
        meta_off = 20 + name_block_size - 4
        gain = 1.0
        if meta_off + 8 <= len(rec):
            try:
                g_val = struct.unpack_from("<f", rec, meta_off)[0]
                if 0.2 <= g_val <= 4.0:
                    gain = g_val
            except Exception:
                pass
        records[filename.lower()] = {
            "filename": filename,
            "file_size": file_size,
            "gain": gain,
        }
        pos += rec_size
    return records
