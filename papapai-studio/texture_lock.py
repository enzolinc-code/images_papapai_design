"""Restore opaque source texture inside a generated scene standee."""
from pathlib import Path
import math
import random

import cv2
import numpy as np


VERSION = "opaque-texture-lock-v1"
MIN_MATCH_SCORE = 0.04


def _load_product(path):
    image = cv2.imdecode(
        np.frombuffer(Path(path).read_bytes(), dtype=np.uint8),
        cv2.IMREAD_UNCHANGED,
    )
    if image is None:
        raise ValueError("人物母版不可读取")
    if image.shape[2] == 3:
        image = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
    return image


def _matrix(scale, angle, translation):
    cosine = math.cos(angle)
    sine = math.sin(angle)
    return np.array(
        [
            [scale * cosine, -scale * sine, translation[0]],
            [scale * sine, scale * cosine, translation[1]],
        ],
        dtype=np.float32,
    )


def _hypothesis(source_points, target_points, source, target_size):
    best = None
    randomizer = random.Random(13)
    pairs = max(2000, min(30000, len(source_points) * 100))
    for _ in range(pairs):
        first, second = randomizer.sample(range(len(source_points)), 2)
        source_vector = source_points[second] - source_points[first]
        target_vector = target_points[second] - target_points[first]
        source_distance = float(np.linalg.norm(source_vector))
        target_distance = float(np.linalg.norm(target_vector))
        if source_distance < 18 or target_distance < 12:
            continue
        scale = target_distance / source_distance
        if not 0.25 <= scale <= 1.25:
            continue
        angle = math.atan2(target_vector[1], target_vector[0]) - math.atan2(
            source_vector[1], source_vector[0]
        )
        angle = (angle + math.pi) % (2 * math.pi) - math.pi
        if abs(angle) > 0.12:
            continue
        matrix = _matrix(scale, angle, target_points[first] - scale * source_points[first])
        predicted = source_points @ matrix[:, :2].T + matrix[:, 2]
        errors = np.linalg.norm(predicted - target_points, axis=1)
        inliers = errors < 5
        count = int(inliers.sum())
        if count < 9:
            continue
        error = float(errors[inliers].mean())
        corners = np.float32(
            [
                [
                    [0, 0],
                    [source.shape[1], 0],
                    [source.shape[1], source.shape[0]],
                    [0, source.shape[0]],
                ]
            ]
        )
        transformed = cv2.transform(corners, matrix)[0]
        overlap_width = max(
            0.0,
            min(float(transformed[:, 0].max()), float(target_size[0]))
            - max(float(transformed[:, 0].min()), 0.0),
        )
        overlap_height = max(
            0.0,
            min(float(transformed[:, 1].max()), float(target_size[1]))
            - max(float(transformed[:, 1].min()), 0.0),
        )
        overlap = overlap_width * overlap_height
        total = max(1.0, abs(cv2.contourArea(corners)) * scale * scale)
        if overlap / total < 0.35:
            continue
        candidate = {
            "score": round(float(count / max(1, len(source_points))), 4),
            "inliers": count,
            "mean_error": round(error, 3),
            "scale": round(float(scale), 6),
            "angle_degrees": round(math.degrees(angle), 3),
            "matrix": matrix.tolist(),
            "method": "constrained_sift_ransac",
        }
        rank = (count, -error)
        if best is None or rank > best[0]:
            best = (rank, candidate)
    return best[1] if best else None


