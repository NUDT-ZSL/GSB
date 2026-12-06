"""固定种子路段样本生成器（分层高度场 + 清单真值）。"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

DEFAULT_SEED = 20261206
GRID_N = 160
CELL = 2.0  # m / pixel

ROAD_HALF_WIDTH_CELLS = 3
CUT_SECTIONS = ((35, 60), (105, 130))
CUT_WALL_HEIGHT = 8.0
CUT_WALL_SPAN_CELLS = 10
INNER_SLOPE_HEIGHT = 6.0
VEG_PATCHES = 8

SIGN_STATION_STEP = 14
SIGN_STATION_START = 15
SIGHT_POINT_STEP = 5
EYE_HEIGHT = 1.2
SIGHT_RANGE_M = 160.0

LIGHT = {"azimuth_deg": 300.0, "altitude_deg": 40.0}
NIGHT = {
    "ambient_lux": 0.2,
    "headlamp_intensity": 20000.0,
    "recognition_threshold": 10.0,
    "required_distance": 150.0,
}


def _smooth(noise, radius=4, passes=2):
    k = 2 * radius + 1
    kernel = np.ones(k) / k
    out = noise
    for _ in range(passes):
        out = np.apply_along_axis(lambda r: np.convolve(r, kernel, mode="same"), 0, out)
        out = np.apply_along_axis(lambda r: np.convolve(r, kernel, mode="same"), 1, out)
    return out


def road_center_x(j):
    """道路中心线列坐标（像素），j 为行号。"""
    return GRID_N / 2.0 + 25.0 * math.sin(2.0 * math.pi * j / 120.0)


def generate(seed=DEFAULT_SEED, out_dir="data"):
    rng = np.random.default_rng(seed)
    n = GRID_N
    cell = CELL

    # --- 分层高度场 ---
    base = 2.0 * _smooth(rng.random((n, n)), radius=5, passes=3)
    base += np.linspace(0.0, 4.0, n)[:, None]  # 纵向缓坡

    cutwall = np.zeros((n, n))
    hw = ROAD_HALF_WIDTH_CELLS
    for j0, j1 in CUT_SECTIONS:
        for j in range(j0, j1):
            cx = road_center_x(j)
            for side in (-1, 1):
                for o in range(hw + 1, hw + 1 + CUT_WALL_SPAN_CELLS):
                    col = int(round(cx)) + side * o
                    if 0 <= col < n:
                        cutwall[j, col] = max(
                            cutwall[j, col],
                            CUT_WALL_HEIGHT * (1.0 - (o - hw) / CUT_WALL_SPAN_CELLS),
                        )

    inner = np.zeros((n, n))
    for j in range(2, n - 2):
        d1 = road_center_x(j + 1) - road_center_x(j - 1)
        if abs(d1) < 0.6:  # 仅在弯道段布置内侧高坡
            continue
        d2 = road_center_x(j + 1) - 2 * road_center_x(j) + road_center_x(j - 1)
        side = -1 if d2 > 0 else 1  # 弯道内侧
        cx = road_center_x(j)
        for o in range(hw + 2, hw + 14):
            col = int(round(cx)) + side * o
            if 0 <= col < n:
                inner[j, col] = max(
                    inner[j, col],
                    INNER_SLOPE_HEIGHT * math.exp(-(((o - hw - 6) / 3.0) ** 2)),
                )
    base += inner  # 内侧高坡并入地形本体

    vegetation = np.zeros((n, n))
    veg_info = []
    for k in range(VEG_PATCHES):
        cj = int(rng.integers(10, n - 10))
        side = 1 if rng.random() < 0.5 else -1
        off = int(rng.integers(hw + 3, hw + 14))
        ci = int(round(road_center_x(cj))) + side * off
        if not (4 <= ci < n - 4):
            continue
        radius = float(rng.uniform(3.0, 6.0))
        height = float(rng.uniform(2.5, 5.0))
        yy, xx = np.mgrid[0:n, 0:n]
        mask = (xx - ci) ** 2 + (yy - cj) ** 2 <= radius ** 2
        taper = height * np.exp(-(((xx - ci) ** 2 + (yy - cj) ** 2) / (radius ** 2)))
        vegetation = np.maximum(vegetation, np.where(mask, taper, 0.0))
        veg_info.append({"id": "V%02d" % k, "cx": ci, "cy": cj,
                         "radius": radius, "height": height})

    total = base + cutwall + vegetation

    # --- 驾驶员视线采样点 ---
    sight_points = []
    for j in range(SIGHT_POINT_STEP, n - SIGHT_POINT_STEP, SIGHT_POINT_STEP):
        cx = road_center_x(j)
        gz = float(total[j, int(round(cx))])
        sight_points.append({
            "id": len(sight_points), "x": cx, "y": float(j),
            "ground_z": gz, "eye_height": EYE_HEIGHT,
        })

    # --- 标志 ---
    ra_choices = (50.0, 120.0, 260.0, 380.0)
    signs = []
    sid = 0
    for j in range(SIGN_STATION_START, n - 10, SIGN_STATION_STEP):
        side = 1 if sid % 2 == 0 else -1
        cx = road_center_x(j)
        sx = cx + side * (hw + 2)
        col = int(round(sx))
        if not (0 <= col < n):
            continue
        gz = float(total[j, col])
        # 牌面法向：指向来车方向（-y 切向）并略偏向路面
        tx = road_center_x(j + 1) - road_center_x(j - 1)
        tnorm = math.hypot(tx, 2.0)
        nx = -(tx / tnorm) - 0.25 * side
        ny = -(2.0 / tnorm)
        nn = math.hypot(nx, ny)
        nx, ny = nx / nn, ny / nn
        cos_inc = max(0.05, -ny)  # 车灯沿行驶方向照射，入射角余弦近似
        age_factor = float(rng.uniform(0.08, 1.0))  # 反光膜老化折减
        sp_ids = [sp["id"] for sp in sight_points
                  if 0 < (j - sp["y"]) * cell <= SIGHT_RANGE_M]
        signs.append({
            "id": sid, "x": sx, "y": float(j), "ground_z": gz,
            "pole_height": 2.5 + 0.3 * (sid % 3),
            "normal": [nx, ny, 0.0],
            "ra": round(ra_choices[sid % len(ra_choices)] * age_factor, 1),
            "ra_nominal": ra_choices[sid % len(ra_choices)],
            "age_factor": round(age_factor, 3),
            "cos_incidence": cos_inc,
            "sight_point_ids": sp_ids,
        })
        sid += 1

    # --- 真值（写入样本清单，供各步对照） ---
    ground_truth = {
        "slope": {
            "description": "固定坡向坡角平面：坡向90度(下坡朝+x)，坡度30度",
            "slope_deg": 30.0, "aspect_deg": 90.0,
            "sun_toward": {"azimuth_deg": 90.0, "altitude_deg": 20.0, "expect": "lit"},
            "sun_away": {"azimuth_deg": 270.0, "altitude_deg": 20.0, "expect": "shadow"},
        },
        "occlusion": {
            "description": "平地直线路段，x in [40,50]m 处 10m 高墙，视线 eye(0,10,2)->sign(100,10,3)；双线性插值使墙缘在 x=39.5m 处形成 5m 过渡高度，故首个遮挡采样点为 39.5m",
            "eye": [0.0, 10.0, 2.0], "target": [100.0, 10.0, 3.0],
            "wall_x_range": [40.0, 50.0], "wall_height": 10.0,
            "expect_visible": False, "expect_first_blocker_x": 39.5,
        },
        "brightness": {
            "description": "RA=200, I=20000cd, d=100m, cos=1 -> L=400; 阈值10 -> d_max=632.46m",
            "ra": 200.0, "intensity": 20000.0, "distance": 100.0, "cos_inc": 1.0,
            "threshold": 10.0,
            "expect_luminance": 400.0,
            "expect_max_distance": math.sqrt(200.0 * 20000.0 / 10.0),
            "doubling": {"luminance_ratio": 2.0, "distance_ratio": math.sqrt(2.0)},
        },
    }

    manifest = {
        "seed": seed,
        "grid": {"n": n, "cell": cell},
        "light": LIGHT,
        "night": NIGHT,
        "layers": {"base": "base.npy", "cutwall": "cutwall.npy",
                   "vegetation": "vegetation.npy", "total": "total.npy"},
        "vegetation_patches": veg_info,
        "signs": signs,
        "sight_points": sight_points,
        "ground_truth": ground_truth,
    }

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "base.npy", base)
    np.save(out / "cutwall.npy", cutwall)
    np.save(out / "vegetation.npy", vegetation)
    np.save(out / "total.npy", total)
    with open(out / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    return manifest


def load(data_dir):
    data_dir = Path(data_dir)
    with open(data_dir / "manifest.json", encoding="utf-8") as f:
        manifest = json.load(f)
    layers = {name: np.load(data_dir / fname)
              for name, fname in manifest["layers"].items()}
    return {"manifest": manifest, "layers": layers}
