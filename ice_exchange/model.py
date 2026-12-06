from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Iterable, Mapping, Sequence

SCHEMA_VERSION = "1.0"
KERNEL_NAME = "ice-preview-exchange"
TARGET_DATE = "2025-12-15"
PARTITION_DATES = ("2025-12-13", "2025-12-14", "2025-12-15")
PREVIEW_STATUSES = ("approved", "draft", "preview", "rejected")
ROW_FIELDS = (
    "part_no",
    "version",
    "preview_status",
    "geometry_hash",
    "submitted_date",
)
INDEX_FIELDS = (
    "entry_id",
    "part_no",
    "version",
    "partition_date",
    "preview_status",
    "geometry_hash",
    "source_batch",
    "row_uid",
    "entry_state",
)
INDEX_NAME = "idx_preview_global_unique"


@dataclass(frozen=True)
class ColumnDef:
    name: str
    type: str
    not_null: bool
    default: Any = None
    primary_key: bool = False


@dataclass(frozen=True)
class PartitionDefinition:
    partition_date: str
    start_date: str
    end_date: str
    table_name: str
    columns: tuple[ColumnDef, ...]
    status_check: str
    boundary_check: str

    @property
    def boundary(self) -> dict[str, str]:
        return {
            "start_inclusive": self.start_date,
            "end_exclusive": self.end_date,
        }

    @property
    def schema_signature(self) -> str:
        payload = {
            "columns": [
                {
                    "name": column.name,
                    "type": column.type,
                    "not_null": column.not_null,
                    "default": column.default,
                    "primary_key": column.primary_key,
                }
                for column in self.columns
            ],
            "status_check": self.status_check,
            "boundary_check": self.boundary_check,
        }
        return sha256_text(canonical_json(payload))


@dataclass
class BatchSpec:
    batch_id: str
    target_date: str
    table_name: str
    schema_variant: str
    records: list[dict[str, Any]]
    description: str
    fault_plan: dict[str, tuple[str, int]] | None = None


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def stable_geometry(seed: int, tag: str, part_no: str, version: int, status: str) -> str:
    material = f"seed={seed}|tag={tag}|part={part_no}|version={version}|status={status}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16].upper()


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def pretty_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)


def digest_value(value: Any) -> str:
    return sha256_text(canonical_json(value))


