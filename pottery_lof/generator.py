"""Fixed-seed generator for the pottery feature table with known ground truth.

The generated table embeds three kinds of sherds that the acceptance checks
use to validate LOF direction and ranking:

* ``normal``            -- ordinary group-consistent sherds;
* ``rare_same_group``   -- rare decoration type but numeric profile matching
                           the host vessel group (must be judged 同组稀有);
* ``foreign_mixed``      -- rows carrying the host group's coarse label but
                           with the numeric/category profile of another vessel
                           type (must rank at the top and be judged 不同器型混入).

A small set of malformed rows is appended to exercise skip codes.  The seed is
an embedded constant so every regeneration is byte-for-byte reproducible.
"""

from __future__ import annotations
import argparse
import csv
from pathlib import Path
from typing import Any

import numpy as np

from .util import dump_json

GENERATOR_SEED = 749

FEATURE_COLUMNS = [
    "原始编号",
    "纹饰类型",
    "陶色编码",
    "刻划密度",
    "断面弧度",
    "壁厚",
    "器型粗标",
]

ROLE_NORMAL = "normal"
ROLE_RARE = "rare_same_group"
ROLE_FOREIGN = "foreign_mixed"

# Profile: numeric field -> (mean, sd).  Units are arbitrary but internally
# consistent: 刻划密度 (incision density), 断面弧度 (section arc), 壁厚 (wall).
PROFILES: dict[str, dict[str, tuple[float, float]]] = {
    "罐型": {
        "刻划密度": (12.0, 2.2),
        "断面弧度": (148.0, 11.0),
        "壁厚": (9.2, 1.1),
    },
    "盆型": {
        "刻划密度": (19.5, 2.6),
        "断面弧度": (208.0, 16.0),
        "壁厚": (5.8, 0.75),
    },
    "豆型": {
        "刻划密度": (8.5, 1.4),
        "断面弧度": (96.0, 7.0),
        "壁厚": (7.4, 0.9),
    },
}

DECORATION_POOLS: dict[str, dict[str, float]] = {
    "罐型": {"绳纹": 0.40, "篮纹": 0.30, "素面": 0.15, "弦纹": 0.15},
    "盆型": {"篮纹": 0.35, "弦纹": 0.25, "素面": 0.20, "刻划纹": 0.20},
    "豆型": {"绳纹": 0.50, "弦纹": 0.30, "素面": 0.20},
}

COLOR_POOLS: dict[str, dict[str, float]] = {
    "罐型": {"T02": 0.45, "T01": 0.35, "T03": 0.15, "T04": 0.05},
    "盆型": {"T01": 0.40, "T03": 0.30, "T02": 0.25, "T04": 0.05},
    "豆型": {"T02": 0.50, "T01": 0.30, "T03": 0.20},
}

# Explicit embedded special ids (stable across regenerations).
RARE_JAR_IDS = ["S0101", "S0102", "S0103"]      # 罐型 host, rare 回纹
RARE_BASIN_ID = "S0401"                          # 盆型 host, rare 云雷纹
FOREIGN_BASIN_IDS = ["S0201", "S0202"]           # 盆 profile hidden in 罐型 group
FOREIGN_DOUB_ID = "S0203"                        # 豆 profile hidden in 罐型 group

DIRTY_ROWS: list[dict[str, str]] = [
    {
        "原始编号": "S9901", "纹饰类型": "绳纹", "陶色编码": "T02",
        "刻划密度": "", "断面弧度": "150.2", "壁厚": "9.1", "器型粗标": "罐型",
        "_expected_code": "E1002_NUMERIC_VALUE_INVALID",
    },
    {
        "原始编号": "S9902", "纹饰类型": "绳纹", "陶色编码": "T02",
        "刻划密度": "12.4", "断面弧度": "NaN", "壁厚": "9.0", "器型粗标": "罐型",
        "_expected_code": "E1002_NUMERIC_VALUE_INVALID",
    },
    {
        "原始编号": "S9903", "纹饰类型": "篮纹", "陶色编码": "T01",
        "刻划密度": "11.8", "断面弧度": "147.5", "壁厚": "9.3", "器型粗标": "",
        "_expected_code": "E1003_GROUP_LABEL_MISSING",
    },
    {
        "原始编号": "S9904", "纹饰类型": "弦纹", "陶色编码": "T02",
        "刻划密度": "abc", "断面弧度": "149.0", "壁厚": "9.2", "器型粗标": "罐型",
        "_expected_code": "E1002_NUMERIC_VALUE_INVALID",
    },
    {
        "原始编号": "S9905", "纹饰类型": "绳纹", "陶色编码": "T03",
        "刻划密度": "1e309", "断面弧度": "150.0", "壁厚": "9.0", "器型粗标": "罐型",
        "_expected_code": "E1002_NUMERIC_VALUE_INVALID",
    },
]


