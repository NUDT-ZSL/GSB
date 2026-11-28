from __future__ import annotations

import copy
from pathlib import Path

from taa_lab.config import default_config
from taa_lab.generator import generate_scene


def small_config(frame_count: int = 6) -> dict:
    config = default_config()
    config.update({"width": 40, "height": 28, "frame_count": frame_count, "supersample": 2})
    config["camera"]["path"] = config["camera"]["path"][:frame_count]
    config["showcase"]["open"] = config["showcase"]["open"][:frame_count]
    config["showcase"]["slide_x"] = config["showcase"]["slide_x"][:frame_count]
    config["lighting"] = config["lighting"][:frame_count]
    config["taa"]["history_reset_span"] = 4
    return config


def generated_scene(root: Path, frame_count: int = 6) -> Path:
    scene = root / "scene"
    generate_scene(small_config(frame_count), scene)
    return scene


def clone_scene(source: Path, target: Path) -> Path:
    import shutil

    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)
    return target


def local_change() -> dict:
    return {
        "camera_path": {
            "2": {"eye": [0.22, 0.12, 3.4], "target": [0.12, 0.0, -0.2]}
        },
        "showcase": {"2": {"open": 0.2, "slide_x": 0.02}},
    }


def deep_copy(data: dict) -> dict:
    return copy.deepcopy(data)

