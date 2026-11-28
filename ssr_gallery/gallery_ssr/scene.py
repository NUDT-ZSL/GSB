"""Deterministic gallery scene generator and scene file IO."""

from __future__ import annotations

import json

import numpy as np

SCENE_FORMAT_VERSION = 1


def _rounded(values, digits=6):
    return [round(float(v), digits) for v in values]


def generate_scene(seed, width=96, height=64):
    """Build a deterministic gallery scene dict from an integer seed."""
    rng = np.random.default_rng(seed)

    room_min = [0.0, 0.0, 0.0]
    room_max = [12.0, 9.0, 4.0]
    materials = {
        "floor": {"color": [0.32, 0.30, 0.28], "reflectivity": 0.25},
        "ceiling": {"color": [0.80, 0.80, 0.82], "reflectivity": 0.10},
        "wall_x0": {"color": [0.72, 0.55, 0.40], "reflectivity": 0.35},
        "wall_x1": {"color": [0.40, 0.58, 0.72], "reflectivity": 0.35},
        "wall_y0": {"color": [0.55, 0.68, 0.50], "reflectivity": 0.35},
        "wall_y1": {"color": [0.68, 0.60, 0.45], "reflectivity": 0.35},
    }

    palette = [
        [0.85, 0.30, 0.25],
        [0.25, 0.55, 0.85],
        [0.90, 0.75, 0.30],
        [0.45, 0.75, 0.45],
    ]
    obstacles = []
    count = 3
    for index in range(count):
        cx = float(rng.uniform(3.0, 9.0))
        cy = float(rng.uniform(2.0, 7.0))
        sx = float(rng.uniform(0.8, 1.6))
        sy = float(rng.uniform(0.8, 1.6))
        sz = float(rng.uniform(1.0, 2.2))
        obstacles.append(
            {
                "min": _rounded([cx - sx * 0.5, cy - sy * 0.5, 0.0]),
                "max": _rounded([cx + sx * 0.5, cy + sy * 0.5, sz]),
                "color": palette[index % len(palette)],
                "reflectivity": round(float(rng.uniform(0.4, 0.7)), 4),
            }
        )

    scene = {
        "format_version": SCENE_FORMAT_VERSION,
        "seed": int(seed),
        "resolution": {"width": int(width), "height": int(height)},
        "room": {"min": room_min, "max": room_max, "materials": materials},
        "obstacles": obstacles,
        "antenna": {
            "position": _rounded(rng.uniform([2.0, 2.0, 2.2], [10.0, 7.0, 3.4])),
            "direction": _rounded(
                np.array([0.2, 1.0, -0.15]) / np.linalg.norm([0.2, 1.0, -0.15])
            ),
            "frequency_ghz": round(float(rng.uniform(2.0, 6.0)), 4),
            "power_dbm": 20.0,
            "pattern": {"kind": "cosine", "exponent": 2.0},
        },
        "camera": {
            "position": [6.0, 0.6, 2.9],
            "target": [6.0, 6.0, 0.9],
            "up": [0.0, 0.0, 1.0],
            "fov_y_deg": 60.0,
        },
        "render": {
            "max_bounces": 3,
            "max_distance": 30.0,
            "thickness": 0.05,
            "max_steps": 400,
            "background_color": [0.05, 0.06, 0.09],
        },
    }
    return scene


def mutate_scene(scene, mutation, rng):
    """Return a mutated deep copy of a scene dict."""
    new_scene = json.loads(json.dumps(scene))
    kind = mutation["kind"]
    if kind == "antenna_position":
        delta = np.asarray(mutation["delta"], dtype=np.float64)
        pos = np.asarray(new_scene["antenna"]["position"], dtype=np.float64)
        new_scene["antenna"]["position"] = _rounded(pos + delta)
    elif kind == "frequency":
        new_scene["antenna"]["frequency_ghz"] = round(
            float(mutation["frequency_ghz"]), 4
        )
    elif kind == "obstacle_shift":
        index = int(mutation["index"])
        delta = np.asarray(mutation["delta"], dtype=np.float64)
        obs = new_scene["obstacles"][index]
        obs["min"] = _rounded(np.asarray(obs["min"]) + delta)
        obs["max"] = _rounded(np.asarray(obs["max"]) + delta)
    else:
        raise ValueError("unknown mutation kind: %s" % kind)
    return new_scene


def save_scene(scene, path):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(scene, handle, indent=2, sort_keys=True)
        handle.write("\n")


def load_scene(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)
