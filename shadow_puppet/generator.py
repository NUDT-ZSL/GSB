from __future__ import annotations

import copy
import json
import math
import random
from pathlib import Path
from typing import Any


DEFAULT_SEED = 20261203


def _deg(value: float) -> float:
    return math.radians(value)


def _base_scene(seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    upper_arm = round(rng.uniform(0.46, 0.52), 4)
    forearm = round(rng.uniform(0.39, 0.45), 4)
    hand = round(rng.uniform(0.14, 0.18), 4)
    target_angle = _deg(17.0 + rng.uniform(-4.0, 4.0))
    target_radius = upper_arm + forearm + hand - 0.31 + rng.uniform(-0.02, 0.02)
    target_position = [
        round(target_radius * math.cos(target_angle), 6),
        round(target_radius * math.sin(target_angle), 6),
        0.0,
    ]
    return {
        "schema_version": 1,
        "seed": seed,
        "production": "皮影剧目《灯幕留影》排练",
        "character": "arm-puppet-01",
        "units": "meters",
        "bones": [
            {
                "name": "shoulder",
                "parent": None,
                "offset": [0.0, 0.0, 0.0],
                "rotation_order": "Z",
                "angle_range": {"min": _deg(-165), "max": _deg(165)},
                "initial_angle": _deg(20),
            },
            {
                "name": "elbow",
                "parent": "shoulder",
                "offset": [upper_arm, 0.0, 0.0],
                "rotation_order": "Z",
                "angle_range": {"min": _deg(-5), "max": _deg(145)},
                "initial_angle": _deg(55),
            },
            {
                "name": "wrist",
                "parent": "elbow",
                "offset": [forearm, 0.0, 0.0],
                "rotation_order": "Z",
                "angle_range": {"min": _deg(-75), "max": _deg(75)},
                "initial_angle": _deg(10),
            },
        ],
        "end_effector_bone": "wrist",
        "tip_offset": [hand, 0.0, 0.0],
        "targets": [
            {
                "id": "prop_handle",
                "position": target_position,
                "end_effector_bone": "wrist",
            }
        ],
        "projection": {
            "origin": [0.0, 0.0, 0.0],
            "u": [1.0, 0.0, 0.0],
            "v": [0.0, 1.0, 0.0],
            "width": 4.0,
            "height": 2.5,
            "resolution": [960, 600],
            "shadow_width": 0.065,
            "gap_threshold_px": 2.5,
        },
        "tolerance": 0.005,
        "max_iterations": 80,
        "metadata": {
            "generated_by": "shadow_puppet.generator",
            "fixed_seed": seed,
            "bone_lengths": {
                "upper_arm": upper_arm,
                "forearm": forearm,
                "hand": hand,
            },
        },
    }


def build_scene(seed: int = DEFAULT_SEED, variant: str = "main") -> dict[str, Any]:
    scene = _base_scene(seed)
    if variant == "main":
        return scene
    if variant == "unreachable":
        scene = copy.deepcopy(scene)
        scene["production"] = "皮影剧目《灯幕留影》- 不可达样本"
        scene["variant"] = "unreachable"
        scene["targets"] = [
            {
                "id": "unreachable_prop",
                "position": [1.55, 0.0, 0.0],
                "end_effector_bone": "wrist",
            }
        ]
        return scene
    if variant == "restricted":
        scene = copy.deepcopy(scene)
        scene["production"] = "皮影剧目《灯幕留影》- 区间受限样本"
        scene["variant"] = "restricted"
        ranges = {
            "shoulder": (-30.0, 30.0),
            "elbow": (15.0, 70.0),
            "wrist": (-15.0, 15.0),
        }
        for bone in scene["bones"]:
            lower, upper = ranges[bone["name"]]
            bone["angle_range"] = {"min": _deg(lower), "max": _deg(upper)}
            bone["initial_angle"] = _deg((lower + upper) / 2.0)
        scene["targets"] = [
            {
                "id": "restricted_behind_prop",
                "position": [-0.82, 0.06, 0.0],
                "end_effector_bone": "wrist",
                "tolerance": 0.005,
            }
        ]
        return scene
    raise ValueError(f"unknown scene variant {variant!r}")


def write_scene(path: str | Path, data: dict[str, Any]) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def generate_files(
    *,
    seed: int = DEFAULT_SEED,
    output: str | Path = "data/shadow_puppet.json",
    samples_dir: str | Path | None = "data/samples",
) -> dict[str, Any]:
    output_path = Path(output)
    written: list[str] = []
    write_scene(output_path, build_scene(seed, "main"))
    written.append(str(output_path))
    if samples_dir is not None:
        sample_directory = Path(samples_dir)
        for variant in ("unreachable", "restricted"):
            sample_path = sample_directory / f"{variant}_scene.json"
            write_scene(sample_path, build_scene(seed, variant))
            written.append(str(sample_path))
    return {
        "ok": True,
        "seed": seed,
        "files": written,
    }
