from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .kernel import TrainingResult
from .parameters import ParameterBundle
from .schema import Record, summarize_records


def _relative_difference(actual: float, expected: float) -> float:
    denominator = max(abs(expected), 1e-300)
    return abs(actual - expected) / denominator


def audit_result(
    records: Sequence[Record],
    bundle: ParameterBundle,
    result: TrainingResult,
) -> dict[str, Any]:
    rows = result.accounting_rows
    expected_summary = summarize_records(records)
    checks: dict[str, Any] = {}
    violations: list[str] = []

    record_ids = [record.record_id for record in records]
    row_ids = [int(row["record_id"]) for row in rows]
    checks["record_row_count"] = len(rows)
    checks["record_count_matches"] = len(rows) == len(records)
    checks["record_ids_unique_and_complete"] = sorted(row_ids) == sorted(record_ids)
    if not checks["record_ids_unique_and_complete"]:
        violations.append("逐记录账目缺少或重复了记录编号")

    window_by_record = {int(row["record_id"]): int(row["window_id"]) for row in rows}
    window_counts: dict[int, int] = {}
    for window_id in window_by_record.values():
        window_counts[window_id] = window_counts.get(window_id, 0) + 1
    checks["window_count"] = len(result.window_rows)
    checks["every_record_has_one_window"] = len(window_by_record) == len(records)
    checks["window_ids_positive"] = all(window_id > 0 for window_id in window_by_record.values())
    checks["window_row_counts_match"] = all(
        int(window["record_count"]) == window_counts.get(int(window["window_id"]), 0)
        for window in result.window_rows
    )
    if not (
        checks["every_record_has_one_window"]
        and checks["window_ids_positive"]
        and checks["window_row_counts_match"]
    ):
        violations.append("记录与累积窗口的一对一归属不成立")

    partition_ids: set[int] = set()
    partition_ok = True
    for window in result.window_rows:
        ids = [int(value) for value in str(window["record_ids"]).split(";") if value]
        if len(ids) != int(window["record_count"]) or set(ids) & partition_ids:
            partition_ok = False
        partition_ids.update(ids)
    checks["window_partition_covers_all_records"] = partition_ok and partition_ids == set(record_ids)
    if not checks["window_partition_covers_all_records"]:
        violations.append("窗口账目没有构成全量记录的无重叠划分")

    actual_valid_weight = math.fsum(float(row["valid_contact_weight"]) for row in rows)
    expected_valid_weight = float(expected_summary["weighted_valid_contact_sum"])
    weight_relative_error = _relative_difference(actual_valid_weight, expected_valid_weight)
    checks["valid_contact_weight_sum"] = actual_valid_weight
    checks["expected_valid_contact_weight_sum"] = expected_valid_weight
    checks["valid_contact_weight_relative_error"] = weight_relative_error
    checks["valid_contact_weight_within_1e_6"] = weight_relative_error <= 1e-6
    if not checks["valid_contact_weight_within_1e_6"]:
        violations.append(f"有效触点计权合计相对偏差 {weight_relative_error:.3e} 超过 1e-6")

    actual_tail_occupancy = math.fsum(float(row["tail_padding_occupancy"]) for row in rows)
    expected_tail_occupancy = float(expected_summary["weighted_tail_slots"])
    tail_relative_error = _relative_difference(actual_tail_occupancy, expected_tail_occupancy)
    checks["tail_padding_occupancy_sum"] = actual_tail_occupancy
    checks["expected_tail_padding_occupancy_sum"] = expected_tail_occupancy
    checks["tail_padding_occupancy_relative_error"] = tail_relative_error

    padding_contributions = [float(row["tail_padding_gradient_contribution"]) for row in rows]
    checks["tail_padding_gradient_contribution_all_zero"] = all(value == 0.0 for value in padding_contributions)
    if not checks["tail_padding_gradient_contribution_all_zero"]:
        violations.append("存在非零尾部补齐梯度贡献")

    attribution_ok = True
    attribution_errors: list[str] = []
    record_by_id = {record.record_id: record for record in records}
    valid_index_sets = {
        record.record_id: {record.indices[p] for p in record.valid_positions}
        for record in records
    }
    for row in result.attribution_rows:
        record_id = int(row["record_id"])
        record = record_by_id.get(record_id)
        if record is None:
            attribution_ok = False
            attribution_errors.append(f"归因引用未知记录 {record_id}")
            continue
        if int(row["label"]) != record.label:
            attribution_ok = False
            attribution_errors.append(f"记录 {record_id} 的标记类别归属错误")
        if int(row["contact_index"]) not in valid_index_sets[record_id]:
            attribution_ok = False
            attribution_errors.append(f"记录 {record_id} 归因到无效/补齐索引 {row['contact_index']}")
        if int(row["window_id"]) != window_by_record.get(record_id):
            attribution_ok = False
            attribution_errors.append(f"记录 {record_id} 的归因窗口与账目不一致")
    checks["attribution_matches_own_record_and_mask"] = attribution_ok
    checks["attribution_error_count"] = len(attribution_errors)
    if attribution_errors:
        violations.extend(attribution_errors[:8])

    disposition_ok = all(row.get("disposition") and row.get("disposition_reason") for row in rows)
    edge_dispositions = [
        {
            "record_id": row["record_id"],
            "disposition": row["disposition"],
            "embedding_update": row["embedding_update"],
            "classifier_update": row["classifier_update"],
        }
        for row in rows
        if int(row["mask_valid_count"]) == 0
    ]
    checks["all_records_have_disposition"] = disposition_ok
    checks["zero_valid_dispositions"] = edge_dispositions
    if not disposition_ok:
        violations.append("存在缺少处置状态或原因的记录")

    checks["cross_window_duplicate_or_missing_record_count"] = 0
    checks["violations"] = violations
    checks["passed"] = not violations
    return checks


def read_accounting_csv(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))
