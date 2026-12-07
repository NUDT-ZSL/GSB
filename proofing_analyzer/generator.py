"""Deterministic synthetic proofing image sequence and ground truth generator."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .config import GeneratorConfig
from .imageops import bbox

STAGE_KEYS = ("not_proofed", "proofing", "complete", "overproof")
STAGE_NAMES_ZH = {
    "not_proofed": "未醒发",
    "proofing": "醒发中",
    "complete": "完成",
    "overproof": "过发",
}


def _smoothstep(value: float) -> float:
    value = min(1.0, max(0.0, value))
    return value * value * (3.0 - 2.0 * value)


def _ellipse_mask(
    height: int, width: int, center_x: float, center_y: float, radius_x: float, radius_y: float
) -> np.ndarray:
    ys, xs = np.ogrid[:height, :width]
    normalized = ((xs - center_x) / max(radius_x, 1.0)) ** 2 + (
        (ys - center_y) / max(radius_y, 1.0)
    ) ** 2
    return normalized <= 1.0


def _draw_line_mask(
    height: int, width: int, points: list[tuple[float, float]], line_width: int
) -> np.ndarray:
    image = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(image)
    draw.line(points, fill=255, width=line_width, joint="curve")
    return np.asarray(image, dtype=bool)


def _stage_for_frame(frame_index: int, config: GeneratorConfig) -> str:
    if frame_index < config.not_proofed_end:
        return "not_proofed"
    if frame_index < config.proofing_end:
        return "proofing"
    if frame_index < config.complete_end:
        return "complete"
    return "overproof"


def _truth_segments(config: GeneratorConfig, start: datetime) -> list[dict[str, Any]]:
    boundaries = (
        (0, "not_proofed"),
        (config.not_proofed_end, "proofing"),
        (config.proofing_end, "complete"),
        (config.complete_end, "overproof"),
    )
    segments: list[dict[str, Any]] = []
    for position, (frame, stage) in enumerate(boundaries):
        next_frame = boundaries[position + 1][0] if position + 1 < len(boundaries) else config.frame_count
        segments.append(
            {
                "stage": stage,
                "stage_zh": STAGE_NAMES_ZH[stage],
                "start_frame_index": frame,
                "end_frame_index_exclusive": next_frame,
                "start_timestamp": (start + timedelta(seconds=frame * config.interval_s)).isoformat(),
                "end_timestamp": (
                    start + timedelta(seconds=next_frame * config.interval_s)
                ).isoformat(),
            }
        )
    return segments


def _dough_radii(frame_index: int, config: GeneratorConfig) -> tuple[float, float, float]:
    base_rx, base_ry = 30.0, 18.5
    proof_rx, proof_ry = 71.0, 45.5
    if frame_index < config.not_proofed_end:
        return base_rx, base_ry, 0.0
    if frame_index < config.proofing_end:
        span = max(1, config.proofing_end - config.not_proofed_end)
        progress = min(1.0, max(0.0, (frame_index - config.not_proofed_end) / span))
        return (
            base_rx + (proof_rx - base_rx) * progress,
            base_ry + (proof_ry - base_ry) * progress,
            progress,
        )
    if frame_index < config.complete_end:
        span = max(1, config.complete_end - config.proofing_end)
        tiny = 0.7 * np.sin(np.pi * (frame_index - config.proofing_end) / span)
        return proof_rx + tiny, proof_ry + tiny * 0.6, 1.0
    span = max(1, config.frame_count - config.complete_end)
    collapse = min(1.0, max(0.0, (frame_index - config.complete_end) / span)) ** 1.35
    return proof_rx - 17.0 * collapse, proof_ry - 11.0 * collapse, collapse


def _environment_reading(
    frame_index: int, config: GeneratorConfig, start: datetime, rng: np.random.Generator
) -> dict[str, Any]:
    stage = _stage_for_frame(frame_index, config)
    temperature = 34.3
    humidity = 77.5
    if stage == "proofing":
        temperature += 0.8
        humidity += 5.0
    elif stage == "complete":
        temperature += 1.1
        humidity += 6.2
    elif stage == "overproof":
        temperature += 1.5
        humidity += 8.4
    temperature += float(rng.normal(0.0, 0.08))
    humidity += float(rng.normal(0.0, 0.35))
    timestamp = start + timedelta(seconds=frame_index * config.interval_s)
    return {
        "frame_index": frame_index,
        "timestamp": timestamp.isoformat(),
        "temperature_c": round(temperature, 3),
        "humidity_pct": round(min(96.0, humidity), 3),
        "version": config.environment_version,
    }


def _render_frame(
    frame_index: int,
    config: GeneratorConfig,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Render one frame and return image, dough mask, crack mask, reflection mask."""

    height, width = config.height, config.width
    ys, xs = np.mgrid[0:height, 0:width]
    background = np.zeros((height, width, 3), dtype=np.float32)
    background[..., 0] = 66.0 + 13.0 * ys / max(1, height - 1)
    background[..., 1] = 70.0 + 12.0 * ys / max(1, height - 1)
    background[..., 2] = 73.0 + 9.0 * ys / max(1, height - 1)

    border = np.zeros((height, width), dtype=bool)
    border[:8, :] = True
    border[-8:, :] = True
    border[:, :8] = True
    border[:, -8:] = True
    background[border] = np.array([36.0, 39.0, 42.0], dtype=np.float32)
    background[:, 15:20] = np.array([116.0, 118.0, 120.0], dtype=np.float32)
    background[:, -20:-15] = np.array([116.0, 118.0, 120.0], dtype=np.float32)

    glare = np.zeros((height, width), dtype=bool)
    top_left = _ellipse_mask(height, width, width * 0.16, height * 0.10, 31.0, 13.0)
    top_right = _ellipse_mask(height, width, width * 0.83, height * 0.12, 24.0, 10.0)
    glare |= top_left | top_right
    background[glare] = np.array([244.0, 245.0, 238.0], dtype=np.float32)

    stage = _stage_for_frame(frame_index, config)
    radius_x, radius_y, progress = _dough_radii(frame_index, config)
    center_x = width * 0.51
    center_y = height * 0.58
    dough = _ellipse_mask(height, width, center_x, center_y, radius_x, radius_y)

    surface = (
        184.0
        + 7.0 * np.sin((xs - center_x) / 17.0 + frame_index * 0.012)
        + 5.0 * np.cos((ys - center_y) / 12.0 - frame_index * 0.008)
        + 9.0 * progress
    )
    dough_color = np.zeros((height, width, 3), dtype=np.float32)
    dough_color[..., 0] = surface + 18.0
    dough_color[..., 1] = surface - 18.0
    dough_color[..., 2] = surface - 74.0
    background[dough] = dough_color[dough]

    shadow = _ellipse_mask(
        height,
        width,
        center_x + 3.0,
        center_y + radius_y * 0.88,
        radius_x * 0.88,
        max(5.0, radius_y * 0.24),
    )
    shadow &= ~dough
    background[shadow] *= 0.72

    crack_mask = np.zeros((height, width), dtype=bool)
    wrinkle_mask = np.zeros((height, width), dtype=bool)
    if frame_index >= config.complete_end:
        local = (frame_index - config.complete_end) / max(1, config.frame_count - config.complete_end)
        cracks = (
            [
                (center_x - radius_x * 0.50, center_y - radius_y * 0.42),
                (center_x - radius_x * 0.20, center_y - radius_y * 0.10),
                (center_x + radius_x * 0.03, center_y + radius_y * 0.13),
                (center_x + radius_x * 0.22, center_y + radius_y * 0.33),
            ],
            [
                (center_x + radius_x * 0.35, center_y - radius_y * 0.62),
                (center_x + radius_x * 0.22, center_y - radius_y * 0.24),
                (center_x + radius_x * 0.29, center_y + radius_y * 0.11),
                (center_x + radius_x * 0.14, center_y + radius_y * 0.48),
            ],
            [
                (center_x - radius_x * 0.59, center_y + radius_y * 0.14),
                (center_x - radius_x * 0.25, center_y + radius_y * 0.20),
                (center_x + radius_x * 0.11, center_y + radius_y * 0.11),
                (center_x + radius_x * 0.51, center_y + radius_y * 0.18),
            ],
        )
        crack_count = 1 if local < 0.35 else (2 if local < 0.70 else 3)
        for crack in cracks[:crack_count]:
            crack_mask |= _draw_line_mask(height, width, crack, 2)
        for offset in (-0.23, 0.0, 0.24):
            points = []
            for step in range(9):
                x = center_x - radius_x * 0.55 + radius_x * 1.10 * step / 8
                y = center_y + radius_y * offset + 2.6 * np.sin(step * 1.15 + offset * 9)
                points.append((float(x), float(y)))
            wrinkle_mask |= _draw_line_mask(height, width, points, 1)
        crack_mask &= dough
        wrinkle_mask &= dough
        background[crack_mask] = np.array([89.0, 61.0, 38.0], dtype=np.float32)
        wrinkle_pixels = wrinkle_mask & ~crack_mask
        background[wrinkle_pixels] *= 0.80

    reflection = np.zeros((height, width), dtype=bool)
    if stage in ("proofing", "complete") or (stage == "overproof" and progress < 0.35):
        reflection_centers = (
            (center_x - radius_x * 0.31, center_y - radius_y * 0.34, 15.0, 7.0),
            (center_x + radius_x * 0.45, center_y + radius_y * 0.12, 10.0, 5.0),
        )
        for rx, ry, wobble, vertical in reflection_centers:
            center_shift = 2.0 * np.sin(frame_index * 0.08 + rx)
            patch = _ellipse_mask(
                height, width, rx + center_shift, ry, wobble, vertical + 1.5
            )
            reflection |= patch
        reflection &= dough & ~glare
        background[reflection] = np.array([249.0, 248.0, 239.0], dtype=np.float32)

    noise = rng.normal(0.0, 3.2, size=(height, width, 1))
    dough_noise = rng.normal(0.0, 2.0, size=(height, width, 1))
    background += noise
    background[dough] += dough_noise[dough]
    image = np.clip(background, 0, 255).astype(np.uint8)
    return image, dough, crack_mask | wrinkle_mask, reflection | glare


