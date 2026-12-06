"""Fixed-seed generator for the local audit sample set.

The generator writes three deterministic JSON inputs into a data directory:

* ``terrain.json``  - 18x26 raster with P/O/R codes and three grouped zones;
* ``rules.json``    - clauses, three ordered checkpoints, boundary rules;
* ``tracks.json``   - seven constructed players covering every adjudication
  path (clean legal + boundary sample, skip + order reversal, zone weave,
  golden legal route, non-monotonic timestamps, sparse insufficient sampling,
  obstacle crossing + missing checkpoint).

The seed drives the seeded scatter of ambient obstacle clusters; all
scenario-critical coordinates are explicit so the constructed expectations
are exact.  Re-running the generator reproduces byte-identical files.
"""

from __future__ import annotations

import json
import os
import random
from typing import Dict, List, Tuple

from . import SEED
from .spatial import SpatialGrid, query_cells_within_radius, traverse_segment

ROWS = 18
COLS = 26

CP1 = {"cp_id": "CP1", "label": "一号检查点", "x": 3, "y": 3, "radius": 2, "order": 1,
       "clause_id": "R-ORDER-01"}
CP2 = {"cp_id": "CP2", "label": "二号检查点", "x": 12, "y": 4, "radius": 2, "order": 2,
       "clause_id": "R-ORDER-01"}
CP3 = {"cp_id": "CP3", "label": "三号检查点", "x": 21, "y": 11, "radius": 2, "order": 3,
       "clause_id": "R-ORDER-01"}

ZONES = [
    {
        "zone_id": "RZ-A",
        "label": "东密林禁入区",
        "clause_id": "R-ZONE-01",
        "cells": [[r, c] for r in range(9, 13) for c in range(15, 19)],
    },
    {
        "zone_id": "RZ-B",
        "label": "东北密林禁入区",
        "clause_id": "R-ZONE-02",
        "cells": [[r, c] for r in range(2, 5) for c in range(17, 21)],
    },
    {
        "zone_id": "RZ-C",
        "label": "西南密林禁入区",
        "clause_id": "R-ZONE-03",
        "cells": [[14, c] for c in range(3, 8)] + [[r, 7] for r in range(15, 17)],
    },
]

CRAFTED_OBSTACLES = [(8, 9)]

CLAUSES = [
    {"clause_id": "R-ORDER-01", "title": "检查点顺序与完整性总规则",
     "text": "选手必须按 CP1→CP2→CP3 的规定顺序依次通过全部检查点；缺少任一检查点或未在规定顺序内完成通过，即判定顺序类违规。"},
    {"clause_id": "R-ORDER-02", "title": "禁止提前到达后续检查点",
     "text": "在前序检查点未按规则完成到达并形成有效停留前，不得提前到达后续检查点；实际合格到达序列与规定顺序不符的，提前到达的检查点标记为顺序颠倒并记录违规。"},
    {"clause_id": "R-SKIP-01", "title": "禁止绕行跳过检查点",
     "text": "选手轨迹从检查点允许半径与邻近带宽范围内经过、却未在允许半径内形成至少两个连续采样点的有效停留，视为绕行跳过该检查点，记录绕行跳过违规并附最近采样段。"},
    {"clause_id": "R-ZONE-01", "title": "东密林禁入区管制 (RZ-A)",
     "text": "禁入区 RZ-A（东密林，格坐标分组见 terrain.json zones）内所有格禁止进入；逐采样段将线段与整数格网精确遍历，任一经过格属于 RZ-A 即记录一次穿越违规，附区段起止时刻与经过格坐标。"},
    {"clause_id": "R-ZONE-02", "title": "东北密林禁入区管制 (RZ-B)",
     "text": "禁入区 RZ-B（东北密林）内所有格禁止进入；穿越判定与证据要求同 R-ZONE-01。"},
    {"clause_id": "R-ZONE-03", "title": "西南密林禁入区管制 (RZ-C)",
     "text": "禁入区 RZ-C（西南密林 L 形分组）内所有格禁止进入；穿越判定与证据要求同 R-ZONE-01。"},
    {"clause_id": "R-TERRAIN-01", "title": "障碍格禁行规则",
     "text": "栅格中通行属性为 obstacle（障碍）的格为不可通行地形；采样段线段按格网遍历经过障碍格即记录障碍穿越违规，附格坐标与采样段时间区间。"},
    {"clause_id": "R-SAMPLE-01", "title": "采样充分性与边界归属规则",
     "text": "检查点有效通过须在允许半径内存在至少 2 个连续采样点；半径边界上的采样点按 radius_boundary=include 规则计入半径内。若半径内无足够连续采样或时间戳非单调，相关检查点/选手结论为无法判定。"},
    {"clause_id": "R-GRID-01", "title": "格网边界归属规则",
     "text": "格 (r,c) 对应半开区域 [c,c+1)×[r,r+1)；落在整数格界线上的点按 half_open_floor 归属坐标增大方向一侧的格；线段中点恰落在格边界时按同一规则归属并在结果中记录边界情形，保证同一段不重复、不漏记。"},
]

