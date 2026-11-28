"""块级跳过索引：值域集合、最小/最大值、空值标记。

索引粒度 granularity=G 表示每 G 个相邻列块合并为一个索引条目；粒度越大
条目越少、单条覆盖块越多，排除能力越弱，可据此量化粒度取舍。
"""

from __future__ import annotations

import hashlib
from typing import Any, Optional

from .errors import KernelError, ERR_INDEX_CORRUPT
from .model import ColumnBlock

SUPPORTED_OPS = frozenset(
    {"eq", "ne", "in", "not_in", "lt", "lte", "gt", "gte", "between", "is_null", "is_not_null"}
)


def _column_groups(
    blocks: list[ColumnBlock], granularity: int
) -> list[tuple[list[ColumnBlock], int, int]]:
    groups: list[tuple[list[ColumnBlock], int, int]] = []
    for start in range(0, len(blocks), granularity):
        chunk = blocks[start:start + granularity]
        groups.append((chunk, start, start + len(chunk) - 1))
    return groups


def _column_payload(
    column: str,
    blocks: list[ColumnBlock],
    timestamp_cols: list[str],
    range_cols: list[str],
) -> dict[str, Any]:
    values = [value for block in blocks for value in block.columns[column]]
    present = [value for value in values if value is not None]
    has_null = any(value is None for value in values)
    if column in timestamp_cols or column in range_cols:
        return {
            "index_type": "minmax",
            "min": min(present) if present else None,
            "max": max(present) if present else None,
            "has_null": has_null,
            "all_null": not bool(present),
        }
    return {
        "index_type": "value_set",
        "values": sorted(set(present)),
        "has_null": has_null,
        "all_null": not bool(present),
    }


def build_skip_index(
    blocks: list[ColumnBlock], cfg: dict[str, Any], granularity: int
) -> list[dict[str, Any]]:
    index_cfg = cfg["skip_index"]
    timestamp_cols = list(index_cfg["timestamp_columns"])
    range_cols = list(index_cfg["range_columns"])
    set_cols = list(index_cfg["set_columns"])
    all_columns = timestamp_cols + [c for c in range_cols if c not in timestamp_cols]
    all_columns += [c for c in set_cols if c not in all_columns]

    entries: list[dict[str, Any]] = []
    for group_idx, (chunk, first, last) in enumerate(_column_groups(blocks, granularity)):
        entry = {
            "entry_id": f"I{group_idx:05d}",
            "granularity": granularity,
            "block_range": [first, last],
            "block_ids": [block.block_id for block in chunk],
            "columns": {},
        }
        for column in all_columns:
            entry["columns"][column] = _column_payload(
                column, chunk, timestamp_cols, range_cols
            )
        entry["checksum"] = entry_checksum(entry)
        entries.append(entry)
    return entries


def entry_checksum(entry: dict[str, Any]) -> str:
    material = {k: v for k, v in entry.items() if k != "checksum"}
    blob = repr(material).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def verify_index_entries(entries: list[dict[str, Any]]) -> None:
    """校验条目自描述校验和，损坏时抛出 E4004。"""
    for entry in entries:
        stored = entry.get("checksum")
        if stored != entry_checksum(entry):
            raise KernelError(
                ERR_INDEX_CORRUPT,
                f"索引条目 {entry.get('entry_id')} 校验和不匹配",
            )


def verify_index_against_blocks(
    entries: list[dict[str, Any]],
    blocks: list[ColumnBlock],
    cfg: dict[str, Any],
    expected_granularity: int | None = None,
) -> None:
    """重建索引并与持久化条目逐条比对，发现内容不符抛 E4004。"""
    granularity = (
        int(expected_granularity)
        if expected_granularity is not None
        else (entries[0]["granularity"] if entries else 1)
    )
    rebuilt = build_skip_index(blocks, cfg, granularity)
    if len(rebuilt) != len(entries):
        raise KernelError(ERR_INDEX_CORRUPT, "索引条目数量与列块不符")
    for expected, actual in zip(rebuilt, entries):
        expected_sum = expected["checksum"]
        actual_sum = actual.get("checksum")
        if actual_sum != entry_checksum(actual) or actual_sum != expected_sum:
            raise KernelError(
                ERR_INDEX_CORRUPT,
                f"索引条目 {actual.get('entry_id')} 与列块内容不符",
            )


