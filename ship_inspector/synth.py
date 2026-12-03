from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .constants import (
    CLASS_CN,
    CLASSES,
    DEFAULT_CALIBRATION_COUNT,
    DEFAULT_HEIGHT,
    DEFAULT_IMAGE_COUNT,
    DEFAULT_SEED,
    DEFAULT_WIDTH,
    SCHEMA_VERSION,
)
from .util import BusinessError, ensure_dir, write_json, write_png


def _clip_box(box: tuple[float, float, float, float], width: int, height: int) -> list[int]:
    x1, y1, x2, y2 = box
    cx1 = int(math.floor(max(0.0, x1)))
    cy1 = int(math.floor(max(0.0, y1)))
    cx2 = int(math.ceil(min(float(width), x2)))
    cy2 = int(math.ceil(min(float(height), y2)))
    if cx2 <= cx1:
        cx2 = min(width, cx1 + 1)
    if cy2 <= cy1:
        cy2 = min(height, cy1 + 1)
    return [cx1, cy1, cx2, cy2]


def _ellipse_mask(
    width: int,
    height: int,
    center_x: float,
    center_y: float,
    radius_x: float,
    radius_y: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, list[int]]:
    yy, xx = np.mgrid[0:height, 0:width]
    angle = rng.uniform(0.0, math.pi)
    cosine = math.cos(angle)
    sine = math.sin(angle)
    shifted_x = xx - center_x
    shifted_y = yy - center_y
    rotated_x = shifted_x * cosine + shifted_y * sine
    rotated_y = -shifted_x * sine + shifted_y * cosine
    radius_x = max(1.0, radius_x)
    radius_y = max(1.0, radius_y)
    distance = (rotated_x / radius_x) ** 2 + (rotated_y / radius_y) ** 2
    noise = rng.normal(0.0, 0.16, size=(height, width))
    mask = distance <= 1.0 + noise
    ys, xs = np.nonzero(mask)
    if len(xs) < 4:
        return mask, _clip_box(
            (center_x - 1, center_y - 1, center_x + 2, center_y + 2), width, height
        )
    box = _clip_box(
        (
            float(xs.min()),
            float(ys.min()),
            float(xs.max() + 1),
            float(ys.max() + 1),
        ),
        width,
        height,
    )
    return mask, box


def _paint_region(
    image: np.ndarray,
    mask: np.ndarray,
    color: np.ndarray,
    rng: np.random.Generator,
    roughness: float = 0.04,
) -> None:
    variation = rng.normal(0.0, roughness, size=mask.shape)
    shade = np.clip(1.0 + variation, 0.55, 1.35)
    selected = image[mask]
    tinted = color[None, :] * shade[mask, None]
    image[mask] = np.clip(tinted, 0.0, 1.0)
    if selected.size:
        return


def _draw_rust(
    image: np.ndarray,
    rng: np.random.Generator,
    center_x: float,
    center_y: float,
    radius: float,
    severity: int,
) -> tuple[list[int], list[str]]:
    height, width, _ = image.shape
    radius_y = radius * rng.uniform(0.65, 1.05)
    mask, box = _ellipse_mask(
        width, height, center_x, center_y, radius, radius_y, rng
    )
    palettes = {
        1: np.array([0.44, 0.29, 0.20]),
        2: np.array([0.37, 0.18, 0.10]),
        3: np.array([0.23, 0.08, 0.04]),
    }
    _paint_region(image, mask, palettes[severity], rng, roughness=0.075)
    inner_noise = rng.random(size=mask.shape) < (0.10 + 0.07 * severity)
    inner_mask = mask & inner_noise
    image[inner_mask] = np.clip(
        image[inner_mask] * np.array([0.72, 0.66, 0.62]), 0.0, 1.0
    )
    return box, []


def _draw_coating_spall(
    image: np.ndarray,
    rng: np.random.Generator,
    center_x: float,
    center_y: float,
    radius: float,
    severity: int,
) -> tuple[list[int], list[str]]:
    height, width, _ = image.shape
    mask, box = _ellipse_mask(
        width,
        height,
        center_x,
        center_y,
        radius,
        radius * rng.uniform(0.55, 0.95),
        rng,
    )
    palette = {
        1: np.array([0.55, 0.57, 0.59]),
        2: np.array([0.66, 0.68, 0.69]),
        3: np.array([0.78, 0.79, 0.80]),
    }[severity]
    _paint_region(image, mask, palette, rng, roughness=0.055)
    edge = rng.random(size=mask.shape) < 0.13
    edge_mask = mask & edge
    image[edge_mask] = np.clip(
        image[edge_mask] * np.array([0.60, 0.62, 0.64]), 0.0, 1.0
    )
    return box, []


