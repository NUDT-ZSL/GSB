"""按列车与作业阶段汇总异常计数，并组装批号/过滤级/行号证据链。"""

from __future__ import annotations

from typing import Any

import numpy as np

from . import SOURCE_CODE_TO_CANONICAL
from .cascade import CascadeResult
from .model import ColumnBlock
from .predicates import Predicate
from .reference import ReferenceResult, _ref_kind


def build_level_accounts(
    blocks: list[ColumnBlock],
    cascades: dict[str, CascadeResult],
    chain: list[Predicate],
    est_by_id: dict[str, dict[str, Any]],
    predicates_by_id: dict[str, Predicate] | None = None,
) -> list[dict[str, Any]]:
    accounts: list[dict[str, Any]] = []
    for block in blocks:
        result = cascades[block.block_id]
        level_rows = []
        for trace in result.levels:
            account = trace.to_account()
            est = est_by_id.get(trace.level_id, {})
            predicate = predicates_by_id.get(trace.level_id) if predicates_by_id else None
            account["estimated_selectivity"] = (
                predicate.estimated_selectivity() if predicate is not None
                else (est["matched_rows"] / est["reference_rows"]
                      if est.get("reference_rows") and est.get("matched_rows") is not None else None)
            )
            account["ref_rows"] = est.get("reference_rows")
            account["matched_rows"] = est.get("matched_rows")
            level_rows.append(account)
        accounts.append(
            {
                "block_id": block.block_id,
                "train_id": block.train_id,
                "stage": block.stage,
                "schema_version": block.schema_version,
                "n_rows": block.n,
                "initial_bitmap_hex": result.initial_bitmap_hex,
                "initial_vector_bytes": result.initial_vector_bytes,
                "levels": level_rows,
            }
        )
    return accounts


def build_row_paths(
    blocks: list[ColumnBlock],
    cascades: dict[str, CascadeResult],
) -> list[dict[str, Any]]:
    paths: list[dict[str, Any]] = []
    for block in blocks:
        result = cascades[block.block_id]
        survivor_masks = [trace.survivors for trace in result.levels]
        for row_id in range(block.n):
            path = []
            fail_level = None
            for index, trace in enumerate(result.levels):
                survived = bool(survivor_masks[index][row_id])
                path.append(
                    {
                        "order": trace.order,
                        "level_id": trace.level_id,
                        "survived": survived,
                    }
                )
                if not survived and fail_level is None:
                    fail_level = trace.level_id
            selected = fail_level is None
            expected = block.expectation[row_id] if row_id < len(block.expectation) else {}
            source_code = int(block.cols["source"][row_id])
            paths.append(
                {
                    "block_id": block.block_id,
                    "train_id": block.train_id,
                    "stage": block.stage,
                    "row_id": row_id,
                    "source_code": source_code,
                    "source_name": SOURCE_CODE_TO_CANONICAL.get(source_code, "UNK"),
                    "is_backfill": bool(block.cols["is_backfill"][row_id]),
                    "source_conflict": bool(block.cols["source_conflict"][row_id]),
                    "expected_abnormal": bool(expected.get("abnormal", False)),
                    "expected_kind": expected.get("kind"),
                    "selected": selected,
                    "anomaly_kind": _ref_kind(block, row_id) if selected else None,
                    "fail_level_id": fail_level,
                    "path": path,
                }
            )
    return paths


