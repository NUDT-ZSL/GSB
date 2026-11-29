from __future__ import annotations

import math
import shutil
from pathlib import Path
from typing import Any

import imageio.v2 as imageio
import numpy as np

from .utils import read_json, round_number, stable_hash, write_json

WIDTH = 192
HEIGHT = 108
FPS = 4
FRAME_COUNT = 16

ROTATION_ENTRIES = [
    ("cherry", "spring", 1, 2.7),
    ("cherry", "summer", 1, 2.4),
    ("maple", "spring", 1, 2.6),
    ("maple", "autumn", 1, 3.0),
    ("ginkgo", "autumn", 1, 2.9),
    ("ginkgo", "winter", 1, 2.6),
    ("hydrangea", "summer", 2, 2.8),
    ("pine", "spring", 1, 2.7),
    ("pine", "summer", 1, 2.5),
    ("pine", "winter", 2, 2.8),
    ("reed", "autumn", 1, 2.5),
    ("reed", "winter", 1, 2.6),
]

ZONES = [
    {
        "zone_id": "Z01",
        "name": "春樱林缘",
        "total_duration_limit_s": 18.0,
        "min_shot_duration_s": 1.25,
        "preferred_time_slots": ["morning", "noon"],
        "plants": [
            {"species": "cherry", "tiers": ["spring", "summer"]},
            {"species": "maple", "tiers": ["spring", "autumn"]},
        ],
    },
    {
        "zone_id": "Z02",
        "name": "秋色旱溪",
        "total_duration_limit_s": 18.0,
        "min_shot_duration_s": 1.25,
        "preferred_time_slots": ["noon", "dusk"],
        "plants": [
            {"species": "ginkgo", "tiers": ["autumn"]},
            {"species": "maple", "tiers": ["autumn"]},
            {"species": "reed", "tiers": ["autumn"]},
        ],
    },
    {
        "zone_id": "Z03",
        "name": "盛夏花境",
        "total_duration_limit_s": 18.0,
        "min_shot_duration_s": 1.25,
        "preferred_time_slots": ["morning", "noon"],
        "plants": [
            {"species": "hydrangea", "tiers": ["summer"]},
            {"species": "pine", "tiers": ["summer"]},
            {"species": "cherry", "tiers": ["summer"]},
        ],
    },
    {
        "zone_id": "Z04",
        "name": "冬枝松影",
        "total_duration_limit_s": 18.0,
        "min_shot_duration_s": 1.25,
        "preferred_time_slots": ["noon"],
        "plants": [
            {"species": "pine", "tiers": ["winter"]},
            {"species": "reed", "tiers": ["winter"]},
            {"species": "ginkgo", "tiers": ["winter"]},
        ],
    },
]

TIER_PALETTES = {
    "spring": {
        "base": (92, 164, 76),
        "accent": (226, 178, 70),
        "shadow": (46, 108, 58),
        "texture": 0.075,
        "brightness": 1.04,
    },
    "summer": {
        "base": (30, 112, 48),
        "accent": (20, 145, 63),
        "shadow": (12, 68, 30),
        "texture": 0.115,
        "brightness": 0.92,
    },
    "autumn": {
        "base": (151, 77, 28),
        "accent": (214, 112, 30),
        "shadow": (89, 49, 23),
        "texture": 0.105,
        "brightness": 0.96,
    },
    "winter": {
        "base": (155, 167, 172),
        "accent": (192, 201, 205),
        "shadow": (102, 112, 119),
        "texture": 0.055,
        "brightness": 1.02,
    },
}

SPECIES_SHIFT = {
    "cherry": (14, 4, 8),
    "maple": (18, -3, -6),
    "ginkgo": (15, 10, -12),
    "hydrangea": (-8, 2, 16),
    "pine": (-10, 3, -2),
    "reed": (10, 4, -10),
}

TIER_MONTHS = {
    "spring": (3, 4, 5),
    "summer": (6, 7, 8),
    "autumn": (9, 10, 11),
    "winter": (12, 1, 2),
}

TIME_SLOTS = ("morning", "noon", "dusk")


def _rng(seed: int, key: str) -> np.random.Generator:
    digest = stable_hash({"seed": seed, "key": key}, length=16)
    return np.random.default_rng(int(digest, 16))


