"""Detect and render the visible display-top support edge in a source scene."""
from pathlib import Path
import math

from PIL import Image, ImageDraw, ImageOps


VERSION = "display-top-v1"
MAX_ANALYSIS_SIDE = 1600


def _line_center(line):
    (x1, y1), (x2, y2) = line
    return (x1 + x2) / 2, (y1 + y2) / 2


def _angle_degrees(line):
    (x1, y1), (x2, y2) = line
    return math.degrees(math.atan2(y2 - y1, x2 - x1))


def manual_record(line, size):
    """Validate and normalize a two-point manual display edge."""
    width, height = [int(value) for value in size]
    if width <= 0 or height <= 0 or not isinstance(line, list) or len(line) != 2:
        raise ValueError("手动屏幕定位坐标无效")
    points = []
    for point in line:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError("手动屏幕定位坐标无效")
        x, y = float(point[0]), float(point[1])
        if not (0 <= x <= width and 0 <= y <= height):
            raise ValueError("手动屏幕定位超出场景范围")
        points.append([round(x, 3), round(y, 3)])
    if abs(points[1][0] - points[0][0]) < width * 0.08 or abs(points[1][1] - points[0][1]) > height * 0.18:
        raise ValueError("请拉出一条清晰的屏幕横向边")
    return {
        "status": "manual",
        "version": VERSION,
        "line": points,
        "angle_degrees": round(_angle_degrees(points), 3),
        "confidence": 1.0,
        "method": "manual_two_point",
        "anatomy_verified": False,
        "original_size": [width, height],
    }


def analyze(path, mode="auto"):
    """Return a conservative top-edge estimate without inventing a screen."""
    if mode == "flat":
        return {"status": "not_applicable", "version": VERSION, "reason": "flat_scene"}

    import cv2
    import numpy as np

    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    original_size = image.size
    scale = min(1.0, MAX_ANALYSIS_SIDE / max(image.size))
    if scale < 1.0:
        image = image.resize(
            (round(image.width * scale), round(image.height * scale)),
            Image.Resampling.LANCZOS,
        )
    width, height = image.size
    gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 45, 125)
    raw_lines = cv2.HoughLinesP(
        edges,
        1,
        np.pi / 360,
        threshold=max(36, round(width * 0.045)),
        minLineLength=max(48, round(width * 0.18)),
        maxLineGap=max(20, round(width * 0.055)),
    )
    if raw_lines is None:
        return {"status": "uncertain", "version": VERSION, "reason": "no_horizontal_edges"}

    sobel_y = np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3))
    candidates = []
    for raw in raw_lines.reshape(-1, 4):
        x1, y1, x2, y2 = [int(value) for value in raw]
        dx = abs(x2 - x1)
        if dx < width * 0.18:
            continue
        slope = (y2 - y1) / (x2 - x1) if x2 != x1 else 99
        if abs(slope) > 0.24:
            continue
        length = math.hypot(x2 - x1, y2 - y1)
        center_x = (x1 + x2) / 2
        center_y = (y1 + y2) / 2
        if not 0.30 * height <= center_y <= 0.90 * height:
            continue
        if not 0.27 * width <= center_x <= 0.73 * width:
            continue

        samples = []
        for fraction in np.linspace(0.08, 0.92, 28):
            x = round(x1 + (x2 - x1) * fraction)
            y = round(y1 + (y2 - y1) * fraction)
            y = max(2, min(height - 3, y))
            samples.append(float(np.mean(sobel_y[y - 2 : y + 3, max(0, x - 2) : min(width, x + 3)])))
        contrast = sum(samples) / len(samples) if samples else 0
        score = length / width + min(contrast, 180) / 360 - abs(slope) * 0.45
        candidates.append(
            {
                "score": score,
                "line": [(x1, y1), (x2, y2)],
                "length": length,
                "slope": slope,
                "contrast": contrast,
            }
        )

    if not candidates:
        return {"status": "uncertain", "version": VERSION, "reason": "no_display_top_candidate"}
    candidates.sort(key=lambda item: item["score"], reverse=True)
    best = candidates[0]
    length_ratio = best["length"] / width
    if length_ratio < 0.24 or best["contrast"] < 16:
        return {
            "status": "uncertain",
            "version": VERSION,
            "reason": "weak_display_top_candidate",
            "confidence": round(length_ratio, 3),
        }

    inverse = 1 / scale
    line = [
        [round(best["line"][0][0] * inverse), round(best["line"][0][1] * inverse)],
        [round(best["line"][1][0] * inverse), round(best["line"][1][1] * inverse)],
    ]
    confidence = min(0.99, 0.35 + length_ratio * 0.65 + min(best["contrast"], 100) / 500)
    return {
        "status": "estimated",
        "version": VERSION,
        "line": line,
        "angle_degrees": round(_angle_degrees(line), 3),
        "confidence": round(confidence, 3),
        "method": "horizontal_edge_contrast",
        "anatomy_verified": False,
        "original_size": list(original_size),
    }


