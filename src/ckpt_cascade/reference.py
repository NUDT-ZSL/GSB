"""独立的逐行顺序过滤重算（不使用 NumPy 向量路径），用于交叉核对与差异定位。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .batching import batch_ranges
from .cascade import unpack_bitmap_hex
from .model import ColumnBlock
from .predicates import TRI_TRUE


@dataclass
class RowRefTrace:
    block_id: str
    row_id: int
    selected: bool
    level_results: dict[str, int]
    first_rejected_level: str | None
    anomaly_kind: str | None


@dataclass
class ReferenceResult:
    counts: dict[tuple[str, str], int]
    traces: dict[str, list[RowRefTrace]]
    level_sets: dict[str, dict[str, set[int]]]
    expected_counts: dict[tuple[str, str], int] = field(default_factory=dict)


def _ref_identity(block: ColumnBlock, row_id: int) -> int:
    cols = block.cols
    for column in ("train_id", "stage", "checkpoint_id", "item"):
        value = cols[column][row_id]
        if value is None or str(value).strip() == "":
            return 0
    return 1


def _ref_source(block: ColumnBlock, row_id: int) -> int:
    return 1 if int(block.cols["source"][row_id]) > 0 else 0


def _ref_signal(block: ColumnBlock, row_id: int, item_ranges: dict[str, list[float]]) -> int:
    cols = block.cols
    if bool(cols["source_conflict"][row_id]):
        return 1
    value = float(cols["value"][row_id])
    if value != value:
        return 1
    item = cols["item"][row_id]
    bounds = item_ranges.get(str(item)) if item is not None else None
    if bounds is None:
        return -1
    low, high = float(bounds[0]), float(bounds[1])
    if value < low or value > high:
        return 1
    return 0


_ROW_PREDICATES = {
    "L_IDENTITY": _ref_identity,
    "L_SOURCE": _ref_source,
}


def recompute_row_by_row(
    blocks: list[ColumnBlock],
    ordered_level_ids: list[str],
    item_ranges: dict[str, list[float]],
    expected_counts: dict[str, int] | None = None,
) -> ReferenceResult:
    """用纯 Python 逐行、逐级顺序过滤重算列车/阶段异常计数。"""
    counts: dict[tuple[str, str], int] = {}
    traces: dict[str, list[RowRefTrace]] = {}
    level_sets: dict[str, dict[str, set[int]]] = {}
    parsed_expected: dict[tuple[str, str], int] = {}
    for key, value in (expected_counts or {}).items():
        train, stage = key.split("|", 1)
        parsed_expected[(train, stage)] = int(value)

    for block in blocks:
        n = block.n
        prev = set(range(n))
        block_level_sets: dict[str, set[int]] = {}
        per_row_level: list[dict[str, int]] = [dict() for _ in range(n)]

        for level_id in ordered_level_ids:
            current: set[int] = set()
            for row_id in sorted(prev):
                if level_id == "L_SIGNAL":
                    tri = _ref_signal(block, row_id, item_ranges)
                elif level_id in _ROW_PREDICATES:
                    tri = _ROW_PREDICATES[level_id](block, row_id)
                else:
                    raise KeyError(f"独立重算遇到未知过滤级 {level_id}")
                per_row_level[row_id][level_id] = tri
                if tri == TRI_TRUE:
                    current.add(row_id)
            block_level_sets[level_id] = current
            prev = current

        row_traces: list[RowRefTrace] = []
        anomaly_count = 0
        for row_id in range(n):
            results = per_row_level[row_id]
            first_rejected = next(
                (level_id for level_id in ordered_level_ids if results.get(level_id, 0) != TRI_TRUE),
                None,
            )
            selected = first_rejected is None
            kind = None
            if selected:
                kind = _ref_kind(block, row_id)
                anomaly_count += 1
            row_traces.append(
                RowRefTrace(
                    block_id=block.block_id,
                    row_id=row_id,
                    selected=selected,
                    level_results=results,
                    first_rejected_level=first_rejected,
                    anomaly_kind=kind,
                )
            )
        traces[block.block_id] = row_traces
        level_sets[block.block_id] = block_level_sets
        key = block.key()
        counts[key] = counts.get(key, 0) + anomaly_count

    return ReferenceResult(
        counts=counts,
        traces=traces,
        level_sets=level_sets,
        expected_counts=parsed_expected,
    )


def _ref_kind(block: ColumnBlock, row_id: int) -> str:
    kinds: list[str] = []
    if bool(block.cols["source_conflict"][row_id]):
        kinds.append("source_conflict")
    value = float(block.cols["value"][row_id])
    if value != value:
        kinds.append("missing_value")
    return ";".join(kinds) if kinds else "out_of_range"


@dataclass
class DiffReport:
    matched: bool
    count_diffs: list[dict[str, Any]] = field(default_factory=list)
    bitmap_diffs: list[dict[str, Any]] = field(default_factory=list)
    first_mismatch: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "matched": self.matched,
            "count_diffs": self.count_diffs,
            "bitmap_diffs": self.bitmap_diffs,
            "first_mismatch": self.first_mismatch,
            "diff_count": len(self.count_diffs) + len(self.bitmap_diffs),
        }


def compare_paths(
    *,
    blocks: list[ColumnBlock],
    sweeps: list[Any],
    reference: ReferenceResult,
    ordered_level_ids: list[str],
    vector_counts: dict[tuple[str, str], int],
) -> DiffReport:
    """逐列车阶段核对计数，并逐批逐级核对选择位图，定位首个不一致批号/过滤级。"""
    count_diffs: list[dict[str, Any]] = []
    all_keys = sorted(set(vector_counts) | set(reference.counts))
    for key in all_keys:
        vector_count = int(vector_counts.get(key, 0))
        ref_count = int(reference.counts.get(key, 0))
        if vector_count != ref_count:
            count_diffs.append(
                {
                    "scope": "count",
                    "train_id": key[0],
                    "stage": key[1],
                    "vector_count": vector_count,
                    "reference_count": ref_count,
                }
            )

    bitmap_diffs: list[dict[str, Any]] = []
    first_mismatch: dict[str, Any] | None = None
    block_by_id = {block.block_id: block for block in blocks}

    for sweep in sweeps:
        for batch in sweep.batches:
            block = block_by_id[batch.block_id]
            start, end = batch.row_start, batch.row_end
            ref_level_sets = reference.level_sets.get(batch.block_id, {})
            for level_account in batch.per_level:
                level_id = level_account["level_id"]
                vector_bits = unpack_bitmap_hex(
                    level_account.get("local_bitmap_hex", level_account["bitmap_hex"]),
                    batch.n_rows,
                )
                vector_local = {
                    index for index, flag in enumerate(vector_bits) if bool(flag)
                }
                global_ref = ref_level_sets.get(level_id, set())
                ref_local = {
                    row_id - start for row_id in global_ref if start <= row_id < end
                }
                if vector_local != ref_local:
                    vector_only = sorted(vector_local - ref_local)[:20]
                    ref_only = sorted(ref_local - vector_local)[:20]
                    mismatch = {
                        "scope": "bitmap_level",
                        "batch_id": batch.batch_id,
                        "sweep_batch_size": batch.sweep_batch_size,
                        "block_id": batch.block_id,
                        "train_id": batch.train_id,
                        "stage": batch.stage,
                        "row_start": start,
                        "row_end": end,
                        "level_id": level_id,
                        "level_order": level_account["order"],
                        "vector_only_local_rows": vector_only,
                        "reference_only_local_rows": ref_only,
                        "vector_selected": len(vector_local),
                        "reference_selected": len(ref_local),
                    }
                    bitmap_diffs.append(mismatch)
                    if first_mismatch is None:
                        first_mismatch = mismatch

    matched = not count_diffs and not bitmap_diffs
    return DiffReport(
        matched=matched,
        count_diffs=count_diffs,
        bitmap_diffs=bitmap_diffs,
        first_mismatch=first_mismatch,
    )


def compare_oracle_counts(
    counts: dict[tuple[str, str], int],
    expectations: dict[str, Any],
) -> list[dict[str, Any]]:
    """把向量路径计数与生成器内嵌预期逐列车逐阶段核对。"""
    diffs: list[dict[str, Any]] = []
    expected = expectations.get("counts_by_train_stage", {})
    keys = sorted(set(counts) | {tuple(key.split("|", 1)) for key in expected})
    for key in keys:
        actual = int(counts.get(key, 0))
        wanted = int(expected.get(f"{key[0]}|{key[1]}", 0))
        if actual != wanted:
            diffs.append(
                {
                    "scope": "oracle_count",
                    "train_id": key[0],
                    "stage": key[1],
                    "vector_count": actual,
                    "expected_count": wanted,
                }
            )
    return diffs


def reference_count_map(reference: ReferenceResult) -> dict[str, int]:
    return {f"{train}|{stage}": count for (train, stage), count in sorted(reference.counts.items())}


__all__ = [
    "recompute_row_by_row",
    "compare_paths",
    "compare_oracle_counts",
    "reference_count_map",
    "DiffReport",
    "ReferenceResult",
]
