from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image


SEED = 20261203
BAND_HEIGHT = 160
BAND_WIDTH = 1600
PX_PER_M = 32.0
FRAME_WIDTH = 256
FRAME_OVERLAP = 32
PATCH_THETA = 0.24


def _smooth_axis(values: np.ndarray) -> np.ndarray:
    padded = np.pad(values, ((2, 2), (0, 0)), mode="edge")
    return (
        padded[0:-4]
        + 4.0 * padded[1:-3]
        + 6.0 * padded[2:-2]
        + 4.0 * padded[3:-1]
        + padded[4:]
    ) / 16.0


def _smooth2d(values: np.ndarray) -> np.ndarray:
    return _smooth_axis(_smooth_axis(values.T).T)


def _crack_center(columns: np.ndarray) -> np.ndarray:
    return (
        82.0
        + 14.0 * np.sin(2.0 * np.pi * columns / 510.0 + 0.35)
        + 4.0 * np.sin(2.0 * np.pi * columns / 137.0)
        + 0.004 * (columns - 820.0)
    )


def _crack_derivative(columns: np.ndarray) -> np.ndarray:
    return (
        14.0 * (2.0 * np.pi / 510.0) * np.cos(2.0 * np.pi * columns / 510.0 + 0.35)
        + 4.0 * (2.0 * np.pi / 137.0) * np.cos(2.0 * np.pi * columns / 137.0)
        + 0.004
    )