def quote_ident(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def shift_iso_date(value: str, days: int) -> str:
    return (date.fromisoformat(value) + timedelta(days=days)).isoformat()


def partition_table_name(partition_date: str) -> str:
    return "task_partition_" + partition_date.replace("-", "")


def stage_table_name(batch_id: str) -> str:
    return "stage_" + batch_id


def expected_partition_definition(partition_date: str) -> PartitionDefinition:
    start_date = partition_date
    end_date = shift_iso_date(partition_date, 1)
    status_values = ", ".join("'" + status + "'" for status in PREVIEW_STATUSES)
    columns = (
        ColumnDef("part_no", "TEXT", True),
        ColumnDef("version", "INTEGER", True),
        ColumnDef("preview_status", "TEXT", True),
        ColumnDef("geometry_hash", "TEXT", True),
        ColumnDef("submitted_date", "TEXT", True),
    )
    return PartitionDefinition(
        partition_date=partition_date,
        start_date=start_date,
        end_date=end_date,
        table_name=partition_table_name(partition_date),
        columns=columns,
        status_check=f"preview_status IN ({status_values})",
        boundary_check=(
            f"submitted_date >= '{start_date}' AND "
            f"submitted_date < '{end_date}'"
        ),
    )


def expected_table_sql(definition: PartitionDefinition) -> str:
    return create_partition_sql(definition.table_name, definition, "exact")


def create_partition_sql(
    table_name: str,
    definition: PartitionDefinition,
    schema_variant: str = "exact",
) -> str:
    if schema_variant == "bad_type":
        columns = tuple(
            ColumnDef(
                column.name,
                "TEXT" if column.name == "version" else column.type,
                column.not_null,
                column.default,
                column.primary_key,
            )
            for column in definition.columns
        )
    else:
        columns = definition.columns

    if schema_variant == "boundary_wide":
        start_date = shift_iso_date(definition.start_date, -1)
        end_date = shift_iso_date(definition.end_date, 1)
        boundary_check = (
            f"submitted_date >= '{start_date}' AND "
            f"submitted_date < '{end_date}'"
        )
    else:
        boundary_check = definition.boundary_check

    if schema_variant == "bad_status_check":
        status_values = ", ".join(
            "'" + status + "'" for status in (*PREVIEW_STATUSES, "unknown")
        )
        status_check = f"preview_status IN ({status_values})"
    else:
        status_check = definition.status_check

    lines: list[str] = []
    for column in columns:
        line = f"  {quote_ident(column.name)} {column.type}"
        if column.not_null:
            line += " NOT NULL"
        if column.default is not None:
            line += f" DEFAULT {column.default}"
        if column.primary_key:
            line += " PRIMARY KEY"
        lines.append(line)
    lines.append(f"  CHECK ({status_check})")
    lines.append(f"  CHECK ({boundary_check})")
    body = ",\n".join(lines)
    return f"CREATE TABLE {quote_ident(table_name)} (\n{body}\n)"


def row_from_mapping(mapping: Mapping[str, Any]) -> dict[str, Any]:
    return {field: mapping.get(field) for field in ROW_FIELDS}


def row_from_sequence(values: Sequence[Any]) -> dict[str, Any]:
    return dict(zip(ROW_FIELDS, values, strict=True))


def row_sort_key(row: Mapping[str, Any]) -> tuple[Any, ...]:
    version = row.get("version")
    if not isinstance(version, int):
        version = 1 << 30
    return (
        str(row.get("part_no", "")),
        version,
        str(row.get("submitted_date", "")),
        str(row.get("preview_status", "")),
        str(row.get("geometry_hash", "")),
    )


def key_tuple(row: Mapping[str, Any]) -> tuple[str, Any]:
    return (str(row.get("part_no")), row.get("version"))


def key_text(part_no: str, version: Any) -> str:
    return f"{part_no}:{version}"


def normalise_rows(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [row_from_mapping(row) for row in sorted(rows, key=row_sort_key)]


def row_uid(row: Mapping[str, Any]) -> str:
    return digest_value(row_from_mapping(row))[:20]


def index_entry_sort_key(entry: Mapping[str, Any]) -> tuple[Any, ...]:
    version = entry.get("version")
    if not isinstance(version, int):
        version = 1 << 30
    return (
        str(entry.get("part_no", "")),
        version,
        int(entry.get("entry_id") or 0),
        str(entry.get("source_batch", "")),
    )


def normalise_index_entries(entries: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {field: entry.get(field) for field in INDEX_FIELDS}
        for entry in sorted(entries, key=index_entry_sort_key)
    ]


CATALOG_DDL = """
CREATE TABLE partition_catalog (
  table_name TEXT PRIMARY KEY,
  partition_date TEXT NOT NULL,
  partition_kind TEXT NOT NULL CHECK (partition_kind IN ('partition', 'stage', 'backup')),
  batch_id TEXT NOT NULL,
  start_date TEXT NOT NULL,
  end_date TEXT NOT NULL,
  state TEXT NOT NULL,
  schema_variant TEXT NOT NULL,
  schema_signature TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT ''
)
"""

SAMPLE_MANIFEST_DDL = """
CREATE TABLE sample_manifest (
  batch_id TEXT PRIMARY KEY,
  seed INTEGER NOT NULL,
  target_date TEXT NOT NULL,
  table_name TEXT NOT NULL,
  schema_variant TEXT NOT NULL,
  description TEXT NOT NULL,
  fault_plan_json TEXT
)
"""

INDEX_DDL = """
CREATE TABLE preview_index (
  entry_id INTEGER PRIMARY KEY,
  part_no TEXT NOT NULL,
  version INTEGER NOT NULL,
  partition_date TEXT NOT NULL,
  preview_status TEXT NOT NULL,
  geometry_hash TEXT NOT NULL,
  source_batch TEXT NOT NULL,
  row_uid TEXT NOT NULL,
  entry_state TEXT NOT NULL
)
"""

INDEX_UNIQUE_DDL = (
    f"CREATE UNIQUE INDEX {INDEX_NAME} "
    "ON preview_index (part_no, version)"
)

JOURNAL_DDL = """
CREATE TABLE exchange_journal (
  journal_id INTEGER PRIMARY KEY,
  operation_seq INTEGER NOT NULL,
  operation_type TEXT NOT NULL,
  object_type TEXT NOT NULL,
  object_key TEXT NOT NULL,
  before_json TEXT,
  after_json TEXT
)
"""


def catalog_row(
    *,
    table_name: str,
    partition_date: str,
    kind: str,
    batch_id: str,
    start_date: str,
    end_date: str,
    state: str,
    schema_variant: str,
    schema_signature: str,
    description: str = "",
) -> dict[str, Any]:
    return {
        "table_name": table_name,
        "partition_date": partition_date,
        "partition_kind": kind,
        "batch_id": batch_id,
        "start_date": start_date,
        "end_date": end_date,
        "state": state,
        "schema_variant": schema_variant,
        "schema_signature": schema_signature,
        "description": description,
    }