def _render_frame(
    tier: str,
    species: str,
    time_slot: str,
    frame_index: int,
    rng: np.random.Generator,
    quality: float,
) -> np.ndarray:
    palette = TIER_PALETTES[tier]
    species_shift = np.asarray(SPECIES_SHIFT.get(species, (0, 0, 0)), dtype=np.float64)
    base = np.asarray(palette["base"], dtype=np.float64) + species_shift * 0.55
    accent = np.asarray(palette["accent"], dtype=np.float64) + species_shift * 0.35
    shadow = np.asarray(palette["shadow"], dtype=np.float64)
    y, x = np.mgrid[0:HEIGHT, 0:WIDTH]
    xn = x / max(WIDTH - 1, 1)
    yn = y / max(HEIGHT - 1, 1)
    phase = frame_index * 0.19
    frequency = 3.0 + (int(stable_hash(species, 2), 16) % 3)
    waves = (
        np.sin((xn * frequency + phase) * math.tau) * 0.45
        + np.cos((yn * (frequency + 1.0) - phase * 0.7) * math.tau) * 0.32
        + np.sin((xn + yn) * (frequency + 2.0) * math.tau + phase) * 0.23
    )
    foliage = np.clip((waves + 1.0) * 0.5, 0.0, 1.0)
    radial = np.sqrt((xn - 0.48) ** 2 + (yn - 0.58) ** 2)
    canopy = np.clip(1.0 - radial * 1.35, 0.0, 1.0)
    mix = np.clip(canopy * 0.70 + foliage * 0.30, 0.0, 1.0)
    image = base[None, None, :] * (1.0 - mix[:, :, None]) + accent[None, None, :] * mix[:, :, None]
    lower = np.clip((yn - 0.62) / 0.38, 0.0, 1.0)
    image = image * (1.0 - lower[:, :, None] * 0.45) + shadow[None, None, :] * (lower[:, :, None] * 0.45)

    frequency_x = 0.55 + float(rng.random()) * 0.35
    frequency_y = 0.45 + float(rng.random()) * 0.30
    texture_phase = float(rng.random()) * math.tau
    amplitude = palette["texture"] * 255.0 * (0.75 + 0.25 * min(quality / 10.0, 1.0))
    fine_pattern = (
        np.sin(x * frequency_x + y * frequency_y + texture_phase + frame_index * 0.35)
        + np.sin(x * 0.19 - y * 0.27 + texture_phase * 0.5)
        * 0.55
    )
    image += fine_pattern[:, :, None] * amplitude

    if tier == "spring":
        blossoms = (np.sin((x * 0.23 + y * 0.31 + frame_index * 0.8)) > 0.94).astype(np.float64)
        image += blossoms[:, :, None] * np.asarray((72, 48, 22), dtype=np.float64)
    elif tier == "autumn":
        leaves = (np.sin((x * 0.17 - y * 0.21 + frame_index * 0.5)) > 0.91).astype(np.float64)
        image += leaves[:, :, None] * np.asarray((55, 25, -8), dtype=np.float64)
    elif tier == "winter":
        snow = np.clip((yn - 0.60) * 2.4, 0.0, 1.0)
        image = image * (1.0 - snow[:, :, None] * 0.38) + np.asarray((222, 229, 231))[None, None, :] * (
            snow[:, :, None] * 0.38
        )

    if time_slot == "morning":
        image *= np.asarray((1.06, 1.01, 0.92))
    elif time_slot == "noon":
        image *= np.asarray((1.04, 1.04, 1.02))
    else:
        image *= np.asarray((0.86, 0.82, 0.76))
    image *= palette["brightness"]
    return np.clip(image, 0, 255).astype(np.uint8)


def _write_video(path: Path, frames: list[np.ndarray], bitrate_kbps: int) -> None:
    writer = imageio.get_writer(
        str(path),
        fps=FPS,
        codec="libx264",
        quality=None,
        bitrate=f"{bitrate_kbps}k",
        macro_block_size=1,
        output_params=["-movflags", "+faststart"],
    )
    try:
        for frame in frames:
            writer.append_data(frame)
    finally:
        writer.close()


def _generate_asset(
    assets_dir: Path,
    seed: int,
    tier: str,
    species: str,
    entry_index: int,
    replicate: int,
) -> dict[str, Any]:
    asset_id = f"{tier[:2].upper()}-{species[:4].upper()}-{replicate + 1:02d}"
    asset_dir = assets_dir / asset_id
    frames_dir = asset_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    time_slot = TIME_SLOTS[(entry_index + replicate) % len(TIME_SLOTS)]
    months = TIER_MONTHS[tier]
    month = months[(entry_index + replicate) % len(months)]
    day = 7 + (entry_index * 5 + replicate * 7) % 19
    year = 2025
    capture_date = f"{year:04d}-{month:02d}-{day:02d}"
    quality = round_number(7.0 + ((entry_index * 7 + replicate * 13 + 3) % 28) / 10.0)
    bitrate = 360 + ((entry_index * 37 + replicate * 83) % 260)
    rng = _rng(seed, asset_id)
    frames = [
        _render_frame(tier, species, time_slot, index, rng, quality)
        for index in range(FRAME_COUNT)
    ]
    for index, frame in enumerate(frames):
        imageio.imwrite(frames_dir / f"{index:06d}.png", frame)
    _write_video(asset_dir / "source.mp4", frames, bitrate)
    return {
        "asset_id": asset_id,
        "mp4": f"{asset_id}/source.mp4",
        "frames": f"{asset_id}/frames",
        "location": f"sample-garden-{((entry_index + replicate) % 4) + 1}",
        "capture_date": capture_date,
        "time_slot": time_slot,
        "species": [species],
        "annotated_tier": tier,
        "quality": quality,
        "bitrate_kbps": bitrate,
        "fps": FPS,
        "width": WIDTH,
        "height": HEIGHT,
        "frame_count": FRAME_COUNT,
        "notes": "fixed-seed synthetic time-lapse sample",
    }


