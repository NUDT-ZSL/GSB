#!/usr/bin/env python3
"""Generate the deterministic teaching-resource sample.

The generator writes JSON files consumed by the kernel.  It deliberately keeps
the query text separate from the embedded ground-truth relevance grades used by
acceptance tests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any

SEED = 20261204
QUERY_DATE = date(2026, 12, 4)


def _write(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _upload_date(rng: random.Random, anchor: date, days_ago: int) -> str:
    jitter = rng.randint(0, 2)
    return (anchor - timedelta(days=days_ago + jitter)).isoformat()


def build_sample(seed: int = SEED) -> tuple[dict, dict, dict, dict, dict]:
    rng = random.Random(seed)
    anchor = QUERY_DATE

    def quality(base: float) -> float:
        return round(min(0.99, max(0.05, base + rng.uniform(-0.015, 0.015))), 6)

    resources: list[dict[str, Any]] = [
        {
            "resource_id": "R01",
            "body_part": "肝脏",
            "signs": ["低密度灶"],
            "quality_score": quality(0.91),
            "uploaded_at": _upload_date(rng, anchor, 7),
            "title": "肝脏低密度灶教学片",
        },
        {
            "resource_id": "R02",
            "body_part": "肝脏",
            "signs": ["环形强化"],
            "quality_score": quality(0.88),
            "uploaded_at": _upload_date(rng, anchor, 43),
            "title": "肝脓肿环形强化教学片",
        },
        {
            "resource_id": "R03",
            "body_part": "肝脏",
            "signs": ["低密度灶", "环形强化"],
            "quality_score": quality(0.76),
            "uploaded_at": _upload_date(rng, anchor, 4),
            "title": "肝脏低密度灶伴环形强化",
        },
        {
            "resource_id": "R04",
            "body_part": "肝脏",
            "signs": ["低密度灶"],
            "quality_score": quality(0.62),
            "uploaded_at": _upload_date(rng, anchor, 350),
            "title": "肝脏低密度灶旧版课件",
        },
        {
            "resource_id": "R05",
            "body_part": "肝脏",
            "signs": ["钙化"],
            "quality_score": quality(0.84),
            "uploaded_at": _upload_date(rng, anchor, 15),
            "title": "肝内钙化教学片",
        },
        {
            "resource_id": "R06",
            "body_part": "肺",
            "signs": ["磨玻璃影"],
            "quality_score": quality(0.86),
            "uploaded_at": _upload_date(rng, anchor, 9),
            "title": "肺部磨玻璃影基础片",
        },
        {
            "resource_id": "R07",
            "body_part": "肺",
            "signs": ["结节"],
            "quality_score": quality(0.72),
            "uploaded_at": _upload_date(rng, anchor, 90),
            "title": "肺结节教学片",
        },
        {
            "resource_id": "R08",
            "body_part": "肺",
            "signs": ["磨玻璃影", "结节"],
            "quality_score": quality(0.91),
            "uploaded_at": _upload_date(rng, anchor, 3),
            "title": "磨玻璃结节综合教学片",
        },
        {
            "resource_id": "R09",
            "body_part": "肺",
            "signs": ["磨玻璃影"],
            "quality_score": quality(0.58),
            "uploaded_at": _upload_date(rng, anchor, 700),
            "title": "肺部磨玻璃影旧版片",
        },
        {
            "resource_id": "R10",
            "body_part": "脑",
            "signs": ["脑出血"],
            "quality_score": quality(0.83),
            "uploaded_at": _upload_date(rng, anchor, 5),
            "title": "脑出血急诊教学片",
        },
        {
            "resource_id": "R11",
            "body_part": "脑",
            "signs": ["环形强化"],
            "quality_score": quality(0.69),
            "uploaded_at": _upload_date(rng, anchor, 110),
            "title": "颅内环形强化教学片",
        },
        {
            "resource_id": "R12",
            "body_part": "脑",
            "signs": ["脑出血", "环形强化"],
            "quality_score": quality(0.90),
            "uploaded_at": _upload_date(rng, anchor, 2),
            "title": "脑出血伴环形强化",
        },
        {
            "resource_id": "R13",
            "body_part": "肾脏",
            "signs": ["囊肿"],
            "quality_score": quality(0.87),
            "uploaded_at": _upload_date(rng, anchor, 8),
            "title": "肾囊肿典型教学片",
        },
        {
            "resource_id": "R14",
            "body_part": "肾脏",
            "signs": ["囊肿"],
            "quality_score": quality(0.67),
            "uploaded_at": _upload_date(rng, anchor, 180),
            "title": "肾囊肿旧版教学片",
        },
        {
            "resource_id": "R21",
            "body_part": "肝脏",
            "signs": ["低密度灶"],
            "quality_score": quality(0.95),
            "uploaded_at": _upload_date(rng, anchor, 1),
            "title": "肝脏低密度灶高质量新片",
        },
        {
            "resource_id": "R22",
            "body_part": "肝脏",
            "signs": ["低密度灶"],
            "quality_score": quality(0.90),
            "uploaded_at": _upload_date(rng, anchor, 6),
            "title": "肝脏低密度灶高质量片",
        },
    ]

    for number in range(15, 21):
        resources.append(
            {
                "resource_id": f"R{number:02d}",
                "body_part": "胸部",
                "signs": ["胸腔积液"],
                "quality_score": quality(
                    {15: 0.80, 16: 0.92, 17: 0.61, 18: 0.79, 19: 0.75, 20: 0.88}[number]
                ),
                "uploaded_at": _upload_date(
                    rng,
                    anchor,
                    {15: 14, 16: 2, 17: 160, 18: 55, 19: 30, 20: 1}[number],
                ),
                "title": f"胸腔积液教学资源 {number}",
            }
        )

    grade_for_q1 = {
        "R03": 3,
        "R01": 2,
        "R02": 2,
        "R04": 2,
        "R21": 2,
        "R22": 2,
        "R05": 0,
    }
    grade_for_q2 = {"R08": 3, "R06": 2, "R07": 2, "R09": 2}
    grade_for_q3 = {"R12": 3, "R10": 2, "R11": 2}
    grade_for_q4 = {"R13": 2, "R14": 2}
    grade_for_q5 = {
        **{f"R{number:02d}": 2 for number in range(15, 21)},
    }

    queries = [
        {
            "query_id": "Q01",
            "query_text": "肝脏CT：可见低密度灶，局部伴环形强化",
            "query_date": QUERY_DATE.isoformat(),
            "known_topic_labels": {"body_part": "肝脏", "signs": ["低密度灶", "环形强化"]},
            "relevance_grade": grade_for_q1,
        },
        {
            "query_id": "Q02",
            "query_text": "肺部HRCT：磨玻璃影与小结节，边界模糊",
            "query_date": QUERY_DATE.isoformat(),
            "known_topic_labels": {
                "body_part": "肺",
                "signs": ["磨玻璃影", "结节", "边缘模糊"],
            },
            "relevance_grade": grade_for_q2,
        },
        {
            "query_id": "Q03",
            "query_text": "颅内MRI：脑出血灶并环形强化",
            "query_date": QUERY_DATE.isoformat(),
            "known_topic_labels": {"body_part": "脑", "signs": ["脑出血", "环形强化"]},
            "relevance_grade": grade_for_q3,
        },
        {
            "query_id": "Q04",
            "query_text": "左肾超声：无回声囊肿",
            "query_date": QUERY_DATE.isoformat(),
            "known_topic_labels": {"body_part": "肾脏", "signs": ["囊肿"]},
            "relevance_grade": grade_for_q4,
        },
        {
            "query_id": "Q05",
            "query_text": "胸部X线：双侧胸腔积液",
            "query_date": QUERY_DATE.isoformat(),
            "known_topic_labels": {"body_part": "胸部", "signs": ["胸腔积液"]},
            "relevance_grade": grade_for_q5,
        },
    ]

    history_anchor = date(2026, 11, 20)
    exposure_specs = [
        ("H01", "R01", "QH01", 1, 1),
        ("H02", "R02", "QH02", 4, 0),
        ("H03", "R06", "QH03", 1, 1),
        ("H04", "R07", "QH04", 4, 0),
        ("H05", "R10", "QH05", 1, 1),
        ("H06", "R11", "QH06", 5, 0),
        ("H07", "R13", "QH07", 1, 1),
        ("H08", "R14", "QH08", 4, 0),
        ("H09", "R15", "QH09", 4, 0),
        ("H10", "R18", "QH10", 3, 0),
    ]
    exposures = [
        {
            "exposure_id": exposure_id,
            "resource_id": resource_id,
            "query_id": query_id,
            "query_date": (history_anchor + timedelta(days=i // 2)).isoformat(),
            "position": position,
            "explored": False,
            "clicked": bool(clicked),
            "theme_tags": [],
        }
        for i, (exposure_id, resource_id, query_id, position, clicked) in enumerate(
            exposure_specs
        )
    ]

    config = {
        "daily_exploration_budget": 3,
        "display_slots": 4,
        "body_weight": 0.35,
        "sign_weight": 0.65,
        "relevance_floor": 0.55,
        "prior_mix": 0.25,
        "quality_weight": 0.65,
        "freshness_weight": 0.35,
        "freshness_half_life_days": 365,
        "sufficient_exposure_count": 2,
        "ucb_weight": 0.25,
        "coverage_gap_weight": 0.20,
        "min_coverage_ratio": 0.85,
        "neglect_exposure_threshold": 1,
        "low_position_threshold": 2,
    }
    manifest = {
        "seed": seed,
        "query_date": QUERY_DATE.isoformat(),
        "resource_count": len(resources),
        "query_count": len(queries),
        "initial_exposure_count": len(exposures),
        "files": ["resources.json", "queries.json", "exposures.json", "config.json"],
    }
    return (
        {"resources": resources},
        {"queries": queries},
        {"exposures": exposures},
        config,
        manifest,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="生成固定种子的医学影像探索样本")
    parser.add_argument(
        "--out",
        default=str(Path(__file__).resolve().parent / "sample_data"),
        help="输出目录",
    )
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    resources, queries, exposures, config, manifest = build_sample(args.seed)
    payloads = {
        "resources.json": resources,
        "queries.json": queries,
        "exposures.json": exposures,
        "config.json": config,
    }
    hashes = {}
    for name, payload in payloads.items():
        _write(out_dir / name, payload)
        hashes[name] = hashlib.sha256((out_dir / name).read_bytes()).hexdigest()
    manifest["sha256"] = hashes
    _write(out_dir / "manifest.json", manifest)
    print(
        f"generated {len(resources['resources'])} resources, "
        f"{len(queries['queries'])} queries, "
        f"{len(exposures['exposures'])} initial exposures -> {out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
