"""Conservative local technical checks for scene replacements."""
from pathlib import Path

from PIL import Image, ImageOps

import scene_anchor


VERSION = "scene-quality-v1"


def _rgb(path, size=None):
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    if size and image.size != size:
        image = image.resize(size, Image.Resampling.LANCZOS)
    return image


def _white_bloom_ratio(scene, result):
    import numpy as np

    scene_pixels = np.asarray(scene, dtype=np.int16)
    result_pixels = np.asarray(result, dtype=np.int16)
    difference = np.max(np.abs(result_pixels - scene_pixels), axis=2)
    changed = difference > 22
    if changed.sum() < 500:
        return 0.0, 0

    high = result_pixels.max(axis=2)
    low = result_pixels.min(axis=2)
    near_white = (high >= 225) & (high - low <= 22)
    bloom = changed & near_white
    return float(bloom.sum()) / max(1, int(changed.sum())), int(bloom.sum())


def _product_white_ratio(product):
    import numpy as np

    with Image.open(product) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
    pixels = np.asarray(image, dtype=np.int16)
    opaque = pixels[:, :, 3] > 80
    if opaque.sum() == 0:
        return 0.0
    rgb = pixels[:, :, :3]
    high = rgb.max(axis=2)
    low = rgb.min(axis=2)
    white = (high >= 225) & (high - low <= 22) & opaque
    return float(white.sum()) / max(1, int(opaque.sum()))


def review(scene_path, result_path, product_path, anchor_record):
    """Return warnings only when local evidence is reasonably strong."""
    result = _rgb(result_path)
    scene = _rgb(scene_path, result.size)
    anchor = scene_anchor.compare(scene_path, result_path, anchor_record)
    bloom_ratio, bloom_pixels = _white_bloom_ratio(scene, result)
    product_white = _product_white_ratio(product_path)
    excess_white = bloom_ratio - product_white
    glare_review = excess_white > 0.16 and bloom_pixels > max(800, result.width * result.height * 0.002)
    anchor_review = (
        anchor.get("status") == "review"
        and anchor.get("reason") != "result_anchor_uncertain"
    )
    geometry_failed = anchor_review and (
        anchor.get("angle_delta", 99) > 2
        or anchor.get("y_delta_normalized", 1) > 0.015
    )
    warnings = []
    if geometry_failed:
        warnings.append("显示器上沿疑似移动或倾斜，请检查承托线")
    if glare_review:
        warnings.append("人物内部疑似出现白色雾层或异常亮光，请检查")
    return {
        "version": VERSION,
        "status": "review" if warnings else "passed",
        "warnings": warnings,
        "anchor": anchor,
        "white_bloom_ratio": round(bloom_ratio, 4),
        "product_white_ratio": round(product_white, 4),
        "white_bloom_pixels": bloom_pixels,
        "manual_review_required": bool(warnings),
    }