def _predicate_excludes(predicate: dict[str, Any], payload: dict[str, Any]) -> Optional[bool]:
    """返回 True 表示可排除，False 表示保留，None 表示该谓词无法判定。"""
    op = predicate["op"]
    if payload["all_null"]:
        if op == "is_not_null":
            return True
        if op in {"is_null", "eq", "ne", "in", "not_in", "lt", "lte", "gt", "gte", "between"}:
            return op != "is_null"
        return None
    if op == "is_null":
        return not payload["has_null"]
    if op == "is_not_null":
        return False

    if payload["index_type"] == "minmax":
        low, high = payload["min"], payload["max"]
        if op == "eq":
            return not (low <= predicate["value"] <= high)
        if op == "ne":
            return False
        if op == "in":
            return all(not (low <= value <= high) for value in predicate["values"])
        if op == "not_in":
            return False
        if op == "lt":
            return high < predicate["value"]
        if op == "lte":
            return high < predicate["value"]
        if op == "gt":
            return low > predicate["value"]
        if op == "gte":
            return low > predicate["value"]
        if op == "between":
            return high < predicate["low"] or low > predicate["high"]
        return None

    value_set = set(payload["values"])
    if op == "eq":
        return predicate["value"] not in value_set
    if op == "ne":
        return False
    if op == "in":
        return value_set.isdisjoint(predicate["values"])
    if op == "not_in":
        return False
    if op == "between":
        return all(not (predicate["low"] <= value <= predicate["high"]) for value in value_set)
    if op in {"lt", "lte", "gt", "gte"}:
        target = predicate["value"]
        if op == "lt":
            return all(value >= target for value in value_set)
        if op == "lte":
            return all(value > target for value in value_set)
        if op == "gt":
            return all(value <= target for value in value_set)
        return all(value < target for value in value_set)
    return None


def prune_blocks(
    entries: list[dict[str, Any]],
    predicates: list[dict[str, Any]],
    block_count: int,
) -> dict[str, Any]:
    """逐索引条目判定整组块是否可排除。"""
    excluded_block_ids: list[str] = []
    exclusion_hits: list[dict[str, Any]] = []
    candidate_ranges: list[list[int]] = []
    for entry in entries:
        decisive: list[dict[str, str]] = []
        for predicate in predicates:
            payload = entry["columns"].get(predicate["column"])
            if payload is None:
                continue
            verdict = _predicate_excludes(predicate, payload)
            if verdict is True:
                decisive.append({
                    "column": predicate["column"],
                    "op": predicate["op"],
                    "index_type": payload["index_type"],
                    "entry_id": entry["entry_id"],
                })
        if decisive:
            excluded_block_ids.extend(entry["block_ids"])
            exclusion_hits.append({
                "entry_id": entry["entry_id"],
                "block_ids": list(entry["block_ids"]),
                "block_range": list(entry["block_range"]),
                "matched_entries": decisive,
            })
        else:
            candidate_ranges.append(list(entry["block_range"]))

    excluded_set = set(excluded_block_ids)
    candidate_block_ids = [
        block_id
        for entry in entries
        for block_id in entry["block_ids"]
        if block_id not in excluded_set
    ]
    return {
        "block_count": block_count,
        "index_entry_count": len(entries),
        "excluded_block_ids": excluded_block_ids,
        "exclusion_hits": exclusion_hits,
        "candidate_block_ids": candidate_block_ids,
        "candidate_ranges": candidate_ranges,
        "scanned_block_count": len(candidate_block_ids),
    }
