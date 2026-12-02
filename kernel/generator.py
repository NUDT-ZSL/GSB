"""确定性园林场景生成器。

固定种子 -> 固定场景文件，可复现，是无真实景观资产时的唯一输入来源。
内置样本 autumn_block：主游步道在秋季（8 月起）被快速生长的植被遮断。
"""

import json
import math
import os
import random

from .model import ASPECTS

GROWTH_BASE = [0.02, 0.02, 0.04, 0.06, 0.08, 0.09, 0.10, 0.12, 0.14, 0.10, 0.05, 0.03]


def _sun_altitudes(rng, month, hours=12):
    """逐月逐时太阳高度角：夏季高、冬季低的确定曲线 + 种子抖动。"""
    peak = 28.0 + 40.0 * math.sin(math.pi * (month - 1) / 11.0)
    jitter = rng.uniform(-1.5, 1.5)
    alts = []
    for h in range(hours):
        alt = peak * math.sin(math.pi * h / (hours - 1)) + jitter
        alts.append(round(max(0.0, alt), 2))
    return alts


def generate(seed, width, height, scene_id=None, autumn_block=False, n_months=12):
    """按固定种子生成场景字典（确定性）。"""
    rng = random.Random(seed)
    scene_id = scene_id or "garden_%s_%dx%d" % (seed, width, height)
    mid_y = height // 2
    seg_lo, seg_hi = width // 3, (2 * width) // 3

    blocks = []
    for y in range(height):
        for x in range(width):
            idx = y * width + x
            bid = "B%04d" % idx
            on_path = (y == mid_y)
            in_segment = seg_lo <= x <= seg_hi
            if on_path:
                ground = "PATH"
            elif autumn_block and in_segment:
                ground = rng.choice(["ROCK", "WATER"])  # 切段两侧，逼出唯一走廊
            else:
                ground = rng.choices(
                    ["MEADOW", "SHRUB", "ROCK", "WATER"],
                    weights=[70, 20, 5, 5],
                )[0]
            if autumn_block and on_path and in_segment:
                density = 0.40  # 秋季高速生长下于 8 月越过遮蔽阈值
            elif ground in ("ROCK", "WATER"):
                density = 0.0
            else:
                density = round(rng.uniform(0.05, 0.30), 3)
            blocks.append({
                "id": bid,
                "x": x,
                "y": y,
                "aspect": rng.choice(ASPECTS),
                "vegetation_density": density,
                "ground_type": ground,
            })

    def bid_at(x, y):
        return "B%04d" % (y * width + x)

    entrances = [{"id": "EN1", "block": bid_at(0, mid_y)}]
    spots = [
        {"id": "SP1", "block": bid_at(width - 1, mid_y)},
        {"id": "SP2", "block": bid_at(max(0, seg_lo - 1), mid_y)},
    ]
    months = []
    for m in range(1, n_months + 1):
        base = GROWTH_BASE[(m - 1) % 12]
        months.append({
            "month": m,
            "growth_rate": round(base * rng.uniform(0.95, 1.05), 4),
            "sun_altitudes": _sun_altitudes(rng, m),
        })
    return {
        "scene_id": scene_id,
        "seed": seed,
        "grid": {"width": width, "height": height},
        "blocks": blocks,
        "entrances": entrances,
        "spots": spots,
        "rules": {},
        "months": months,
    }


def write_scene(scene, directory):
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "%s.json" % scene["scene_id"])
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(scene, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    return path


def build_samples(directory):
    """生成内置样本集；返回 {样本名: 路径}。重复生成结果逐字节一致。"""
    outputs = {}
    specs = [
        ("small", generate(7, 6, 4, scene_id="small")),
        ("autumn_block", generate(42, 12, 5, scene_id="autumn_block", autumn_block=True)),
        ("large", generate(2026, 24, 12, scene_id="large")),
    ]
    for name, scene in specs:
        outputs[name] = write_scene(scene, directory)
    return outputs