def _choice(rng: np.random.Generator, pool: dict[str, float]) -> str:
    keys = list(pool.keys())
    probs = np.array([pool[k] for k in keys], dtype=float)
    probs = probs / probs.sum()
    return str(rng.choice(keys, p=probs))


def _numeric(rng: np.random.Generator, profile: dict[str, tuple[float, float]], field: str,
             central: bool = False) -> float:
    mean, sd = profile[field]
    if central:
        return float(rng.normal(mean, 0.55 * sd))
    return float(rng.normal(mean, sd))


def _make_row(rng: np.random.Generator, shard_id: str, host_label: str,
              profile_label: str | None = None, decoration_override: str | None = None,
              color_override: str | None = None, central_numeric: bool = False,
              numeric_overrides: dict[str, float] | None = None) -> dict[str, str]:
    """Create one CSV row.

    ``host_label`` is the value written to 器型粗标 (the organizer's coarse
    assignment).  ``profile_label`` selects the numeric/category profile to
    draw from; defaults to the host label (ordinary same-group sherd).
    """
    source = profile_label or host_label
    profile = PROFILES[source]
    decoration = decoration_override or _choice(rng, DECORATION_POOLS[source])
    color = color_override or _choice(rng, COLOR_POOLS[source])
    numeric_overrides = numeric_overrides or {}
    numeric_text = {
        field: (
            f"{float(numeric_overrides[field]):.3f}"
            if field in numeric_overrides
            else f"{_numeric(rng, profile, field, central_numeric):.3f}"
        )
        for field in ("刻划密度", "断面弧度", "壁厚")
    }
    return {
        "原始编号": shard_id,
        "纹饰类型": decoration,
        "陶色编码": color,
        "刻划密度": numeric_text["刻划密度"],
        "断面弧度": numeric_text["断面弧度"],
        "壁厚": numeric_text["壁厚"],
        "器型粗标": host_label,
    }


