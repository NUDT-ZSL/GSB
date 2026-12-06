"""SQLite 表状态快照捕获与按版本号回看。"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from .canonical import content_hash, row_hash, read_json, write_json
from .schema_loader import primary_key, table_map


def capture_snapshot(conn: sqlite3.Connection, schema: dict[str, Any]) -> dict[str, Any]:
    tables: dict[str, Any] = {}
    for table in schema["tables"]:
        name = table["name"]
        pk = primary_key(table)
        columns = [col["name"] for col in table["columns"]]
        quoted_cols = ", ".join(f'"{col}"' for col in columns)
        cursor = conn.execute(f'SELECT {quoted_cols} FROM "{name}" ORDER BY "{pk}" ASC')
        rows: list[dict[str, Any]] = []
        hashes: list[str] = []
        for raw in cursor.fetchall():
            row = {col: value for col, value in zip(columns, raw)}
            rows.append(row)
            hashes.append(row_hash(row))
        tables[name] = {"columns": columns, "primary_key": pk, "rows": rows, "row_hashes": hashes}
    snapshot = {
        "schema_name": schema["schema_name"],
        "tables": tables,
        "table_row_counts": {name: len(payload["rows"]) for name, payload in tables.items()},
    }
    snapshot["content_hash"] = content_hash(_hashable_snapshot(snapshot))
    return snapshot


def _hashable_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_name": snapshot["schema_name"],
        "tables": {
            name: {"columns": payload["columns"], "rows": payload["rows"]}
            for name, payload in snapshot["tables"].items()
        },
    }


def snapshots_equal(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return content_hash(_hashable_snapshot(left)) == content_hash(_hashable_snapshot(right))


def write_version_snapshot(
    run_dir: str | Path,
    version: int,
    batch_id: str,
    seed: int,
    snapshot: dict[str, Any],
    note: str = "",
) -> Path:
    version_dir = Path(run_dir) / "snapshots"
    version_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": version,
        "batch_id": batch_id,
        "seed": seed,
        "note": note,
        "table_row_counts": snapshot["table_row_counts"],
        "content_hash": snapshot["content_hash"],
        "tables": snapshot["tables"],
    }
    path = version_dir / f"version_{version}.json"
    write_json(path, payload)
    return path


def load_version_snapshot(run_dir: str | Path, version: int) -> dict[str, Any]:
    path = Path(run_dir) / "snapshots" / f"version_{version}.json"
    if not path.exists():
        raise FileNotFoundError(f"版本 v{version} 不存在（回滚事务不消耗版本号）：{path}")
    return read_json(path)


def load_version_index(run_dir: str | Path) -> dict[str, Any]:
    path = Path(run_dir) / "snapshots" / "index.json"
    if not path.exists():
        return {"versions": [], "current_version": 0}
    return read_json(path)


def write_version_index(run_dir: str | Path, index: dict[str, Any]) -> Path:
    return write_json(Path(run_dir) / "snapshots" / "index.json", index)


def render_table_at_version(
    run_dir: str | Path, version: int | None, table_name: str = "fitments"
) -> tuple[list[str], list[dict[str, Any]]]:
    index = load_version_index(run_dir)
    if version is None:
        version = index.get("current_version", 0)
    if version == 0:
        snapshot = {
            "version": 0,
            "tables": {},
        }
        # v0 基线：从 run 目录的事务前快照读取（若存在），否则视为空。
        pre_path = Path(run_dir) / "pre_txn_snapshot.json"
        if pre_path.exists():
            pre = read_json(pre_path)
            rows = pre["tables"][table_name]["rows"]
            columns = pre["tables"][table_name]["columns"]
            return columns, rows
        return [], []
    snapshot = load_version_snapshot(run_dir, version)
    if table_name not in snapshot["tables"]:
        raise KeyError(f"版本 v{version} 中没有表 {table_name}")
    return snapshot["tables"][table_name]["columns"], snapshot["tables"][table_name]["rows"]