def _draw_weld_bead(
    image: np.ndarray,
    rng: np.random.Generator,
    center_x: float,
    center_y: float,
    radius: float,
) -> tuple[list[int], list[str]]:
    height, width, _ = image.shape
    mask, box = _ellipse_mask(
        width,
        height,
        center_x,
        center_y,
        radius * rng.uniform(0.65, 1.0),
        radius * rng.uniform(0.45, 0.75),
        rng,
    )
    _paint_region(
        image, mask, np.array([0.17, 0.18, 0.17]), rng, roughness=0.055
    )
    shine = rng.random(size=mask.shape) < 0.20
    shine_mask = mask & shine
    image[shine_mask] = np.clip(
        image[shine_mask] * np.array([1.30, 1.25, 1.20]), 0.0, 1.0
    )
    return box, []


def _apply_shadow(
    image: np.ndarray,
    rng: np.random.Generator,
    center_x: float,
    width_px: float,
    slope: float,
    depth: float,
    tint: tuple[float, float, float],
) -> None:
    height, image_width, _ = image.shape
    yy, xx = np.mgrid[0:height, 0:image_width]
    center_line = center_x + slope * (yy - height / 2.0)
    distance = np.abs(xx - center_line)
    soft_width = max(2.0, width_px / 2.0)
    profile = np.clip(1.0 - distance / soft_width, 0.0, 1.0)
    profile = profile**1.4
    factor = 1.0 - depth * profile
    image[..., 0] *= factor * tint[0]
    image[..., 1] *= factor * tint[1]
    image[..., 2] *= factor * tint[2]


def _safe_position(
    rng: np.random.Generator,
    occupied: list[list[int]],
    width: int,
    height: int,
    radius: float,
    x_low: float,
    x_high: float,
    y_low: float,
    y_high: float,
) -> tuple[float, float]:
    minimum_gap = radius * 0.8
    for _ in range(80):
        cx = float(rng.uniform(x_low, x_high))
        cy = float(rng.uniform(y_low, y_high))
        candidate = [cx - radius, cy - radius, cx + radius, cy + radius]
        if all(
            candidate[2] + minimum_gap < existing[0]
            or candidate[0] - minimum_gap > existing[2]
            or candidate[3] + minimum_gap < existing[1]
            or candidate[1] - minimum_gap > existing[3]
            for existing in occupied
        ):
            return cx, cy
        if all(
            candidate[3] + minimum_gap < existing[1]
            or candidate[1] - minimum_gap > existing[3]
            for existing in occupied
        ):
            return cx, cy
    return (
        float(rng.uniform(x_low, x_high)),
        float(rng.uniform(y_low, y_high)),
    )