def generate_dataset(seed: int = GENERATOR_SEED) -> tuple[list[dict[str, str]], dict[str, Any]]:
    rng = np.random.default_rng(seed)
    rows: list[dict[str, str]] = []
    roles: dict[str, list[str]] = {ROLE_NORMAL: [], ROLE_RARE: [], ROLE_FOREIGN: []}

    # Ordinary group populations.  豆型 is intentionally small (sparse group).
    population = {"罐型": 44, "盆型": 38, "豆型": 6}
    id_counters = {"罐型": 1, "盆型": 301, "豆型": 501}
    for label, n in population.items():
        for _ in range(n):
            shard_id = f"S{id_counters[label]:04d}"
            id_counters[label] += 1
            rows.append(_make_row(rng, shard_id, host_label=label))
            roles[ROLE_NORMAL].append(shard_id)

    # Same-group rare decoration samples.  They carry a decoration type that
    # occurs nowhere else and sit near the edge of the host group's numeric
    # support (unusual section arc / wall thickness, roughly 1-2 sigma), so a
    # raw distance threshold would flag them -- but their profile is still the
    # host vessel type and their LOF stays far below the true intruders.
    rare_jar_overrides = {
        "S0101": {"刻划密度": 15.6, "断面弧度": 172.5, "壁厚": 10.6},
        "S0102": {"刻划密度": 9.2, "断面弧度": 127.8, "壁厚": 7.9},
        "S0103": {"刻划密度": 14.2, "断面弧度": 164.0, "壁厚": 10.1},
    }
    for shard_id in RARE_JAR_IDS:
        rows.append(
            _make_row(
                rng, shard_id, host_label="罐型", profile_label="罐型",
                decoration_override="回纹", color_override="T02",
                numeric_overrides=rare_jar_overrides[shard_id],
            )
        )
        roles[ROLE_RARE].append(shard_id)
    rows.append(
        _make_row(
            rng, RARE_BASIN_ID, host_label="盆型", profile_label="盆型",
            decoration_override="云雷纹", color_override="T01",
            numeric_overrides={"刻划密度": 24.5, "断面弧度": 232.0, "壁厚": 4.9},
        )
    )
    roles[ROLE_RARE].append(RARE_BASIN_ID)

    # Foreign / intruder sherds: coarse label says 罐型, but features follow
    # the 盆型 / 豆型 reference clusters.  Values are explicit and strongly
    # separated from the 罐型 support so the embedded ground truth is robust
    # across k values and grouping configs (not dependent on RNG draws).
    for shard_id in FOREIGN_BASIN_IDS:
        basin_overrides = {
            "S0201": {"刻划密度": 20.6, "断面弧度": 216.0, "壁厚": 5.5},
            "S0202": {"刻划密度": 18.9, "断面弧度": 203.0, "壁厚": 6.0},
        }
        rows.append(
            _make_row(
                rng, shard_id, host_label="罐型", profile_label="盆型",
                decoration_override="刻划纹" if shard_id == "S0201" else "弦纹",
                color_override="T01" if shard_id == "S0201" else "T03",
                numeric_overrides=basin_overrides[shard_id],
            )
        )
        roles[ROLE_FOREIGN].append(shard_id)
    rows.append(
        _make_row(
            rng, FOREIGN_DOUB_ID, host_label="罐型", profile_label="豆型",
            decoration_override="绳纹", color_override="T02",
            numeric_overrides={"刻划密度": 8.1, "断面弧度": 93.5, "壁厚": 7.1},
        )
    )
    roles[ROLE_FOREIGN].append(FOREIGN_DOUB_ID)

    # Deterministic shuffle of the main (non-dirty) rows so special ids are
    # not visually clustered in file order.
    main_rows = rows[:]
    permutation = rng.permutation(len(main_rows))
    rows = [main_rows[i] for i in permutation]

    expected_skips = []
    for dirty in DIRTY_ROWS:
        record = {k: v for k, v in dirty.items() if not k.startswith("_")}
        rows.append(record)
        expected_skips.append(
            {"raw_id": dirty["原始编号"], "expected_code": dirty["_expected_code"]}
        )

    ground_truth = {
        "schema": "pottery-lof/ground-truth/v1",
        "generator_seed": seed,
        "feature_columns": FEATURE_COLUMNS,
        "roles": roles,
        "role_descriptions": {
            ROLE_NORMAL: "与同组器型轮廓一致的普通陶片",
            ROLE_RARE: "罕见纹饰但数值轮廓与同组一致的稀有残片（应判同组稀有）",
            ROLE_FOREIGN: "粗标归入罐型但数值/类别轮廓属于盆型/豆型的混入残片（应高排名并判不同器型混入）",
        },
        "embedded_profiles": PROFILES,
        "expected_skips": expected_skips,
        "sparse_group": "豆型",
        "note": "本文件由固定种子生成器内嵌真值，供验收脚本核对 LOF 方向、排序与稳定性。",
    }
    return rows, ground_truth


def write_dataset(
    out_csv: str | Path = "data/pottery_features.csv",
    ground_truth_path: str | Path | None = "data/pottery_ground_truth.json",
    seed: int = GENERATOR_SEED,
) -> tuple[Path, Path | None]:
    out_csv = Path(out_csv)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    rows, ground_truth = generate_dataset(seed)
    with out_csv.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FEATURE_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in FEATURE_COLUMNS})

    gt_path = None
    if ground_truth_path is not None:
        gt_path = Path(ground_truth_path)
        gt_path.parent.mkdir(parents=True, exist_ok=True)
        ground_truth["feature_file"] = str(out_csv)
        dump_json(gt_path, ground_truth)
    return out_csv, gt_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成固定种子陶片特征表与内嵌真值")
    parser.add_argument("--out", default="data/pottery_features.csv", help="特征表 CSV 输出路径")
    parser.add_argument("--ground-truth", default="data/pottery_ground_truth.json", help="真值 JSON 输出路径")
    parser.add_argument("--seed", type=int, default=GENERATOR_SEED, help="固定随机种子")
    args = parser.parse_args(argv)

    csv_path, gt_path = write_dataset(args.out, args.ground_truth, args.seed)
    print(f"特征表已生成: {csv_path}")
    if gt_path is not None:
        print(f"内嵌真值已生成: {gt_path} (seed={args.seed})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
