from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .config import GeneratorConfig
from .geometry import ellipse_mask, ellipse_profile


@dataclass(frozen=True)
class CellScript:
    track_id: str
    kind: str
    waypoints: tuple[tuple[int, float, float], ...]
    frame_range: tuple[int, int] = (0, 23)
    radius_x: float = 10.0
    radius_y: float = 8.0
    angle: float = 0.0
    bright_contrast: float = 0.18
    bright_rim: float = 0.04
    fluorescence_contrast: float = 0.50
    hidden_frames: tuple[int, ...] = ()
    role: str = "cell"


@dataclass
class SampleBundle:
    config: GeneratorConfig
    bright_frames: list[np.ndarray]
    fluor_frames: list[np.ndarray]
    truth_masks: np.ndarray
    truth_labels: np.ndarray
    track_ids: list[str]
    cell_records: list[dict[str, Any]]
    events: list[dict[str, Any]]
    output_dir: Path


def default_scripts() -> list[CellScript]:
    return [
        CellScript(
            "GT-ADH-01",
            "adherent",
            ((0, 72, 72), (6, 96, 82), (12, 108, 90), (18, 118, 96), (23, 124, 100)),
            radius_x=14.0,
            radius_y=8.0,
            angle=0.18,
            bright_contrast=0.20,
            bright_rim=0.035,
            fluorescence_contrast=0.70,
            role="adherent_cluster",
        ),
        CellScript(
            "GT-ADH-02",
            "adherent",
            ((0, 116, 76), (4, 118, 84), (6, 122, 88), (8, 126, 92),
             (10, 132, 96), (12, 134, 98), (18, 144, 106), (23, 150, 112)),
            radius_x=13.0,
            radius_y=8.0,
            angle=-0.22,
            bright_contrast=0.19,
            bright_rim=0.035,
            fluorescence_contrast=0.66,
            role="adherent_cluster",
        ),
        CellScript(
            "GT-ADH-FIX",
            "adherent",
            ((0, 312, 64), (23, 312, 64)),
            radius_x=17.0,
            radius_y=10.0,
            angle=0.05,
            bright_contrast=0.21,
            bright_rim=0.04,
            fluorescence_contrast=0.72,
            role="fixed_adherent",
        ),
        CellScript(
            "GT-ADH-DIV-M",
            "adherent",
            ((0, 200, 130), (4, 204, 132), (7, 207, 134)),
            frame_range=(0, 7),
            radius_x=16.0,
            radius_y=10.0,
            angle=0.10,
            bright_contrast=0.22,
            bright_rim=0.04,
            fluorescence_contrast=0.75,
            role="division_mother",
        ),
        CellScript(
            "GT-ADH-D1",
            "adherent",
            ((8, 197, 130), (12, 188, 126), (18, 182, 123), (23, 176, 120)),
            frame_range=(8, 23),
            radius_x=10.0,
            radius_y=6.5,
            angle=0.25,
            bright_contrast=0.19,
            bright_rim=0.035,
            fluorescence_contrast=0.68,
            role="division_daughter_1",
        ),
        CellScript(
            "GT-ADH-D2",
            "adherent",
            ((8, 217, 138), (12, 228, 145), (18, 236, 150), (23, 244, 154)),
            frame_range=(8, 23),
            radius_x=10.0,
            radius_y=6.5,
            angle=-0.20,
            bright_contrast=0.19,
            bright_rim=0.035,
            fluorescence_contrast=0.68,
            role="division_daughter_2",
        ),
        CellScript(
            "GT-SUSP-OCC",
            "suspension",
            ((0, 72, 205), (4, 92, 198), (8, 118, 188), (9, 126, 185),
             (12, 142, 180), (16, 158, 174), (20, 176, 167), (23, 190, 162)),
            radius_x=8.0,
            radius_y=8.0,
            bright_contrast=0.13,
            bright_rim=0.11,
            fluorescence_contrast=0.29,
            hidden_frames=(10, 11),
            role="occlusion_recovery_target",
        ),
        CellScript(
            "GT-SUSP-OCCL",
            "suspension",
            ((0, 188, 160), (4, 172, 168), (8, 150, 178), (9, 143, 181),
             (10, 136, 184), (11, 130, 186), (12, 124, 190), (16, 92, 207),
             (20, 70, 224), (23, 54, 238)),
            radius_x=11.0,
            radius_y=11.0,
            bright_contrast=0.12,
            bright_rim=0.12,
            fluorescence_contrast=0.27,
            role="occluding_neighbor",
        ),
        CellScript(
            "GT-SUSP-ENTER-1",
            "suspension",
            ((4, 18, 120), (8, 46, 126), (12, 80, 132), (16, 108, 138),
             (20, 136, 144), (23, 157, 148)),
            frame_range=(4, 23),
            radius_x=8.0,
            radius_y=8.0,
            bright_contrast=0.13,
            bright_rim=0.10,
            fluorescence_contrast=0.28,
            role="enter_left",
        ),
        CellScript(
            "GT-SUSP-LEAVE-1",
            "suspension",
            ((0, 326, 208), (4, 340, 216), (8, 354, 224), (12, 366, 230),
             (14, 374, 234)),
            frame_range=(0, 14),
            radius_x=9.0,
            radius_y=9.0,
            bright_contrast=0.12,
            bright_rim=0.11,
            fluorescence_contrast=0.26,
            role="leave_right_bottom",
        ),
        CellScript(
            "GT-SUSP-ENTER-2",
            "suspension",
            ((7, 250, 250), (11, 246, 226), (15, 240, 202), (19, 232, 176),
             (23, 224, 150)),
            frame_range=(7, 23),
            radius_x=8.0,
            radius_y=8.0,
            bright_contrast=0.13,
            bright_rim=0.10,
            fluorescence_contrast=0.28,
            role="enter_bottom",
        ),
        CellScript(
            "GT-SUSP-LEAVE-2",
            "suspension",
            ((0, 74, 42), (6, 62, 32), (10, 54, 26), (14, 46, 20),
             (17, 42, 16)),
            frame_range=(0, 17),
            radius_x=8.0,
            radius_y=8.0,
            bright_contrast=0.12,
            bright_rim=0.11,
            fluorescence_contrast=0.27,
            role="leave_top_left",
        ),
    ]


