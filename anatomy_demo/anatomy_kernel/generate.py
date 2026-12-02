"""Generate the fixed-seed demo dataset (hierarchy, meshes, op sequence)."""

import argparse
import json
import random
from pathlib import Path
from typing import Any

from .geometry import make_box_mesh, make_ellipsoid_mesh

DEFAULT_SEED = 20261203


def _box_organ(
    organ_id: str,
    name: str,
    parent: str | None,
    lo: tuple[float, float, float],
    hi: tuple[float, float, float],
    default_visible: bool = True,
    default_opacity: float = 1.0,
    aliases: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": organ_id,
        "name": name,
        "parent": parent,
        "bbox": [list(lo), list(hi)],
        "mesh": [
            [list(vertex) for vertex in tri] for tri in make_box_mesh(lo, hi)
        ],
        "default_visible": default_visible,
        "default_opacity": default_opacity,
        "aliases": aliases or [],
    }


def _ellipsoid_organ(
    organ_id: str,
    name: str,
    parent: str | None,
    center: tuple[float, float, float],
    radii: tuple[float, float, float],
    default_visible: bool = True,
    default_opacity: float = 1.0,
    aliases: list[str] | None = None,
) -> dict[str, Any]:
    mesh = make_ellipsoid_mesh(center, radii, segments=12, rings=8)
    lo = tuple(center[i] - radii[i] for i in range(3))
    hi = tuple(center[i] + radii[i] for i in range(3))
    return {
        "id": organ_id,
        "name": name,
        "parent": parent,
        "bbox": [list(lo), list(hi)],
        "mesh": [[list(v) for v in tri] for tri in mesh],
        "default_visible": default_visible,
        "default_opacity": default_opacity,
        "aliases": aliases or [],
    }


