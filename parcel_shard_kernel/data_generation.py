from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

from . import DEFAULT_ROUTE_COUNT
from .utils import ensure_dir, sha256_file, write_json

ROUTE_COLORS: tuple[tuple[int, int, int], ...] = (
    (214, 45, 45),
    (38, 92, 220),
    (24, 158, 86),
    (238, 145, 18),
    (139, 62, 205),
    (0, 166, 188),
)

ASPECT_RATIOS: tuple[float, ...] = (1.0, 1.25, 1.5, 2.0, 3.0)
SHANGHAI_TZ = timezone(timedelta(hours=8))
BASE_TIME = datetime(2026, 12, 9, 8, 0, 0, tzinfo=SHANGHAI_TZ)


def _draw_rectangle(
    image: np.ndarray,
    y0: int,
    y1: int,
    x0: int,
    x1: int,
    color: tuple[int, int, int],
    alpha: float = 1.0,
) -> None:
    height, width = image.shape[1], image.shape[2]
    y0, y1 = max(0, y0), min(height, y1)
    x0, x1 = max(0, x0), min(width, x1)
    if y1 <= y0 or x1 <= x0:
        return
    patch = image[:, y0:y1, x0:x1].astype(np.float32)
    target = np.asarray(color, dtype=np.float32).reshape(3, 1, 1)
    blended = patch * (1.0 - alpha) + target * alpha
    image[:, y0:y1, x0:x1] = np.clip(blended, 0, 255).astype(np.uint8)