def known_events() -> list[dict[str, Any]]:
    return [
        {
            "event_type": "enter",
            "frame": 4,
            "track_id": "GT-SUSP-ENTER-1",
            "key_frames": [4],
            "boundary": "left",
            "description": "悬浮细胞从左边界进入视野",
        },
        {
            "event_type": "enter",
            "frame": 7,
            "track_id": "GT-SUSP-ENTER-2",
            "key_frames": [7],
            "boundary": "bottom",
            "description": "悬浮细胞从下边界进入视野",
        },
        {
            "event_type": "division",
            "frame": 8,
            "track_id": "GT-ADH-DIV-M",
            "parent_track_id": "GT-ADH-DIV-M",
            "child_track_ids": ["GT-ADH-D1", "GT-ADH-D2"],
            "key_frames": [7, 8],
            "description": "贴壁母细胞在第8帧产生两个子细胞核",
        },
        {
            "event_type": "leave",
            "frame": 14,
            "track_id": "GT-SUSP-LEAVE-1",
            "transition_frame": 15,
            "key_frames": [14],
            "boundary": "right_bottom",
            "description": "悬浮细胞从右下边界离开视野",
        },
        {
            "event_type": "leave",
            "frame": 17,
            "track_id": "GT-SUSP-LEAVE-2",
            "transition_frame": 18,
            "key_frames": [17],
            "boundary": "top_left",
            "description": "悬浮细胞从左上边界离开视野",
        },
        {
            "event_type": "occlusion_recovery",
            "frame": 12,
            "track_id": "GT-SUSP-OCC",
            "occluder_track_id": "GT-SUSP-OCCL",
            "missing_frames": [10, 11],
            "key_frames": [9, 10, 11, 12],
            "description": "目标被邻细胞遮挡两帧后在预测邻域重现",
        },
    ]