def estimate(product_path, result_path):
    source = _load_product(product_path)
    target = cv2.imdecode(
        np.frombuffer(Path(result_path).read_bytes(), dtype=np.uint8),
        cv2.IMREAD_COLOR,
    )
    if target is None:
        raise ValueError("场景成品不可读取")
    analysis_scale = min(
        1.0,
        1600 / max(source.shape[:2] + target.shape[:2]),
    )
    if analysis_scale < 1.0:
        source = cv2.resize(
            source,
            (
                max(1, round(source.shape[1] * analysis_scale)),
                max(1, round(source.shape[0] * analysis_scale)),
            ),
            interpolation=cv2.INTER_AREA,
        )
        target = cv2.resize(
            target,
            (
                max(1, round(target.shape[1] * analysis_scale)),
                max(1, round(target.shape[0] * analysis_scale)),
            ),
            interpolation=cv2.INTER_AREA,
        )
    target_gray = cv2.cvtColor(target, cv2.COLOR_BGR2GRAY)
    source_gray = cv2.cvtColor(source[:, :, :3], cv2.COLOR_BGR2GRAY)
    detector = cv2.SIFT_create(
        nfeatures=8000, contrastThreshold=0.008, edgeThreshold=15
    )
    keypoints_source, descriptors_source = detector.detectAndCompute(
        source_gray, (source[:, :, 3] > 80).astype(np.uint8) * 255
    )
    keypoints_target, descriptors_target = detector.detectAndCompute(target_gray, None)
    if descriptors_source is None or descriptors_target is None:
        return {"status": "uncertain", "version": VERSION, "reason": "no_features"}
    pairs = cv2.BFMatcher(cv2.NORM_L2).knnMatch(
        descriptors_source, descriptors_target, k=2
    )
    matches = []
    used_targets = set()
    for pair in sorted(pairs, key=lambda values: values[0].distance):
        if len(pair) != 2 or pair[0].distance >= 0.78 * pair[1].distance:
            continue
        match = pair[0]
        if match.trainIdx in used_targets:
            continue
        used_targets.add(match.trainIdx)
        matches.append(match)
    if len(matches) < 12:
        return {
            "status": "uncertain",
            "version": VERSION,
            "reason": "too_few_matches",
            "matches": len(matches),
        }
    source_points = np.float32(
        [keypoints_source[match.queryIdx].pt for match in matches]
    )
    target_points = np.float32(
        [keypoints_target[match.trainIdx].pt for match in matches]
    )

    candidates = []
    opencv_matrix, inlier_mask = cv2.estimateAffinePartial2D(
        source_points.reshape(-1, 1, 2),
        target_points.reshape(-1, 1, 2),
        method=cv2.RANSAC,
        ransacReprojThreshold=4,
        maxIters=5000,
        confidence=0.995,
        refineIters=10,
    )
    if opencv_matrix is not None:
        scale = float(np.hypot(opencv_matrix[0, 0], opencv_matrix[1, 0]))
        angle = math.atan2(opencv_matrix[1, 0], opencv_matrix[0, 0])
        if 0.25 <= scale <= 1.25 and abs(angle) <= 0.12:
            count = int(inlier_mask.sum()) if inlier_mask is not None else 0
            predicted = source_points @ opencv_matrix[:, :2].T + opencv_matrix[:, 2]
            errors = np.linalg.norm(predicted - target_points, axis=1)
            candidates.append(
                {
                    "score": round(count / max(1, len(matches)), 4),
                    "inliers": count,
                    "mean_error": round(float(errors[inlier_mask].mean()), 3)
                    if count
                    else 999,
                    "scale": round(scale, 6),
                    "angle_degrees": round(math.degrees(angle), 3),
                    "matrix": opencv_matrix.tolist(),
                    "method": "sift_ransac",
                }
            )
    constrained = _hypothesis(
        source_points,
        target_points,
        source,
        (target.shape[1], target.shape[0]),
    )
    if constrained:
        candidates.append(constrained)
    if not candidates:
        return {
            "status": "uncertain",
            "version": VERSION,
            "reason": "no_geometrically_valid_match",
            "matches": len(matches),
        }
    best = max(
        candidates,
        key=lambda item: (item["inliers"], -item["mean_error"], item["score"]),
    )
    if best["inliers"] < 9 or best["score"] < MIN_MATCH_SCORE or best["mean_error"] > 4:
        return {
            **best,
            "status": "uncertain",
            "version": VERSION,
            "reason": "weak_inlier_support",
            "matches": len(matches),
        }
    if analysis_scale < 1.0:
        full_matrix = np.asarray(best["matrix"], dtype=np.float32)
        full_matrix[:, 2] /= analysis_scale
        best["matrix"] = full_matrix.tolist()
        best["translation"] = [
            round(float(full_matrix[0, 2]), 3),
            round(float(full_matrix[1, 2]), 3),
        ]
    return {
        **best,
        "status": "estimated",
        "version": VERSION,
        "matches": len(matches),
        "semantic_pose_verified": False,
    }


def apply(product_path, result_path, output_path=None, report_path=None):
    result_path = Path(result_path)
    estimate_result = estimate(product_path, result_path)
    if estimate_result.get("status") != "estimated":
        return estimate_result

    source = _load_product(product_path)
    generated = cv2.imdecode(
        np.frombuffer(result_path.read_bytes(), dtype=np.uint8),
        cv2.IMREAD_COLOR,
    )
    height, width = generated.shape[:2]
    matrix = np.asarray(estimate_result["matrix"], dtype=np.float32)
    warped = cv2.warpAffine(
        source,
        matrix,
        (width, height),
        flags=cv2.INTER_LANCZOS4,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0, 0),
    )
    alpha = warped[:, :, 3].astype(np.float32) / 255.0
    interior = np.clip((alpha - 0.72) / 0.28, 0, 1)
    interior = cv2.erode(interior, np.ones((3, 3), np.uint8), iterations=1)
    interior = cv2.GaussianBlur(interior, (3, 3), 0.7)
    blended = (
        generated.astype(np.float32) * (1 - interior[:, :, None])
        + warped[:, :, :3].astype(np.float32) * interior[:, :, None]
    )
    output_path = Path(output_path or result_path.with_name("result-texture-locked.jpg"))
    ok, encoded = cv2.imencode(
        output_path.suffix or ".jpg",
        np.clip(blended, 0, 255).astype(np.uint8),
        [cv2.IMWRITE_JPEG_QUALITY, 96],
    )
    if not ok:
        raise ValueError("纹理修复图片编码失败")
    output_path.write_bytes(encoded.tobytes())
    report = {
        **estimate_result,
        "status": "applied",
        "output": str(output_path),
        "replaced_fraction": round(float((interior > 0.5).mean()), 6),
    }
    if report_path:
        Path(report_path).write_text(
            __import__("json").dumps(report, ensure_ascii=False, indent=2), "utf-8"
        )
    return report