def _sha256_files(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.name.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def generate_dataset(
    output_dir: str | Path,
    config: GeneratorConfig | None = None,
    **config_overrides: Any,
) -> dict[str, Any]:
    """Generate frames, manifest, environment readings and ground truth.

    The same ``GeneratorConfig`` always yields byte-identical PNG frames and
    identical truth masks/transition times.
    """

    config = config or GeneratorConfig()
    if config_overrides:
        config = replace(config, **config_overrides)
    if config.frame_count < 3:
        raise ValueError("frame_count 至少为 3")
    stage_boundaries_valid = (
        0 < config.not_proofed_end < config.proofing_end < config.complete_end < config.frame_count
    )
    if not stage_boundaries_valid:
        not_proofed_end = max(1, int(round(config.frame_count * 24 / 140)))
        proofing_end = max(not_proofed_end + 1, int(round(config.frame_count * 84 / 140)))
        complete_end = max(proofing_end + 1, int(round(config.frame_count * 112 / 140)))
        complete_end = min(complete_end, config.frame_count - 1)
        if complete_end <= proofing_end:
            proofing_end = max(not_proofed_end + 1, complete_end - 1)
        config = replace(
            config,
            not_proofed_end=not_proofed_end,
            proofing_end=proofing_end,
            complete_end=complete_end,
        )
    output = Path(output_dir)
    frames_dir = output / "frames"
    truth_dir = output / "truth_masks"
    frames_dir.mkdir(parents=True, exist_ok=True)
    truth_dir.mkdir(parents=True, exist_ok=True)

    start = datetime.fromisoformat(config.start_iso)
    rng = np.random.default_rng(config.seed)
    frame_records: list[dict[str, Any]] = []
    truth_frames: list[dict[str, Any]] = []
    environment: list[dict[str, Any]] = []
    reference_dough: np.ndarray | None = None
    frame_paths: list[Path] = []
    truth_paths: list[Path] = []

    for frame_index in range(config.frame_count):
        image, dough, surface_artifact, excluded_reflection = _render_frame(
            frame_index, config, rng
        )
        if reference_dough is None:
            reference_dough = dough.copy()
        changed = (dough ^ reference_dough) | surface_artifact
        changed &= ~excluded_reflection
        changed[:8, :] = False
        changed[-8:, :] = False
        changed[:, :8] = False
        changed[:, -8:] = False

        filename = f"frame_{frame_index:06d}.png"
        frame_path = frames_dir / filename
        Image.fromarray(image, mode="RGB").save(frame_path, format="PNG", optimize=False)
        frame_paths.append(frame_path)

        truth_filename = f"truth_{frame_index:06d}.png"
        truth_path = truth_dir / truth_filename
        Image.fromarray((changed.astype(np.uint8) * 255), mode="L").save(
            truth_path, format="PNG", optimize=False
        )
        truth_paths.append(truth_path)

        timestamp = start + timedelta(seconds=frame_index * config.interval_s)
        stage = _stage_for_frame(frame_index, config)
        frame_records.append(
            {
                "batch_id": config.batch_id,
                "frame_index": frame_index,
                "timestamp": timestamp.isoformat(),
                "timestamp_s": round(frame_index * config.interval_s, 6),
                "path": str(frame_path.relative_to(output)),
                "stage_truth": stage,
            }
        )
        truth_bounds = bbox(changed)
        truth_frames.append(
            {
                "frame_index": frame_index,
                "timestamp": timestamp.isoformat(),
                "stage_truth": stage,
                "change_area_ratio": round(float(changed.mean()), 6),
                "change_bbox": list(truth_bounds) if truth_bounds else None,
                "mask_path": str(truth_path.relative_to(output)),
            }
        )
        environment.append(_environment_reading(frame_index, config, start, rng))

    manifest = {
        "schema_version": "proofing-dataset-v1",
        "batch_id": config.batch_id,
        "environment_version": config.environment_version,
        "frame_interval_s": config.interval_s,
        "generator": config.to_dict(),
        "frames": frame_records,
        "environment": environment,
    }
    if config.inject_loader_anomalies and len(frame_records) > 70:
        anomaly_frames: list[dict[str, Any]] = []
        for record in frame_records:
            if record["frame_index"] == 10:
                continue
            if record["frame_index"] == 45:
                anomaly_frames.append(dict(record))
            if record["frame_index"] == 65:
                regressed = dict(record)
                regressed["timestamp"] = (
                    start + timedelta(seconds=(record["frame_index"] - 3) * config.interval_s)
                ).isoformat()
                regressed["timestamp_s"] = regressed["timestamp_s"] - 3 * config.interval_s
                anomaly_frames.append(regressed)
                continue
            anomaly_frames.append(record)
        manifest["frames"] = anomaly_frames

    transitions = []
    for segment_index, segment in enumerate(_truth_segments(config, start)):
        if segment_index == 0:
            continue
        transitions.append(
            {
                "from_stage": _truth_segments(config, start)[segment_index - 1]["stage"],
                "to_stage": segment["stage"],
                "frame_index": segment["start_frame_index"],
                "timestamp": segment["start_timestamp"],
            }
        )

    truth = {
        "schema_version": "proofing-truth-v1",
        "batch_id": config.batch_id,
        "seed": config.seed,
        "interval_s": config.interval_s,
        "frame_count": config.frame_count,
        "stage_segments": _truth_segments(config, start),
        "transitions": transitions,
        "frames": truth_frames,
        "environment_version": config.environment_version,
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output / "truth.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    artifact_hash = _sha256_files(frame_paths + truth_paths)
    truth["artifact_sha256"] = artifact_hash
    (output / "truth.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {
        "output_dir": str(output.resolve()),
        "manifest_path": str((output / "manifest.json").resolve()),
        "truth_path": str((output / "truth.json").resolve()),
        "frames": len(frame_records),
        "artifact_sha256": artifact_hash,
        "transitions": transitions,
    }