def interpolate_center(
    waypoints: tuple[tuple[int, float, float], ...], frame: int
) -> tuple[float, float]:
    if frame <= waypoints[0][0]:
        return waypoints[0][1], waypoints[0][2]
    if frame >= waypoints[-1][0]:
        return waypoints[-1][1], waypoints[-1][2]
    for index in range(len(waypoints) - 1):
        frame0, x0, y0 = waypoints[index]
        frame1, x1, y1 = waypoints[index + 1]
        if frame0 <= frame <= frame1:
            alpha = (frame - frame0) / (frame1 - frame0)
            return x0 + (x1 - x0) * alpha, y0 + (y1 - y0) * alpha
    raise RuntimeError("waypoint interpolation failed")


def cell_event_type(script: CellScript, frame: int) -> str:
    if script.role == "division_mother":
        return "division_parent"
    if script.role.startswith("division_daughter"):
        return "division_child"
    if script.role.startswith("enter"):
        return "enter"
    if script.role.startswith("leave"):
        return "leave"
    if script.role == "occlusion_recovery_target":
        if frame in script.hidden_frames:
            return "occluded"
        if frame == 12:
            return "occlusion_recovery"
        return "occlusion_subject"
    if script.role == "occluding_neighbor":
        return "occluding_neighbor"
    return "persistent_cell"


def _save_png(frame: np.ndarray, path: Path, bit_depth: int) -> None:
    if bit_depth == 8:
        image = Image.fromarray(frame.astype(np.uint8), mode="L")
    else:
        # Pillow infers the native unsigned 16-bit grayscale mode as I;16.
        image = Image.fromarray(frame.astype(np.uint16))
    image.save(path, format="PNG")


def _write_culture_records(output_dir: Path, config: GeneratorConfig) -> None:
    import csv

    with (output_dir / "culture_conditions.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "sample_seed",
                "condition_id",
                "cell_mix",
                "temperature_c",
                "co2_percent",
                "seeding_density_cells_per_cm2",
                "channels",
            ],
        )
        writer.writeheader()
        writer.writerow(
            {
                "sample_seed": config.seed,
                "condition_id": "C-MIX-DENSITY-3",
                "cell_mix": "adherent_elliptical_nuclei_plus_suspension_cytoplasm",
                "temperature_c": 37.0,
                "co2_percent": 5.0,
                "seeding_density_cells_per_cm2": 12000,
                "channels": "brightfield,fluorescence",
            }
        )
    with (output_dir / "density_gradient.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["well", "density_cells_per_cm2", "role"],
        )
        writer.writeheader()
        for well, density, role in [
            ("W1", 4000, "low"),
            ("W2", 8000, "medium_low"),
            ("W3", 12000, "target_batch"),
            ("W4", 16000, "high"),
        ]:
            writer.writerow({"well": well, "density_cells_per_cm2": density, "role": role})


