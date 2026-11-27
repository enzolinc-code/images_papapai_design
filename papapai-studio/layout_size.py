from __future__ import annotations

import hashlib
import json
import math
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageOps

VERSION = "layout-size-v1"
CACHE_DIR = "layout-size-cache"
CANDIDATE_THRESHOLD = 16


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _read(path, flags=cv2.IMREAD_COLOR):
    image = cv2.imdecode(np.frombuffer(Path(path).read_bytes(), dtype=np.uint8), flags)
    if image is None:
        raise ValueError(f"图片不可读取: {path}")
    return image


def _line_angle(line):
    (x1, y1), (x2, y2) = line
    return math.atan2(y2 - y1, x2 - x1)


def _line_center(line):
    (x1, y1), (x2, y2) = line
    return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)


def _y_at(line, x):
    (x1, y1), (x2, y2) = line
    if abs(x2 - x1) < 1e-9:
        return (y1 + y2) / 2.0
    return y1 + (y2 - y1) * (x - x1) / (x2 - x1)


def _target_transform(product_alpha, support_line, old_bbox, screen_line, canvas_size):
    h, w = canvas_size
    px, py, pw, ph = cv2.boundingRect((product_alpha > 3).astype(np.uint8))
    ox, oy, ow, oh = old_bbox
    angle = _line_angle(screen_line) - _line_angle(support_line)
    c, s = math.cos(angle), math.sin(angle)
    rotation = np.array([[c, -s], [s, c]], dtype=np.float64)
    product_center = np.array([px + pw / 2.0, py + ph / 2.0], dtype=np.float64)
    support_center = np.array(_line_center(support_line), dtype=np.float64)
    target_x = ox + ow / 2.0
    target_y = _y_at(screen_line, target_x)
    scale = min(ow / max(1.0, pw), oh / max(1.0, ph))
    mapped_center = rotation @ product_center
    mapped_support = rotation @ support_center
    tx = target_x - scale * mapped_center[0]
    ty = target_y - scale * mapped_support[1]
    matrix = np.array([
        [scale * rotation[0, 0], scale * rotation[0, 1], tx],
        [scale * rotation[1, 0], scale * rotation[1, 1], ty],
    ], dtype=np.float64)
    return matrix, {
        "scale": round(float(scale), 6),
        "rotation_degrees": round(math.degrees(angle), 4),
        "product_bbox": [int(px), int(py), int(pw), int(ph)],
    }


def _select_old_component(mask):
    import cv2
    import numpy as np
    binary = (mask > CANDIDATE_THRESHOLD).astype(np.uint8)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(binary, 8)
    if count <= 1:
        return mask
    candidates = sorted((int(stats[index, cv2.CC_STAT_AREA]), index) for index in range(1, count))
    area, index = candidates[-1]
    if area < 1000:
        return mask
    selected = labels == index
    output = np.zeros_like(mask)
    output[selected] = mask[selected]
    return output


def _mask_metrics(mask, scene_size):
    w, h = scene_size
    binary = (mask > CANDIDATE_THRESHOLD).astype(np.uint8)
    bbox = cv2.boundingRect(binary)
    area = int(binary.sum())
    if bbox[2] < 10 or bbox[3] < 10:
        raise ValueError("原场景未检测出完整的旧立牌")
    box_area = max(1, bbox[2] * bbox[3])
    return {
        "bbox_px": list(map(int, bbox)),
        "bbox_norm": [round(bbox[0] / w, 6), round(bbox[1] / h, 6), round(bbox[2] / w, 6), round(bbox[3] / h, 6)],
        "width_pct": round(bbox[2] / w * 100, 2),
        "height_pct": round(bbox[3] / h * 100, 2),
        "area_pct": round(area / (w * h) * 100, 3),
        "box_fill": round(area / box_area, 4),
        "aspect": round(bbox[2] / bbox[3], 4),
    }