def _rotation_payload(version: str, revision: bool = False) -> dict[str, Any]:
    entries = []
    for index, (species, tier, min_shots, target) in enumerate(ROTATION_ENTRIES):
        effective_min = min_shots
        effective_target = target
        if revision and species == "ginkgo" and tier == "autumn":
            effective_min = 2
            effective_target = 3.0
        entries.append(
            {
                "entry_id": f"rot-{species}-{tier}",
                "species": species,
                "tier": tier,
                "priority": {
                    "spring": 1,
                    "summer": 2,
                    "autumn": 3,
                    "winter": 4,
                }[tier],
                "min_shots": effective_min,
                "target_duration_s": effective_target,
                "note": (
                    "局部修订：秋季银杏由 1 个最短镜头调整为 2 个"
                    if revision and species == "ginkgo" and tier == "autumn"
                    else ""
                ),
            }
        )
    return {
        "rotation_version": version,
        "tier_order": ["spring", "summer", "autumn", "winter"],
        "entries": entries,
    }


def _inject_faults(out: Path) -> list[str]:
    annotations_path = out / "assets" / "annotations.json"
    payload = read_json(annotations_path)
    records = payload["assets"]
    affected = []
    first = records[0]
    frames_dir = out / "assets" / first["frames"]
    shutil.rmtree(frames_dir, ignore_errors=True)
    affected.append(first["asset_id"] + ":E_MISSING_FRAMES")

    second = records[1]
    second["bitrate_kbps"] = None
    affected.append(second["asset_id"] + ":E_MISSING_BITRATE")

    third = records[2]
    frames = sorted((out / "assets" / third["frames"]).glob("*.png"))
    short_frames = [
        imageio.imread(path) for path in frames[: max(1, len(frames) - 3)]
    ]
    _write_video(out / "assets" / third["mp4"], short_frames, 700)
    affected.append(third["asset_id"] + ":E_FRAME_COUNT_MISMATCH")
    write_json(annotations_path, payload)
    return affected


def generate_sample(out: Path, seed: int = 20261130, force: bool = False, faults: bool = False) -> dict[str, Any]:
    out = out.resolve()
    if out.exists() and any(out.iterdir()):
        if not force:
            raise FileExistsError(f"output directory is not empty: {out} (use --force)")
        shutil.rmtree(out)
    assets_dir = out / "assets"
    design_dir = out / "design"
    assets_dir.mkdir(parents=True, exist_ok=True)
    design_dir.mkdir(parents=True, exist_ok=True)
    annotations = []
    for entry_index, (species, tier, _, _) in enumerate(ROTATION_ENTRIES):
        for replicate in range(3):
            annotations.append(
                _generate_asset(
                    assets_dir,
                    seed,
                    tier,
                    species,
                    entry_index,
                    replicate,
                )
            )
    annotations.sort(key=lambda item: item["asset_id"])
    write_json(
        assets_dir / "annotations.json",
        {
            "schema_version": 1,
            "seed": seed,
            "assets": annotations,
        },
    )
    zone_map = {
        "map_version": "zones-v1",
        "zones": [
            {
                "zone_id": zone["zone_id"],
                "name": zone["name"],
                "polygon": [
                    [index * 30, 0],
                    [(index + 1) * 30, 0],
                    [(index + 1) * 30, 100],
                    [index * 30, 100],
                ],
            }
            for index, zone in enumerate(ZONES)
        ],
    }
    write_json(design_dir / "zone_map.json", zone_map)
    design = {
        "design_id": "sample-garden-seasonal-rotation",
        "design_version": "design-v1",
        "zone_map_path": "zone_map.json",
        "defaults": {
            "total_duration_limit_s": 18.0,
            "min_shot_duration_s": 1.25,
            "transition_duration_s": 0.4,
        },
        "zones": ZONES,
    }
    write_json(design_dir / "planting_design.json", design)
    write_json(design_dir / "rotation_v1.json", _rotation_payload("rot-v1"))
    write_json(design_dir / "rotation_v2.json", _rotation_payload("rot-v2", revision=True))
    fault_codes = _inject_faults(out) if faults else []
    scenario = {
        "seed": seed,
        "asset_count": len(annotations),
        "zones": [zone["zone_id"] for zone in ZONES],
        "rotation_versions": ["rot-v1", "rot-v2"],
        "faults": fault_codes,
        "usage": {
            "run": (
                f"python -m seasonal_studio run --assets {out}/assets "
                f"--design {out}/design/planting_design.json "
                f"--rotation {out}/design/rotation_v1.json "
                f"--out {out}/../runs/v1 --store {out}/../runs/store"
            ),
            "revise": (
                f"python -m seasonal_studio revise --assets {out}/assets "
                f"--design {out}/design/planting_design.json "
                f"--rotation {out}/design/rotation_v2.json "
                f"--out {out}/../runs/v2 --store {out}/../runs/store"
            ),
        },
    }
    write_json(out / "scenario.json", scenario)
    return scenario
