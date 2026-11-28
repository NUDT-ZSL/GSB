"""Logical-time replay over configuration snapshots and log segments."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .constants import RECORD_DATA_FIELDS


@dataclass
class FieldValue:
    value: Any
    source: str
    logical_time: int
    kind: str
    rank: tuple[int, int, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "source": self.source,
            "logical_time": self.logical_time,
            "kind": self.kind,
        }


@dataclass
class ReplayIndex:
    values: dict[str, dict[str, FieldValue]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def lookup(self, key: str) -> dict[str, FieldValue]:
        return self.values.get(key, {})

    def has_complete_record(self, key: str) -> bool:
        values = self.lookup(key)
        return all(field_name in values for field_name in RECORD_DATA_FIELDS)

    def complete_record(self, key: str) -> dict[str, Any] | None:
        values = self.lookup(key)
        if not all(field_name in values for field_name in RECORD_DATA_FIELDS):
            return None
        return {field_name: values[field_name].value for field_name in RECORD_DATA_FIELDS}

    def source_map(self, key: str) -> dict[str, dict[str, Any]]:
        return {
            field_name: field_value.to_dict()
            for field_name, field_value in self.lookup(key).items()
            if field_name in RECORD_DATA_FIELDS
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_count": len(self.values),
            "records": {
                key: {
                    field_name: field_value.to_dict()
                    for field_name, field_value in sorted(fields.items())
                }
                for key, fields in sorted(self.values.items())
            },
            "errors": self.errors,
        }


@dataclass
class ReplayResult:
    index: ReplayIndex
    expected: dict[str, dict[str, dict[str, Any]]]
    connection_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index.to_dict(),
            "expected_key_count": len(self.expected),
            "connection_error": self.connection_error,
        }


def _parse_value(field_name: str, value: str) -> Any:
    if field_name in ("logical_time", "comm_seq"):
        try:
            return int(value)
        except ValueError:
            return value
    return value


def _connect_read_only(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def replay_database(db_path: str | Path) -> ReplayResult:
    path = Path(db_path)
    index = ReplayIndex()
    expected: dict[str, dict[str, dict[str, Any]]] = {
        "patrol": {},
        "comm": {},
    }
    if not path.exists():
        return ReplayResult(index, expected, f"数据库不存在: {path}")
    try:
        connection = _connect_read_only(path)
    except sqlite3.Error as exc:
        return ReplayResult(index, expected, f"数据库无法打开: {exc}")
    try:
        snapshot_rows = connection.execute(
            "SELECT snapshot_id, logical_time, kind, key, field, value "
            "FROM config_snapshot"
        ).fetchall()
        segment_rows = connection.execute(
            "SELECT segment_seq, logical_time, kind, key, field, value "
            "FROM log_segment"
        ).fetchall()
        candidates: list[tuple[str, str, str, str, FieldValue]] = []
        for snapshot_id, logical_time, kind, key, field_name, value in snapshot_rows:
            if field_name not in RECORD_DATA_FIELDS:
                continue
            field_value = FieldValue(
                value=_parse_value(field_name, value),
                source=f"snapshot:{snapshot_id}",
                logical_time=int(logical_time),
                kind=kind,
                rank=(int(logical_time), 0, int(snapshot_id)),
            )
            candidates.append((kind, key, field_name, value, field_value))
        for segment_seq, logical_time, kind, key, field_name, value in segment_rows:
            if field_name not in RECORD_DATA_FIELDS:
                continue
            field_value = FieldValue(
                value=_parse_value(field_name, value),
                source=f"log_segment:{int(segment_seq)}",
                logical_time=int(logical_time),
                kind=kind,
                rank=(int(logical_time), 1, int(segment_seq)),
            )
            candidates.append((kind, key, field_name, value, field_value))
        candidates.sort(key=lambda item: (*item[4].rank, item[0], item[1], item[2]))
        for kind, key, field_name, _raw_value, field_value in candidates:
            index.values.setdefault(key, {})[field_name] = field_value
        for table_name, kind in (("patrol_log", "patrol"), ("comm_log", "comm")):
            rows = connection.execute(
                f"SELECT key, field, value, logical_time, source FROM {table_name}"
            ).fetchall()
            for key, field_name, value, logical_time, source in rows:
                expected[kind].setdefault(key, {})[field_name] = {
                    "value": _parse_value(field_name, value),
                    "logical_time": int(logical_time),
                    "source": source,
                    "kind": kind,
                }
    except sqlite3.Error as exc:
        index.errors.append(f"重放查询失败: {exc}")
        return ReplayResult(index, expected, str(exc))
    finally:
        connection.close()
    return ReplayResult(index, expected, None)


def expected_flat(result: ReplayResult) -> dict[str, dict[str, dict[str, Any]]]:
    flat: dict[str, dict[str, dict[str, Any]]] = {}
    for table in result.expected.values():
        for key, fields in table.items():
            flat.setdefault(key, {}).update(fields)
    return flat

