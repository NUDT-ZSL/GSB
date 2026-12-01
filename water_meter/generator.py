"""Deterministic synthetic dataset generator.

The generator intentionally avoids external image/data dependencies.  It emits
small dial images, crop annotations, an imbalanced character training set,
hourly usage series, a meter ledger, and ground truth used only for evaluation.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

import numpy as np


_DIGIT_PATTERNS: dict[int, tuple[str, ...]] = {
    0: ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    1: ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    2: ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    3: ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    4: ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    5: ("11111", "10000", "10000", "11110", "00001", "00001", "11110"),
    6: ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    7: ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    8: ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    9: ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
}

_MODELS: tuple[dict[str, Any], ...] = (
    {
        "model": "LXS-15",
        "n_digits": 5,
        "resolution": 1,
        "max_flow": 3.0,
        "noise_scale": 0.075,
    },
    {
        "model": "LXS-20",
        "n_digits": 5,
        "resolution": 1,
        "max_flow": 5.0,
        "noise_scale": 0.085,
    },
    {
        "model": "LXS-25",
        "n_digits": 5,
        "resolution": 1,
        "max_flow": 7.0,
        "noise_scale": 0.070,
    },
)

_LOCATIONS: tuple[str, ...] = (
    "1号楼2单元西侧表井",
    "2号楼1单元东侧表井",
    "3号楼负一层表房",
    "5号楼2单元管道井",
    "7号楼1单元表箱",
    "9号楼地下车库表房",
    "12号楼1单元西侧表井",
    "15号楼2单元表箱",
)


def _json_dump(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def _resize_nearest(image: np.ndarray, height: int, width: int) -> np.ndarray:
    src_h, src_w = image.shape
    rows = np.minimum((np.arange(height) * src_h / height).astype(int), src_h - 1)
    cols = np.minimum((np.arange(width) * src_w / width).astype(int), src_w - 1)
    return image[rows[:, None], cols[None, :]]


def _box_blur(image: np.ndarray) -> np.ndarray:
    padded = np.pad(image, 1, mode="edge")
    total = np.zeros_like(image, dtype=np.float64)
    for dy in range(3):
        for dx in range(3):
            total += padded[dy : dy + image.shape[0], dx : dx + image.shape[1]]
    return total / 9.0


def _digit_mask(
    label: int,
    height: int,
    width: int,
    rng: np.random.Generator,
    *,
    blend_label: int | None = None,
    blend_weight: float = 0.0,
) -> np.ndarray:
    def raw_mask(digit: int) -> np.ndarray:
        pattern = np.array(
            [[float(ch) for ch in row] for row in _DIGIT_PATTERNS[digit]],
            dtype=np.float64,
        )
        mask = _resize_nearest(pattern, height, width)
        dx = int(rng.integers(-2, 3))
        dy = int(rng.integers(-2, 3))
        shear = float(rng.uniform(-0.11, 0.11))
        shifted = np.zeros_like(mask)
        for row in range(height):
            offset = int(round(dx + shear * (row - height / 2.0)))
            start = max(0, offset)
            stop = min(width, width + offset)
            if start < stop:
                shifted[row, start:stop] = mask[row, start - offset : stop - offset]
        shifted = np.roll(shifted, dy, axis=0)
        if bool(rng.integers(0, 2)):
            padded = np.pad(shifted, 1, mode="constant")
            shifted = np.maximum.reduce(
                [
                    padded[0:height, 0:width],
                    padded[0:height, 1 : width + 1],
                    padded[0:height, 2 : width + 2],
                    padded[1 : height + 1, 0:width],
                    padded[1 : height + 1, 1 : width + 1],
                    padded[1 : height + 1, 2 : width + 2],
                ]
            )
        return shifted

    primary = raw_mask(label)
    if blend_label is None or blend_weight <= 0.0:
        return primary
    secondary = raw_mask(blend_label)
    return np.clip((1.0 - blend_weight) * primary + blend_weight * secondary, 0.0, 1.0)


def _make_crop(
    label: int,
    rng: np.random.Generator,
    *,
    height: int = 40,
    width: int = 30,
    blend_label: int | None = None,
    blend_weight: float = 0.0,
    severe: bool = False,
) -> np.ndarray:
    mask = _digit_mask(
        label,
        height,
        width,
        rng,
        blend_label=blend_label,
        blend_weight=blend_weight,
    )
    contrast = float(rng.uniform(0.42, 0.92))
    if severe:
        contrast = float(rng.uniform(0.18, 0.34))
    ink_level = float(rng.uniform(20.0, 75.0))
    paper_level = float(rng.uniform(185.0, 245.0))
    image = paper_level - contrast * (paper_level - ink_level) * mask

    yy, xx = np.mgrid[0:height, 0:width]
    illumination = (
        float(rng.uniform(-10.0, 10.0))
        + float(rng.uniform(-0.24, 0.24)) * (xx - width / 2.0)
        + float(rng.uniform(-0.22, 0.22)) * (yy - height / 2.0)
    )
    if bool(rng.integers(0, 2)):
        stripe = np.exp(
            -0.5
            * (
                (xx - float(rng.uniform(0.0, width)))
                / float(rng.uniform(2.0, 7.0))
            )
            ** 2
        )
        illumination += float(rng.uniform(20.0, 75.0)) * stripe
    image = image + illumination

    dirt_count = int(rng.integers(1, 5 if severe else 3))
    for _ in range(dirt_count):
        cx = float(rng.uniform(0.0, width))
        cy = float(rng.uniform(0.0, height))
        sx = float(rng.uniform(1.5, 6.0))
        sy = float(rng.uniform(1.5, 6.0))
        blob = np.exp(-0.5 * (((xx - cx) / sx) ** 2 + ((yy - cy) / sy) ** 2))
        image += float(rng.uniform(-75.0, 35.0)) * blob

    if severe:
        image = _box_blur(image)
        image += rng.normal(0.0, 18.0, size=image.shape)
    else:
        image += rng.normal(0.0, float(rng.uniform(1.0, 5.0)), size=image.shape)
    return np.clip(image, 0.0, 255.0)


def _make_training_image(
    label: int, rng: np.random.Generator
) -> tuple[np.ndarray, list[int]]:
    canvas_h, canvas_w = 52, 44
    bbox = [7, 6, 30, 40]
    canvas = rng.integers(196, 236, size=(canvas_h, canvas_w), dtype=np.uint8).astype(
        np.float64
    )
    crop = _make_crop(label, rng)
    x, y, w, h = bbox
    canvas[y : y + h, x : x + w] = crop
    return np.clip(canvas, 0.0, 255.0).astype(np.uint8), bbox


def _make_dial_image(
    digits: str,
    rng: np.random.Generator,
    *,
    contaminated_positions: Iterable[int] = (),
    blended_labels: dict[int, int] | None = None,
) -> tuple[np.ndarray, list[list[int]]]:
    canvas_h, canvas_w = 64, 192
    yy, xx = np.mgrid[0:canvas_h, 0:canvas_w]
    base = 218.0
    illumination = (
        float(rng.uniform(-7.0, 7.0))
        + float(rng.uniform(-0.10, 0.10)) * (xx - canvas_w / 2.0)
        + float(rng.uniform(-0.08, 0.08)) * (yy - canvas_h / 2.0)
    )
    canvas = base + illumination
    for _ in range(int(rng.integers(2, 5))):
        cx = float(rng.uniform(0.0, canvas_w))
        cy = float(rng.uniform(0.0, canvas_h))
        sx = float(rng.uniform(4.0, 18.0))
        sy = float(rng.uniform(2.0, 8.0))
        blob = np.exp(-0.5 * (((xx - cx) / sx) ** 2 + ((yy - cy) / sy) ** 2))
        canvas += float(rng.uniform(-28.0, 18.0)) * blob
    if bool(rng.integers(0, 2)):
        stripe = np.exp(
            -0.5
            * (
                (xx - float(rng.uniform(0.0, canvas_w)))
                / float(rng.uniform(5.0, 16.0))
            )
            ** 2
        )
        canvas += float(rng.uniform(15.0, 50.0)) * stripe

    contaminated = set(contaminated_positions)
    blends = blended_labels or {}
    boxes: list[list[int]] = []
    for position, digit_char in enumerate(digits):
        x = 9 + position * 36
        y = 12
        w = 30
        h = 40
        boxes.append([x, y, w, h])
        crop = _make_crop(
            int(digit_char),
            rng,
            blend_label=blends.get(position),
            blend_weight=0.52 if position in contaminated else 0.0,
            severe=position in contaminated,
        )
        canvas[y : y + h, x : x + w] = crop
    return np.clip(canvas, 0.0, 255.0).astype(np.uint8), boxes


def _class_counts(seed: int, total: int = 720) -> np.ndarray:
    weights = np.array([0.17, 0.08, 0.15, 0.05, 0.13, 0.06, 0.09, 0.04, 0.15, 0.08])
    raw = weights * total
    counts = np.floor(raw).astype(int)
    remainder = total - int(counts.sum())
    order = np.argsort(-(raw - counts), kind="stable")
    for index in range(remainder):
        counts[order[index % len(order)]] += 1
    rng = np.random.default_rng(seed + 991)
    while int(counts.min()) < 3:
        donor = int(np.argmax(counts))
        receiver = int(np.argmin(counts))
        counts[donor] -= 1
        counts[receiver] += 1
    return counts


def _meter_digits(index: int, rng: np.random.Generator, n_digits: int) -> str:
    digits = rng.integers(0, 10, size=n_digits)
    if int(digits[0]) == 0:
        digits[0] = 1 + (index % 9)
    return "".join(str(int(value)) for value in digits)


def _usage_series(
    index: int,
    model_spec: dict[str, Any],
    rng: np.random.Generator,
    n_hours: int,
    leak_start: int | None,
    leak_magnitude: float,
) -> np.ndarray:
    level = float(rng.uniform(1.15, 2.75))
    daily_amp = float(rng.uniform(0.22, 0.48))
    daily_phase = float(rng.uniform(0.0, 2.0 * math.pi))
    trend_per_day = float(rng.uniform(-0.18, 0.28))
    harmonic_amp = daily_amp * float(rng.uniform(0.18, 0.36))
    t = np.arange(n_hours, dtype=np.float64)
    mean = (
        level
        + trend_per_day * t / 24.0
        + daily_amp * np.sin(2.0 * math.pi * t / 24.0 + daily_phase)
        + harmonic_amp * np.sin(4.0 * math.pi * t / 24.0 + 0.7 * daily_phase)
    )
    noise = rng.normal(0.0, model_spec["noise_scale"], size=n_hours)
    values = mean + noise
    if leak_start is not None:
        mask = t >= leak_start
        ramp = np.clip((t - leak_start) / 12.0, 0.0, 1.0)
        values = values + leak_magnitude * ramp * mask
    return np.maximum(0.0, values)


def _fingerprint(
    train_images: np.ndarray,
    train_labels: np.ndarray,
    meter_images: np.ndarray,
    meter_labels: dict[str, str],
    usage: dict[str, np.ndarray],
    annotations: list[dict[str, Any]],
    ledger: list[dict[str, Any]],
    seed: int,
) -> str:
    digest = hashlib.sha256()
    digest.update(str(seed).encode("ascii"))
    digest.update(train_images.tobytes())
    digest.update(train_labels.astype(np.int16).tobytes())
    digest.update(meter_images.tobytes())
    digest.update(
        json.dumps(meter_labels, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    for meter_id in sorted(usage):
        digest.update(meter_id.encode("utf-8"))
        digest.update(usage[meter_id].astype("<f8").tobytes())
    digest.update(
        json.dumps(annotations, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    digest.update(
        json.dumps(ledger, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    return digest.hexdigest()


def generate_dataset(
    data_dir: str | Path,
    *,
    seed: int = 2026,
    meter_count: int = 16,
    n_hours: int = 336,
    leak_start_base: int = 250,
) -> dict[str, Any]:
    """Generate a deterministic dataset and return its metadata."""

    if meter_count < 1:
        raise ValueError("meter_count must be positive")
    if n_hours < 288:
        raise ValueError("n_hours must be at least 288 to contain a useful daily history")

    data_path = Path(data_dir)
    data_path.mkdir(parents=True, exist_ok=True)

    train_rng = np.random.default_rng(seed + 1001)
    dial_rng = np.random.default_rng(seed + 2001)
    usage_rng = np.random.default_rng(seed + 3001)

    counts = _class_counts(seed)
    train_labels = np.concatenate(
        [np.full(int(count), digit, dtype=np.int16) for digit, count in enumerate(counts)]
    )
    train_rng.shuffle(train_labels)
    train_images = np.empty((train_labels.size, 52, 44), dtype=np.uint8)
    annotations: list[dict[str, Any]] = []
    for index, label in enumerate(train_labels):
        image, bbox = _make_training_image(int(label), train_rng)
        train_images[index] = image
        annotations.append(
            {
                "sample_id": f"TRAIN-{index + 1:05d}",
                "split": "train",
                "meter_id": None,
                "position": None,
                "image_set": "train",
                "image_index": index,
                "bbox": bbox,
                "label": int(label),
            }
        )

    meter_images = np.empty((meter_count, 64, 192), dtype=np.uint8)
    ledger: list[dict[str, Any]] = []
    meter_labels: dict[str, str] = {}
    usage: dict[str, np.ndarray] = {}
    leak_events: list[dict[str, Any]] = []
    fault_meter_ids: list[str] = []
    normal_meter_ids: list[str] = []

    for index in range(meter_count):
        model_spec = _MODELS[index % len(_MODELS)]
        meter_id = f"MTR-{index + 1:04d}"
        digits = _meter_digits(index, dial_rng, int(model_spec["n_digits"]))
        meter_labels[meter_id] = digits

        is_fault = index % 7 == 4
        is_leak = index % 5 == 2
        if is_fault:
            fault_meter_ids.append(meter_id)
        elif is_leak:
            leak_events.append(
                {
                    "meter_id": meter_id,
                    "start_hour": leak_start_base + (index % 3) * 8,
                    "magnitude": round(0.38 + 0.04 * (index % 5), 4),
                }
            )
        else:
            normal_meter_ids.append(meter_id)

        contaminated_positions: tuple[int, ...] = ()
        blends: dict[int, int] = {}
        if is_fault:
            contaminated_positions = (0, 1)
            blends[0] = (int(digits[0]) + 3 + index) % 10
            blends[1] = (int(digits[1]) + 4 + index) % 10
        dial_image, boxes = _make_dial_image(
            digits,
            dial_rng,
            contaminated_positions=contaminated_positions,
            blended_labels=blends,
        )
        meter_images[index] = dial_image

        ledger.append(
            {
                "meter_id": meter_id,
                "model": model_spec["model"],
                "installation_location": _LOCATIONS[index % len(_LOCATIONS)],
                "n_digits": int(model_spec["n_digits"]),
                "resolution_l": int(model_spec["resolution"]),
                "max_flow_m3h": float(model_spec["max_flow"]),
                "noise_scale": float(model_spec["noise_scale"]),
            }
        )
        for position, bbox in enumerate(boxes):
            annotations.append(
                {
                    "sample_id": f"{meter_id}-P{position + 1}",
                    "split": "inference",
                    "meter_id": meter_id,
                    "position": position,
                    "image_set": "meter",
                    "image_index": index,
                    "bbox": bbox,
                    "label": None,
                }
            )

        leak = next((event for event in leak_events if event["meter_id"] == meter_id), None)
        leak_start = int(leak["start_hour"]) if leak else None
        leak_magnitude = float(leak["magnitude"]) if leak else 0.0
        usage[meter_id] = _usage_series(
            index,
            model_spec,
            usage_rng,
            n_hours,
            leak_start,
            leak_magnitude,
        )

    fingerprint = _fingerprint(
        train_images,
        train_labels,
        meter_images,
        meter_labels,
        usage,
        annotations,
        ledger,
        seed,
    )
    np.savez_compressed(
        data_path / "characters.npz",
        train_images=train_images,
        train_labels=train_labels,
        meter_images=meter_images,
    )

    with (data_path / "ledger.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ledger[0].keys()))
        writer.writeheader()
        writer.writerows(ledger)

    with (data_path / "usage.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["meter_id", "hour_index", "timestamp", "value_m3h"])
        start_time = datetime(2026, 11, 1, 0, 0, 0)
        for index in range(meter_count):
            meter_id = f"MTR-{index + 1:04d}"
            for hour, value in enumerate(usage[meter_id]):
                timestamp = (start_time + timedelta(hours=hour)).isoformat()
                writer.writerow(
                    [
                        meter_id,
                        hour,
                        timestamp,
                        f"{float(value):.10f}",
                    ]
                )

    _json_dump(data_path / "annotations.json", {"seed": seed, "records": annotations})
    _json_dump(
        data_path / "ground_truth.json",
        {
            "seed": seed,
            "meter_count": meter_count,
            "character_labels": meter_labels,
            "leak_events": leak_events,
            "fault_meter_ids": fault_meter_ids,
            "normal_meter_ids": normal_meter_ids,
            "training_samples": int(train_labels.size),
            "training_class_counts": {
                str(digit): int(count) for digit, count in enumerate(counts)
            },
        },
    )
    metadata = {
        "dataset_id": fingerprint,
        "seed": seed,
        "meter_count": meter_count,
        "n_hours": n_hours,
        "leak_start_base": leak_start_base,
        "training_samples": int(train_labels.size),
        "inference_characters": meter_count * 5,
        "splits": {
            "character": "train records train the classifier; inference records are scored",
            "usage": "hours [0, training_hours) fit; following hours score; horizon forecast",
        },
        "files": {
            "characters": "characters.npz",
            "annotations": "annotations.json",
            "ledger": "ledger.csv",
            "usage": "usage.csv",
            "ground_truth": "ground_truth.json",
        },
    }
    _json_dump(data_path / "meta.json", metadata)
    return metadata
