"""高度场步进通视判定与遮挡类型识别。"""
from __future__ import annotations

import math

import numpy as np

LAYER_ORDER = ("base", "cutwall", "vegetation")
OCCLUSION_TYPES = ("terrain", "cutwall", "vegetation")


def bilinear(field: np.ndarray, px: float, py: float) -> float:
    """像素坐标（浮点）双线性采样，越界按边缘截断。"""
    rows, cols = field.shape
    px = min(max(px, 0.0), cols - 1.0 - 1e-9)
    py = min(max(py, 0.0), rows - 1.0 - 1e-9)
    x0 = int(math.floor(px))
    y0 = int(math.floor(py))
    fx = px - x0
    fy = py - y0
    return (
        field[y0, x0] * (1 - fx) * (1 - fy)
        + field[y0, x0 + 1] * fx * (1 - fy)
        + field[y0 + 1, x0] * (1 - fx) * fy
        + field[y0 + 1, x0 + 1] * fx * fy
    )


def march_los(layers: dict, cell: float, eye: tuple, target: tuple,
              step: float = 0.5) -> dict:
    """沿 eye -> target 视线步进，遇首个高于视线的采样点即停止。

    eye/target 为 (x, y, z)，单位米。返回 visible 与 blocker
    （含坐标、像素位置与遮挡类型；可见时 blocker 为 None）。
    遮挡类型按累积图层判定：base 超高 -> terrain；
    base+cutwall 超高 -> cutwall；其余 -> vegetation。
    """
    total = layers["base"] + layers["cutwall"] + layers["vegetation"]
    ex, ey, ez = eye
    tx, ty, tz = target
    dist = math.dist(eye, target)
    n = max(2, int(dist / step))
    for i in range(1, n):  # 终点（标志牌面）本身不计入遮挡
        t = i / n
        x = ex + (tx - ex) * t
        y = ey + (ty - ey) * t
        z = ez + (tz - ez) * t
        px = x / cell
        py = y / cell
        if bilinear(total, px, py) > z + 1e-9:
            zb = bilinear(layers["base"], px, py)
            zc = zb + bilinear(layers["cutwall"], px, py)
            if zb > z:
                kind = "terrain"
            elif zc > z:
                kind = "cutwall"
            else:
                kind = "vegetation"
            return {
                "visible": False,
                "blocker": {
                    "x": float(x), "y": float(y), "z": float(bilinear(total, px, py)),
                    "px": float(px), "py": float(py), "type": kind,
                    "t": float(t),
                    # 在目标端（标志）抬高多少可使视线越过该遮挡点
                    "clear_raise": float((bilinear(total, px, py) - z) / t),
                },
            }
    return {"visible": True, "blocker": None}


def assess_signs(layers: dict, cell: float, signs: list,
                 sight_points: list, step: float = 0.5) -> list:
    """逐标志对所有关联视线采样点做通视判定，并汇总遮挡物编号。"""
    results = []
    occluder_registry = {}

    for sign in signs:
        target = (
            sign["x"] * cell,
            sign["y"] * cell,
            sign["ground_z"] + sign["pole_height"],
        )
        entries = []
        for sp_id in sign["sight_point_ids"]:
            sp = sight_points[sp_id]
            eye = (sp["x"] * cell, sp["y"] * cell, sp["ground_z"] + sp["eye_height"])
            r = march_los(layers, cell, eye, target, step)
            entry = {"sight_point_id": sp_id, "visible": r["visible"]}
            if not r["visible"]:
                b = r["blocker"]
                key = (round(b["px"]), round(b["py"]), b["type"])
                if key not in occluder_registry:
                    occluder_registry[key] = "O%02d" % (len(occluder_registry) + 1)
                entry["blocker"] = b
                entry["occluder_id"] = occluder_registry[key]
            entries.append(entry)

        blocked = [e for e in entries if not e["visible"]]
        first = None
        if blocked:
            first = min(blocked, key=lambda e: (e["sight_point_id"], e["blocker"]["t"]))
        results.append({
            "sign_id": sign["id"],
            "visible": not blocked,
            "n_sight_points": len(entries),
            "n_blocked": len(blocked),
            "sightlines": entries,
            "first_blocker": (first or {}).get("blocker"),
            "first_occluder_id": (first or {}).get("occluder_id"),
        })
    return results
