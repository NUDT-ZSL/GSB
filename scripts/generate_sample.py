#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from seismic_exhibit.models import parse_project  # noqa: E402
from seismic_exhibit.travel_time import resolve_ray, travel_time_to_point  # noqa: E402


def build_project(seed: int) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    thickness_base = np.array([10.5, 14.0, 18.5, 27.0], dtype=float)
    thickness = np.round(thickness_base * rng.uniform(0.92, 1.08, size=4), 2)
    vs_base = np.array([190.0, 255.0, 370.0, 680.0], dtype=float)
    vs = np.round(vs_base * rng.uniform(0.94, 1.06, size=4), 2)
    density = np.round(
        np.array([1810.0, 1870.0, 1960.0, 2070.0]) * rng.uniform(0.98, 1.02, size=4),
        1,
    )
    damping = np.round(
        np.array([0.040, 0.034, 0.025, 0.014]) * rng.uniform(0.9, 1.1, size=4),
        4,
    )
    total_depth = float(np.sum(thickness))

    layers = []
    top = 0.0
    for index in range(4):
        layers.append(
            {
                "id": f"L{index + 1}",
                "top_depth": round(top, 2),
                "thickness": float(thickness[index]),
                "vs": float(vs[index]),
                "density": float(density[index]),
                "damping": float(damping[index]),
            }
        )
        top += float(thickness[index])

    source_x = round(float(rng.uniform(42.0, 58.0)), 2)
    source_depth = round(float(rng.uniform(0.38, 0.46) * total_depth), 2)
    magnitude = round(float(rng.uniform(5.9, 6.5)), 2)
    frequency = round(float(rng.uniform(3.0, 3.8)), 2)
    floors = []
    mass_base = np.linspace(410000.0, 330000.0, 6)
    stiffness_base = np.linspace(2.55e8, 1.75e8, 6)
    masses = mass_base * rng.uniform(0.97, 1.03, size=6)
    stiffnesses = stiffness_base * rng.uniform(0.96, 1.04, size=6)
    for index in range(6):
        floors.append(
            {
                "level": index + 1,
                "mass": round(float(masses[index]), 1),
                "story_stiffness": round(float(stiffnesses[index]), 1),
                "story_height": round(float(rng.uniform(3.35, 3.75)), 2),
            }
        )

    slices = [
        {"id": f"T{index + 1:02d}", "time": float(value)}
        for index, value in enumerate(np.round(0.02 + 0.10 * np.arange(12), 2))
    ]
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "project_id": "seismic-exhibit-demo",
        "title": "防震减灾科普馆确定性地震波-场地-结构演示工程",
        "site": {"layers": layers},
        "source": {
            "x": source_x,
            "depth": source_depth,
            "magnitude": magnitude,
            "amplitude": 0.022,
            "dominant_frequency_hz": frequency,
            "rise_time": 0.055,
            "decay_time": 0.62,
        },
        "grid": {
            "x_min": -100.0,
            "x_max": 100.0,
            "nx": 101,
            "z_min": 0.0,
            "z_max": round(total_depth, 2),
            "nz": 65,
        },
        "building": {
            "foundation": {"x": 0.0, "depth": 0.0},
            "damping_ratio": 0.05,
            "floors": floors,
        },
        "time": {
            "dt": 0.005,
            "duration": 3.2,
            "alignment_tolerance": 0.02,
            "slices": slices,
        },
        "generator": {
            "script": "scripts/generate_sample.py",
            "seed": int(seed),
            "deterministic": True,
        },
    }

    project = parse_project(payload)
    base = travel_time_to_point(
        project.site,
        project.source,
        project.building.foundation.x,
        project.building.foundation.depth,
    )
    ray = resolve_ray(
        project.site,
        project.source,
        project.building.foundation.x,
        project.building.foundation.depth,
    )
    payload["expected"] = {
        "base_arrival_s": float(base["time"]),
        "source_to_base_distance_m": round(float(base["distance"]), 6),
        "ray_mode": ray["mode"],
        "travel_time_algorithm": "direct_snell_plus_critical_head_wave",
        "time_origin": "event_origin_seconds",
        "note": "由仓库内解析到时函数计算；仅用于样本自检，不参与引擎默认值修补。",
    }
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate deterministic exhibit sample")
    parser.add_argument("--seed", type=int, default=20261129)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "samples" / "demo_project.json",
    )
    args = parser.parse_args()
    payload = build_project(args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(
        json.dumps(
            {
                "output": str(args.output),
                "seed": args.seed,
                "project_id": payload["project_id"],
                "expected_base_arrival_s": payload["expected"]["base_arrival_s"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