def generate_sample(
    config: GeneratorConfig, output_dir: str | Path
) -> SampleBundle:
    output_path = Path(output_dir)
    bright_dir = output_path / "brightfield"
    fluor_dir = output_path / "fluorescence"
    bright_dir.mkdir(parents=True, exist_ok=True)
    fluor_dir.mkdir(parents=True, exist_ok=True)
    _write_culture_records(output_path, config)

    rng = np.random.default_rng(config.seed)
    height, width, frames = config.height, config.width, config.frames
    static_bf = rng.normal(0.0, 0.006, size=(height, width)).astype(np.float64)
    static_fl = rng.normal(0.0, 0.004, size=(height, width)).astype(np.float64)
    y_grid, x_grid = np.mgrid[0:height, 0:width].astype(np.float64)
    base_bf = (
        0.80
        + 0.045 * (x_grid / max(width - 1, 1) - 0.5)
        + 0.025 * (y_grid / max(height - 1, 1) - 0.5)
        + static_bf
    )
    base_fl = (
        0.075
        + 0.018 * (x_grid / max(width - 1, 1))
        + 0.012 * np.sin(y_grid / 19.0)
        + static_fl
    )

    scripts = default_scripts()
    track_ids = [script.track_id for script in scripts]
    track_index = {track_id: index for index, track_id in enumerate(track_ids)}
    truth_masks = np.zeros((len(scripts), frames, height, width), dtype=bool)
    truth_labels = np.zeros((frames, height, width), dtype=np.uint16)
    bright_frames: list[np.ndarray] = []
    fluor_frames: list[np.ndarray] = []
    cell_records: list[dict[str, Any]] = []

    for frame in range(frames):
        bright = base_bf.copy() + rng.normal(0.0, 0.006, size=(height, width))
        fluor = base_fl.copy() + rng.normal(0.0, 0.004, size=(height, width))

        for script in scripts:
            frame_start, frame_end = script.frame_range
            if not (frame_start <= frame <= min(frame_end, frames - 1)):
                continue
            center_x, center_y = interpolate_center(script.waypoints, frame)
            mask = ellipse_mask(
                (height, width),
                center_x,
                center_y,
                script.radius_x,
                script.radius_y,
                script.angle,
            )
            index = track_index[script.track_id]
            truth_masks[index, frame] = mask
            truth_labels[frame][mask] = np.uint16(index + 1)
            is_rendered = frame not in script.hidden_frames
            cell_records.append(
                {
                    "frame": frame,
                    "track_id": script.track_id,
                    "cell_index": index,
                    "kind": script.kind,
                    "role": script.role,
                    "event_type": cell_event_type(script, frame),
                    "center_x": round(float(center_x), 4),
                    "center_y": round(float(center_y), 4),
                    "radius_x": script.radius_x,
                    "radius_y": script.radius_y,
                    "angle": script.angle,
                    "pixel_mask_shape": [height, width],
                    "visible_in_image": bool(is_rendered),
                }
            )
            if not is_rendered:
                continue

            profile = ellipse_profile(
                (height, width),
                center_x,
                center_y,
                script.radius_x,
                script.radius_y,
                script.angle,
                exponent=1.25 if script.kind == "adherent" else 1.8,
            )
            if script.kind == "adherent":
                bright -= script.bright_contrast * profile
                rim = np.exp(
                    -((np.sqrt(np.maximum(profile, 0.0)) - 0.72) / 0.16) ** 2
                )
                bright += script.bright_rim * rim * mask
                fluor += script.fluorescence_contrast * profile
            else:
                radial = np.sqrt(
                    ((x_grid - center_x) * np.cos(script.angle)
                     + (y_grid - center_y) * np.sin(script.angle)) ** 2
                    / script.radius_x** 2
                    + (-(x_grid - center_x) * np.sin(script.angle)
                       + (y_grid - center_y) * np.cos(script.angle)) ** 2
                    / script.radius_y** 2
                )
                core = np.clip(1.0 - radial**2, 0.0, 1.0)
                rim = np.exp(-((radial - 0.92) / 0.15) ** 2)
                bright -= script.bright_contrast * (0.62 * core + 0.38 * profile)
                bright += script.bright_rim * rim
                fluor += script.fluorescence_contrast * (
                    0.55 * core + 0.45 * profile
                )

        bright_quantized = np.clip(bright * config.max_value, 0, config.max_value).astype(
            np.uint8 if config.bit_depth == 8 else np.uint16
        )
        fluor_quantized = np.clip(fluor * config.max_value, 0, config.max_value).astype(
            np.uint8 if config.bit_depth == 8 else np.uint16
        )
        bright_frames.append(bright_quantized)
        fluor_frames.append(fluor_quantized)
        _save_png(bright_quantized, bright_dir / f"frame_{frame:03d}.png", config.bit_depth)
        _save_png(fluor_quantized, fluor_dir / f"frame_{frame:03d}.png", config.bit_depth)

    events = known_events()
    manifest = {
        "config": config.to_dict(),
        "generator": "deterministic_scripted_microscopy_v1",
        "track_ids": track_ids,
        "events": events,
        "cells": cell_records,
        "channels": {
            "brightfield": [f"brightfield/frame_{frame:03d}.png" for frame in range(frames)],
            "fluorescence": [f"fluorescence/frame_{frame:03d}.png" for frame in range(frames)],
        },
    }
    (output_path / "ground_truth.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    np.savez_compressed(
        output_path / "ground_truth.npz",
        truth_masks=truth_masks,
        truth_labels=truth_labels,
        track_ids=np.asarray(track_ids),
        frame_indices=np.arange(frames, dtype=np.int32),
    )
    return SampleBundle(
        config=config,
        bright_frames=bright_frames,
        fluor_frames=fluor_frames,
        truth_masks=truth_masks,
        truth_labels=truth_labels,
        track_ids=track_ids,
        cell_records=cell_records,
        events=events,
        output_dir=output_path,
    )
