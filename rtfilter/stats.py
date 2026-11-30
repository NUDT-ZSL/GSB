"""Partition statistics summaries and selectivity estimation."""

from __future__ import annotations

import bisect
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import StatsSummaryError
from .keycodec import KeySpec


REQUIRED_STATS_COLUMNS = (
    "column_name",
    "row_count",
    "null_count",
    "distinct_count",
    "min_value",
    "max_value",
    "histogram_json",
)


@dataclass(frozen=True)
class SelectivityEstimate:
    column: str
    estimated_hit_ratio: float
    estimated_hit_rows: float
    buckets: int


class PartitionStats:
    """Reads the per-partition summary table created by the data generator."""

    def __init__(self, columns: set[str], rows: dict[str, dict[str, Any]]):
        self.columns = columns
        self.rows = rows

    @classmethod
    def load(cls, db_path: Path, table: str = "partition_stats") -> "PartitionStats":
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        except sqlite3.Error as exc:
            raise StatsSummaryError(
                f"无法打开分区统计库: {exc}", detail={"path": str(db_path)}
            ) from exc
        try:
            self_columns = {
                row[1]
                for row in conn.execute(f"PRAGMA table_info({_quote_ident(table)})")
            }
            if not self_columns:
                raise StatsSummaryError(
                    "分区统计摘要表缺失",
                    detail={"code": "STATS_TABLE_MISSING", "table": table},
                )
            missing = sorted(set(REQUIRED_STATS_COLUMNS) - self_columns)
            if missing:
                raise StatsSummaryError(
                    "分区统计摘要列缺失",
                    detail={
                        "code": "STATS_COLUMN_MISSING",
                        "table": table,
                        "missing_columns": missing,
                    },
                )
            stat_rows: dict[str, dict[str, Any]] = {}
            query = (
                f"SELECT column_name,row_count,null_count,distinct_count,"
                f"min_value,max_value,histogram_json FROM {_quote_ident(table)}"
            )
            for row in conn.execute(query):
                stat_rows[str(row[0])] = {
                    "row_count": int(row[1] or 0),
                    "null_count": int(row[2] or 0),
                    "distinct_count": int(row[3] or 0),
                    "min_value": row[4],
                    "max_value": row[5],
                    "histogram_json": row[6],
                }
            return cls(self_columns, stat_rows)
        except StatsSummaryError:
            raise
        except sqlite3.Error as exc:
            raise StatsSummaryError(
                f"读取分区统计摘要失败: {exc}", detail={"path": str(db_path)}
            ) from exc
        finally:
            conn.close()

    def estimate_hit_ratio(
        self, column: str, candidate_keys: set[str], spec: KeySpec
    ) -> SelectivityEstimate:
        stat = self.rows.get(column)
        if stat is None:
            raise StatsSummaryError(
                "分区统计摘要缺少连接键列记录",
                detail={"code": "STATS_ROW_MISSING", "column": column},
            )
        raw_histogram = stat.get("histogram_json")
        if not raw_histogram:
            raise StatsSummaryError(
                "分区统计摘要直方图为空",
                detail={"code": "STATS_HISTOGRAM_INVALID", "column": column},
            )
        try:
            histogram = json.loads(raw_histogram)
        except (TypeError, ValueError) as exc:
            raise StatsSummaryError(
                "分区统计摘要直方图无法解析",
                detail={"code": "STATS_HISTOGRAM_INVALID", "column": column},
            ) from exc
        if not isinstance(histogram, list) or not histogram:
            raise StatsSummaryError(
                "分区统计摘要直方图结构无效",
                detail={"code": "STATS_HISTOGRAM_INVALID", "column": column},
            )

        sorted_candidates: list[Any] = []
        for key in candidate_keys:
            try:
                sorted_candidates.append(spec.sort_value(key))
            except (TypeError, ValueError) as exc:
                raise StatsSummaryError(
                    "候选键无法转换为统计摘要排序值",
                    detail={"code": "STATS_HISTOGRAM_INVALID", "column": column},
                ) from exc
        sorted_candidates.sort()

        estimated_hit_rows = 0.0
        used_buckets = 0
        for bucket in histogram:
            try:
                low = spec.sort_value(_coerce_bound(bucket["lo"], spec))
                high = spec.sort_value(_coerce_bound(bucket["hi"], spec))
                rows = float(bucket["rows"])
                distinct = max(1.0, float(bucket.get("distinct", 0) or 0))
            except (KeyError, TypeError, ValueError) as exc:
                raise StatsSummaryError(
                    "分区统计摘要直方图桶结构无效",
                    detail={"code": "STATS_HISTOGRAM_INVALID", "column": column},
                ) from exc
            if high < low:
                low, high = high, low
            bucket_values = bucket.get("values")
            if isinstance(bucket_values, list) and bucket_values:
                normalized_values = set()
                for value in bucket_values:
                    try:
                        normalized = spec.normalize(value)
                    except Exception:
                        normalized = None
                    if normalized is not None:
                        normalized_values.add(normalized)
                member_count = len(normalized_values & candidate_keys)
                sample_size = max(1.0, float(len(normalized_values)))
            else:
                member_count = bisect.bisect_right(
                    sorted_candidates, high
                ) - bisect.bisect_left(sorted_candidates, low)
                sample_size = distinct
            if member_count <= 0:
                continue
            used_buckets += 1
            estimated_hit_rows += rows * min(1.0, member_count / sample_size)

        row_count = max(0, int(stat["row_count"]))
        ratio = estimated_hit_rows / row_count if row_count else 0.0
        return SelectivityEstimate(
            column=column,
            estimated_hit_ratio=max(0.0, min(1.0, ratio)),
            estimated_hit_rows=estimated_hit_rows,
            buckets=used_buckets,
        )


def _coerce_bound(value: Any, spec: KeySpec) -> Any:
    if value is None:
        return value
    if spec.kind == "int":
        return int(value)
    return str(value)


def _quote_ident(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'
