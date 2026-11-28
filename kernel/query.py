"""谓词解析、跳过索引块排除、候选块解码过滤与全量基准。"""

from __future__ import annotations

from typing import Any, Optional

from .codecs import decode
from .errors import (
    AllBlocksExcluded,
    KernelError,
    ERR_INVALID_PARAM,
    ERR_UNKNOWN_COLUMN,
    ERR_UNSUPPORTED_OP,
)
from .model import COLUMN_ORDER, ColumnBlock, parse_iso_ms
from .skipindex import SUPPORTED_OPS, prune_blocks
from .stats import encode_block


def _require_int(value: Any, column: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise KernelError(
            ERR_INVALID_PARAM,
            f"列 {column} 的谓词值必须是整数，实际类型: {type(value).__name__}",
        )
    return value


def validate_predicates(
    predicates: list[dict[str, Any]], cfg: dict[str, Any]
) -> list[dict[str, Any]]:
    schema = cfg["generator"]["schema"]
    amount_bounds = cfg["query"]["amount_boundary"]
    time_low = parse_iso_ms(cfg["query"]["time_boundary"][0])
    time_high = parse_iso_ms(cfg["query"]["time_boundary"][1])
    validated: list[dict[str, Any]] = []
    for predicate in predicates:
        column = predicate.get("column")
        op = predicate.get("op")
        if column not in COLUMN_ORDER or column not in schema:
            raise KernelError(ERR_UNKNOWN_COLUMN, f"未知列: {column}")
        if op not in SUPPORTED_OPS:
            raise KernelError(ERR_UNSUPPORTED_OP, f"列 {column} 不支持运算符: {op}")
        item = {"column": column, "op": op}
        if op in {"eq", "ne", "lt", "lte", "gt", "gte"}:
            item["value"] = _require_int(predicate.get("value"), column)
        elif op in {"in", "not_in"}:
            values = predicate.get("values")
            if not isinstance(values, list) or not values:
                raise KernelError(ERR_INVALID_PARAM, f"{column}.{op} 需要非空 values 列表")
            item["values"] = [_require_int(value, column) for value in values]
        elif op == "between":
            low = _require_int(predicate.get("low"), column)
            high = _require_int(predicate.get("high"), column)
            if low > high:
                raise KernelError(
                    ERR_INVALID_PARAM,
                    f"{column}.between 下界 {low} 大于上界 {high}",
                )
            item["low"], item["high"] = low, high
        if column == "amount_cent":
            bounds = [amount_bounds[0], amount_bounds[1]]
            nums = _numeric_terms(item)
            if any(num < bounds[0] or num > bounds[1] for num in nums):
                raise KernelError(
                    ERR_INVALID_PARAM,
                    f"金额谓词越界，合法区间: [{bounds[0]}, {bounds[1]}]",
                )
        if column == "accept_time_ms":
            nums = _numeric_terms(item)
            if any(num < time_low or num > time_high for num in nums):
                raise KernelError(
                    ERR_INVALID_PARAM,
                    "受理时间谓词超出配置的生成时间范围",
                )
        validated.append(item)
    return validated


def _numeric_terms(predicate: dict[str, Any]) -> list[int]:
    if "value" in predicate:
        return [predicate["value"]]
    if "values" in predicate:
        return list(predicate["values"])
    if "low" in predicate:
        return [predicate["low"], predicate["high"]]
    return []


def _row_matches(row: dict[str, Optional[int]], predicates: list[dict[str, Any]]) -> bool:
    for predicate in predicates:
        value = row[predicate["column"]]
        op = predicate["op"]
        if op == "is_null":
            if value is not None:
                return False
            continue
        if op == "is_not_null":
            if value is None:
                return False
            continue
        if value is None:
            return False
        if op == "eq" and not value == predicate["value"]:
            return False
        if op == "ne" and not value != predicate["value"]:
            return False
        if op == "in" and value not in predicate["values"]:
            return False
        if op == "not_in" and value in predicate["values"]:
            return False
        if op == "lt" and not value < predicate["value"]:
            return False
        if op == "lte" and not value <= predicate["value"]:
            return False
        if op == "gt" and not value > predicate["value"]:
            return False
        if op == "gte" and not value >= predicate["value"]:
            return False
        if op == "between" and not (predicate["low"] <= value <= predicate["high"]):
            return False
    return True


def full_scan_baseline(
    records: list[dict[str, Optional[int]]], predicates: list[dict[str, Any]]
) -> list[dict[str, Optional[int]]]:
    """独立基准：全量不压缩逐行扫描，不经过任何编码与索引。"""
    matched = [row for row in records if _row_matches(row, predicates)]
    return sorted(matched, key=lambda row: (row["accept_time_ms"], row["txn_id"]))


def _needed_columns(predicates: list[dict[str, Any]]) -> list[str]:
    referenced = {predicate["column"] for predicate in predicates}
    referenced.update({"accept_time_ms", "txn_id"})
    return [column for column in COLUMN_ORDER if column in referenced]


def execute_indexed_query(
    blocks: list[ColumnBlock],
    encoded_blocks: list[dict[str, dict[str, Any]]],
    index_entries: list[dict[str, Any]],
    predicates: list[dict[str, Any]],
) -> dict[str, Any]:
    """跳过索引排除 + 仅解码候选块 + 列裁剪 + 剩余谓词过滤。"""
    pruning = prune_blocks(index_entries, predicates, len(blocks))
    candidate_ids = set(pruning["candidate_block_ids"])
    needed = _needed_columns(predicates)
    pruned_columns = [column for column in COLUMN_ORDER if column not in needed]

    if not candidate_ids:
        raise AllBlocksExcluded(pruning["exclusion_hits"])

    results: list[dict[str, Optional[int]]] = []
    block_reports: list[dict[str, Any]] = []
    total_decoded_bytes = 0
    scanned_rows = 0
    for block, encoded in zip(blocks, encoded_blocks):
        if block.block_id not in candidate_ids:
            continue
        decoded_columns: dict[str, list[Optional[int]]] = {}
        decoded_bytes = 0
        for column in needed:
            blob = encoded[column]["blob"]
            decoded_columns[column] = decode(blob, block.row_count)
            decoded_bytes += len(blob)
        total_decoded_bytes += decoded_bytes
        scanned_rows += block.row_count
        for row_idx in range(block.row_count):
            row = {column: decoded_columns[column][row_idx] for column in needed}
            if _row_matches(row, predicates):
                results.append(row)
        block_reports.append({
            "block_id": block.block_id,
            "row_count": block.row_count,
            "decoded_columns": needed,
            "decoded_bytes": decoded_bytes,
        })

    results.sort(key=lambda row: (row["accept_time_ms"], row["txn_id"]))
    return {
        "pruning": pruning,
        "needed_columns": needed,
        "pruned_columns": pruned_columns,
        "scanned_rows": scanned_rows,
        "decoded_bytes_total": total_decoded_bytes,
        "block_decode_reports": block_reports,
        "rows": results,
        "row_count": len(results),
    }


def build_encoded_blocks(
    blocks: list[ColumnBlock], profile_rules: dict[str, Any]
) -> list[dict[str, dict[str, Any]]]:
    return [
        encode_block(block.columns, block.null_masks, profile_rules)
        for block in blocks
    ]
