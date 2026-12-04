"""Deterministic fixed-seed terrain, course, track and truth generator."""

from __future__ import annotations

import random
from typing import Any

from .model import Cell, Checkpoint, Dataset, Terrain, TrackEvent

DEFAULT_SEED = 42


def _terrain_for_seed(seed: int, width: int = 21, height: int = 17) -> Terrain:
    rng = random.Random(seed)
    interval = 4
    cells: list[list[Cell]] = []
    for y in range(height):
        row: list[Cell] = []
        for x in range(width):
            elevation = 2 + ((x * 13 + y * 7 + seed * 3) % 5)
            elevation += rng.randint(0, 1)

            # A broad north-south ridge creates a true ridge-occlusion case.
            if 9 <= x <= 11 and 3 <= y <= 12:
                elevation = 13 + ((x + y + seed) % 3)
                if x == 10:
                    elevation += 1
            elif x == 10 and (y == 2 or y == 13):
                elevation += 5

            # Raised side slopes make the ridge silhouette less ambiguous.
            if 8 <= x <= 12 and 2 <= y <= 13 and not (9 <= x <= 11 and 3 <= y <= 12):
                elevation = max(elevation, 7 + ((x + y) % 3))

            # Two small, deterministic hills provide contour variety.
            if (x - 16) ** 2 + (y - 14) ** 2 <= 5:
                elevation += 4
            if (x - 4) ** 2 + (y - 3) ** 2 <= 3:
                elevation += 3

            passable = not (9 <= x <= 11 and 3 <= y <= 12)
            contour = elevation % interval == 0
            row.append(Cell(elevation=elevation, passable=passable, contour=contour))
        cells.append(row)

    # A narrow one-cell spur is intentionally kept for scan/ray divergence.
    cells[11][7] = Cell(elevation=12, passable=False, contour=True)
    # The eastern saddle keeps the CP2 -> CP3 planned evidence edge open.
    cells[12][16] = Cell(elevation=6, passable=True, contour=False)
    cells[12][17] = Cell(elevation=7, passable=True, contour=False)
    return Terrain(width, height, interval, cells)


def build_default_dataset(seed: int = DEFAULT_SEED) -> Dataset:
    terrain = _terrain_for_seed(seed)
    checkpoints = [
        Checkpoint(
            1,
            "CP1",
            4,
            8,
            11,
            {
                "feature": "山脊西侧岩台",
                "clue": "沿等高线向东南接近",
                "marker": "黄白旗",
            },
        ),
        Checkpoint(
            2,
            "CP2",
            15,
            8,
            11,
            {
                "feature": "山脊东侧碎石坡",
                "clue": "从鞍部以东寻低洼",
                "marker": "橙白旗",
            },
        ),
        Checkpoint(
            3,
            "CP3",
            17,
            13,
            9,
            {
                "feature": "南侧高台",
                "clue": "近山顶平台边缘",
                "marker": "红白旗",
            },
        ),
        Checkpoint(
            4,
            "CP4",
            18,
            4,
            9,
            {
                "feature": "东北坡脚",
                "clue": "沿林缘向东北",
                "marker": "蓝白旗",
            },
        ),
        Checkpoint(
            5,
            "CP5",
            4,
            14,
            10,
            {
                "feature": "西南草坡",
                "clue": "独立岩石南侧",
                "marker": "绿白旗",
            },
        ),
        Checkpoint(
            6,
            "CP6",
            15,
            15,
            10,
            {
                "feature": "南端缓坡",
                "clue": "等高线转折处",
                "marker": "紫白旗",
            },
        ),
    ]
    start = Checkpoint(
        0,
        "START",
        2,
        8,
        9,
        {"feature": "西侧起点空地", "clue": "山脊西侧低地", "marker": "起点横幅"},
    )
    course_order = [1, 2, 3, 4, 5, 6]
    track_events = [
        TrackEvent(0, "start", 2, 8, note="起点打卡"),
        TrackEvent(6, "punch", 4, 8, checkpoint=1, note="CP1 合法打卡"),
        TrackEvent(12, "sighting", 7, 8, checkpoint=2, note="看到东侧旗点但被山脊遮挡"),
        TrackEvent(20, "punch", 17, 13, checkpoint=3, note="跳过 CP2 后打卡 CP3"),
        TrackEvent(
            30,
            "out_of_bounds",
            22,
            4,
            context_checkpoint=4,
            note="向 CP4 绕行时越过东北图廓",
        ),
        TrackEvent(42, "punch", 15, 15, checkpoint=6, note="先于 CP5 到达 CP6"),
        TrackEvent(50, "punch", 4, 14, checkpoint=5, note="补打卡 CP5，但顺序已互斥"),
        TrackEvent(60, "finish", 2, 8, note="返回终点"),
    ]
    truths = [
        {
            "case": "ridge_occlusion",
            "checkpoint": 2,
            "predecessor": 1,
            "expected_branch": "ridge",
            "expected_occluder": [8, 8],
            "expected_occluder_kind": "ridge",
            "note": "CP1 到 CP2 的直线视线被 x=9..11 的山脊挡住",
        },
        {
            "case": "out_of_bounds",
            "checkpoint": 4,
            "expected_branch": "out_of_bounds",
            "event_t": 30,
            "event_position": [22, 4],
            "note": "前往 CP4 的轨迹越过东北侧图廓",
        },
        {
            "case": "order_exclusive",
            "checkpoint": 5,
            "expected_branch": "order_exclusive",
            "pair": [5, 6],
            "note": "CP6 先于 CP5 打卡，CP5 补打卡违反顺序规则",
        },
    ]

    # Populated below after a first exact-ray pass. The values are constants,
    # rather than computed at load time, so verification is not self-fulfilling.
    visibility_truth: dict[str, Any] = {
        "1": {
            "visible_count": 81,
            "fingerprint": "256358e7fc89c22dc0d7",
            "must_see": [[4, 8]],
            "must_not_see": [[15, 8]],
        },
        "2": {
            "visible_count": 46,
            "fingerprint": "12b25018eed969ed9ca7",
            "must_see": [[15, 8], [17, 13]],
            "must_not_see": [],
        },
        "3": {
            "visible_count": 59,
            "fingerprint": "e40288df20016d9f8278",
            "must_see": [[17, 13], [15, 15]],
            "must_not_see": [],
        },
        "4": {
            "visible_count": 59,
            "fingerprint": "386d3c81b54241d19817",
            "must_see": [[18, 4]],
            "must_not_see": [],
        },
        "5": {
            "visible_count": 17,
            "fingerprint": "e3380deb0066ae57a323",
            "must_see": [[4, 14]],
            "must_not_see": [],
        },
        "6": {
            "visible_count": 17,
            "fingerprint": "06cfac86552ff5379f11",
            "must_see": [[15, 15]],
            "must_not_see": [],
        },
    }
    dataset = Dataset(
        seed=seed,
        terrain=terrain,
        start=start,
        checkpoints=checkpoints,
        course_order=course_order,
        track_events=track_events,
        truths=truths,
        visibility_truth=visibility_truth,
        metadata={
            "name": "固定种子定向赛事诊断样本",
            "generated_by": f"random.Random({seed})",
            "ridge_axis": [[9, 3], [11, 12]],
            "truth_cases": ["ridge_occlusion", "out_of_bounds", "order_exclusive"],
        },
    )
    dataset.validate()
    return dataset
