"""列模式、记录结构与列块数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

# 列的物理顺序即落盘顺序；所有字段统一为 64 位有符号整数，空值用 None 表示。
COLUMN_ORDER: tuple[str, ...] = (
    "txn_id",
    "merchant_id",
    "accept_time_ms",
    "amount_cent",
    "txn_type",
    "status_code",
    "terminal_id",
    "clearing_batch",
)

NULLABLE_COLUMNS: frozenset[str] = frozenset({"terminal_id"})

RAW_WIDTH = 8  # 64 位有符号整数，大端序


def parse_iso_ms(value: str) -> int:
    """ISO-8601 时间字符串转毫秒时间戳。"""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError(f"时间字段缺少时区信息: {value}")
    return int(dt.timestamp() * 1000)


def ms_to_iso(value: int) -> str:
    """毫秒时间戳转带 +08:00 时区的 ISO 字符串（仅用于报告展示）。"""
    return datetime.fromtimestamp(value / 1000).astimezone().isoformat(timespec="milliseconds")


def canonical_bytes(row: dict[str, Optional[int]]) -> bytes:
    """单行记录的规范字节序列，用于行级校验摘要。"""
    parts: list[bytes] = []
    for col in COLUMN_ORDER:
        val = row[col]
        if val is None:
            parts.append(b"\x00")
        else:
            parts.append(b"\x01" + int(val).to_bytes(RAW_WIDTH, "big", signed=True))
    return b"".join(parts)


@dataclass
class ColumnBlock:
    """一个分区内的定长行切片，按列保存原始值。"""

    block_id: str
    partition_id: str
    partition_index: int
    row_start: int  # 全局起始行号（含）
    row_end: int  # 全局结束行号（不含）
    columns: dict[str, list[Optional[int]]]
    null_masks: dict[str, list[bool]]
    row_count: int
    is_tail: bool
    row_checksum: str
    raw_bytes_by_column: dict[str, int] = field(default_factory=dict)
    null_count_by_column: dict[str, int] = field(default_factory=dict)

    def rows(self) -> list[dict[str, Optional[int]]]:
        """按列存还原为行视图。"""
        result = []
        for idx in range(self.row_count):
            result.append({col: self.columns[col][idx] for col in COLUMN_ORDER})
        return result