def build_count_evidence(
    blocks: list[ColumnBlock],
    cascades: dict[str, CascadeResult],
    sweeps: list[Any],
    reference: ReferenceResult,
    expectations: dict[str, Any],
    row_paths: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[tuple[str, str], int]]:
    expected_counts_raw = expectations.get("counts_by_train_stage", {})
    row_path_index: dict[tuple[str, int], dict[str, Any]] = {
        (path["block_id"], path["row_id"]): path for path in row_paths
    }

    grouped: dict[tuple[str, str], list[ColumnBlock]] = {}
    order: list[tuple[str, str]] = []
    for block in blocks:
        key = block.key()
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(block)

    count_rows: list[dict[str, Any]] = []
    vector_counts: dict[tuple[str, str], int] = {}

    for key in order:
        train_id, stage = key
        key_text = f"{train_id}|{stage}"
        group_blocks = grouped[key]
        anomaly_count = sum(int(cascades[block.block_id].final_sel.sum()) for block in group_blocks)
        vector_counts[key] = anomaly_count
        expected_count = int(expected_counts_raw.get(key_text, 0))
        reference_count = int(reference.counts.get(key, 0))

        level_contraction = []
        hit_rows: list[dict[str, Any]] = []
        for block in group_blocks:
            result = cascades[block.block_id]
            level_contraction.append(
                {
                    "block_id": block.block_id,
                    "schema_version": block.schema_version,
                    "n_rows": block.n,
                    "levels": [trace.to_account() for trace in result.levels],
                }
            )
            for row_id in result.final_row_ids.tolist():
                path_row = row_path_index[(block.block_id, int(row_id))]
                hit_rows.append(
                    {
                        "block_id": block.block_id,
                        "row_id": int(row_id),
                        "source": path_row["source_name"],
                        "source_code": path_row["source_code"],
                        "is_backfill": path_row["is_backfill"],
                        "source_conflict": path_row["source_conflict"],
                        "anomaly_kind": path_row["anomaly_kind"],
                        "expected_abnormal": path_row["expected_abnormal"],
                        "path": path_row["path"],
                    }
                )

        batch_evidence = []
        for sweep in sweeps:
            sweep_batches = []
            for batch in sweep.batches:
                if batch.train_id != train_id or batch.stage != stage:
                    continue
                level_brief = [
                    {
                        "level_id": level["level_id"],
                        "order": level["order"],
                        "rows_in": level["rows_in"],
                        "selected_after": level["survivors_count"],
                        "selectivity_after": level["selectivity_after"],
                        "vector_bytes": level["vector_bytes"],
                    }
                    for level in batch.per_level
                ]
                sweep_batches.append(
                    {
                        "batch_id": batch.batch_id,
                        "seq_in_block": batch.seq_in_block,
                        "block_id": batch.block_id,
                        "row_start": batch.row_start,
                        "row_end": batch.row_end,
                        "n_rows": batch.n_rows,
                        "status": batch.status,
                        "hit_count": batch.selected_count,
                        "hit_row_ids": batch.selected_row_ids,
                        "selection_sequence": batch.selection_sequence,
                        "levels": level_brief,
                    }
                )
            batch_evidence.append(
                {
                    "sweep_batch_size": sweep.batch_size,
                    "batches": sweep_batches,
                }
            )

        evidence = {
            "train_id": train_id,
            "stage": stage,
            "stage_label": group_blocks[0].stage_label,
            "block_ids": [block.block_id for block in group_blocks],
            "anomaly_count": anomaly_count,
            "level_contraction": level_contraction,
            "batch_evidence": batch_evidence,
            "hit_rows": hit_rows,
        }
        count_rows.append(
            {
                "train_id": train_id,
                "stage": stage,
                "anomaly_count": anomaly_count,
                "expected_count": expected_count,
                "reference_count": reference_count,
                "vector_count": anomaly_count,
                "oracle_match": anomaly_count == expected_count,
                "reference_match": anomaly_count == reference_count,
                "evidence": evidence,
            }
        )
    return count_rows, vector_counts


def backfill_preservation_check(
    blocks: list[ColumnBlock],
    row_paths: list[dict[str, Any]],
    expectations: dict[str, Any],
) -> dict[str, Any]:
    """核对所有预期异常的补传行都未在正确链路上被误清位。"""
    expected_rows = expectations.get("rows", {})
    by_key = {(path["block_id"], path["row_id"]): path for path in row_paths}
    checked = 0
    preserved = 0
    missing: list[dict[str, Any]] = []
    for block in blocks:
        for expect in expected_rows.get(block.block_id, []):
            if not expect.get("backfill") or not expect.get("abnormal"):
                continue
            checked += 1
            path_row = by_key[(block.block_id, expect["row_id"])]
            if path_row["selected"]:
                preserved += 1
            else:
                missing.append(
                    {
                        "block_id": block.block_id,
                        "row_id": expect["row_id"],
                        "fail_level_id": path_row["fail_level_id"],
                        "expected_kind": expect.get("kind"),
                    }
                )
    return {
        "backfill_abnormal_expected": checked,
        "preserved": preserved,
        "mis_cleared": missing,
        "ok": not missing,
    }


def sweep_invariance_check(sweeps: list[Any], blocks: list[ColumnBlock],
                           cascades: dict[str, CascadeResult]) -> dict[str, Any]:
    """不同批规模下命中行号集合必须与整块级联一致，且跨批规模彼此一致。"""
    block_ids = [block.block_id for block in blocks]
    per_sweep = {sweep.batch_size: sweep.hit_ids_by_block() for sweep in sweeps}
    mismatches: list[dict[str, Any]] = []
    baseline: dict[str, list[int]] | None = None
    for batch_size, hit_map in per_sweep.items():
        for block_id in block_ids:
            batch_hits = hit_map.get(block_id, [])
            cascade_hits = sorted(int(row_id) for row_id in cascades[block_id].final_row_ids.tolist())
            if batch_hits != cascade_hits:
                mismatches.append(
                    {
                        "batch_size": batch_size,
                        "block_id": block_id,
                        "batch_hits": batch_hits[:30],
                        "cascade_hits": cascade_hits[:30],
                    }
                )
        if baseline is None:
            baseline = hit_map
        elif hit_map != baseline:
            mismatches.append({"batch_size": batch_size, "block_id": "*", "reason": "跨批规模命中集合不一致"})
    return {
        "batch_sizes": [sweep.batch_size for sweep in sweeps],
        "mismatches": mismatches,
        "ok": not mismatches,
    }


def bitmap_byte_check(cascades: dict[str, CascadeResult]) -> dict[str, Any]:
    """校验每级位图字节数与打包长度一致。"""
    problems: list[dict[str, Any]] = []
    for block_id, result in cascades.items():
        for trace in result.levels:
            expected_bytes = (trace.n_rows + 7) // 8
            if trace.packed_bytes != expected_bytes or len(trace.bitmap_hex) != expected_bytes * 2:
                problems.append(
                    {
                        "block_id": block_id,
                        "level_id": trace.level_id,
                        "n": trace.n_rows,
                        "packed_bytes": trace.packed_bytes,
                        "expected_bytes": expected_bytes,
                    }
                )
    return {"ok": not problems, "problems": problems}
