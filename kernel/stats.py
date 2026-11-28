"""列块逐列统计与编码档位选择。"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Optional

from .codecs import (
    NAME_TO_CODE,
    _required_width,
    _rle_runs,
    encode,
)
from .model import COLUMN_ORDER, RAW_WIDTH


@dataclass
class ColumnStat:
    column: str
    row_count: int
    null_count: int
    distinct_count: int
    duplication_ratio: float
    run_count: int
    run_ratio: float
    min_value: Optional[int]
    max_value: Optional[int]
    required_bit_width: Optional[int]
    raw_bytes: int


def _duplication_ratio(values: list[int], distinct: int) -> float:
    if not values:
        return 0.0
    return round(1.0 - distinct / len(values), 6)


def compute_column_stat(column: str, values: list[Optional[int]]) -> ColumnStat:
    null_count = sum(1 for value in values if value is None)
    present = [value for value in values if value is not None]
    distinct_set = set(present)
    distinct = len(distinct_set)
    runs = _rle_runs(present)
    width = _required_width(min(present), max(present)) if present else None
    return ColumnStat(
        column=column,
        row_count=len(values),
        null_count=null_count,
        distinct_count=distinct,
        duplication_ratio=_duplication_ratio(present, distinct),
        run_count=len(runs),
        run_ratio=round(len(runs) / len(present), 6) if present else 0.0,
        min_value=min(present) if present else None,
        max_value=max(present) if present else None,
        required_bit_width=width,
        raw_bytes=len(values) * RAW_WIDTH,
    )


def choose_codec(stat: ColumnStat, profile: dict[str, Any]) -> tuple[str, str]:
    """按游程 -> 字典 -> 位宽打包 -> 原始的顺序套用阈值。

    返回 (codec_name, decision_reason)。
    """
    distinct = stat.distinct_count
    if distinct == 0:
        return "raw", "all_null"
    if (
        distinct <= int(profile["rle_max_cardinality"])
        and stat.run_ratio <= float(profile["rle_min_run_ratio"])
    ):
        return "rle", (
            f"distinct={distinct} <= rle_max_cardinality="
            f"{profile['rle_max_cardinality']} and run_ratio={stat.run_ratio} "
            f"<= {profile['rle_min_run_ratio']}"
        )
    if distinct <= int(profile["dict_max_cardinality"]):
        return "dict", (
            f"distinct={distinct} <= dict_max_cardinality="
            f"{profile['dict_max_cardinality']}"
        )
    width = stat.required_bit_width or 64
    if width <= int(profile["bitpack_max_width"]):
        return "bitpack", (
            f"required_bit_width={width} <= bitpack_max_width="
            f"{profile['bitpack_max_width']}"
        )
    return "raw", f"required_bit_width={width} exceeds bitpack_max_width"


def encode_block(
    block_columns: dict[str, list[Optional[int]]],
    null_masks: dict[str, list[bool]],
    profile: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """逐列统计、选编码并执行编码。"""
    result: dict[str, dict[str, Any]] = {}
    for column in COLUMN_ORDER:
        values = block_columns[column]
        stat = compute_column_stat(column, values)
        codec_name, reason = choose_codec(stat, profile)
        blob = encode(codec_name, values, null_masks[column])
        result[column] = {
            "codec": codec_name,
            "codec_code": NAME_TO_CODE[codec_name],
            "reason": reason,
            "stats": asdict(stat),
            "encoded_bytes": len(blob),
            "raw_bytes": stat.raw_bytes,
            "ratio": round(len(blob) / stat.raw_bytes, 6) if stat.raw_bytes else 0.0,
            "blob": blob,
        }
    return result


def summarize_encoding(encoded: dict[str, dict[str, Any]]) -> dict[str, Any]:
    raw_total = sum(item["raw_bytes"] for item in encoded.values())
    enc_total = sum(item["encoded_bytes"] for item in encoded.values())
    return {
        "raw_bytes_total": raw_total,
        "encoded_bytes_total": enc_total,
        "overall_ratio": round(enc_total / raw_total, 6) if raw_total else 0.0,
        "codec_by_column": {col: item["codec"] for col, item in encoded.items()},
    }