def _render_scene(
    rng: np.random.Generator,
    width: int,
    height: int,
    image_index: int,
) -> tuple[np.ndarray, list[dict[str, Any]], list[str]]:
    yy, xx = np.mgrid[0:height, 0:width]
    base = np.zeros((height, width, 3), dtype=np.float32)
    base[..., 0] = 0.40 + 0.018 * (xx / max(1, width - 1))
    base[..., 1] = 0.46 + 0.015 * (xx / max(1, width - 1))
    base[..., 2] = 0.49 + 0.012 * (xx / max(1, width - 1))
    base += rng.normal(0.0, 0.008, size=base.shape).astype(np.float32)

    weld_x = float(width * rng.uniform(0.46, 0.54))
    weld_half = float(rng.uniform(8.0, 11.0))
    weld_distance = np.abs(xx - weld_x)
    weld_mask = weld_distance <= weld_half
    weld_profile = 0.045 + 0.018 * np.cos(
        (weld_distance / max(weld_half, 1.0)) * math.pi
    )
    for channel in range(3):
        base[..., channel][weld_mask] -= weld_profile[weld_mask]
    ripple = 0.012 * np.sin(yy * 0.7 + rng.uniform(0.0, 6.0))
    base[..., 1][weld_mask] += ripple[weld_mask]
    edge_highlight = (weld_distance > weld_half - 1.2) & (weld_distance <= weld_half)
    base[edge_highlight] += 0.035
    base = np.clip(base, 0.0, 1.0)

    annotations: list[dict[str, Any]] = []
    occupied: list[list[int]] = []
    tags: list[str] = []
    edge_flag = image_index % 3 == 0
    shadow_over_flag = image_index % 2 == 0
    tiny_flag = image_index % 5 == 0

    rust_radius = float(rng.uniform(8.0, 14.0))
    if edge_flag:
        side = -1.0 if rng.random() < 0.5 else 1.0
        rust1_center = (
            weld_x + side * (weld_half - 1.0),
            float(rng.uniform(30.0, height - 30.0)),
        )
        tags.append("rust_on_weld_edge")
    else:
        rust1_center = _safe_position(
            rng,
            occupied,
            width,
            height,
            rust_radius,
            20.0,
            width - 20.0,
            24.0,
            height - 24.0,
        )
    rust1_box, _ = _draw_rust(
        base, rng, rust1_center[0], rust1_center[1], rust_radius, int(rng.integers(2, 4))
    )
    rust1_flags = ["edge_weld"] if edge_flag else []
    annotations.append(
        {
            "class": "rust",
            "class_cn": CLASS_CN["rust"],
            "bbox": rust1_box,
            "severity": int(rng.integers(2, 4)),
            "flags": rust1_flags,
        }
    )
    occupied.append(rust1_box)

    secondary_radius = float(rng.uniform(2.0, 3.2) if tiny_flag else rng.uniform(6.0, 11.0))
    if tiny_flag:
        tags.append("tiny_rust")
    rust2_center = _safe_position(
        rng,
        occupied,
        width,
        height,
        secondary_radius,
        16.0,
        width - 16.0,
        20.0,
        height - 20.0,
    )
    rust2_box, _ = _draw_rust(
        base, rng, rust2_center[0], rust2_center[1], secondary_radius, int(rng.integers(1, 4))
    )
    rust2_flags = ["tiny"] if tiny_flag else []
    annotations.append(
        {
            "class": "rust",
            "class_cn": CLASS_CN["rust"],
            "bbox": rust2_box,
            "severity": int(rng.integers(1, 4)),
            "flags": rust2_flags,
        }
    )
    occupied.append(rust2_box)

    spall_radius = float(rng.uniform(7.0, 12.0))
    spall_center = _safe_position(
        rng, occupied, width, height, spall_radius, 22.0, width - 22.0, 22.0, height - 22.0
    )
    spall_box, _ = _draw_coating_spall(
        base, rng, spall_center[0], spall_center[1], spall_radius, int(rng.integers(1, 4))
    )
    annotations.append(
        {
            "class": "coating_spall",
            "class_cn": CLASS_CN["coating_spall"],
            "bbox": spall_box,
            "severity": int(rng.integers(1, 4)),
            "flags": [],
        }
    )
    occupied.append(spall_box)

    bead_center_y = float(rng.uniform(30.0, height - 30.0))
    bead_box, _ = _draw_weld_bead(
        base, rng, weld_x + float(rng.uniform(-2.0, 2.0)), bead_center_y, float(rng.uniform(5.0, 9.0))
    )
    annotations.append(
        {
            "class": "weld_bead",
            "class_cn": CLASS_CN["weld_bead"],
            "bbox": bead_box,
            "severity": int(rng.integers(1, 3)),
            "flags": [],
        }
    )
    occupied.append(bead_box)

    if shadow_over_flag:
        shadow_center = rust1_center[0] + rng.uniform(-8.0, 8.0)
        _apply_shadow(
            base,
            rng,
            shadow_center,
            float(rng.uniform(18.0, 32.0)),
            float(rng.uniform(-0.12, 0.12)),
            float(rng.uniform(0.25, 0.45)),
            (0.92, 0.92, 1.02),
        )
        tags.append("shadow_over_rust")
        annotations[0]["flags"].append("shadow_over")

    standalone_width = float(rng.uniform(6.0, 12.0))
    standalone_slope = float(rng.uniform(-0.35, 0.35))
    standalone_x = float(rng.uniform(18.0, width - 18.0))
    best_x = standalone_x
    best_slope = standalone_slope
    best_clearance = -1e9
    for _ in range(80):
        trial_x = float(rng.uniform(18.0, width - 18.0))
        trial_slope = float(rng.uniform(-0.35, 0.35))
        minimum_clearance = 1e9
        for annotation in annotations:
            box = annotation["bbox"]
            defect_center_x = (box[0] + box[2]) / 2.0
            defect_center_y = (box[1] + box[3]) / 2.0
            shadow_center_at_defect = trial_x + trial_slope * (
                defect_center_y - height / 2.0
            )
            clearance = (
                abs(defect_center_x - shadow_center_at_defect)
                - standalone_width / 2.0
                - (box[2] - box[0]) / 2.0
            )
            minimum_clearance = min(minimum_clearance, clearance)
        if minimum_clearance >= 24.0:
            standalone_x = trial_x
            standalone_slope = trial_slope
            break
        if minimum_clearance > best_clearance:
            best_clearance = minimum_clearance
            best_x = trial_x
            best_slope = trial_slope
    else:
        standalone_x = best_x
        standalone_slope = best_slope
    _apply_shadow(
        base,
        rng,
        standalone_x,
        standalone_width,
        standalone_slope,
        float(rng.uniform(0.20, 0.42)),
        (1.05, 0.93, 0.90),
    )
    tags.append("shadow_stripes")

    base += rng.normal(0.0, 0.010, size=base.shape).astype(np.float32)
    base = np.clip(base, 0.0, 1.0)
    return (base * 255.0).round().astype(np.uint8), annotations, tags


