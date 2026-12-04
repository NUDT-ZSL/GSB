"""固定种子样本生成：器官三角网格、层级、切面、光照、相机与教学步骤序列.

同一 seed 重复运行得到完全一致的数据文件.
"""
from __future__ import annotations

import json
import os

import numpy as np

SEED = 42


def make_sphere(center, radius, n_lon=28, n_lat=16):
    lons = np.linspace(0.0, 2.0 * np.pi, n_lon, endpoint=False)
    lats = np.linspace(-np.pi / 2.0, np.pi / 2.0, n_lat)
    verts = []
    for lat in lats:
        for lon in lons:
            verts.append(
                [
                    center[0] + radius * np.cos(lat) * np.cos(lon),
                    center[1] + radius * np.cos(lat) * np.sin(lon),
                    center[2] + radius * np.sin(lat),
                ]
            )
    faces = []
    for i in range(n_lat - 1):
        for j in range(n_lon):
            a = i * n_lon + j
            b = i * n_lon + (j + 1) % n_lon
            c = (i + 1) * n_lon + j
            d = (i + 1) * n_lon + (j + 1) % n_lon
            faces.append([a, b, c])
            faces.append([b, d, c])
    return np.array(verts, dtype=np.float64), np.array(faces, dtype=np.int64)


def make_cylinder(axis_y, axis_z, radius, x0, x1, n_seg=48):
    """轴线平行 x 的圆柱侧壁（轮廓半径解析值 = radius）."""
    angs = np.linspace(0.0, 2.0 * np.pi, n_seg, endpoint=False)
    ring = np.stack([np.cos(angs), np.sin(angs)], axis=1)
    verts = []
    for x in (x0, x1):
        for cx, cy in ring:
            verts.append([x, axis_y + radius * cx, axis_z + radius * cy])
    faces = []
    for j in range(n_seg):
        a = j
        b = (j + 1) % n_seg
        c = n_seg + j
        d = n_seg + (j + 1) % n_seg
        faces.append([a, b, c])
        faces.append([b, d, c])
    return np.array(verts, dtype=np.float64), np.array(faces, dtype=np.int64)


def build_sample(data_dir: str, seed: int = SEED) -> None:
    rng = np.random.default_rng(seed)
    _ = rng.random()  # 固定消耗，保证种子参与生成流程

    os.makedirs(data_dir, exist_ok=True)

    organ_specs = [
        (1, "body_wall", None, (0.85, 0.75, 0.65), make_sphere((0.0, 0.0, 0.0), 5.0)),
        (2, "outer_organ", 1, (0.80, 0.40, 0.35), make_sphere((0.5, 0.0, 0.0), 2.5)),
        (3, "inner_organ", 2, (0.90, 0.60, 0.20), make_sphere((0.5, 0.0, 0.0), 1.2)),
        (4, "vessel", 1, (0.55, 0.30, 0.60),
         make_cylinder(1.5, 0.5, 0.8, -1.0, 4.0, n_seg=720)),
        (5, "gland_a", 1, (0.40, 0.65, 0.45), make_sphere((-2.5, 1.0, 1.5), 1.0)),
        (6, "gland_b", 5, (0.35, 0.50, 0.80), make_sphere((-2.5, 1.0, 3.2), 0.9)),
        (7, "stray", 99, (0.70, 0.70, 0.30), make_sphere((1.5, -2.5, 0.5), 0.7)),
    ]

    arrays = {}
    organs_cfg = []
    for oid, name, parent, color, (v, f) in organ_specs:
        arrays[f"organ_{oid}_v"] = v
        arrays[f"organ_{oid}_f"] = f
        organs_cfg.append({"id": oid, "name": name, "parent": parent, "color": list(color)})

    config = {
        "seed": seed,
        "resolution": 360,
        "organs": organs_cfg,
        "plane": {"normal": [0.0, 0.0, 1.0], "offset": 1.0},
        "light_dir": [0.3, 0.5, 0.8],
        "cameras": [
            {"name": "front", "eye": [0.0, 0.0, 14.0], "center": [0.0, 0.0, 0.0],
             "up": [0.0, 1.0, 0.0], "half_height": 6.0},
            {"name": "oblique", "eye": [8.0, 4.0, 11.0], "center": [0.0, 0.0, 0.0],
             "up": [0.0, 1.0, 0.0], "half_height": 6.0},
        ],
        "steps": [
            {"name": "整体外观", "toggles": {}, "plane_offset": 10.0, "camera": 0},
            {"name": "切开体壁", "toggles": {}, "plane_offset": 1.0, "camera": 0},
            {"name": "隐藏外层", "toggles": {"2": False}, "plane_offset": 0.5,
             "camera": 0},
            {"name": "斜位观察", "toggles": {}, "plane_offset": 0.0, "camera": 1},
        ],
    }

    np.savez(os.path.join(data_dir, "meshes.npz"), **arrays)
    with open(os.path.join(data_dir, "config.json"), "w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False, indent=1)