def render_guide(path, record, output):
    """Render a compact scene-side guide for the image model."""
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    scale = min(1.0, MAX_ANALYSIS_SIDE / max(image.size))
    if scale < 1.0:
        image = image.resize(
            (round(image.width * scale), round(image.height * scale)),
            Image.Resampling.LANCZOS,
        )
    draw = ImageDraw.Draw(image, "RGBA")
    line = [(round(x * scale), round(y * scale)) for x, y in record["line"]]
    band = max(3, round(image.height * 0.006))
    draw.line(line, fill=(0, 229, 229, 235), width=max(4, band // 2))
    for x, y in line:
        draw.ellipse((x - band, y - band, x + band, y + band), fill=(0, 229, 229, 235))
    for x, y in line:
        draw.line((x, max(0, y - band * 3), x, min(image.height, y + band * 3)), fill=(255, 62, 154, 230), width=2)
    output = Path(output)
    image.save(output, "JPEG", quality=90, optimize=True, progressive=True)
    return output


def _edge_preservation(path, record):
    import cv2
    import numpy as np

    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("L")
    pixels = np.asarray(image)
    height, width = pixels.shape
    sobel_y = np.abs(cv2.Sobel(pixels, cv2.CV_32F, 0, 1, ksize=3))
    (x1, y1), (x2, y2) = record["line"]
    values = []
    for fraction in np.linspace(0.06, 0.94, 36):
        x = round(x1 + (x2 - x1) * fraction)
        y = round(y1 + (y2 - y1) * fraction)
        x = max(2, min(width - 3, x))
        y = max(2, min(height - 3, y))
        values.append(float(np.max(sobel_y[y - 2 : y + 3, x - 2 : x + 3])))
    strong = [value for value in values if value >= 18]
    return {
        "coverage": round(len(strong) / len(values), 3),
        "mean": round(sum(values) / len(values), 3),
        "max": round(max(values), 3),
    }


def compare(original, result, original_record, angle_tolerance=2.0, y_tolerance=0.015):
    """Conservative drift check. Uncertain result edges are a warning, not a rejection."""
    if original_record.get("status") not in ("estimated", "manual"):
        return {"status": "skipped", "reason": "no_original_anchor"}
    preserved = _edge_preservation(result, original_record)
    if preserved["coverage"] >= 0.42 and preserved["mean"] >= 14:
        return {
            "status": "passed",
            "reason": "expected_display_edge_preserved",
            "edge_preservation": preserved,
        }
    detected = analyze(result)
    if detected.get("status") != "estimated":
        return {"status": "review", "reason": "result_anchor_uncertain"}
    original_center = _line_center(original_record["line"])
    result_center = _line_center(detected["line"])
    height = max(1, detected.get("original_size", [1, 1])[1])
    angle_delta = abs(original_record["angle_degrees"] - detected["angle_degrees"])
    y_delta = abs(original_center[1] - result_center[1]) / height
    passed = angle_delta <= angle_tolerance and y_delta <= y_tolerance
    return {
        "status": "passed" if passed else "review",
        "angle_delta": round(angle_delta, 3),
        "y_delta_normalized": round(y_delta, 4),
        "angle_tolerance": angle_tolerance,
        "y_tolerance": y_tolerance,
        "edge_preservation": preserved,
    }
