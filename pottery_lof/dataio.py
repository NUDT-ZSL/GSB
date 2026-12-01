"""Read the pottery feature table and validate every shard row.

Row-level problems produce stable business error codes and skip records
that keep the original raw identifier (requirement 1 and 8).  A missing
required *column* is a table-level schema error raised as ``KernelError``
with code ``E1001_MISSING_REQUIRED_COLUMN``.
"""

from __future__ import annotations
import csv
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import Code, KernelError


@dataclass
class RowRecord:
    raw_id: str
    line: int
    categories: dict[str, str]
    numerics: dict[str, float]
    group: str
    vessel_label: str
    id_synthetic: bool = False


@dataclass
class LoadedTable:
    path: Path
    header: list[str]
    rows: list[RowRecord] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)


def _skip(raw_id: str, line: int, code: str, reason: str,
          field_name: str | None = None, raw_value: Any = None) -> dict[str, Any]:
    return {
        "raw_id": raw_id or f"__ROW_{line}__",
        "line": line,
        "code": code,
        "reason": reason,
        "field": field_name,
        "raw_value": raw_value,
    }


def _group_source_columns(grouping: dict[str, Any], group_col: str) -> list[str]:
    mode = grouping.get("mode", "column")
    if mode == "column":
        return [grouping.get("column", group_col)]
    if mode == "combined":
        return list(grouping.get("columns", []))
    if mode == "mapping":
        return [grouping.get("column", group_col)]
    return []


def resolve_group(cells: dict[str, str], params: dict[str, Any], group_col: str) -> tuple[str, str]:
    """Return ``(group_key, raw_vessel_label)`` for one row.

    ``group_key`` is the clustering key used by LOF; ``raw_vessel_label``
    is always the value of ``columns.group`` (器型粗标) and drives the
    cross-type classification evidence.
    """
    grouping = params["grouping"]
    mode = grouping.get("mode", "column")
    vessel_label = (cells.get(group_col) or "").strip()

    if mode == "column":
        source_col = grouping.get("column", group_col)
        key = (cells.get(source_col) or "").strip()
        return key, vessel_label

    if mode == "combined":
        parts = [f"{col}={(cells.get(col) or '').strip()}" for col in grouping["columns"]]
        return "｜".join(parts), vessel_label

    if mode == "mapping":
        source_col = grouping.get("column", group_col)
        source_value = (cells.get(source_col) or "").strip()
        key = grouping.get("map", {}).get(source_value, source_value)
        return str(key), vessel_label

    raise KernelError(Code.CONFIG_INVALID, f"不支持的分组模式: {mode}")


def parse_numeric(raw: Any) -> float:
    """Parse a numeric cell, rejecting blanks and non-finite values."""
    if raw is None:
        raise ValueError("空值")
    text = str(raw).strip()
    if text == "":
        raise ValueError("数值为空")
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("数值非有限（NaN/Inf）")
    return value


def load_table(features_path: str | Path, params: dict[str, Any]) -> LoadedTable:
    path = Path(features_path)
    if not path.exists():
        raise KernelError(Code.MISSING_COLUMN, f"特征表文件不存在: {path}", {"path": str(path)})

    columns = params["columns"]
    id_col = columns["id"]
    group_col = columns["group"]
    cat_cols = list(columns["categorical"])
    num_cols = list(columns["numeric"])
    grouping = params["grouping"]

    required = [id_col, group_col] + cat_cols + num_cols + _group_source_columns(grouping, group_col)

    table = LoadedTable(path=path, header=[])
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        header = reader.fieldnames or []
        table.header = header
        missing = [col for col in dict.fromkeys(required) if col not in header]
        if missing:
            raise KernelError(
                Code.MISSING_COLUMN,
                f"特征表缺少必需列: {missing}",
                {"missing_columns": missing, "available_columns": header},
            )

        seen_ids: dict[str, int] = {}
        for cells in reader:
            line = reader.line_num
            raw_id = (cells.get(id_col) or "").strip()
            if not raw_id:
                raw_id = f"__ROW_{line}__"
                table.warnings.append(
                    _skip(raw_id, line, Code.ID_BLANK, f"原始编号列 [{id_col}] 为空，使用行号占位编号")
                )
                id_synthetic = True
            else:
                id_synthetic = False
                if raw_id in seen_ids:
                    table.warnings.append(
                        _skip(
                            raw_id,
                            line,
                            Code.ID_BLANK,
                            f"原始编号重复（首次出现于第 {seen_ids[raw_id]} 行），证据按行位置区分",
                        )
                    )
                else:
                    seen_ids[raw_id] = line

            vessel_label = (cells.get(group_col) or "").strip()
            if not vessel_label:
                table.skipped.append(
                    _skip(raw_id, line, Code.GROUP_MISSING, f"器型粗标列 [{group_col}] 缺失，跳过该陶片", group_col, cells.get(group_col))
                )
                continue

            try:
                group_key, vessel_label = resolve_group(cells, params, group_col)
            except KernelError:
                raise
            if not group_key:
                table.skipped.append(
                    _skip(raw_id, line, Code.GROUP_MISSING, "分组键解析为空，跳过该陶片", group_col)
                )
                continue

            numerics: dict[str, float] = {}
            bad_numeric = False
            for col in num_cols:
                try:
                    numerics[col] = parse_numeric(cells.get(col))
                except (ValueError, TypeError) as exc:
                    table.skipped.append(
                        _skip(
                            raw_id,
                            line,
                            Code.NUMERIC_INVALID,
                            f"数值字段 [{col}] 无法解析为有限数值: {exc}",
                            col,
                            cells.get(col),
                        )
                    )
                    bad_numeric = True
                    break
            if bad_numeric:
                continue

            categories = {col: (cells.get(col) or "").strip() for col in cat_cols}
            table.rows.append(
                RowRecord(
                    raw_id=raw_id,
                    line=line,
                    categories=categories,
                    numerics=numerics,
                    group=group_key,
                    vessel_label=vessel_label,
                    id_synthetic=id_synthetic,
                )
            )

    return table