def make_parcel_image(
    rng: np.random.Generator,
    route_label: int,
    aspect_ratio: float,
    orientation_vertical_long: bool,
) -> np.ndarray:
    """Create a deterministic synthetic parcel image with route cues."""
    long_side = 96
    short_side = max(24, int(round(long_side / aspect_ratio)))
    if orientation_vertical_long:
        height, width = long_side, short_side
    else:
        height, width = short_side, long_side

    background = np.full((3, height, width), 236, dtype=np.int16)
    background += rng.integers(-7, 8, size=(3, height, width), dtype=np.int16)
    image = np.clip(background, 0, 255).astype(np.uint8)

    margin_y = max(2, height // 10)
    margin_x = max(2, width // 10)
    parcel_y0 = int(rng.integers(margin_y, max(margin_y + 1, height // 4)))
    parcel_y1 = int(rng.integers(max(parcel_y0 + 5, int(height * 0.72)), height - margin_y + 1))
    parcel_x0 = int(rng.integers(margin_x, max(margin_x + 1, width // 5)))
    parcel_x1 = int(rng.integers(max(parcel_x0 + 5, int(width * 0.78)), width - margin_x + 1))
    _draw_rectangle(image, parcel_y0, parcel_y1, parcel_x0, parcel_x1, (181, 126, 78), 0.84)
    _draw_rectangle(image, parcel_y0, parcel_y0 + 2, parcel_x0, parcel_x1, (92, 60, 35))
    _draw_rectangle(image, parcel_y1 - 2, parcel_y1, parcel_x0, parcel_x1, (92, 60, 35))
    _draw_rectangle(image, parcel_y0, parcel_y1, parcel_x0, parcel_x0 + 2, (92, 60, 35))
    _draw_rectangle(image, parcel_y0, parcel_y1, parcel_x1 - 2, parcel_x1, (92, 60, 35))

    stripe_height = max(4, int(round(min(height, width) * 0.14)))
    route_color = ROUTE_COLORS[route_label % len(ROUTE_COLORS)]
    _draw_rectangle(image, 0, stripe_height, 0, width, route_color, 1.0)
    _draw_rectangle(image, stripe_height, min(height, stripe_height + 2), 0, width, (248, 248, 248), 1.0)

    marker_size = max(2, stripe_height - 2)
    marker_step = max(3, width // (route_label + 3))
    for marker_index in range(route_label + 1):
        marker_x = 3 + marker_index * marker_step
        _draw_rectangle(
            image,
            max(0, stripe_height // 2 - marker_size // 2),
            max(1, stripe_height // 2 + marker_size // 2),
            marker_x,
            min(width, marker_x + marker_size),
            (255, 255, 255),
            1.0,
        )

    panel_height = max(6, min(height // 4, 18))
    panel_width = max(16, width - 8)
    panel_x0 = (width - panel_width) // 2
    panel_y1 = height - 3
    panel_y0 = max(stripe_height + 4, panel_y1 - panel_height)
    _draw_rectangle(image, panel_y0, panel_y1, panel_x0, panel_x0 + panel_width, (250, 250, 250), 1.0)

    cursor_x = panel_x0 + 2
    while cursor_x < panel_x0 + panel_width - 2:
        bar_width = int(rng.choice((1, 1, 2, 2, 3)))
        if rng.random() < 0.68:
            _draw_rectangle(
                image,
                panel_y0 + 2,
                max(panel_y0 + 3, panel_y1 - 2),
                cursor_x,
                min(panel_x0 + panel_width - 1, cursor_x + bar_width),
                (18, 18, 18),
                1.0,
            )
        cursor_x += bar_width + int(rng.choice((1, 1, 2)))

    return np.ascontiguousarray(image)


def generate_batch(
    root: str | Path,
    batch_name: str,
    sample_count: int,
    seed: int,
    route_count: int = DEFAULT_ROUTE_COUNT,
) -> dict[str, Any]:
    root = Path(root)
    batch_dir = ensure_dir(root / "data" / batch_name)
    image_dir = ensure_dir(batch_dir / "images")
    rng = np.random.default_rng(seed)
    delivery_permutation = rng.permutation(sample_count)

    samples: list[dict[str, Any]] = []
    for index in range(sample_count):
        sample_id = f"{batch_name.upper().replace('-', '_')}-{index:05d}"
        barcode = f"BC-{seed % 100000:05d}-{index:06d}"
        route_label = int(rng.integers(0, route_count))
        aspect_ratio = float(ASPECT_RATIOS[index % len(ASPECT_RATIOS)])
        vertical_long = bool(index % 2)
        image = make_parcel_image(rng, route_label, aspect_ratio, vertical_long)
        image_name = f"{sample_id}.npy"
        image_path = image_dir / image_name
        np.save(image_path, image, allow_pickle=False)

        collected_at = BASE_TIME + timedelta(seconds=13 * index)
        samples.append(
            {
                "sample_id": sample_id,
                "barcode": barcode,
                "route_label": route_label,
                "collected_at": collected_at.isoformat(),
                "delivery_order": int(delivery_permutation[index]) + 1,
                "aspect_ratio": aspect_ratio,
                "aspect_bucket": f"{aspect_ratio:.2f}",
                "width": int(image.shape[2]),
                "height": int(image.shape[1]),
                "orientation": "vertical_long" if vertical_long else "horizontal_long",
                "image": f"images/{image_name}",
                "image_sha256": sha256_file(image_path),
            }
        )

    manifest = {
        "schema_version": "parcel-batch-manifest/1",
        "batch_id": batch_name,
        "seed": seed,
        "route_count": route_count,
        "sample_count": sample_count,
        "image_format": "numpy-chw-uint8",
        "target_size": 64,
        "samples": samples,
    }
    write_json(batch_dir / "manifest.json", manifest)
    return manifest


def prepare_workspace(
    root: str | Path,
    base_samples: int = 256,
    scale_factor: int = 4,
    seed: int = 20261209,
    route_count: int = DEFAULT_ROUTE_COUNT,
) -> dict[str, Any]:
    from .model_train import ensure_model_and_shards

    root = Path(root)
    base_manifest = generate_batch(root, "base", base_samples, seed, route_count)
    scaled_count = base_samples * scale_factor
    scaled_manifest = generate_batch(root, "scaled", scaled_count, seed + 1009, route_count)
    calibration_samples = max(512, base_samples * 2)
    calibration_manifest = generate_batch(
        root,
        "calibration",
        calibration_samples,
        seed + 5001,
        route_count,
    )
    model_info, declarations = ensure_model_and_shards(root, calibration_manifest, seed=seed + 77)
    summary = {
        "root": str(root),
        "base_samples": base_manifest["sample_count"],
        "scaled_samples": scaled_manifest["sample_count"],
        "calibration_samples": calibration_manifest["sample_count"],
        "scale_factor": scale_factor,
        "seed": seed,
        "model": model_info,
        "shard_counts": sorted(declarations),
    }
    write_json(root / "prepare_summary.json", summary)
    return summary
