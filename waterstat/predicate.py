"""查询谓词的共享定义与逐行求值（生成器内嵌真值、对账扫描共用）。"""

from __future__ import annotations

from typing import Any, Iterable

from .config import COLUMN_BATCH


def partition_id_for_batch(batch_no: int, year: int) -> str:
    """抄表批次即按月分区：batch_no=1..12 对应 `P<year>-<MM>`。"""
    return f"P{year}-{int(batch_no):02d}"


def month_label_for_batch(batch_no: int, year: int) -> str:
    return f"{year}-{int(batch_no):02d}"


def predicate_combo_string(predicates: list[dict]) -> str:
    """生成确定性的谓词组合可读串，用于审计报告定位。"""
    parts: list[str] = []
    for pred in predicates:
        column = pred["column"]
        op = pred["op"]
        if op == "eq":
            parts.append(f"{column}={pred['value']!r}")
        elif op == "between":
            parts.append(f"{column} BETWEEN {pred['lo']} AND {pred['hi']}")
        else:  # pragma: no cover - 预留
            parts.append(f"{column} {op} {pred}")
    return " AND ".join(parts)


def get_predicate(predicates: list[dict], column: str) -> dict | None:
    for pred in predicates:
        if pred["column"] == column:
            return pred
    return None


def row_matches(row: dict[str, Any], predicates: Iterable[dict]) -> bool:
    """对一行字典数据逐条求值全部谓词（合取）。"""
    for pred in predicates:
        column = pred["column"]
        value = row.get(column)
        op = pred["op"]
        if op == "eq":
            if value != pred["value"]:
                return False
        elif op == "between":
            if value is None or not (pred["lo"] <= value <= pred["hi"]):
                return False
        else:  # pragma: no cover
            raise ValueError(f"不支持的谓词操作符: {op}")
    return True


def batch_range_months(predicates: list[dict]) -> tuple[int, int] | None:
    pred = get_predicate(predicates, COLUMN_BATCH)
    if pred is None or pred["op"] != "between":
        return None
    return int(pred["lo"]), int(pred["hi"])


def range_partition_ids(lo: int, hi: int, year: int) -> list[str]:
    """单列裁剪口径：批次范围覆盖的全部月度分区（不依赖住户相关性）。"""
    return [partition_id_for_batch(m, year) for m in range(int(lo), int(hi) + 1)]
