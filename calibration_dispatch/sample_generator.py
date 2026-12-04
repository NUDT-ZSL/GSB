"""确定性样本生成器。

按固定整数种子生成一次集中校准时段的全部本地样本：

- ``platform_config.json``：块卷/条带几何与每逻辑轮次容量；
- ``stripe_metadata.json``：固定条带切分与每条带上的波长区间分布；
- ``quota_declarations.json``：多份仪器配额声明（含异构单位/刻度与
  故意违反校验的声明，用于检验归一化修正清单）；
- ``batch_arrivals.json``：按逻辑时刻到达的块读取批次序列；
- ``append_events.json``：时段中途追加的配额声明与新批次（需求 7）；
- ``scenarios/<name>/``：保障用尽、超上限、全重叠三个专项验收样本，
  每个目录自带 ``expectations.json`` 真值断言。

同一 ``(seed, out_dir)`` 重复生成的所有文件逐字节一致（无时间戳、
JSON 排序键、固定换行）。

用法：
    python3 sample_generator.py [--out-dir DIR] [--seed INT]
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stripe_planner import Geometry, build_arrival_merge_plan  # noqa: E402
from scheduler import write_json  # noqa: E402


DEFAULT_SEED = 20261205


# 主样本几何：192 个块 / 每条带 16 块 = 12 条带；波长 400-700nm，
# 每块 1.5625nm，每条带恰好 25nm。
MAIN_GEOMETRY = {
    "block_size_bytes": 4096,
    "stripe_width_blocks": 16,
    "total_blocks": 192,
    "wavelength_min_nm": 400.0,
    "wavelength_max_nm": 700.0,
    "round_capacity_blocks": 128,
    "drain_round_limit": 24,
}

SCENARIO_GEOMETRY = {
    "block_size_bytes": 4096,
    "stripe_width_blocks": 16,
    "total_blocks": 128,
    "wavelength_min_nm": 400.0,
    "wavelength_max_nm": 600.0,
    "round_capacity_blocks": 64,
    "drain_round_limit": 8,
}


def wl_edge(block_boundary: int, geometry: dict[str, Any]) -> float:
    span = float(geometry["wavelength_max_nm"]) - float(geometry["wavelength_min_nm"])
    per_block = span / int(geometry["total_blocks"])
    return round(float(geometry["wavelength_min_nm"]) + block_boundary * per_block, 3)


def make_batch(
    sequence: int,
    batch_id: str,
    instrument_id: str,
    arrival_round: int,
    start_block: int,
    block_count: int,
    shape_tag: str,
    geometry: dict[str, Any],
) -> dict[str, Any]:
    return {
        "batch_id": batch_id,
        "sequence": sequence,
        "instrument_id": instrument_id,
        "arrival_round": arrival_round,
        "start_block": start_block,
        "block_count": block_count,
        "wavelength_nm": [
            wl_edge(start_block, geometry),
            wl_edge(start_block + block_count, geometry),
        ],
        "shape_tag": shape_tag,
    }


def build_stripe_metadata(config: dict[str, Any], seed: int) -> dict[str, Any]:
    """生成条带元数据，波长子区间分布由种子驱动的确定性随机数产生。"""
    width = int(config["stripe_width_blocks"])
    total = int(config["total_blocks"])
    geometry = Geometry.from_config(config)
    rng = random.Random(seed ^ 0x5EED5EED)
    stripes: list[dict[str, Any]] = []
    for stripe_id in range(geometry.n_stripes):
        block_start = stripe_id * width
        block_end = min(total - 1, (stripe_id + 1) * width - 1)
        wl_lo, wl_hi = geometry.stripe_wavelength_range(stripe_id)
        # 在条带 25nm 波段内用确定性随机切出两段波长分布区间（留缺口）
        band_lo_int = int(round(wl_lo))
        band_hi_int = int(round(wl_hi))
        gap_start = band_lo_int + rng.randint(8, max(9, band_hi_int - band_lo_int - 6))
        gap_width = rng.randint(1, 3)
        gap_end = min(band_hi_int - 1, gap_start + gap_width)
        intervals = [
            [float(band_lo_int), float(gap_start)],
            [float(gap_end), float(band_hi_int)],
        ]
        stripes.append(
            {
                "stripe_id": stripe_id,
                "block_start": block_start,
                "block_end": block_end,
                "wavelength_start_nm": round(wl_lo, 3),
                "wavelength_end_nm": round(wl_hi, 3),
                "wavelength_intervals_nm": intervals,
                "distribution_seed_component": rng.randint(0, 10**9),
            }
        )
    return {
        "schema": "calibration-dispatch/stripe-metadata/v1",
        "seed": seed,
        "stripe_width_blocks": width,
        "total_blocks": total,
        "n_stripes": geometry.n_stripes,
        "wavelength_min_nm": float(config["wavelength_min_nm"]),
        "wavelength_max_nm": float(config["wavelength_max_nm"]),
        "block_wavelength_nm_per_block": round(geometry.nm_per_block, 6),
        "stripes": stripes,
    }


def build_main_declarations() -> list[dict[str, Any]]:
    return [
        {
            "declaration_id": "Q-INS01-001",
            "instrument_id": "INS-01",
            "declared_at_logical_round": 1,
            "valid_from_round": 1,
            "weight": 3,
            "weight_scale": 1,
            "guarantee": {"value": 96, "unit": "blocks"},
            "cap": {"value": 20, "unit": "stripes"},
            "correction_policy": {
                "weight_violation": "clamp_positive_integer",
                "guarantee_over_cap": "clamp_guarantee_to_cap",
            },
        },
        {
            "declaration_id": "Q-INS02-001",
            "instrument_id": "INS-02",
            "declared_at_logical_round": 1,
            "valid_from_round": 1,
            "weight": 20,
            "weight_scale": 10,
            "guarantee": {"value": 3, "unit": "stripes"},
            "cap": {"value": 15, "unit": "stripes"},
            "correction_policy": {
                "weight_violation": "clamp_positive_integer",
                "guarantee_over_cap": "clamp_guarantee_to_cap",
            },
        },
        {
            "declaration_id": "Q-INS03-001",
            "instrument_id": "INS-03",
            "declared_at_logical_round": 1,
            "valid_from_round": 1,
            "weight": 0,
            "weight_scale": 1,
            "guarantee": {"value": 200, "unit": "blocks"},
            "cap": {"value": 120, "unit": "blocks"},
            "correction_policy": {
                "weight_violation": "clamp_positive_integer",
                "guarantee_over_cap": "clamp_guarantee_to_cap",
            },
        },
        {
            "declaration_id": "Q-INS04-001",
            "instrument_id": "INS-04",
            "declared_at_logical_round": 1,
            "valid_from_round": 1,
            "weight": -2,
            "weight_scale": 1,
            "guarantee": {"value": 256, "unit": "kib"},
            "cap": {"value": 768, "unit": "kib"},
            "correction_policy": {
                "weight_violation": "clamp_positive_integer",
                "guarantee_over_cap": "clamp_guarantee_to_cap",
            },
        },
        {
            "declaration_id": "Q-INS05-001",
            "instrument_id": "INS-05",
            "declared_at_logical_round": 1,
            "valid_from_round": 1,
            "weight": 5,
            "weight_scale": 1,
            "guarantee": {"value": 80, "unit": "blocks"},
            "cap": {"value": 400, "unit": "blocks"},
            "correction_policy": {
                "weight_violation": "clamp_positive_integer",
                "guarantee_over_cap": "clamp_guarantee_to_cap",
            },
        },
        {
            "declaration_id": "Q-INS06-001",
            "instrument_id": "INS-06",
            "declared_at_logical_round": 1,
            "valid_from_round": 1,
            "weight": 1,
            "weight_scale": 1,
            "guarantee": {"value": 32, "unit": "blocks"},
            "cap": {"value": 96, "unit": "blocks"},
            "correction_policy": {
                "weight_violation": "clamp_positive_integer",
                "guarantee_over_cap": "clamp_guarantee_to_cap",
            },
        },
    ]


def build_main_batches(config: dict[str, Any]) -> list[dict[str, Any]]:
    spec: list[tuple[str, str, int, int, int, str]] = [
        # seq, batch_id, instrument, round, start, count, shape_tag
        (1, "B001", "INS-01", 1, 0, 16, "exact_whole_stripe"),
        (2, "B002", "INS-02", 1, 0, 16, "exact_whole_stripe"),
        (3, "B003", "INS-03", 1, 20, 40, "cross_stripe_partial"),
        (4, "B004", "INS-01", 2, 64, 16, "exact_whole_stripe"),
        (5, "B005", "INS-02", 2, 66, 20, "cross_stripe_partial"),
        (6, "B006", "INS-04", 2, 96, 32, "exact_whole_stripe"),
        (7, "B007", "INS-06", 2, 160, 16, "disjoint"),
        (8, "B008", "INS-05", 3, 0, 16, "exact_whole_stripe"),
        (9, "B009", "INS-05", 3, 16, 64, "exact_whole_stripe"),
        (10, "B010", "INS-06", 3, 176, 16, "exact_whole_stripe"),
        (11, "B011", "INS-03", 3, 112, 64, "exact_whole_stripe"),
        (12, "B012", "INS-01", 4, 16, 16, "exact_whole_stripe"),
        (13, "B013", "INS-04", 4, 128, 16, "exact_whole_stripe"),
        (14, "B014", "INS-02", 4, 32, 16, "exact_whole_stripe"),
        (15, "B015", "INS-06", 4, 144, 16, "exact_whole_stripe"),
        (16, "B016", "INS-02", 5, 48, 16, "exact_whole_stripe"),
        (17, "B017", "INS-05", 5, 128, 32, "exact_whole_stripe"),
        (18, "B018", "INS-01", 5, 160, 16, "exact_whole_stripe"),
        (19, "B019", "INS-04", 5, 0, 16, "exact_whole_stripe"),
        (20, "B020", "INS-03", 6, 0, 128, "exact_whole_stripe"),
        (21, "B021", "INS-01", 6, 176, 16, "exact_whole_stripe"),
        (22, "B022", "INS-02", 6, 160, 16, "exact_whole_stripe"),
        (23, "B023", "INS-04", 6, 64, 16, "exact_whole_stripe"),
        (24, "B024", "INS-05", 6, 48, 16, "exact_whole_stripe"),
    ]
    return [
        make_batch(seq, bid, iid, rnd, start, count, tag, config)
        for seq, bid, iid, rnd, start, count, tag in spec
    ]


def build_append_events(config: dict[str, Any]) -> dict[str, Any]:
    batches = [
        make_batch(101, "B101", "INS-07", 4, 0, 32, "exact_whole_stripe", config),
        make_batch(102, "B102", "INS-06", 5, 32, 16, "exact_whole_stripe", config),
        make_batch(103, "B103", "INS-07", 6, 96, 48, "exact_whole_stripe", config),
        make_batch(104, "B104", "INS-01", 7, 128, 16, "exact_whole_stripe", config),
    ]
    event = {
        "append_id": "APP-2026-001",
        "effective_round": 4,
        "note": "校准中途追加：INS-06 配额上调并新增 INS-07，新批次并发到达",
        "declarations": [
            {
                "declaration_id": "Q-INS06-002",
                "instrument_id": "INS-06",
                "declared_at_logical_round": 4,
                "valid_from_round": 4,
                "weight": 4,
                "weight_scale": 1,
                "guarantee": {"value": 64, "unit": "blocks"},
                "cap": {"value": 10, "unit": "stripes"},
                "correction_policy": {
                    "weight_violation": "clamp_positive_integer",
                    "guarantee_over_cap": "clamp_guarantee_to_cap",
                },
            },
            {
                "declaration_id": "Q-INS07-001",
                "instrument_id": "INS-07",
                "declared_at_logical_round": 4,
                "valid_from_round": 4,
                "weight": 2,
                "weight_scale": 1,
                "guarantee": {"value": 48, "unit": "blocks"},
                "cap": {"value": 12, "unit": "stripes"},
                "correction_policy": {
                    "weight_violation": "clamp_positive_integer",
                    "guarantee_over_cap": "clamp_guarantee_to_cap",
                },
            },
        ],
        "batches": batches,
    }
    return {"schema": "calibration-dispatch/append-events/v1", "seed": DEFAULT_SEED, "events": [event]}


def _scenario_guarantee_exhausted() -> dict[str, Any]:
    config = dict(SCENARIO_GEOMETRY, seed=DEFAULT_SEED)
    declarations = [
        {"declaration_id": "Q-GE-A", "instrument_id": "INS-A", "valid_from_round": 1,
         "weight": 1, "weight_scale": 1,
         "guarantee": {"value": 32, "unit": "blocks"}, "cap": {"value": 128, "unit": "blocks"}},
        {"declaration_id": "Q-GE-B", "instrument_id": "INS-B", "valid_from_round": 1,
         "weight": 3, "weight_scale": 1,
         "guarantee": {"value": 0, "unit": "blocks"}, "cap": {"value": 128, "unit": "blocks"}},
    ]
    batches = [
        make_batch(1, "GA1", "INS-A", 1, 0, 32, "exact_whole_stripe", config),
        make_batch(2, "GB1", "INS-B", 1, 0, 32, "exact_whole_stripe", config),
        make_batch(3, "GA2", "INS-A", 2, 32, 32, "exact_whole_stripe", config),
        make_batch(4, "GB2", "INS-B", 2, 64, 16, "exact_whole_stripe", config),
    ]
    expectations = [
        {"type": "batch_round", "batch": "GA1", "round": 1},
        {"type": "batch_round", "batch": "GB1", "round": 1},
        {"type": "round_allocation", "round": 1, "instrument": "INS-A",
         "field": "guarantee_alloc_blocks", "value": 32},
        {"type": "round_allocation", "round": 1, "instrument": "INS-B",
         "field": "surplus_alloc_blocks", "value": 32},
        {"type": "round_dispatched_blocks", "round": 1, "value": 64},
        {"type": "merge_group_by_batch", "batch": "GA1",
         "field": "overlap_relation", "value": "full_overlap"},
        {"type": "merge_group_by_batch", "batch": "GB1",
         "field": "saved_blocks", "value": 32},
        {"type": "batch_round", "batch": "GA2", "round": 2},
        {"type": "batch_round", "batch": "GB2", "round": 2},
        {"type": "round_allocation", "round": 2, "instrument": "INS-A",
         "field": "surplus_alloc_blocks", "value": 32},
        {"type": "round_allocation", "round": 2, "instrument": "INS-B",
         "field": "surplus_alloc_blocks", "value": 16},
        {"type": "round_dispatched_blocks", "round": 2, "value": 48},
        {"type": "ledger_field", "instrument": "INS-A", "field": "used_blocks", "value": 64},
        {"type": "ledger_field", "instrument": "INS-A",
         "field": "remaining_guarantee_blocks", "value": 0},
        {"type": "ledger_field", "instrument": "INS-B", "field": "used_blocks", "value": 48},
        {"type": "identity_ok"},
        {"type": "all_within_cap"},
    ]
    return {"name": "guarantee_exhausted", "config": config,
            "declarations": declarations, "batches": batches, "expectations": expectations}


def _scenario_over_cap() -> dict[str, Any]:
    config = dict(SCENARIO_GEOMETRY, seed=DEFAULT_SEED)
    declarations = [
        {"declaration_id": "Q-OC-1", "instrument_id": "OC-1", "valid_from_round": 1,
         "weight": 1, "weight_scale": 1,
         "guarantee": {"value": 48, "unit": "blocks"}, "cap": {"value": 64, "unit": "blocks"},
         "correction_policy": {"guarantee_over_cap": "clamp_guarantee_to_cap"}},
    ]
    batches = [
        make_batch(1, "OC-B1", "OC-1", 1, 0, 48, "exact_whole_stripe", config),
        make_batch(2, "OC-B2", "OC-1", 2, 64, 32, "cross_stripe_partial", config),
        make_batch(3, "OC-B3", "OC-1", 2, 16, 16, "exact_whole_stripe", config),
    ]
    expectations = [
        {"type": "batch_round", "batch": "OC-B1", "round": 1},
        {"type": "batch_reason", "batch": "OC-B2", "reason": "cap_exceeded"},
        {"type": "batch_round", "batch": "OC-B3", "round": 2},
        {"type": "deferred_count", "value": 1},
        {"type": "ledger_field", "instrument": "OC-1", "field": "used_blocks", "value": 64},
        {"type": "ledger_field", "instrument": "OC-1", "field": "cap_blocks", "value": 64},
        {"type": "ledger_field", "instrument": "OC-1", "field": "over_cap_blocks", "value": 32},
        {"type": "ledger_field", "instrument": "OC-1",
         "field": "low_remaining_guarantee", "value": True},
        {"type": "identity_ok"},
        {"type": "all_within_cap"},
    ]
    return {"name": "over_cap", "config": config,
            "declarations": declarations, "batches": batches, "expectations": expectations}


def _scenario_full_overlap() -> dict[str, Any]:
    config = dict(SCENARIO_GEOMETRY, seed=DEFAULT_SEED)
    declarations = [
        {"declaration_id": "Q-FO-1", "instrument_id": "FO-1", "valid_from_round": 1,
         "weight": 1, "weight_scale": 1,
         "guarantee": {"value": 64, "unit": "blocks"}, "cap": {"value": 256, "unit": "blocks"}},
        {"declaration_id": "Q-FO-2", "instrument_id": "FO-2", "valid_from_round": 1,
         "weight": 2, "weight_scale": 1,
         "guarantee": {"value": 64, "unit": "blocks"}, "cap": {"value": 256, "unit": "blocks"}},
    ]
    batches = [
        make_batch(1, "FO1-A", "FO-1", 1, 0, 32, "exact_whole_stripe", config),
        make_batch(2, "FO2-A", "FO-2", 1, 0, 32, "exact_whole_stripe", config),
        make_batch(3, "FO1-B", "FO-1", 2, 16, 20, "cross_stripe_partial", config),
        make_batch(4, "FO2-B", "FO-2", 2, 24, 8, "cross_stripe_partial", config),
    ]
    expectations = [
        {"type": "merge_group_by_batch", "batch": "FO1-A",
         "field": "overlap_relation", "value": "full_overlap"},
        {"type": "merge_group_by_batch", "batch": "FO2-A",
         "field": "overlap_relation", "value": "full_overlap"},
        {"type": "merge_group_by_batch", "batch": "FO1-A",
         "field": "before_stripe_count", "value": 4},
        {"type": "merge_group_by_batch", "batch": "FO1-A",
         "field": "after_stripe_count", "value": 2},
        {"type": "merge_group_by_batch", "batch": "FO1-A",
         "field": "saved_blocks", "value": 32},
        {"type": "merge_group_by_batch", "batch": "FO1-B",
         "field": "overlap_relation", "value": "partial_intersection"},
        {"type": "merge_group_by_batch", "batch": "FO2-B",
         "field": "overlap_relation", "value": "partial_intersection"},
        {"type": "merge_group_by_batch", "batch": "FO1-B",
         "field": "stripe_interval", "value": [1, 2]},
        {"type": "merge_group_by_batch", "batch": "FO1-B",
         "field": "saved_blocks", "value": 16},
        {"type": "batch_round", "batch": "FO1-A", "round": 1},
        {"type": "batch_round", "batch": "FO2-A", "round": 1},
        {"type": "batch_round", "batch": "FO1-B", "round": 2},
        {"type": "batch_round", "batch": "FO2-B", "round": 2},
        {"type": "identity_ok"},
    ]
    return {"name": "full_overlap", "config": config,
            "declarations": declarations, "batches": batches, "expectations": expectations}


def build_scenarios(seed: int) -> list[dict[str, Any]]:
    scenarios = [
        _scenario_guarantee_exhausted(),
        _scenario_over_cap(),
        _scenario_full_overlap(),
    ]
    for scenario in scenarios:
        scenario["stripe_metadata"] = build_stripe_metadata(scenario["config"], seed)
    return scenarios


def assert_main_shape_coverage(config: dict[str, Any], batches: list[dict[str, Any]]) -> None:
    """生成器自检：三种区间形态必须在主样本中出现。"""
    geometry = Geometry.from_config(config)
    plan = build_arrival_merge_plan(batches, geometry, int(config["stripe_width_blocks"]))
    tags = {b["shape_tag"] for b in batches}
    assert "exact_whole_stripe" in tags, "缺少恰好覆盖整条带的批次"
    assert "cross_stripe_partial" in tags, "缺少跨条带部分重叠的批次"
    assert "disjoint" in tags, "缺少完全不重叠的批次"

    exact_whole = False
    cross_partial = False
    for batch in batches:
        from stripe_planner import map_batch
        info = map_batch(batch, geometry)
        start_aligned = int(batch["start_block"]) % geometry.stripe_width_blocks == 0
        end_aligned = (int(batch["start_block"]) + int(batch["block_count"])) % geometry.stripe_width_blocks == 0
        if info["stripe_span"] == 1 and start_aligned and end_aligned:
            exact_whole = True
        if info["stripe_span"] >= 2 and (not start_aligned or not end_aligned):
            cross_partial = True
    assert exact_whole, "未找到块级恰好覆盖整条带的批次"
    assert cross_partial, "未找到跨条带且边缘部分覆盖的批次"

    disjoint_found = False
    for round_plan in plan["round_plans"]:
        groups = round_plan["groups"]
        if len(groups) >= 2:
            for group in groups:
                tagged = [
                    b for b in round_plan["batch_ids"]
                    if next(x for x in batches if x["batch_id"] == b)["shape_tag"] == "disjoint"
                ]
                if tagged and group["member_batch_ids"] == tagged:
                    disjoint_found = True
    assert disjoint_found, "disjoint 批次未在其到达轮次中形成独立合并组"


def generate_all(out_dir: str, seed: int = DEFAULT_SEED) -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    config = dict(MAIN_GEOMETRY, seed=seed)
    stripe_metadata = build_stripe_metadata(config, seed)
    declarations = build_main_declarations()
    batches = build_main_batches(config)
    append_events = build_append_events(config)
    append_events["seed"] = seed

    assert_main_shape_coverage(config, batches)

    written: list[str] = []
    files = {
        "platform_config.json": {"schema": "calibration-dispatch/config/v1", **config},
        "stripe_metadata.json": stripe_metadata,
        "quota_declarations.json": {
            "schema": "calibration-dispatch/quota-declarations/v1",
            "seed": seed,
            "declaration_count": len(declarations),
            "declarations": declarations,
        },
        "batch_arrivals.json": {
            "schema": "calibration-dispatch/batch-arrivals/v1",
            "seed": seed,
            "batch_count": len(batches),
            "shape_coverage": ["exact_whole_stripe", "cross_stripe_partial", "disjoint"],
            "batches": batches,
        },
        "append_events.json": append_events,
    }
    for filename, payload in files.items():
        path = os.path.join(out_dir, filename)
        write_json(path, payload)
        written.append(path)

    scenarios_dir = os.path.join(out_dir, "scenarios")
    for scenario in build_scenarios(seed):
        scenario_dir = os.path.join(scenarios_dir, scenario["name"])
        os.makedirs(scenario_dir, exist_ok=True)
        scenario_files = {
            "platform_config.json": {"schema": "calibration-dispatch/config/v1", **scenario["config"]},
            "stripe_metadata.json": scenario["stripe_metadata"],
            "quota_declarations.json": {
                "schema": "calibration-dispatch/quota-declarations/v1",
                "seed": seed,
                "declaration_count": len(scenario["declarations"]),
                "declarations": scenario["declarations"],
            },
            "batch_arrivals.json": {
                "schema": "calibration-dispatch/batch-arrivals/v1",
                "seed": seed,
                "batch_count": len(scenario["batches"]),
                "batches": scenario["batches"],
            },
            "expectations.json": {
                "schema": "calibration-dispatch/expectations/v1",
                "scenario": scenario["name"],
                "expectations": scenario["expectations"],
            },
        }
        for filename, payload in scenario_files.items():
            path = os.path.join(scenario_dir, filename)
            write_json(path, payload)
            written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="确定性光谱校准样本生成器")
    parser.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)),
                        help="样本输出目录（默认项目目录）")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定整数种子")
    args = parser.parse_args(argv)
    written = generate_all(args.out_dir, args.seed)
    print(f"[generate] seed={args.seed} out_dir={args.out_dir} files={len(written)}")
    for path in written:
        print(f"  - {os.path.relpath(path, args.out_dir)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