def generate_dataset(
    synth_dir: str | Path,
    split_dir: str | Path,
    seed: int = DEFAULT_SEED,
    image_count: int = DEFAULT_IMAGE_COUNT,
    calibration_count: int = DEFAULT_CALIBRATION_COUNT,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> dict[str, Any]:
    if image_count < 2:
        raise BusinessError("合成图像数量至少为 2")
    if calibration_count < 1 or calibration_count >= image_count:
        raise BusinessError("校准集图像数必须大于 0 且小于总图像数")
    if width < 96 or height < 96:
        raise BusinessError("图像尺寸至少为 96×96")
    test_count = image_count - calibration_count
    if test_count < 1:
        raise BusinessError("测试集图像数必须大于 0")

    output_root = Path(synth_dir)
    image_dir = ensure_dir(output_root / "images")
    label_dir = ensure_dir(output_root / "labels")
    split_root = ensure_dir(split_dir)
    rng = np.random.Generator(np.random.PCG64(seed))

    records: list[dict[str, Any]] = []
    for image_index in range(image_count):
        image_rng = np.random.Generator(np.random.PCG64(seed + image_index * 7919))
        image, annotations, tags = _render_scene(image_rng, width, height, image_index)
        image_id = f"seg-{image_index + 1:04d}"
        segment = f"SEG-{image_index + 1:04d}"
        image_relative = f"images/{image_id}.png"
        label_relative = f"labels/{image_id}.json"
        image_path = image_dir / f"{image_id}.png"
        label_path = label_dir / f"{image_id}.json"
        write_png(image_path, image)
        label_payload = {
            "image_id": image_id,
            "voyage": "VOYAGE-2026",
            "segment": segment,
            "width": width,
            "height": height,
            "degradation_tags": tags,
            "annotations": [
                {
                    "annotation_id": f"{image_id}-a{annotation_index + 1:02d}",
                    **annotation,
                }
                for annotation_index, annotation in enumerate(annotations)
            ],
        }
        write_json(label_path, label_payload)
        records.append(
            {
                "image_id": image_id,
                "voyage": "VOYAGE-2026",
                "segment": segment,
                "image_path": image_relative,
                "label_path": label_relative,
                "width": width,
                "height": height,
                "degradation_tags": tags,
                "annotation_count": len(annotations),
            }
        )

    permutation = rng.permutation(image_count)
    calibration_ids = sorted(
        records[int(index)]["image_id"] for index in permutation[:calibration_count]
    )
    test_ids = sorted(
        records[int(index)]["image_id"] for index in permutation[calibration_count:]
    )
    if set(calibration_ids) & set(test_ids):
        raise BusinessError("校准集与测试集发生重叠")

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "artifact": "synthetic_hull_sections",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "seed": seed,
        "image_size": {"width": width, "height": height},
        "classes": list(CLASSES),
        "class_cn": CLASS_CN,
        "image_count": image_count,
        "images": records,
    }
    split_payload = {
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "calibration_image_ids": calibration_ids,
        "test_image_ids": test_ids,
        "overlap": sorted(set(calibration_ids) & set(test_ids)),
    }
    write_json(output_root / "manifest.json", manifest)
    write_json(split_root / "split.json", split_payload)
    write_json(
        split_root / "dataset.json",
        {
            "schema_version": SCHEMA_VERSION,
            "manifest": str((output_root / "manifest.json").resolve()),
            "split": str((split_root / "split.json").resolve()),
        },
    )
    return {
        "manifest": str(output_root / "manifest.json"),
        "split": str(split_root / "split.json"),
        "calibration_images": calibration_ids,
        "test_images": test_ids,
    }
