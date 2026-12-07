"""固定整数种子的确定性列式卡口块生成器。

生成的场景包含：空值密集段、来源标记冲突、跨版本编码污染、断链补传乱序、
空块、全选块与全不选块，并在每个块内联每行预期是否异常，同时输出分片
失败/重试范围预期，供逐级选择位与调度核对。
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .schema_catalog import SchemaCatalog
from .scheduler import expected_schedule_oracle

DEFAULT_SEED = 20261208

DEFAULT_ITEM_RANGES: dict[str, list[float]] = {
    "AXLE_TEMP": [20.0, 80.0],
    "WHEEL_DIAM": [780.0, 860.0],
    "PANTO_FORCE": [60.0, 120.0],
    "BRAKE_PRESS": [0.45, 0.75],
}

ITEM_CYCLE = ["AXLE_TEMP", "WHEEL_DIAM", "PANTO_FORCE", "BRAKE_PRESS"]

# 段配方：(段类型, 行数)。段的物理顺序即列式块的到达/存储顺序。
BLOCK_RECIPES: list[dict[str, Any]] = [
    {
        "block_id": "BLK-01",
        "train_id": "T-001",
        "stage": "ARR",
        "stage_label": "到达检查",
        "schema_version": "v1",
        "segments": [
            ("normal", 30),
            ("null_dense", 20),
            ("oor", 18),
            ("backfill_oor", 20),
            ("backfill_normal", 10),
            ("conflict", 8),
            ("identity_null", 6),
            ("source_unmapped", 8),
        ],
    },
    {
        "block_id": "BLK-02",
        "train_id": "T-001",
        "stage": "TURN",
        "stage_label": "折返巡检",
        "schema_version": "v2",
        "segments": [("all_abnormal", 40)],
    },
    {
        "block_id": "BLK-03",
        "train_id": "T-002",
        "stage": "ARR",
        "stage_label": "到达检查",
        "schema_version": "v2",
        "segments": [
            ("normal", 50),
            ("null_dense", 24),
            ("oor", 20),
            ("backfill_oor", 24),
            ("conflict", 10),
            ("identity_null", 6),
            ("source_unmapped", 6),
        ],
    },
    {
        "block_id": "BLK-04",
        "train_id": "T-002",
        "stage": "DEP",
        "stage_label": "始发检查",
        "schema_version": "v3",
        "segments": [
            ("normal", 40),
            ("null_dense", 30),
            ("oor", 22),
            ("backfill_oor", 30),
            ("conflict", 12),
            ("identity_null", 8),
            ("source_unmapped", 8),
        ],
    },
    {
        "block_id": "BLK-05",
        "train_id": "T-003",
        "stage": "TURN",
        "stage_label": "折返巡检",
        "schema_version": "v3",
        "segments": [
            ("normal", 30),
            ("null_dense", 16),
            ("oor", 16),
            ("backfill_oor", 62),
            ("backfill_normal", 12),
            ("conflict", 16),
            ("identity_null", 10),
            ("source_unmapped", 8),
        ],
    },
    {
        "block_id": "BLK-06",
        "train_id": "T-003",
        "stage": "ARR",
        "stage_label": "到达检查",
        "schema_version": "v1",
        "segments": [
            ("normal", 30),
            ("null_dense", 10),
            ("oor", 12),
            ("backfill_oor", 14),
            ("conflict", 6),
            ("identity_null", 4),
            ("source_unmapped", 4),
        ],
    },
    {
        "block_id": "BLK-07",
        "train_id": "T-004",
        "stage": "TURN",
        "stage_label": "折返巡检",
        "schema_version": "v2",
        "segments": [
            ("normal", 24),
            ("null_dense", 8),
            ("oor", 10),
            ("backfill_oor", 12),
            ("conflict", 4),
            ("identity_null", 3),
            ("source_unmapped", 3),
        ],
    },
    {
        "block_id": "BLK-08",
        "train_id": "T-004",
        "stage": "DEPOT",
        "stage_label": "库内检修",
        "schema_version": "v3",
        "segments": [],
    },
    {
        "block_id": "BLK-09",
        "train_id": "T-005",
        "stage": "DEP",
        "stage_label": "始发检查",
        "schema_version": "v1",
        "segments": [
            ("normal", 14),
            ("null_dense", 4),
            ("oor", 6),
            ("backfill_oor", 6),
            ("conflict", 2),
            ("identity_null", 2),
            ("source_unmapped", 2),
        ],
    },
    {
        "block_id": "BLK-10",
        "train_id": "T-005",
        "stage": "ARR",
        "stage_label": "到达检查",
        "schema_version": "v3",
        "segments": [("all_normal", 40)],
    },
]

# 跨版本污染标记：在目标版本编码表中无法解码，应被来源级收缩。
FOREIGN_TOKENS = {
    "v1": ["B", "BACKFILL", "R"],
    "v2": [2, "BACKFILL", 1],
    "v3": [1, "R", "B"],
}


@dataclass
class RawJob:
    seed: int
    raw_blocks: list[dict[str, Any]]
    expectations: dict[str, Any]


def _round2(value: float) -> float:
    return round(float(value) + 0.0, 2)


def _normal_value(rng: random.Random, item: str, ranges: dict[str, list[float]]) -> float:
    low, high = ranges[item]
    span = high - low
    return _round2(rng.uniform(low + span * 0.12, high - span * 0.12))


def _oor_value(rng: random.Random, item: str, ranges: dict[str, list[float]]) -> float:
    low, high = ranges[item]
    if rng.random() < 0.72:
        return _round2(high + rng.uniform(2.0, max(6.0, (high - low) * 0.35)))
    return _round2(low - rng.uniform(2.0, max(6.0, (high - low) * 0.35)))


def _build_row(
    rng: random.Random,
    *,
    kind: str,
    row_index: int,
    block_seq: int,
    train_id: str,
    stage: str,
    ranges: dict[str, list[float]],
    version: str,
    foreign_cursor: int,
) -> tuple[dict[str, Any], int]:
    item = ITEM_CYCLE[row_index % len(ITEM_CYCLE)]
    checkpoint = f"CK{train_id.replace('T-', '')}-{row_index + 1:04d}"
    row: dict[str, Any] = {
        "train_id": train_id,
        "stage": stage,
        "checkpoint_id": checkpoint,
        "item": item,
        "value": None,
        "source_canonical": "RT",
        "raw_source_override": None,
        "null_fields": [],
        "link_state": "OK",
        "late": False,
        "abnormal": False,
        "kind": None,
    }

    if kind == "normal" or kind == "all_normal":
        row["value"] = _normal_value(rng, item, ranges)
        if rng.random() < 0.12:
            row["source_canonical"] = "MN"
    elif kind == "null_dense":
        row["value"] = None
        row["null_fields"] = ["value"]
        row["abnormal"] = True
        row["kind"] = "missing_value"
    elif kind in ("oor", "all_abnormal"):
        row["value"] = _oor_value(rng, item, ranges)
        row["abnormal"] = True
        row["kind"] = "out_of_range"
        if kind == "all_abnormal" and block_seq % 2 == 1:
            row["source_canonical"] = "BF"
            row["link_state"] = "RECOVERED"
            row["late"] = True
    elif kind == "backfill_oor":
        row["value"] = _oor_value(rng, item, ranges)
        row["source_canonical"] = "BF"
        row["link_state"] = "RECOVERED"
        row["late"] = True
        row["abnormal"] = True
        row["kind"] = "out_of_range"
    elif kind == "backfill_normal":
        row["value"] = _normal_value(rng, item, ranges)
        row["source_canonical"] = "BF"
        row["link_state"] = "RECOVERED"
        row["late"] = True
    elif kind == "conflict":
        row["source_canonical"] = "RT"
        row["link_state"] = "RECOVERED"
        row["late"] = True
        row["abnormal"] = True
        row["kind"] = "source_conflict"
        if rng.random() < 0.65:
            row["value"] = _oor_value(rng, item, ranges)
            row["kind"] = "source_conflict;out_of_range"
        else:
            row["value"] = _normal_value(rng, item, ranges)
    elif kind == "identity_null":
        row["value"] = _oor_value(rng, item, ranges)
        null_target = ["checkpoint_id", "item", "train_id"][row_index % 3]
        row[null_target] = None
        row["null_fields"] = [null_target]
    elif kind == "source_unmapped":
        row["value"] = _oor_value(rng, item, ranges)
        tokens = FOREIGN_TOKENS[version]
        row["raw_source_override"] = tokens[foreign_cursor % len(tokens)]
        row["source_canonical"] = "UNK"
        foreign_cursor += 1
    else:  # pragma: no cover
        raise ValueError(f"未知段类型: {kind}")

    return row, foreign_cursor


def _encode_source_token(catalog: SchemaCatalog, version: str, row: dict[str, Any]) -> Any:
    if row["raw_source_override"] is not None:
        return row["raw_source_override"]
    spec = catalog.field_spec(version, "source")
    inverse = {canonical: raw for raw, canonical in spec["encoding"].items()}
    raw_token = inverse.get(row["source_canonical"], "X")
    if spec.get("encoding_kind") == "integer_code":
        return int(raw_token)
    return raw_token


def _encode_null_bitmap(catalog: SchemaCatalog, version: str, null_fields: list[str]) -> Any:
    spec = catalog.field_spec(version, "null_bitmap")
    expr = spec["null_expr"]
    canonical_index = {name: index for index, name in enumerate(
        ("train_id", "stage", "checkpoint_id", "item", "value", "source")
    )}
    mask = 0
    for field_name in null_fields:
        mask |= 1 << canonical_index[field_name]
    kind = expr["kind"]
    if kind == "bitmask_int":
        return mask
    if kind == "hex_bitmask_reversed":
        reversed_byte = 0
        for canonical, raw_bit in expr["bits"].items():
            if mask & (1 << canonical_index[canonical]):
                reversed_byte |= 1 << int(raw_bit)
        return f"{reversed_byte:02X}"
    if kind == "field_name_list":
        raw_name_map = {
            field["canonical"]: field["raw_name"]
            for field in catalog.versions[version]["fields"]
        }
        return [raw_name_map[name] for name in null_fields]
    raise ValueError(f"未知空值位图表达: {kind}")  # pragma: no cover


def generate_raw_job(
    config: dict[str, Any],
    schema_dir: str | Path,
    *,
    seed: int | None = None,
) -> RawJob:
    """按配置种子与固定配方生成完整原始列式作业包与内嵌预期。"""
    seed = int(seed if seed is not None else config.get("seed", DEFAULT_SEED))
    ranges = dict(DEFAULT_ITEM_RANGES)
    ranges.update(config.get("item_ranges", {}))
    catalog = SchemaCatalog.load(schema_dir)

    raw_blocks: list[dict[str, Any]] = []
    expectation_blocks: dict[str, list[dict[str, Any]]] = {}
    counts: dict[str, int] = {}
    per_block_counts: dict[str, dict[str, int]] = {}
    total_rows = 0
    total_abnormal = 0

    for block_index, recipe in enumerate(BLOCK_RECIPES):
        version = recipe["schema_version"]
        rng = random.Random(seed * 1000003 + block_index * 97 + 17)
        rows: list[dict[str, Any]] = []
        foreign_cursor = 0
        row_index = 0
        for segment_name, segment_count in recipe["segments"]:
            for _ in range(segment_count):
                row, foreign_cursor = _build_row(
                    rng,
                    kind=segment_name,
                    row_index=row_index,
                    block_seq=row_index,
                    train_id=recipe["train_id"],
                    stage=recipe["stage"],
                    ranges=ranges,
                    version=version,
                    foreign_cursor=foreign_cursor,
                )
                rows.append(row)
                row_index += 1

        n = len(rows)
        late_positions = [index for index, row in enumerate(rows) if row["late"]]
        early_positions = [index for index, row in enumerate(rows) if not row["late"]]
        event_seq_by_row: dict[int, int] = {}
        for slot, position in enumerate(late_positions):
            event_seq_by_row[position] = slot
        for slot, position in enumerate(early_positions):
            event_seq_by_row[position] = len(late_positions) + slot

        columns: dict[str, list[Any]] = {
            catalog.raw_name(version, "train_id"): [row["train_id"] for row in rows],
            catalog.raw_name(version, "stage"): [row["stage"] for row in rows],
            catalog.raw_name(version, "checkpoint_id"): [row["checkpoint_id"] for row in rows],
            catalog.raw_name(version, "item"): [row["item"] for row in rows],
            catalog.raw_name(version, "value"): [row["value"] for row in rows],
            catalog.raw_name(version, "source"): [
                _encode_source_token(catalog, version, row) for row in rows
            ],
            catalog.raw_name(version, "null_bitmap"): [
                _encode_null_bitmap(catalog, version, row["null_fields"]) for row in rows
            ],
            catalog.extra_spec(version, "arrival_seq")["raw_name"]: list(range(n)),
            catalog.extra_spec(version, "event_seq")["raw_name"]: [
                event_seq_by_row[index] for index in range(n)
            ],
            catalog.extra_spec(version, "link_state")["raw_name"]: [
                row["link_state"] for row in rows
            ],
        }

        expect = [
            {
                "row_id": index,
                "abnormal": bool(row["abnormal"]),
                "kind": row["kind"],
                "backfill": bool(row["late"]),
            }
            for index, row in enumerate(rows)
        ]
        block_abnormal = sum(1 for item in expect if item["abnormal"])
        key = f"{recipe['train_id']}|{recipe['stage']}"
        counts[key] = counts.get(key, 0) + block_abnormal
        per_block_counts[recipe["block_id"]] = {"rows": n, "abnormal": block_abnormal}
        total_rows += n
        total_abnormal += block_abnormal
        expectation_blocks[recipe["block_id"]] = expect

        raw_blocks.append(
            {
                "block_id": recipe["block_id"],
                "train_id": recipe["train_id"],
                "stage": recipe["stage"],
                "stage_label": recipe["stage_label"],
                "schema_version": version,
                "row_count": n,
                "segments": [
                    {"name": name, "rows": count} for name, count in recipe["segments"]
                ],
                "columns": columns,
                "expect": expect,
            }
        )

    scheduling_config = config.get("scheduling", {})
    expectations = {
        "format": "gsb-expectations/1",
        "seed": seed,
        "total_rows": total_rows,
        "total_abnormal": total_abnormal,
        "counts_by_train_stage": counts,
        "per_block_counts": per_block_counts,
        "rows": expectation_blocks,
        "schedule": expected_schedule_oracle(scheduling_config),
    }
    return RawJob(seed=seed, raw_blocks=raw_blocks, expectations=expectations)


def write_job_bundle(job: RawJob, out_dir: str | Path) -> tuple[Path, Path]:
    """把原始列式块与预期写到输出目录，返回 (blocks.json, expectations.json)。"""
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    blocks_path = directory / "blocks.json"
    expectations_path = directory / "expectations.json"
    blocks_payload = {
        "format": "gsb-columnar-blocks/1",
        "seed": job.seed,
        "block_count": len(job.raw_blocks),
        "blocks": job.raw_blocks,
    }
    blocks_path.write_text(
        json.dumps(blocks_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    expectations_path.write_text(
        json.dumps(job.expectations, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return blocks_path, expectations_path