BOUNDARY_RULES = {
    "radius_boundary": "include",
    "cell_boundary": "half_open_floor",
    "midpoint_boundary": "floor_side",
    "min_consecutive_inside": 2,
    "skip_proximity_band": 2,
}


def _track(pid: str, label: str, coords: List[Tuple[int, int]], step: int,
           time_patch: Dict[int, int] | None = None) -> dict:
    points = []
    for i, (x, y) in enumerate(coords):
        t = i * step
        if time_patch and i in time_patch:
            t = time_patch[i]
        points.append({"sid": f"{pid}-S{i:04d}", "t": t, "x": x, "y": y})
    return {"player_id": pid, "label": label, "points": points}


# --- Scenario tracks (coordinates are (x, y) = (column axis, row axis)) ---

P01_COORDS = [
    (0, 3), (1, 3), (2, 3), (3, 3), (4, 3), (5, 3), (6, 3), (7, 3),
    (8, 3), (9, 3),
    (10, 4), (11, 4), (12, 4), (13, 4), (14, 4),
    (15, 4), (17, 5),
    (18, 6), (19, 7), (20, 8), (21, 9),
    (21, 10), (21, 11), (22, 11), (23, 11), (24, 11),
]

P02_COORDS = [
    (0, 3), (1, 3), (2, 3), (3, 3), (4, 3), (5, 3), (6, 3),
    (7, 3), (8, 3), (9, 4),
    (9, 5), (9, 7),
    (10, 7), (11, 7), (12, 7), (13, 7), (14, 7), (15, 7),
    (16, 7), (17, 8), (18, 8), (19, 9), (20, 10),
    (21, 11), (22, 11), (23, 11), (24, 11),
]

P03_COORDS = [
    (0, 3), (1, 3), (2, 3), (3, 3), (4, 3), (5, 3), (6, 3),
    (7, 3), (8, 3), (9, 3),
    (10, 4), (11, 4), (12, 4), (13, 4), (14, 4),
    (15, 5), (15, 7), (15, 9), (15, 13),
    (17, 12), (18, 11), (20, 12),
    (19, 12), (18, 12), (19, 13),
    (20, 12), (21, 11), (22, 11), (23, 11), (24, 11),
]

P04_COORDS = [
    (3, 0), (3, 1), (3, 2), (3, 3), (3, 4), (3, 5),
    (4, 3), (5, 3), (6, 3), (7, 3), (8, 3), (9, 3),
    (10, 4), (11, 4), (12, 4), (13, 4), (14, 4),
    (14, 5), (14, 7), (14, 9), (14, 11), (14, 13),
    (15, 14), (17, 14), (19, 14), (21, 14),
    (21, 13), (21, 12), (21, 11), (21, 10), (21, 9),
]

P06_COORDS = [
    (0, 3), (1, 3), (2, 3), (3, 3), (4, 3), (5, 3), (6, 3),
    (7, 3), (8, 3), (9, 3),
    (10, 4), (11, 4), (12, 4), (13, 4), (14, 4),
    (14, 5), (14, 7), (14, 8), (16, 8), (18, 8), (20, 8), (21, 8),
    (21, 14),
    (22, 14), (23, 14),
]

P07_COORDS = [
    (0, 3), (1, 3), (2, 3), (3, 3), (4, 3), (5, 3), (6, 3),
    (7, 3), (8, 3), (9, 3),
    (10, 4), (11, 4), (12, 4), (13, 4), (14, 4),
    (13, 5), (12, 6), (11, 7), (10, 8), (8, 8), (7, 9), (6, 10),
]


