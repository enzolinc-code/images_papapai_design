"""Persistent, content-addressed scene anchor store."""
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import threading
import time

from PIL import Image, ImageOps

import scene_anchor


STORE_VERSION = "scene-anchor-store-v1"
ROOT = Path(__file__).resolve().parent
DEFAULT_ROOT = ROOT / "data" / "scene-anchors"
LOCK = threading.RLock()


class FileLock:
    def __init__(self, path):
        self.path = Path(path)

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = open(self.path, "a+b")
        self.file.seek(0, 2)
        if not self.file.tell():
            self.file.write(b"0")
            self.file.flush()
        self.file.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(self.file.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(self.file, fcntl.LOCK_EX)
        return self

    def __exit__(self, *args):
        self.file.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.file, fcntl.LOCK_UN)
        self.file.close()


def content_key(path):
    """Match the decoded pixels used when the workbench imports scene copies."""
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
        size = image.size
        image.thumbnail((512, 512), Image.Resampling.LANCZOS)
        payload = io.BytesIO()
        image.save(payload, "PNG", compress_level=3)
    digest = hashlib.sha256()
    digest.update(STORE_VERSION.encode())
    digest.update(f"{size[0]}x{size[1]}".encode())
    digest.update(payload.getvalue())
    return digest.hexdigest()


def normalize_line(line, size):
    width, height = [int(value) for value in size]
    if width <= 0 or height <= 0:
        raise ValueError("场景尺寸无效")
    points = []
    for point in line:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError("场景锚点坐标无效")
        x, y = float(point[0]), float(point[1])
        if not (0 <= x <= width and 0 <= y <= height):
            raise ValueError("场景锚点超出范围")
        points.append([round(x / width, 6), round(y / height, 6)])
    return points


def pixel_line(normalized, size):
    width, height = [int(value) for value in size]
    return [
        [round(float(point[0]) * width, 3), round(float(point[1]) * height, 3)]
        for point in normalized
    ]


class Store:
    def __init__(self, root=DEFAULT_ROOT):
        self.root = Path(root)
        self.index_path = self.root / "index.json"
        self.lock_path = self.root / "index.lock"

    def empty(self):
        return {
            "version": STORE_VERSION,
            "detector_version": scene_anchor.VERSION,
            "updated_at": None,
            "entries": {},
        }

    def read(self):
        with LOCK:
            try:
                index = json.loads(self.index_path.read_text("utf-8"))
                if index.get("version") != STORE_VERSION:
                    return self.empty()
                if not isinstance(index.get("entries"), dict):
                    return self.empty()
                return index
            except (OSError, ValueError):
                return self.empty()

    def write(self, index):
        self.root.mkdir(parents=True, exist_ok=True)
        index["updated_at"] = datetime.now().isoformat(timespec="seconds")
        temp = self.index_path.with_suffix(".writing")
        temp.write_text(json.dumps(index, ensure_ascii=False, indent=2), "utf-8")
        for attempt in range(4):
            try:
                os.replace(temp, self.index_path)
                return
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.03 * (attempt + 1))

    def lookup(self, path):
        path = Path(path)
        key = content_key(path)
        index = self.read()
        entry = index["entries"].get(key)
        if not entry or entry.get("detector_version") != scene_anchor.VERSION:
            return None
        result = dict(entry)
        with Image.open(path) as source:
            size = ImageOps.exif_transpose(source).size
        result["line"] = pixel_line(result["line_normalized"], size) if result.get("line_normalized") else None
        result["original_size"] = list(size)
        result["content_key"] = key
        result["cached"] = True
        return result

    def save(self, path, record, source=None, manual=False):
        path = Path(path)
        key = content_key(path)
        with Image.open(path) as source_image:
            size = list(ImageOps.exif_transpose(source_image).size)
        if record.get("status") in ("estimated", "manual") and record.get("line"):
            normalized = normalize_line(record["line"], size)
        else:
            normalized = None
        now = datetime.now().isoformat(timespec="seconds")
        with LOCK, FileLock(self.lock_path):
            index = self.read()
            previous = index["entries"].get(key, {})
            if previous.get("status") == "manual" and not manual:
                result = dict(previous)
                result["line"] = pixel_line(result["line_normalized"], size) if result.get("line_normalized") else None
                result["original_size"] = size
                result["content_key"] = key
                result["cached"] = True
                return result
            sources = list(previous.get("sources") or [])
            if source:
                source = str(source)[:1000]
                if source not in sources:
                    sources.append(source)
            entry = {
                **record,
                "detector_version": scene_anchor.VERSION,
                "content_key": key,
                "size": size,
                "line_normalized": normalized,
                "source": "manual" if manual else record.get("source", "automatic"),
                "sources": sources[-50:],
                "created_at": previous.get("created_at", now),
                "updated_at": now,
                "anatomy_verified": False,
            }
            index["detector_version"] = scene_anchor.VERSION
            index["entries"][key] = entry
            self.write(index)
        result = dict(entry)
        result["line"] = pixel_line(normalized, size) if normalized else None
        result["original_size"] = size
        result["cached"] = False
        return result

    def summary(self):
        index = self.read()
        entries = list(index.get("entries", {}).values())
        return {
            "version": STORE_VERSION,
            "detector_version": scene_anchor.VERSION,
            "updated_at": index.get("updated_at"),
            "total": len(entries),
            "estimated": sum(entry.get("status") == "estimated" for entry in entries),
            "manual": sum(entry.get("status") == "manual" for entry in entries),
            "uncertain": sum(entry.get("status") == "uncertain" for entry in entries),
            "not_applicable": sum(entry.get("status") == "not_applicable" for entry in entries),
        }


DEFAULT_STORE = Store()
