"""Prepare an opaque, edge-decontaminated product reference before fusion."""
from pathlib import Path
import hashlib
import json

import cv2
import numpy as np
from PIL import Image, ImageOps


VERSION = "opaque-product-clean-v1"


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def clean_image(source_path, output_path):
    with Image.open(source_path) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
    pixels = np.asarray(image).copy()
    alpha = pixels[:, :, 3]
    rgb = pixels[:, :, :3].astype(np.float32)

    # Printed interiors should be fully opaque. Semi-transparent low-alpha pixels
    # on hair and fingers remain untouched as part of the outer fringe.
    hardened = int(((alpha >= 220) & (alpha < 255)).sum())
    alpha[(alpha >= 220) & (alpha < 255)] = 255

    # Remove light-colored background contamination carried by soft edges by
    # borrowing RGB from nearby solid source pixels while preserving alpha.
    solid = alpha >= 250
    fringe = (alpha > 0) & ~solid
    changed = 0
    for _ in range(3):
        kernel = np.ones((3, 3), np.float32)
        weight = cv2.filter2D(solid.astype(np.float32), -1, kernel)
        valid = fringe & (weight > 0)
        if not valid.any():
            break
        blurred = cv2.filter2D(rgb * solid[:, :, None], -1, kernel)
        safe = np.maximum(weight, 1)[:, :, None]
        neighbors = blurred / safe
        rgb[valid] = neighbors[valid]
        fringe &= ~valid
        changed += int(valid.sum())
        solid |= alpha >= 250

    cleaned = np.dstack((np.clip(rgb, 0, 255).astype(np.uint8), alpha))
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(cleaned, "RGBA").save(output_path, "PNG", optimize=True)
    return {
        "version": VERSION,
        "status": "cleaned",
        "hardened_pixels": hardened,
        "edge_rgb_pixels": changed,
        "source_hash": _digest(source_path),
        "output_hash": _digest(output_path),
    }


def prepare(task, folder, asset_path):
    if task.get('kind') != 'scene':
        return None, None
    product = task.get('correction_product') or task['refs'][1]
    folder = Path(folder)
    output = folder / "product-preclean.png"
    report_path = folder / "product-preclean.json"
    source_hash = _digest(asset_path(product))
    if output.exists() and report_path.exists():
        try:
            report = json.loads(report_path.read_text("utf-8"))
            if report.get("version") == VERSION and report.get("source_hash") == source_hash:
                return output, report
        except (OSError, ValueError):
            pass
    if any(folder.glob("channel*-task.json")) or (folder/'raw.png').exists():
        raise ValueError("原请求已提交，不能替换已使用的母版参考")
    report = clean_image(asset_path(product), output)
    temp = report_path.with_suffix(".writing")
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    temp.replace(report_path)
    return output, report