def _orientation_truth(rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    rows = np.arange(BAND_HEIGHT, dtype=np.float32)[:, None]
    cols = np.arange(BAND_WIDTH, dtype=np.float32)[None, :]
    crack_center = _crack_center(cols)
    crack_distance = np.abs(rows - crack_center)
    crack_slope = _crack_derivative(cols)
    crack_angle = np.arctan(crack_slope)
    base_angle = (
        0.028 * np.sin(2.0 * np.pi * cols / 760.0)
        + 0.014 * np.sin(2.0 * np.pi * rows / 330.0 + 0.7)
        + 0.006 * (rows - BAND_HEIGHT / 2.0) / BAND_HEIGHT
    )
    base_angle = np.broadcast_to(base_angle, (BAND_HEIGHT, BAND_WIDTH)).copy()
    patch = (
        (cols >= 692)
        & (cols < 922)
        & (rows >= 28)
        & (rows < 130)
    )
    truth = np.broadcast_to(crack_angle, (BAND_HEIGHT, BAND_WIDTH)).copy()
    crack_proximity = np.clip(1.0 - crack_distance / 7.0, 0.0, 1.0)
    truth = base_angle * (1.0 - crack_proximity) + crack_angle * crack_proximity
    truth[patch] = PATCH_THETA
    truth = np.mod(truth + np.pi, np.pi).astype(np.float32)

    low_texture = (
        ((cols - 1195.0) / 78.0) ** 2 + ((rows - 92.0) / 36.0) ** 2
    ) < 1.0
    confidence = np.full((BAND_HEIGHT, BAND_WIDTH), 0.92, dtype=np.float32)
    confidence[low_texture] = 0.20
    confidence[crack_proximity > 0.35] = 0.98
    confidence[patch] = 0.82
    noise = rng.normal(0.0, 0.025, (BAND_HEIGHT, BAND_WIDTH))
    confidence = np.clip(confidence + noise, 0.05, 1.0).astype(np.float32)
    crack = (crack_distance < 2.1).astype(np.uint8)
    channel = np.zeros((BAND_HEIGHT, BAND_WIDTH), dtype=np.uint8)
    channel[crack_proximity > 0.35] = 1
    channel[patch] = 2
    channel[low_texture] = 3
    return truth, confidence, patch, crack, channel


def _occlusion_truth() -> np.ndarray:
    rows = np.arange(BAND_HEIGHT, dtype=np.float32)[:, None]
    cols = np.arange(BAND_WIDTH, dtype=np.float32)[None, :]
    missing = np.zeros((BAND_HEIGHT, BAND_WIDTH), dtype=bool)
    ellipses = [
        (177.0, 86.0, 31.0, 48.0, -0.18),
        (421.0, 90.0, 23.0, 55.0, 0.10),
        (660.0, 92.0, 18.0, 67.0, 0.0),
        (1007.0, 76.0, 35.0, 42.0, 0.25),
        (1258.0, 89.0, 29.0, 57.0, -0.12),
        (1490.0, 61.0, 24.0, 38.0, 0.18),
    ]
    for cx, cy, rx, ry, tilt in ellipses:
        x = (cols - cx) * np.cos(tilt) + (rows - cy) * np.sin(tilt)
        y = -(cols - cx) * np.sin(tilt) + (rows - cy) * np.cos(tilt)
        missing |= (x / rx) ** 2 + (y / ry) ** 2 <= 1.0

    band_centers = [308.0, 546.0, 882.0, 1120.0, 1365.0]
    for center in band_centers:
        width = 12.0 + 5.0 * np.sin(rows[:, 0] / 24.0)
        missing |= np.abs(cols - (center + 9.0 * np.sin(rows / 38.0))) < width[:, None]

    missing[:, 0:4] = True
    missing[:, -4:] = True
    return missing


def _render_texture(
    rng: np.random.Generator,
    truth: np.ndarray,
    confidence: np.ndarray,
    patch: np.ndarray,
    crack: np.ndarray,
) -> np.ndarray:
    rows = np.arange(BAND_HEIGHT, dtype=np.float32)[:, None]
    cols = np.arange(BAND_WIDTH, dtype=np.float32)[None, :]
    grain = rng.normal(0.0, 1.0, (BAND_HEIGHT, BAND_WIDTH))
    fine = grain - 0.72 * _smooth2d(grain)
    coarse = _smooth2d(rng.normal(0.0, 1.0, (BAND_HEIGHT, BAND_WIDTH)))

    image = 128.0 + 8.0 * fine + 5.0 * np.clip(coarse, -2.0, 2.0)
    for wavelength, amplitude in ((6.2, 7.5), (10.5, 3.5), (19.0, 2.0)):
        normal_x = -np.sin(truth)
        normal_y = np.cos(truth)
        phase = 2.0 * np.pi * (normal_x * cols + normal_y * rows) / wavelength
        phase += 0.45 * np.sin(cols / 83.0) + 0.35 * np.sin(rows / 47.0)
        image += amplitude * np.cos(phase)

    patch_shade = np.where(patch, -8.0 + 3.0 * np.sin(cols / 13.0), 0.0)
    image += patch_shade
    crack_center = _crack_center(cols)
    crack_distance = rows - crack_center
    crack_core = np.exp(-(crack_distance / 1.05) ** 2)
    crack_halo = np.exp(-(crack_distance / 4.2) ** 2)
    image -= 82.0 * crack_core + 14.0 * crack_halo

    low = (
        ((cols - 1195.0) / 82.0) ** 2 + ((rows - 92.0) / 39.0) ** 2
    ) < 1.0
    image[low] = 0.28 * image[low] + 0.72 * 121.0

    seam_x = np.array([692, 921], dtype=np.float32)
    for edge in seam_x:
        image += np.where(np.abs(cols - edge) < 1.2, 7.0, 0.0)
    image = np.clip(image, 0.0, 255.0)
    return np.round(image).astype(np.uint8)


def generate_sample(output_dir: Path, seed: int = SEED, force: bool = False) -> Path:
    output_dir = Path(output_dir)
    manifest_path = output_dir / "manifest.json"
    if manifest_path.exists() and not force:
        return manifest_path

    output_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    truth, gt_confidence, patch, crack, channel = _orientation_truth(rng)
    occlusion = _occlusion_truth()
    road = _render_texture(rng, truth, gt_confidence, patch, crack)
    occluded = road.copy()
    occluded[occlusion] = np.round(
        0.10 * road[occlusion] + 0.90 * 8.0
    ).astype(np.uint8)

    frames = []
    masks = []
    trajectory_rows = []
    smoothness_rows = []
    starts = list(range(0, BAND_WIDTH - FRAME_WIDTH + 1, FRAME_WIDTH - FRAME_OVERLAP))
    for index, offset in enumerate(starts):
        frame_id = f"F{index + 1:03d}"
        frame_mask = occlusion[:, offset : offset + FRAME_WIDTH]
        masks.append((~frame_mask).astype(np.uint8) * 255)
        local_cols = np.arange(FRAME_WIDTH, dtype=np.float32)
        station = (offset + local_cols) / PX_PER_M
        lateral = 1.35 + 0.18 * np.sin(local_cols / 41.0 + index * 0.8)
        heading = 0.4 + 0.8 * np.sin(local_cols / 150.0 + index * 0.45)
        speed = 9.2 + 0.6 * np.sin(index * 0.75)
        sample_cols = np.unique(
            np.concatenate(
                [
                    np.arange(0, FRAME_WIDTH, 16, dtype=np.int32),
                    np.array([FRAME_WIDTH - 1], dtype=np.int32),
                ]
            )
        )
        for col in sample_cols:
            trajectory_rows.append(
                (
                    frame_id,
                    int(col),
                    float(station[col]),
                    float(lateral[col]),
                    float(heading[col]),
                    float(speed),
                )
            )
        iri = 2.35 + 0.32 * np.sin(index * 0.9) + (2.5 if index in (3, 5) else 0.0)
        smoothness_rows.append(
            (
                frame_id,
                float(station[0]),
                float(station[-1]),
                float(iri),
                1 if index in (3, 5) else 0,
            )
        )
        frames.append(
            {
                "frame_id": frame_id,
                "index": index,
                "offset_px": offset,
                "start_station_m": float(station[0]),
                "end_station_m": float(station[-1]),
                "overlap_m": FRAME_OVERLAP / PX_PER_M,
                "iri_m_per_km": float(iri),
            }
        )

    np.savez_compressed(
        output_dir / "road_sample.npz",
        road=road,
        occluded=occluded,
        occlusion_mask=occlusion.astype(np.uint8),
        gt_orientation=truth,
        gt_confidence=gt_confidence,
        gt_patch=patch.astype(np.uint8),
        gt_crack=crack,
        gt_channel=channel,
    )
    np.savez_compressed(
        output_dir / "masks.npz",
        masks=np.stack(masks, axis=0).astype(np.uint8),
        frame_ids=np.array([frame["frame_id"] for frame in frames]),
    )
    with (output_dir / "trajectory.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["frame_id", "local_col", "station_m", "lateral_m", "heading_deg", "speed_mps"]
        )
        for row in trajectory_rows:
            writer.writerow(
                [
                    row[0],
                    row[1],
                    f"{row[2]:.6f}",
                    f"{row[3]:.6f}",
                    f"{row[4]:.6f}",
                    f"{row[5]:.6f}",
                ]
            )
    with (output_dir / "smoothness.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "frame_id",
                "station_start_m",
                "station_end_m",
                "iri_m_per_km",
                "exceedance",
            ]
        )
        for row in smoothness_rows:
            writer.writerow(
                [
                    row[0],
                    f"{row[1]:.6f}",
                    f"{row[2]:.6f}",
                    f"{row[3]:.6f}",
                    row[4],
                ]
            )
    manifest = {
        "schema_version": "road-sample-v1",
        "seed": int(seed),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "band": {
            "height": BAND_HEIGHT,
            "width": BAND_WIDTH,
            "px_per_m": PX_PER_M,
            "station_start_m": 0.0,
            "station_end_m": (BAND_WIDTH - 1) / PX_PER_M,
        },
        "frame": {
            "width": FRAME_WIDTH,
            "height": BAND_HEIGHT,
            "overlap_px": FRAME_OVERLAP,
            "frame_count": len(frames),
        },
        "files": {
            "road_sample": "road_sample.npz",
            "masks": "masks.npz",
            "trajectory": "trajectory.csv",
            "smoothness": "smoothness.csv",
        },
        "frames": frames,
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    Image.fromarray(occluded).save(output_dir / "band_preview.png")
    Image.fromarray((occlusion * 255).astype(np.uint8)).save(
        output_dir / "occlusion_preview.png"
    )
    return manifest_path