def build_players() -> List[dict]:
    p05 = _track("P05", "时间戳逆序存疑卡", P04_COORDS, step=5, time_patch={18: 12})
    return [
        _track("P01", "标准合法卡(含半径边界采样)", P01_COORDS, step=5),
        _track("P02", "绕过CP2且提前到达CP3", P02_COORDS, step=5),
        _track("P03", "密林格网来回穿插(RZ-A)", P03_COORDS, step=4),
        _track("P04", "全程合规金样卡(含格顶点中点)", P04_COORDS, step=5),
        p05,
        _track("P06", "CP3稀疏穿越采样不足", P06_COORDS, step=6),
        _track("P07", "穿越障碍且未达CP3", P07_COORDS, step=5),
    ]


def _protected_cells(players: List[dict]) -> set:
    dummy = SpatialGrid(ROWS, COLS, [["P"] * COLS for _ in range(ROWS)], {})
    protected = set()
    for player in players:
        points = player["points"]
        for p0, p1 in zip(points, points[1:]):
            trace = traverse_segment(dummy, (p0["x"], p0["y"]), (p1["x"], p1["y"]))
            for r, c in trace["cell_sequence"]:
                protected.add((r, c))
    for cp in (CP1, CP2, CP3):
        for cell in query_cells_within_radius(dummy, cp["x"], cp["y"], cp["radius"]):
            protected.add((cell["r"], cell["c"]))
    return protected


def build_terrain(players: List[dict], seed: int = SEED) -> dict:
    rng = random.Random(seed)
    zone_cells = {tuple(cell) for zone in ZONES for cell in zone["cells"]}
    protected = _protected_cells(players)

    obstacle_set = set()
    attempts = 0
    clusters = 16
    while len(obstacle_set) < clusters * 3 and attempts < 2000:
        attempts += 1
        r = rng.randrange(ROWS)
        c = rng.randrange(COLS)
        if (r, c) in protected or (r, c) in zone_cells or (r, c) in CRAFTED_OBSTACLES:
            continue
        size = rng.randint(1, 3)
        for _ in range(size):
            nr = max(0, min(ROWS - 1, r + rng.randint(-1, 1)))
            nc = max(0, min(COLS - 1, c + rng.randint(-1, 1)))
            if (nr, nc) in protected or (nr, nc) in zone_cells or (nr, nc) in CRAFTED_OBSTACLES:
                continue
            obstacle_set.add((nr, nc))

    obstacle_set.update(CRAFTED_OBSTACLES)

    grid = [["P" for _ in range(COLS)] for _ in range(ROWS)]
    for r, c in obstacle_set:
        grid[r][c] = "O"
    for zone in ZONES:
        for r, c in zone["cells"]:
            grid[r][c] = "R"

    return {
        "schema": "orient-terrain",
        "version": "1.0",
        "seed": seed,
        "rows": ROWS,
        "cols": COLS,
        "cell_size": 1,
        "coordinate_convention": (
            "(x,y) 中 x 为列方向坐标、y 为行方向坐标; 格 (r,c) 覆盖 "
            "[c,c+1)x[r,r+1); 整数坐标 (x,y) 归属格 (r=y,c=x)"
        ),
        "boundary_rules": BOUNDARY_RULES,
        "grid": grid,
        "zones": ZONES,
    }


def build_rules() -> dict:
    return {
        "schema": "orient-rules",
        "version": "1.0",
        "boundary_rules": BOUNDARY_RULES,
        "clauses": CLAUSES,
        "checkpoints": [CP1, CP2, CP3],
        "required_order": ["CP1", "CP2", "CP3"],
    }


def build_tracks(players: List[dict], seed: int = SEED) -> dict:
    return {
        "schema": "orient-tracks",
        "version": "1.0",
        "seed": seed,
        "generator": "orient_audit.samplegen.fixed_seed",
        "players": players,
    }


def _write_json(path: str, obj: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def generate_data(data_dir: str, seed: int = SEED) -> Dict[str, str]:
    players = build_players()
    terrain = build_terrain(players, seed=seed)
    rules = build_rules()
    tracks = build_tracks(players, seed=seed)
    paths = {
        "terrain": os.path.join(data_dir, "terrain.json"),
        "rules": os.path.join(data_dir, "rules.json"),
        "tracks": os.path.join(data_dir, "tracks.json"),
    }
    _write_json(paths["terrain"], terrain)
    _write_json(paths["rules"], rules)
    _write_json(paths["tracks"], tracks)
    return paths
