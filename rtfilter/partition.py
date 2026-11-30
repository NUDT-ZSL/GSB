"""Readable fact-partition access with explicit unreadable-file handling."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from .errors import PartitionUnreadableError
from .plan import PartitionMeta


@dataclass
class PartitionData:
    meta: PartitionMeta
    columns: set[str]
    table_info: dict[str, str]
    rows: list[dict[str, Any]]


def read_partition(meta: PartitionMeta) -> PartitionData:
    if not meta.path.exists():
        raise PartitionUnreadableError(
            "分区数据文件不存在",
            detail={"partition_id": meta.partition_id, "path": str(meta.path)},
        )
    try:
        conn = sqlite3.connect(f"file:{meta.path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        raise PartitionUnreadableError(
            f"分区数据文件无法打开: {exc}",
            detail={"partition_id": meta.partition_id, "path": str(meta.path)},
        ) from exc
    try:
        columns = {
            str(row[1])
            for row in conn.execute(f"PRAGMA table_info({_quote_ident(meta.table)})")
        }
        if not columns:
            raise PartitionUnreadableError(
                "分区事实表缺失",
                detail={"partition_id": meta.partition_id, "path": str(meta.path)},
            )
        rows = [
            dict(row)
            for row in conn.execute(
                f"SELECT * FROM {_quote_ident(meta.table)}"
            )
        ]
        table_info = {
            str(row[1]): str(row[2] or "TEXT")
            for row in conn.execute(f"PRAGMA table_info({_quote_ident(meta.table)})")
        }
        return PartitionData(
            meta=meta, columns=columns, table_info=table_info, rows=rows
        )
    except PartitionUnreadableError:
        raise
    except sqlite3.Error as exc:
        raise PartitionUnreadableError(
            f"分区数据文件不可读: {exc}",
            detail={"partition_id": meta.partition_id, "path": str(meta.path)},
        ) from exc
    finally:
        conn.close()


def _quote_ident(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'