def build_hierarchy_data(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    rng = random.Random(seed)
    trunk_alpha = rng.choice([0.85, 0.9, 0.95])
    cavity_alpha = rng.choice([0.5, 0.55, 0.6])
    organ_alpha = rng.choice([0.9, 0.95, 1.0])

    organs = [
        _box_organ(
            "O01", "躯干", None,
            (-2.2, -3.2, -1.3), (2.2, 3.2, 1.3),
            default_opacity=trunk_alpha, aliases=["身体", "体腔外壳"],
        ),
        _box_organ(
            "O02", "胸腔", "O01",
            (-1.7, 0.1, -1.05), (1.7, 2.9, 1.05),
            default_opacity=cavity_alpha, aliases=["thoracic cavity"],
        ),
        _ellipsoid_organ(
            "O03", "左肺", "O02",
            (-0.85, 1.55, 0.0), (0.62, 1.05, 0.7),
            default_opacity=organ_alpha, aliases=["left lung"],
        ),
        _ellipsoid_organ(
            "O04", "右肺", "O02",
            (0.85, 1.55, 0.0), (0.62, 1.05, 0.7),
            default_opacity=organ_alpha, aliases=["right lung"],
        ),
        _ellipsoid_organ(
            "O05", "心脏", "O02",
            (0.05, 1.25, 0.15), (0.42, 0.55, 0.45),
            default_opacity=organ_alpha, aliases=["heart"],
        ),
        _box_organ(
            "O10", "胸骨", "O02",
            (-0.28, 0.55, 0.78), (0.28, 2.35, 1.18),
            default_opacity=1.0, aliases=["sternum"],
        ),
        _box_organ(
            "O06", "腹腔", "O01",
            (-1.7, -2.9, -1.05), (1.7, 0.1, 1.05),
            default_opacity=cavity_alpha, aliases=["abdominal cavity"],
        ),
        _ellipsoid_organ(
            "O07", "肝脏", "O06",
            (0.75, -1.55, 0.0), (0.75, 0.62, 0.6),
            default_opacity=organ_alpha, aliases=["liver"],
        ),
        _ellipsoid_organ(
            "O08", "胃", "O06",
            (-0.75, -1.45, 0.05), (0.55, 0.7, 0.55),
            default_opacity=organ_alpha, aliases=["stomach"],
        ),
        _ellipsoid_organ(
            "O09", "肾脏", "O06",
            (-0.55, -1.5, -0.55), (0.3, 0.45, 0.28),
            default_opacity=organ_alpha, aliases=["kidney"],
        ),
        _box_organ(
            "O12", "膈肌", "O01",
            (-1.7, -0.08, -1.05), (1.7, 0.08, 1.05),
            default_opacity=0.8, aliases=["diaphragm"],
        ),
    ]
    return {
        "seed": seed,
        "meta": {
            "viewpoint": [0.0, 0.0, 14.0],
            "sample_step": 0.25,
            "conflict_threshold": 0.5,
            "description": "固定种子生成的胸腹腔器官层级演示样本",
        },
        "generation": {
            "trunk_default_opacity": trunk_alpha,
            "cavity_default_opacity": cavity_alpha,
            "organ_default_opacity": organ_alpha,
        },
        "organs": organs,
    }


def build_ops_data(seed: int = DEFAULT_SEED) -> list[dict[str, Any]]:
    rng = random.Random(seed + 1)
    trunk_opacity = rng.choice([0.4, 0.45, 0.5])
    lung_opacity = rng.choice([0.15, 0.2, 0.25])
    return [
        {"op": "select", "id": "O01"},
        {"op": "opacity", "id": "O01", "value": trunk_opacity},
        {"op": "clip", "target": "O07", "normal": [0.0, 1.0, 0.0], "offset": -1.5},
        {"op": "clip", "target": "O05", "normal": [0.0, 1.0, 0.0], "offset": 4.0},
        {"op": "clip", "target": "O05", "normal": [0.0, 1.0, 0.0], "offset": 1.8},
        {"op": "hide", "id": "O02"},
        {"op": "clip", "target": "O05", "normal": [0.0, 1.0, 0.0], "offset": 1.2},
        {"op": "show", "id": "O02"},
        {"op": "clip", "target": "O05", "normal": [0.0, 1.0, 0.0], "offset": 1.2},
        {"op": "opacity", "id": "O03", "value": lung_opacity},
        {"op": "rollback", "version": 7},
        {"op": "show", "id": "O02"},
        {"op": "clip", "target": "O05", "normal": [0.0, 1.0, 0.0], "offset": 1.2},
        {"op": "select", "id": "O05"},
    ]


def build_bad_ops_data() -> list[dict[str, Any]]:
    return [
        {"op": "frobnicate", "id": "O01"},
        {"op": "opacity", "id": "O01", "value": 1.7},
        {"op": "opacity", "id": "O01", "value": -0.2},
        {"op": "hide", "id": "O04"},
        {"op": "opacity", "id": "O01", "value": 0.3},
        {"op": "clip", "target": "O99", "normal": [0, 1, 0], "offset": 0.0},
    ]


def write_dataset(out_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    hierarchy = build_hierarchy_data(seed)
    ops = build_ops_data(seed)
    bad_ops = build_bad_ops_data()

    hier_path = out / "anatomy_hierarchy.json"
    hier_path.write_text(
        json.dumps(hierarchy, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    ops_path = out / "ops.jsonl"
    ops_path.write_text(
        "\n".join(json.dumps(op, ensure_ascii=False) for op in ops) + "\n",
        encoding="utf-8",
    )
    bad_path = out / "bad_ops.jsonl"
    bad_path.write_text(
        "\n".join(json.dumps(op, ensure_ascii=False) for op in bad_ops) + "\n",
        encoding="utf-8",
    )

    from .boundary import boundary_checklist

    checklist_path = out / "boundary_checklist.json"
    checklist_path.write_text(
        json.dumps(boundary_checklist(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "hierarchy": hier_path,
        "ops": ops_path,
        "bad_ops": bad_path,
        "checklist": checklist_path,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成固定种子解剖层级演示样本")
    parser.add_argument("--out", default="data", help="输出目录（默认 data）")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)
    paths = write_dataset(args.out, args.seed)
    for key, path in paths.items():
        print(f"generated {key}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