def _load_or_create_mask(scene_path, scene_hash, cache_root, runtime, python_executable, mask_override=None):
    cache_root = Path(cache_root)
    mask_folder = cache_root / scene_hash[:24]
    mask_folder.mkdir(parents=True, exist_ok=True)
    mask_path = mask_folder / "standee-alpha.png"
    meta_path = mask_folder / "mask-meta.json"

    if mask_override:
        mask = _read(mask_override, cv2.IMREAD_GRAYSCALE)
        Image.fromarray(mask).save(mask_path)
        meta_path.write_text(json.dumps({"source": "provided_mask", "scene_hash": scene_hash}, ensure_ascii=False), "utf-8")
        return mask_path, "provided_mask"

    if mask_path.is_file() and meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text("utf-8"))
            if meta.get("scene_hash") == scene_hash:
                return mask_path, meta.get("source", "cache")
        except (OSError, ValueError):
            pass

    # Reuse a prior automatic scene-recognition mask when available.
    try:
        import fidelity
        auto_mask = Path(cache_root).parent.parent / "auto-scenes" / fidelity.digest(str(scene_path)) / "detected-alpha.png"
        if auto_mask.is_file():
            mask = _read(auto_mask, cv2.IMREAD_GRAYSCALE)
            Image.fromarray(mask).save(mask_path)
            meta_path.write_text(json.dumps({"source": "auto_scene_cache", "scene_hash": scene_hash}, ensure_ascii=False), "utf-8")
            return mask_path, "auto_scene_cache"
    except Exception:
        pass

    worker = Path(__file__).with_name("layout_size_worker.py")
    result = subprocess.run(
        [str(python_executable), "-X", "utf8", str(worker), "--scene", str(scene_path), "--runtime", str(runtime), "--output", str(mask_path), "--meta", str(meta_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
    )
    if result.returncode != 0 or not mask_path.is_file():
        detail = (result.stderr or result.stdout or "BiRefNet detection failed").strip().splitlines()[-1]
        raise ValueError(f"原立牌尺寸检测失败: {detail[:160]}")
    meta_path.write_text(json.dumps({"source": "birefnet", "scene_hash": scene_hash}, ensure_ascii=False), "utf-8")
    return mask_path, "birefnet"


def _manual_mask(scene_size, bbox_norm):
    w, h = scene_size
    if not isinstance(bbox_norm, (list, tuple)) or len(bbox_norm) != 4:
        raise ValueError("手动立牌范围无效")
    x, y, bw, bh = [float(value) for value in bbox_norm]
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < bw <= 1 and 0 < bh <= 1 and x + bw <= 1.001 and y + bh <= 1.001):
        raise ValueError("手动立牌范围超出画面")
    mask = np.zeros((h, w), dtype=np.uint8)
    x0, y0 = round(x * w), round(y * h)
    x1, y1 = round((x + bw) * w), round((y + bh) * h)
    mask[y0:y1, x0:x1] = 255
    return mask


def _current_metrics(product_path, current_path):
    try:
        import texture_lock
        estimate = texture_lock.estimate(product_path, current_path)
        if estimate.get("status") != "estimated":
            return {"status": "uncertain", "reason": estimate.get("reason")}
        product = _read(product_path, cv2.IMREAD_UNCHANGED)
        target = _read(current_path)
        matrix = np.asarray(estimate["matrix"], dtype=np.float64)
        alpha = cv2.warpAffine(product[:, :, 3], matrix, (target.shape[1], target.shape[0]), flags=cv2.INTER_LINEAR, borderValue=0)
        bbox = cv2.boundingRect((alpha > 3).astype(np.uint8))
        return {
            "status": "estimated",
            "bbox_px": list(map(int, bbox)),
            "width_pct": round(bbox[2] / target.shape[1] * 100, 2),
            "height_pct": round(bbox[3] / target.shape[0] * 100, 2),
            "scale": estimate.get("scale"),
            "inliers": estimate.get("inliers"),
        }
    except Exception as exc:
        return {"status": "uncertain", "reason": str(exc)[:160]}


def _render_guide(scene_path, mask, product_path, matrix, screen_line, output_path):
    scene = ImageOps.exif_transpose(Image.open(scene_path)).convert("RGBA")
    red = np.array(Image.new("RGBA", scene.size, (0, 0, 0, 0)))
    red[(mask > CANDIDATE_THRESHOLD)] = (235, 88, 74, 105)
    base = Image.alpha_composite(scene, Image.fromarray(red, "RGBA")).convert("RGB")
    draw = ImageDraw.Draw(base)
    product = _read(product_path, cv2.IMREAD_UNCHANGED)
    alpha = cv2.warpAffine(product[:, :, 3], matrix, scene.size, flags=cv2.INTER_LINEAR, borderValue=0)
    contours, _ = cv2.findContours((alpha > 3).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        if cv2.contourArea(contour) < 100:
            continue
        points = [tuple(map(int, point)) for point in cv2.approxPolyDP(contour, 1.2, True).reshape(-1, 2)]
        if len(points) > 2:
            draw.line(points + [points[0]], fill=(0, 220, 225), width=max(3, round(scene.width / 220)), joint="curve")
    draw.line([tuple(map(int, point)) for point in screen_line], fill=(255, 45, 170), width=max(3, round(scene.width / 240)))
    x, y, w, h = cv2.boundingRect((mask > CANDIDATE_THRESHOLD).astype(np.uint8))
    draw.rectangle((x, y, x + w, y + h), outline=(235, 88, 74), width=max(3, round(scene.width / 240)))
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    base.save(output_path, "JPEG", quality=94, subsampling=0, optimize=True)
    return output_path


def measure(scene_path, product_path, current_path, cache_root, runtime, python_executable, manual_bbox=None, mask_override=None, force=False):
    scene_path, product_path, current_path = Path(scene_path), Path(product_path), Path(current_path)
    scene_hash, product_hash, current_hash = _sha(scene_path), _sha(product_path), _sha(current_path)
    manual_key = json.dumps(manual_bbox, separators=(",", ":")) if manual_bbox else ""
    check_id = hashlib.sha256((VERSION + scene_hash + product_hash + current_hash + manual_key).encode()).hexdigest()
    folder = Path(cache_root) / check_id
    record_path = folder / "measurement.json"
    if record_path.is_file() and not force:
        try:
            record = json.loads(record_path.read_text("utf-8"))
            if record.get("version") == VERSION and Path(record["guide_path"]).is_file():
                return record
        except (OSError, ValueError, KeyError):
            pass

    with Image.open(scene_path) as source:
        scene_size = list(ImageOps.exif_transpose(source).size)
    if manual_bbox:
        old_mask = _manual_mask(scene_size, manual_bbox)
        mask_path = folder / "manual-mask.png"
        folder.mkdir(parents=True, exist_ok=True)
        Image.fromarray(old_mask).save(mask_path)
        mask_source = "manual"
    else:
        mask_path, mask_source = _load_or_create_mask(scene_path, scene_hash, cache_root, runtime, python_executable, mask_override)
        old_mask = _read(mask_path, cv2.IMREAD_GRAYSCALE)
        if old_mask.shape != (scene_size[1], scene_size[0]):
            old_mask = cv2.resize(old_mask, tuple(scene_size), interpolation=cv2.INTER_NEAREST)
    if mask_source != "manual":
        old_mask = _select_old_component(old_mask)
    old = _mask_metrics(old_mask, tuple(scene_size))
    if mask_source != "manual" and (old["width_pct"] > 90 or old["height_pct"] > 92 or old["box_fill"] > 0.86):
        raise ValueError("原立牌范围过大，可能把显示器主体误判为立牌，请手动框选尺寸")

    product = _read(product_path, cv2.IMREAD_UNCHANGED)
    pbox = cv2.boundingRect((product[:, :, 3] > 3).astype(np.uint8))
    if pbox[2] < 10 or pbox[3] < 10:
        raise ValueError("透明母版有效范围无效")
    product_area = int((product[:, :, 3] > 16).sum())

    import support_anchor
    import scene_anchor
    import scene_anchor_store
    support = support_anchor.analyze(product_path)
    if support.get("status") != "estimated":
        raise ValueError("透明母版前臂承托线无法可靠定位")
    anchor = scene_anchor_store.DEFAULT_STORE.lookup(scene_path)
    if not anchor:
        anchor = scene_anchor.analyze(scene_path, "auto")
    if anchor.get("status") not in ("estimated", "manual"):
        raise ValueError("原场景显示器上沿无法可靠定位，请先手动校正屏幕线")
    matrix, layout = _target_transform(product[:, :, 3], support["line"], old["bbox_px"], np.asarray(anchor["line"], dtype=np.float64), (scene_size[1], scene_size[0]))
    target_alpha = cv2.warpAffine(product[:, :, 3], matrix, tuple(scene_size), flags=cv2.INTER_LINEAR, borderValue=0)
    target_bbox = cv2.boundingRect((target_alpha > 3).astype(np.uint8))
    current = _current_metrics(product_path, current_path)
    current_width = current.get("width_pct") if current.get("status") == "estimated" else None
    recommended_relative = round(old["width_pct"] / current_width, 4) if current_width and current_width > 0 else None

    folder.mkdir(parents=True, exist_ok=True)
    guide_path = folder / "layout-size-guide.jpg"
    guide_path = _render_guide(scene_path, old_mask, product_path, matrix, np.asarray(anchor["line"], dtype=np.float64), guide_path)
    confidence = {"manual": 1.0, "birefnet": 0.9, "auto_scene_cache": 0.86, "provided_mask": 0.9}.get(mask_source, 0.8)
    if old["width_pct"] > 85 or old["height_pct"] > 88 or old["box_fill"] > 0.86:
        confidence -= 0.12
    confidence = round(max(0.55, min(0.96, confidence)), 3)
    record = {
        "version": VERSION,
        "check_id": check_id,
        "status": "manual" if mask_source == "manual" else "estimated",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "scene_hash": scene_hash,
        "product_hash": product_hash,
        "current_hash": current_hash,
        "mask_source": mask_source,
        "scene_size": scene_size,
        "old": old,
        "product": {
            "bbox_px": list(map(int, pbox)),
            "aspect": round(pbox[2] / pbox[3], 4),
            "area_px": product_area,
            "area_pct_in_original_scene": round(product_area * (layout["scale"] ** 2) / (scene_size[0] * scene_size[1]) * 100, 3),
        },
        "screen_anchor": anchor,
        "support": support,
        "layout": layout,
        "target_bbox_px": list(map(int, target_bbox)),
        "target_width_pct": round(target_bbox[2] / scene_size[0] * 100, 2),
        "target_height_pct": round(target_bbox[3] / scene_size[1] * 100, 2),
        "current": current,
        "recommended_relative_scale": recommended_relative,
        "confidence": round(confidence, 3),
        "guide_path": str(guide_path),
        "guide_hash": _sha(guide_path),
    }
    temp = record_path.with_suffix(".writing")
    temp.write_text(json.dumps(record, ensure_ascii=False, indent=2), "utf-8")
    temp.replace(record_path)
    return record


def load(cache_root, check_id):
    if not isinstance(check_id, str) or len(check_id) != 64 or any(ch not in "0123456789abcdef" for ch in check_id):
        raise ValueError("尺寸检查编号无效")
    path = Path(cache_root) / check_id / "measurement.json"
    if not path.is_file():
        raise ValueError("尺寸检查已失效，请重新检测")
    record = json.loads(path.read_text("utf-8"))
    if record.get("version") != VERSION:
        raise ValueError("尺寸检查版本不兼容，请重新检测")
    guide = Path(record.get("guide_path", ""))
    if not guide.is_file() or _sha(guide) != record.get("guide_hash"):
        raise ValueError("尺寸轮廓引导图缺失或已变化，请重新检测")
    return record


def validate_record(record, scene_path, product_path, current_path):
    expected = {
        "scene_hash": _sha(Path(scene_path)),
        "product_hash": _sha(Path(product_path)),
        "current_hash": _sha(Path(current_path)),
    }
    for key, value in expected.items():
        if record.get(key) != value:
            raise ValueError("尺寸检查与原图、母版或当前成品不匹配，请重新检测")
    return True


def prompt_fragment(record):
    old = record["old"]
    current = record.get("current", {})
    current_text = (
        f"当前成品的立牌外框约占画面宽{current.get('width_pct')}%、高{current.get('height_pct')}%。"
        if current.get("status") == "estimated"
        else "当前成品立牌尺寸未能可靠测量，禁止沿用当前尺寸。"
    )
    scale_text = (
        f"当前成品相对原场景需要整体缩放约{record['recommended_relative_scale'] * 100:.1f}%。"
        if record.get("recommended_relative_scale")
        else "按原场景旧立牌外框重新确定尺寸。"
    )
    return (
        "【原立牌尺寸检查】"
        f"原场景旧立牌外框占画面宽{old['width_pct']}%、高{old['height_pct']}%，宽高比{old['aspect']}。"
        f"新透明母版宽高比{record['product']['aspect']}。"
        f"新立牌应整体等比缩放到目标宽约{record['target_width_pct']}%、高约{record['target_height_pct']}%。"
        f"{current_text}{scale_text}"
        "只允许整片等比缩放、平移和必要的轻微透视，不允许以当前错误成品的立牌大小为基准，"
        "不允许拉伸身体、手臂或手指。尺寸优先参考原场景旧立牌，同时保持前臂承托线贴合显示器上沿。"
    )


def prepare_guide(task, prompt, guide_count, cache_root):
    check_id = task.get("layout_check_id")
    if not check_id:
        return prompt, None
    record = load(cache_root, check_id)
    next_number = guide_count + 1
    prompt += (
        f"\n【尺寸与轮廓引导图】图{next_number}中红色区域是原场景旧立牌范围，青色线是新立牌按原尺寸适配后的轮廓，粉色线是显示器承托线。"
        "保持新立牌整体比例接近旧立牌尺寸，不要按当前错误成品的大小放大。辅助线不得出现在最终成品。"
    )
    return prompt, Path(record["guide_path"])