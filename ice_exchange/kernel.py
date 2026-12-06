from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .model import (
    INDEX_FIELDS,
    INDEX_NAME,
    KERNEL_NAME,
    PARTITION_DATES,
    PREVIEW_STATUSES,
    ROW_FIELDS,
    SCHEMA_VERSION,
    BatchSpec,
    canonical_json,
    catalog_row,
    create_partition_sql,
    digest_value,
    expected_partition_definition,
    index_entry_sort_key,
    key_text,
    normalise_index_entries,
    normalise_rows,
    pretty_json,
    quote_ident,
    row_from_mapping,
    row_uid,
    stable_geometry,
)
from .samples import generate_samples
from .store import (
    active_partition_for_date,
    active_table_by_date,
    connect,
    create_unique_index,
    drop_all_preview_indexes,
    expected_index_entries,
    fetch_active_partitions,
    fetch_active_rows,
    fetch_all_catalog_rows,
    fetch_index_entries,
    fetch_index_entry_count,
    fetch_stage_catalog,
    fetch_table_rows,
    insert_index_entries,
    next_index_entry_id,
    query_by_key,
    query_rows_in_active_partition,
    rebuild_healthy_index,
    replace_all_index_entries,
    row_count,
    rows_by_key,
    table_columns,
    table_indexes,
    table_sql,
)


class KernelError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        context: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.context = dict(context or {})

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": "error",
            "error_code": self.code,
            "message": self.message,
            "context": self.context,
        }


def _normalise_expression(expression: str) -> str:
    return re.sub(r"\s+", " ", expression.strip()).lower()


def _extract_check_expressions(sql: str) -> list[str]:
    expressions: list[str] = []
    lower_sql = sql.lower()
    cursor = 0
    while True:
        match = lower_sql.find("check", cursor)
        if match < 0:
            break
        open_index = lower_sql.find("(", match + len("check"))
        if open_index < 0:
            break
        depth = 0
        quote: str | None = None
        index = open_index
        while index < len(sql):
            character = sql[index]
            if quote is not None:
                if character == quote:
                    if index + 1 < len(sql) and sql[index + 1] == quote:
                        index += 2
                        continue
                    quote = None
            elif character in ("'", '"'):
                quote = character
            elif character == "(":
                depth += 1
            elif character == ")":
                depth -= 1
                if depth == 0:
                    expressions.append(sql[open_index + 1 : index].strip())
                    cursor = index + 1
                    break
            index += 1
        else:
            break
    return expressions


def _definition_json(definition: Any) -> dict[str, Any]:
    return {
        "partition_date": definition.partition_date,
        "table_name": definition.table_name,
        "start_inclusive": definition.start_date,
        "end_exclusive": definition.end_date,
        "columns": [
            {
                "name": column.name,
                "type": column.type,
                "not_null": column.not_null,
                "default": column.default,
                "primary_key": column.primary_key,
            }
            for column in definition.columns
        ],
        "checks": {
            "status": definition.status_check,
            "boundary": definition.boundary_check,
        },
        "schema_signature": definition.schema_signature,
    }


def _key_sort(key_tuple: tuple[str, Any]) -> tuple[str, int, Any]:
    version = key_tuple[1]
    if not isinstance(version, int):
        version = 1 << 30
    return (key_tuple[0], version, key_tuple[1])


def _canonical_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return row_from_mapping(row)


class IceExchangeKernel:
    def __init__(
        self,
        db_path: str | Path,
        *,
        seed: int = 42,
        snapshot_dir: str | Path | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.seed = seed
        self.snapshot_dir = (
            Path(snapshot_dir) if snapshot_dir is not None else None
        )
        self.connection = connect(self.db_path)
        self.specs = generate_samples(seed)
        self.specs_by_id = {spec.batch_id: spec for spec in self.specs}

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "IceExchangeKernel":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def get_spec(self, batch_id: str) -> BatchSpec:
        spec = self.specs_by_id.get(batch_id)
        if spec is None:
            raise KernelError(
                "E_BATCH_NOT_FOUND",
                f"批次不存在: {batch_id}",
                context={"batch_id": batch_id, "available_batches": sorted(self.specs_by_id)},
            )
        return spec

    def target_definition(self, batch_id: str) -> Any:
        spec = self.get_spec(batch_id)
        if spec.target_date not in PARTITION_DATES:
            raise KernelError(
                "E_BATCH_OUT_OF_BOUNDS",
                f"批次目标分区越界: {spec.target_date}",
                context={
                    "batch_id": batch_id,
                    "target_date": spec.target_date,
                    "allowed_partitions": list(PARTITION_DATES),
                },
            )
        return expected_partition_definition(spec.target_date)

    def validate_batch(self, batch_id: str) -> dict[str, Any]:
        spec = self.get_spec(batch_id)
        definition = self.target_definition(batch_id)
        stage = fetch_stage_catalog(self.connection, batch_id)
        if stage is None:
            raise KernelError(
                "E_BATCH_NOT_STAGED",
                f"批次没有对应的临时表: {batch_id}",
                context={"batch_id": batch_id},
            )
        table_name = str(stage["table_name"])
        actual_columns = table_columns(self.connection, table_name)
        actual_checks = _extract_check_expressions(
            table_sql(self.connection, table_name)
        )
        actual_indexes = table_indexes(self.connection, table_name)
        structural_differences = self._schema_differences(
            definition,
            actual_columns,
            actual_checks,
            actual_indexes,
        )
        database_rows = fetch_table_rows(self.connection, table_name)
        data_violations = self._data_violations(database_rows, definition)
        swap_eligible = not structural_differences and not data_violations
        reasons: list[str] = []
        if structural_differences:
            reasons.append("schema_mismatch")
        if data_violations:
            reasons.append("data_out_of_partition")
        return {
            "batch_id": batch_id,
            "table_name": table_name,
            "target_partition": definition.partition_date,
            "target_definition": _definition_json(definition),
            "row_count": len(database_rows),
            "structural_differences": structural_differences,
            "data_violations": data_violations,
            "structurally_exchangeable": not structural_differences,
            "data_in_bounds": not data_violations,
            "swap_eligible": swap_eligible,
            "rejection_reasons": reasons,
            "actual_schema": {
                "columns": actual_columns,
                "checks": actual_checks,
                "indexes": actual_indexes,
            },
            "rows": database_rows,
        }

    def validate_all(self) -> dict[str, Any]:
        batches: list[dict[str, Any]] = []
        for spec in self.specs:
            try:
                batches.append(self.validate_batch(spec.batch_id))
            except KernelError as exc:
                if exc.code != "E_BATCH_OUT_OF_BOUNDS":
                    raise
                stage = fetch_stage_catalog(self.connection, spec.batch_id)
                table_name = (
                    spec.table_name if stage is None else str(stage["table_name"])
                )
                rows = (
                    []
                    if stage is None
                    else fetch_table_rows(self.connection, table_name)
                )
                batches.append(
                    {
                        "batch_id": spec.batch_id,
                        "table_name": table_name,
                        "target_partition": spec.target_date,
                        "target_definition": None,
                        "row_count": len(rows),
                        "structural_differences": [
                            {
                                "kind": "target_partition_out_of_bounds",
                                "field": "target_date",
                                "expected": list(PARTITION_DATES),
                                "actual": spec.target_date,
                                "message": "批次目标日期不在已定义分区目录内",
                            }
                        ],
                        "data_violations": [],
                        "structurally_exchangeable": False,
                        "data_in_bounds": False,
                        "swap_eligible": False,
                        "rejection_reasons": ["target_partition_out_of_bounds"],
                        "actual_schema": {
                            "columns": (
                                []
                                if stage is None
                                else table_columns(self.connection, table_name)
                            ),
                            "checks": (
                                []
                                if stage is None
                                else _extract_check_expressions(
                                    table_sql(self.connection, table_name)
                                )
                            ),
                            "indexes": (
                                []
                                if stage is None
                                else table_indexes(self.connection, table_name)
                            ),
                        },
                        "rows": rows,
                        "error_code": exc.code,
                    }
                )
        return {
            "target_date": self.specs[0].target_date,
            "target_definition": _definition_json(
                expected_partition_definition(self.specs[0].target_date)
            ),
            "batches": batches,
            "swap_eligible_batches": [
                batch["batch_id"] for batch in batches if batch["swap_eligible"]
            ],
            "rejected_batches": [
                batch["batch_id"]
                for batch in batches
                if not batch["swap_eligible"]
            ],
        }

    def _schema_differences(
        self,
        definition: Any,
        actual_columns: Sequence[Mapping[str, Any]],
        actual_checks: Sequence[str],
        actual_indexes: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        differences: list[dict[str, Any]] = []
        expected_by_name = {column.name: column for column in definition.columns}
        actual_by_name = {
            str(column["name"]): column for column in actual_columns
        }
        for name, expected in expected_by_name.items():
            actual = actual_by_name.get(name)
            if actual is None:
                differences.append(
                    {
                        "kind": "missing_column",
                        "field": name,
                        "expected": expected.type,
                        "actual": None,
                        "message": f"缺少列 {name}",
                    }
                )
                continue
            actual_type = str(actual["type"]).strip().upper()
            expected_type = expected.type.strip().upper()
            if actual_type != expected_type:
                differences.append(
                    {
                        "kind": "column_type",
                        "field": name,
                        "expected": expected_type,
                        "actual": actual_type,
                        "message": f"列 {name} 类型不一致",
                    }
                )
            if int(actual["not_null"]) != int(expected.not_null):
                differences.append(
                    {
                        "kind": "not_null",
                        "field": name,
                        "expected": int(expected.not_null),
                        "actual": int(actual["not_null"]),
                        "message": f"列 {name} NOT NULL 声明不一致",
                    }
                )
            if int(actual["primary_key"]) != int(expected.primary_key):
                differences.append(
                    {
                        "kind": "primary_key",
                        "field": name,
                        "expected": int(expected.primary_key),
                        "actual": int(actual["primary_key"]),
                        "message": f"列 {name} 主键声明不一致",
                    }
                )
            if actual["default"] != expected.default:
                differences.append(
                    {
                        "kind": "default",
                        "field": name,
                        "expected": expected.default,
                        "actual": actual["default"],
                        "message": f"列 {name} 默认值声明不一致",
                    }
                )
        for name in sorted(set(actual_by_name) - set(expected_by_name)):
            differences.append(
                {
                    "kind": "extra_column",
                    "field": name,
                    "expected": None,
                    "actual": actual_by_name[name]["type"],
                    "message": f"存在额外列 {name}",
                }
            )

        expected_status = _normalise_expression(definition.status_check)
        expected_boundary = _normalise_expression(definition.boundary_check)
        status_checks = [
            expression
            for expression in actual_checks
            if "preview_status" in expression.lower()
        ]
        boundary_checks = [
            expression
            for expression in actual_checks
            if "submitted_date" in expression.lower()
        ]
        if not status_checks:
            differences.append(
                {
                    "kind": "missing_status_check",
                    "field": "preview_status",
                    "expected": definition.status_check,
                    "actual": None,
                    "message": "缺少预览状态 CHECK 约束",
                }
            )
        elif expected_status not in {
            _normalise_expression(expression) for expression in status_checks
        }:
            differences.append(
                {
                    "kind": "status_check",
                    "field": "preview_status",
                    "expected": definition.status_check,
                    "actual": status_checks[0],
                    "message": "预览状态 CHECK 约束声明不一致",
                }
            )
        if not boundary_checks:
            differences.append(
                {
                    "kind": "missing_boundary_check",
                    "field": "submitted_date",
                    "expected": definition.boundary_check,
                    "actual": None,
                    "message": "缺少提交日期分区边界 CHECK 约束",
                }
            )
        elif expected_boundary not in {
            _normalise_expression(expression) for expression in boundary_checks
        }:
            differences.append(
                {
                    "kind": "partition_boundary_check",
                    "field": "submitted_date",
                    "expected": definition.boundary_check,
                    "actual": boundary_checks[0],
                    "message": "提交日期分区边界 CHECK 声明不一致",
                }
            )
        known_checks = {
            _normalise_expression(expression)
            for expression in (*status_checks, *boundary_checks)
        }
        for expression in actual_checks:
            if _normalise_expression(expression) not in known_checks:
                differences.append(
                    {
                        "kind": "extra_check",
                        "field": None,
                        "expected": None,
                        "actual": expression,
                        "message": "存在目标分区未声明的额外 CHECK 约束",
                    }
                )
        known_checks = {
            _normalise_expression(expression)
            for expression in actual_checks
        }
        if len(status_checks) > 1:
            differences.append(
                {
                    "kind": "duplicate_check_declaration",
                    "field": "preview_status",
                    "expected": 1,
                    "actual": len(status_checks),
                    "message": "预览状态 CHECK 重复声明",
                }
            )
        if len(boundary_checks) > 1:
            differences.append(
                {
                    "kind": "duplicate_check_declaration",
                    "field": "submitted_date",
                    "expected": 1,
                    "actual": len(boundary_checks),
                    "message": "提交日期边界 CHECK 重复声明",
                }
            )

        unique_indexes = [
            index
            for index in actual_indexes
            if int(index["unique"]) == 1 and str(index["origin"]) != "pk"
        ]
        if unique_indexes:
            differences.append(
                {
                    "kind": "unique_constraint",
                    "field": "table",
                    "expected": None,
                    "actual": [
                        {
                            "name": index["name"],
                            "columns": index["columns"],
                        }
                        for index in unique_indexes
                    ],
                    "message": "临时表存在目标分区未声明的本地唯一索引",
                }
            )
        return differences

    def _data_violations(
        self,
        rows: Sequence[Mapping[str, Any]],
        definition: Any,
    ) -> list[dict[str, Any]]:
        violations: list[dict[str, Any]] = []
        for row_number, row in enumerate(rows, start=1):
            part_no = row.get("part_no")
            if not isinstance(part_no, str) or not part_no.strip():
                violations.append(
                    {
                        "row_number": row_number,
                        "field": "part_no",
                        "value": part_no,
                        "expected": "非空 TEXT",
                        "reason": "invalid_part_no",
                    }
                )
            version = row.get("version")
            if (
                not isinstance(version, int)
                or isinstance(version, bool)
                or version < 1
            ):
                violations.append(
                    {
                        "row_number": row_number,
                        "field": "version",
                        "value": version,
                        "expected": "正整数 INTEGER",
                        "reason": "invalid_version_type_or_range",
                    }
                )
            preview_status = row.get("preview_status")
            if preview_status not in PREVIEW_STATUSES:
                violations.append(
                    {
                        "row_number": row_number,
                        "field": "preview_status",
                        "value": preview_status,
                        "expected": list(PREVIEW_STATUSES),
                        "reason": "unsupported_preview_status",
                    }
                )
            geometry_hash = row.get("geometry_hash")
            if not isinstance(geometry_hash, str) or not geometry_hash.strip():
                violations.append(
                    {
                        "row_number": row_number,
                        "field": "geometry_hash",
                        "value": geometry_hash,
                        "expected": "非空 TEXT",
                        "reason": "invalid_geometry_hash",
                    }
                )
            submitted_date = row.get("submitted_date")
            if not isinstance(submitted_date, str):
                violations.append(
                    {
                        "row_number": row_number,
                        "field": "submitted_date",
                        "value": submitted_date,
                        "expected": "ISO 日期 TEXT",
                        "reason": "invalid_submitted_date_type",
                    }
                )
            else:
                try:
                    parsed_date = date.fromisoformat(submitted_date)
                except ValueError:
                    violations.append(
                        {
                            "row_number": row_number,
                            "field": "submitted_date",
                            "value": submitted_date,
                            "expected": "ISO 日期 TEXT",
                            "reason": "invalid_submitted_date_format",
                        }
                    )
                else:
                    if not (
                        definition.start_date <= parsed_date.isoformat()
                        < definition.end_date
                    ):
                        violations.append(
                            {
                                "row_number": row_number,
                                "field": "submitted_date",
                                "value": submitted_date,
                                "expected": {
                                    "start_inclusive": definition.start_date,
                                    "end_exclusive": definition.end_date,
                                },
                                "reason": "submitted_date_outside_partition_boundary",
                            }
                        )
        return violations

    def detect_batch_conflicts(self, batch_id: str) -> dict[str, Any]:
        spec = self.get_spec(batch_id)
        definition = self.target_definition(batch_id)
        validation = self.validate_batch(batch_id)
        stage_rows = validation["rows"]
        grouped = rows_by_key(stage_rows)
        conflicts: list[dict[str, Any]] = []
        for key, occurrences in sorted(grouped.items(), key=lambda item: _key_sort(item[0])):
            if len(occurrences) > 1:
                conflicts.append(
                    {
                        "part_no": key[0],
                        "version": key[1],
                        "conflict_type": "intra_batch_duplicate",
                        "sources": [
                            {
                                "batch_id": batch_id,
                                "table_name": spec.table_name,
                                "occurrence": index + 1,
                                "preview_status": occurrence["preview_status"],
                            }
                            for index, occurrence in enumerate(occurrences)
                        ],
                        "occurrence_count": len(occurrences),
                    }
                )

        active_rows = fetch_active_rows(self.connection)
        other_partition_groups: dict[tuple[str, Any], list[dict[str, Any]]] = defaultdict(list)
        target_old_groups: dict[tuple[str, Any], list[dict[str, Any]]] = defaultdict(list)
        for row in active_rows:
            target = (
                target_old_groups
                if row["partition_date"] == spec.target_date
                else other_partition_groups
            )
            target[(str(row["part_no"]), row["version"])].append(row)
        for key in sorted(grouped, key=_key_sort):
            existing = other_partition_groups.get(key, [])
            if existing:
                conflicts.append(
                    {
                        "part_no": key[0],
                        "version": key[1],
                        "conflict_type": "cross_partition_existing",
                        "sources": [
                            {
                                "batch_id": spec.batch_id,
                                "table_name": spec.table_name,
                            }
                        ]
                        + [
                            {
                                "batch_id": row["source_batch"],
                                "partition_date": row["partition_date"],
                                "preview_status": row["preview_status"],
                            }
                            for row in sorted(
                                existing,
                                key=lambda item: (
                                    str(item["partition_date"]),
                                    str(item["source_batch"]),
                                ),
                            )
                        ],
                        "occurrence_count": len(grouped[key]) + len(existing),
                    }
                )

        target_overlap = {
            key: target_old_groups[key]
            for key in grouped
            if key in target_old_groups
        }
        has_conflicts = bool(conflicts)
        recommendation = {
            "action": "reject_whole_batch" if has_conflicts else "accept_batch",
            "alternative": (
                "keep_existing_and_skip_incoming_keys"
                if any(
                    conflict["conflict_type"] == "cross_partition_existing"
                    for conflict in conflicts
                )
                else None
            ),
            "basis": (
                "全局唯一索引以(part_no, version)为键；批内重复或与未交换分区冲突都会"
                "使索引无法唯一、可见性可能出现重复行，因此整批拒绝最安全。"
                if has_conflicts
                else "批次内部键唯一，且与待交换目标分区之外的活动分区无冲突。"
            ),
        }
        return {
            "batch_id": batch_id,
            "target_partition": definition.partition_date,
            "structural_status": {
                "swap_eligible": validation["swap_eligible"],
                "structural_differences": validation["structural_differences"],
                "data_violations": validation["data_violations"],
            },
            "conflicts": conflicts,
            "has_conflicts": has_conflicts,
            "target_partition_overlap_keys": [
                {
                    "part_no": key[0],
                    "version": key[1],
                    "note": "目标分区本身会被交换替换，因此不按跨分区冲突处理",
                }
                for key in sorted(target_overlap, key=_key_sort)
            ],
            "recommendation": recommendation,
        }

    def detect_all_conflicts(self) -> dict[str, Any]:
        reports: list[dict[str, Any]] = []
        for spec in self.specs:
            try:
                reports.append(self.detect_batch_conflicts(spec.batch_id))
            except KernelError as exc:
                if exc.code != "E_BATCH_OUT_OF_BOUNDS":
                    raise
                reports.append(
                    {
                        "batch_id": spec.batch_id,
                        "target_partition": spec.target_date,
                        "structural_status": {
                            "swap_eligible": False,
                            "structural_differences": [
                                {
                                    "kind": "target_partition_out_of_bounds",
                                    "field": "target_date",
                                    "expected": list(PARTITION_DATES),
                                    "actual": spec.target_date,
                                }
                            ],
                            "data_violations": [],
                        },
                        "conflicts": [],
                        "has_conflicts": False,
                        "blocked_by_structure": True,
                        "target_partition_overlap_keys": [],
                        "recommendation": {
                            "action": "reject_whole_batch",
                            "alternative": None,
                            "basis": "目标分区越界，不能进入交换队列。",
                        },
                    }
                )
        return {
            "batches": reports,
            "conflict_free_batches": [
                report["batch_id"]
                for report in reports
                if report["structural_status"]["swap_eligible"]
                and not report["has_conflicts"]
            ],
            "blocked_batches": [
                report["batch_id"]
                for report in reports
                if report["has_conflicts"]
            ],
        }

    def capture_partition_snapshot(self, phase: str) -> dict[str, Any]:
        active: list[dict[str, Any]] = []
        for partition in fetch_active_partitions(self.connection):
            rows = fetch_table_rows(self.connection, partition["table_name"])
            active.append(
                {
                    **partition,
                    "row_count": len(rows),
                    "rows": rows,
                    "row_digest": digest_value(rows),
                }
            )
        stages: list[dict[str, Any]] = []
        catalog_rows = fetch_all_catalog_rows(self.connection)
        for entry in catalog_rows:
            if entry["partition_kind"] != "stage":
                continue
            rows = fetch_table_rows(self.connection, entry["table_name"])
            stages.append({**entry, "row_count": len(rows), "row_digest": digest_value(rows)})
        return {
            "phase": phase,
            "active_partitions": active,
            "stage_partitions": stages,
            "catalog": catalog_rows,
        }

    def capture_index_snapshot(self, phase: str) -> dict[str, Any]:
        entries = fetch_index_entries(self.connection)
        indexes = table_indexes(self.connection, "preview_index")
        unique_indexes = [
            index
            for index in indexes
            if int(index["unique"]) == 1 and str(index["origin"]) != "pk"
        ]
        return {
            "phase": phase,
            "entry_count": len(entries),
            "entries": entries,
            "sha256": digest_value(entries),
            "sql_indexes": indexes,
            "unique_index_present": any(
                index["name"] == INDEX_NAME for index in unique_indexes
            ),
        }

    def visibility_keys(self, batch_id: str | None = None) -> list[tuple[str, Any]]:
        keys = {
            (str(row["part_no"]), row["version"])
            for row in fetch_active_rows(self.connection)
        }
        if batch_id is not None:
            stage = fetch_stage_catalog(self.connection, batch_id)
            if stage is None:
                raise KernelError(
                    "E_BATCH_NOT_STAGED",
                    f"批次没有对应的临时表: {batch_id}",
                    context={"batch_id": batch_id},
                )
            keys.update(
                (str(row["part_no"]), row["version"])
                for row in fetch_table_rows(
                    self.connection, str(stage["table_name"])
                )
            )
        return sorted(keys, key=_key_sort)

    def _full_scan_rows_for_key(
        self,
        part_no: str,
        version: Any,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for partition in fetch_active_partitions(self.connection):
            table_rows = self.connection.execute(
                f"SELECT {', '.join(quote_ident(field) for field in ROW_FIELDS)} "
                f"FROM {quote_ident(partition['table_name'])} "
                "WHERE part_no = ? AND version = ?",
                (part_no, version),
            ).fetchall()
            for row in table_rows:
                enriched = dict(row)
                enriched["partition_date"] = partition["partition_date"]
                enriched["source_batch"] = partition["batch_id"]
                rows.append(enriched)
        return normalise_rows(rows)

    def capture_visibility(
        self,
        phase: str,
        *,
        batch_id: str | None = None,
        keys: Sequence[tuple[str, Any]] | None = None,
    ) -> dict[str, Any]:
        selected_keys = (
            list(keys) if keys is not None else self.visibility_keys(batch_id)
        )
        key_snapshots: list[dict[str, Any]] = []
        for part_no, version in sorted(selected_keys, key=_key_sort):
            lookup = query_by_key(self.connection, part_no, version)
            scan_rows = self._full_scan_rows_for_key(part_no, version)
            key_snapshots.append(
                    {
                        "part_no": part_no,
                        "version": version,
                        "index_entry_count": lookup["index_entry_count"],
                        "row_count": lookup["row_count"],
                        "rows": lookup["rows"],
                        "index_entries": lookup["index_entries"],
                        "unresolved_index_entries": lookup[
                            "unresolved_index_entries"
                        ],
                        "authoritative_full_scan_row_count": len(scan_rows),
                        "authoritative_scan_rows": scan_rows,
                    }
                )
        indexes = self.capture_index_snapshot("visibility:" + phase)
        return {
            "phase": phase,
            "unique_index_present": indexes["unique_index_present"],
            "index_entry_count": indexes["entry_count"],
            "keys": key_snapshots,
            "sha256": digest_value(key_snapshots),
        }

    def compare_visibility(
        self,
        before_snapshot: Mapping[str, Any],
        after_snapshot: Mapping[str, Any],
        pre_active_rows: Sequence[Mapping[str, Any]],
        post_active_rows: Sequence[Mapping[str, Any]],
        *,
        after_rebuild_snapshot: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        before_by_key = {
            (key["part_no"], key["version"]): key
            for key in before_snapshot["keys"]
        }
        after_by_key = {
            (key["part_no"], key["version"]): key
            for key in after_snapshot["keys"]
        }
        pre_data = rows_by_key(pre_active_rows)
        post_data = rows_by_key(post_active_rows)
        rebuilt_by_key = (
            {}
            if after_rebuild_snapshot is None
            else {
                (key["part_no"], key["version"]): key
                for key in after_rebuild_snapshot["keys"]
            }
        )
        keys = sorted(
            set(pre_data) | set(post_data) | set(after_by_key),
            key=_key_sort,
        )
        details: list[dict[str, Any]] = []
        inconsistent: list[dict[str, Any]] = []
        for key in keys:
            before_key = before_by_key.get(key)
            after_key = after_by_key.get(key, {})
            expected_pre = pre_data.get(key, [])
            expected_post = post_data.get(key, [])
            pre_issue = self._visibility_issue(
                before_key or {},
                expected_pre,
                phase="before_commit",
            )
            post_issue = self._visibility_issue(
                after_key,
                expected_post,
                phase="after_commit",
            )
            rebuilt_issue = None
            rebuilt_key = rebuilt_by_key.get(key)
            if rebuilt_key is not None:
                rebuilt_issue = self._visibility_issue(
                    rebuilt_key,
                    expected_post,
                    phase="after_rebuild",
                )
            if post_issue is not None:
                inconsistent.append(
                    {
                        "part_no": key[0],
                        "version": key[1],
                        **post_issue,
                        "index_entry_count": after_key.get("index_entry_count", 0),
                        "row_count": after_key.get("row_count", 0),
                        "expected_row_count": len(expected_post),
                    }
                )
            if rebuilt_issue is not None:
                inconsistent.append(
                    {
                        "part_no": key[0],
                        "version": key[1],
                        **rebuilt_issue,
                        "index_entry_count": rebuilt_key.get("index_entry_count", 0),
                        "row_count": rebuilt_key.get("row_count", 0),
                        "expected_row_count": len(expected_post),
                    }
                )
            details.append(
                {
                    "part_no": key[0],
                    "version": key[1],
                    "transition": (
                        (
                            "replaced"
                            if canonical_json(
                                [
                                    row_from_mapping(row)
                                    for row in expected_pre
                                ]
                            )
                            != canonical_json(
                                [
                                    row_from_mapping(row)
                                    for row in expected_post
                                ]
                            )
                            else "unchanged"
                        )
                        if expected_pre and expected_post
                        else "new"
                        if expected_post
                        else "removed"
                        if expected_pre
                        else "unaffected"
                    ),
                    "pre_data_visible": pre_issue is None,
                    "post_data_visible": post_issue is None,
                    "post_issue": post_issue["issue"] if post_issue else None,
                    "post_issue_description": (
                        post_issue["description"] if post_issue else None
                    ),
                    "after_rebuild_visible": rebuilt_issue is None,
                    "before_rows": (before_key or {}).get("rows", []),
                    "after_rows": after_key.get("rows", []),
                    "after_index_entry_count": after_key.get(
                        "index_entry_count", 0
                    ),
                    "expected_post_rows": expected_post,
                }
            )
        missing_keys = [
            item for item in inconsistent if item["issue"] == "missing_row"
        ]
        duplicate_keys = [
            item for item in inconsistent if item["issue"] == "duplicate_rows"
        ]
        post_consistency = not missing_keys and not duplicate_keys and not any(
            item["issue"] in ("wrong_row", "unexpected_row")
            for item in inconsistent
        )
        return {
            "keys": details,
            "inconsistent_keys": inconsistent,
            "pre_snapshot_consistent": not any(
                detail["pre_data_visible"] is False for detail in details
            ),
            "post_snapshot_consistent": post_consistency,
            "missing_row_keys": [
                {"part_no": item["part_no"], "version": item["version"]}
                for item in missing_keys
            ],
            "duplicate_row_keys": [
                {"part_no": item["part_no"], "version": item["version"]}
                for item in duplicate_keys
            ],
            "after_rebuild_consistent": (
                None
                if after_rebuild_snapshot is None
                else all(
                    detail["after_rebuild_visible"] is True
                    for detail in details
                )
            ),
            "summary": {
                "checked_key_count": len(keys),
                "pre_old_visible_key_count": sum(
                    1
                    for detail in details
                    if detail["before_rows"]
                    and detail["pre_data_visible"]
                ),
                "post_new_visible_key_count": sum(
                    1
                    for detail in details
                    if detail["expected_post_rows"]
                    and detail["after_rows"]
                    and detail["post_issue"] is None
                ),
                "missing_row_count": len(missing_keys),
                "duplicate_row_count": len(duplicate_keys),
            },
        }

    def _visibility_issue(
        self,
        snapshot: Mapping[str, Any],
        expected_rows: Sequence[Mapping[str, Any]],
        *,
        phase: str,
    ) -> dict[str, Any] | None:
        actual_rows = list(snapshot.get("rows", []))
        expected_count = len(expected_rows)
        actual_count = len(actual_rows)
        if expected_count == 0:
            if actual_count > 0:
                return {
                    "issue": "unexpected_row",
                    "phase": phase,
                    "description": f"预期无记录，但检索返回 {actual_count} 行",
                }
            return None
        if expected_count > 1:
            return {
                "issue": "authoritative_duplicate",
                "phase": phase,
                "description": "活动分区本身存在重复唯一键，需先处理数据冲突",
            }
        if actual_count == 0:
            return {
                "issue": "missing_row",
                "phase": phase,
                "description": "活动分区有数据，但全局索引检索漏行",
            }
        if actual_count > 1:
            return {
                "issue": "duplicate_rows",
                "phase": phase,
                "description": f"唯一键检索返回 {actual_count} 行，出现重复可见性",
            }
        expected_row = row_from_mapping(expected_rows[0])
        actual_row = row_from_mapping(actual_rows[0])
        if canonical_json(expected_row) != canonical_json(actual_row):
            return {
                "issue": "wrong_row",
                "phase": phase,
                "description": "检索命中的预览字段与活动分区权威行不一致",
            }
        return None

    def _query_plan(
        self,
        part_no: str,
        version: Any,
        *,
        marker: str = "",
    ) -> dict[str, Any]:
        schema_version = int(
            self.connection.execute("PRAGMA schema_version").fetchone()[0]
        )
        sql = (
            f"EXPLAIN QUERY PLAN /* plan:{marker}:{schema_version} */ "
            "SELECT entry_id FROM preview_index "
            "WHERE part_no = ? AND version = ?"
        )
        rows = self.connection.execute(sql, (part_no, version)).fetchall()
        details = [str(row["detail"]) for row in rows]
        joined = " | ".join(details)
        plan_lower = joined.lower()
        index_match = re.search(
            r"using (?:covering )?index ([A-Za-z0-9_]+)",
            joined,
            flags=re.IGNORECASE,
        )
        if "scan preview_index" in plan_lower:
            path = "full_table_scan"
            index_name = None
        elif index_match is not None:
            path = "index_lookup"
            index_name = index_match.group(1)
        else:
            path = "other"
            index_name = None
        entries = query_by_key(self.connection, part_no, version)
        total_index_entries = fetch_index_entry_count(self.connection)
        if path == "full_table_scan":
            rows_scanned = total_index_entries
        elif index_name == INDEX_NAME:
            rows_scanned = max(0, entries["index_entry_count"])
        else:
            rows_scanned = entries["index_entry_count"]
        return {
            "part_no": part_no,
            "version": version,
            "path": path,
            "index_name": index_name,
            "plan": details,
            "rows_scanned": rows_scanned,
            "index_entry_count": entries["index_entry_count"],
            "returned_row_count": entries["row_count"],
            "index_entries": entries["index_entries"],
        }

    def capture_access_path(
        self,
        phase: str,
        *,
        keys: Sequence[tuple[str, Any]] | None = None,
    ) -> dict[str, Any]:
        selected_keys = list(keys) if keys is not None else self.visibility_keys()
        indexes = self.capture_index_snapshot("access:" + phase)
        queries = [
            self._query_plan(part_no, version, marker=phase)
            for part_no, version in sorted(selected_keys, key=_key_sort)
        ]
        return {
            "phase": phase,
            "unique_index_present": indexes["unique_index_present"],
            "index_entry_count": indexes["entry_count"],
            "queries": queries,
        }

    def compare_access_paths(
        self,
        before: Mapping[str, Any],
        after: Mapping[str, Any],
        rebuilt: Mapping[str, Any],
    ) -> dict[str, Any]:
        before_by_key = {
            (query["part_no"], query["version"]): query
            for query in before["queries"]
        }
        after_by_key = {
            (query["part_no"], query["version"]): query
            for query in after["queries"]
        }
        rebuilt_by_key = {
            (query["part_no"], query["version"]): query
            for query in rebuilt["queries"]
        }
        keys = sorted(
            set(before_by_key) | set(after_by_key) | set(rebuilt_by_key),
            key=_key_sort,
        )
        rows: list[dict[str, Any]] = []
        fallback_queries: list[dict[str, Any]] = []
        for key in keys:
            pre_query = before_by_key.get(key, {})
            post_query = after_by_key.get(key, {})
            fixed_query = rebuilt_by_key.get(key, {})
            fallback = post_query.get("path") == "full_table_scan"
            if fallback:
                fallback_queries.append(
                    {
                        "part_no": key[0],
                        "version": key[1],
                        "path": "full_table_scan",
                        "rows_scanned": post_query.get("rows_scanned", 0),
                        "reason": (
                            "global_unique_index_missing_after_partition_exchange"
                            if not after.get("unique_index_present", False)
                            else "query_planner_selected_scan"
                        ),
                    }
                )
            rows.append(
                {
                    "part_no": key[0],
                    "version": key[1],
                    "before": {
                        "path": pre_query.get("path"),
                        "index_name": pre_query.get("index_name"),
                        "rows_scanned": pre_query.get("rows_scanned"),
                        "returned_rows": pre_query.get("returned_row_count"),
                    },
                    "after_exchange": {
                        "path": post_query.get("path"),
                        "index_name": post_query.get("index_name"),
                        "rows_scanned": post_query.get("rows_scanned"),
                        "returned_rows": post_query.get("returned_row_count"),
                    },
                    "after_rebuild": {
                        "path": fixed_query.get("path"),
                        "index_name": fixed_query.get("index_name"),
                        "rows_scanned": fixed_query.get("rows_scanned"),
                        "returned_rows": fixed_query.get("returned_row_count"),
                    },
                    "regressed": fallback,
                    "recovered_after_rebuild": (
                        fixed_query.get("path") == "index_lookup"
                        and fixed_query.get("index_name") == INDEX_NAME
                    ),
                }
            )
        return {
            "rows": rows,
            "fallback_queries": fallback_queries,
            "affected_part_numbers": sorted(
                {item["part_no"] for item in fallback_queries}
            ),
            "fallback_key_count": len(fallback_queries),
            "all_fallback_queries_recovered": all(
                row["recovered_after_rebuild"]
                for row in rows
                if row["regressed"]
            ),
        }

    def _resolve_fault_keys(
        self,
        spec: BatchSpec,
        old_target_rows: Sequence[Mapping[str, Any]],
    ) -> dict[str, tuple[str, int] | None]:
        old_keys = {
            (str(row["part_no"]), int(row["version"]))
            for row in old_target_rows
        }
        new_keys = {
            (str(row["part_no"]), int(row["version"]))
            for row in spec.records
        }
        overlap = sorted(old_keys & new_keys, key=_key_sort)
        new_only = sorted(new_keys - old_keys, key=_key_sort)
        old_only = sorted(old_keys - new_keys, key=_key_sort)
        resolved = dict(spec.fault_plan or {})
        if resolved.get("duplicate_key") not in overlap:
            resolved["duplicate_key"] = overlap[0] if overlap else None
        if resolved.get("missing_key") not in new_only:
            resolved["missing_key"] = new_only[0] if new_only else None
        if resolved.get("orphan_key") not in old_only:
            resolved["orphan_key"] = old_only[0] if old_only else None
        return resolved

    def _expected_entry_for_row(
        self,
        row: Mapping[str, Any],
        *,
        entry_id: int | None = None,
    ) -> dict[str, Any]:
        return {
            "entry_id": entry_id,
            "part_no": row["part_no"],
            "version": row["version"],
            "partition_date": row["partition_date"],
            "preview_status": row["preview_status"],
            "geometry_hash": row["geometry_hash"],
            "source_batch": row.get("source_batch", ""),
            "row_uid": row_uid(row),
            "entry_state": "live",
        }

    def perform_exchange(
        self,
        batch_id: str,
        *,
        simulate_index_fault: bool = True,
    ) -> dict[str, Any]:
        spec = self.get_spec(batch_id)
        validation = self.validate_batch(batch_id)
        if validation["structural_differences"]:
            boundary_fields = {
                difference["field"]
                for difference in validation["structural_differences"]
                if difference["kind"]
                in (
                    "partition_boundary_check",
                    "missing_boundary_check",
                )
            }
            schema_fields = {
                difference["field"]
                for difference in validation["structural_differences"]
                if difference["kind"]
                not in (
                    "partition_boundary_check",
                    "missing_boundary_check",
                    "duplicate_check_declaration",
                )
            }
            boundary_data_violations = [
                violation
                for violation in validation["data_violations"]
                if violation["field"] == "submitted_date"
                or violation["reason"]
                in (
                    "submitted_date_outside_partition_boundary",
                    "invalid_submitted_date_type",
                    "invalid_submitted_date_format",
                )
            ]
            code = (
                "E_BOUNDARY_VIOLATION"
                if boundary_fields or boundary_data_violations
                else "E_SCHEMA_MISMATCH"
            )
            if schema_fields and not boundary_fields and not boundary_data_violations:
                code = "E_SCHEMA_MISMATCH"
            raise KernelError(
                code,
                f"批次结构校验失败: {batch_id}",
                context={
                    "batch_id": batch_id,
                    "structural_differences": validation[
                        "structural_differences"
                    ],
                },
            )
        if validation["data_violations"]:
            raise KernelError(
                "E_BOUNDARY_VIOLATION",
                f"批次记录越过分区边界: {batch_id}",
                context={
                    "batch_id": batch_id,
                    "data_violations": validation["data_violations"],
                },
            )
        conflicts = self.detect_batch_conflicts(batch_id)
        if conflicts["has_conflicts"]:
            raise KernelError(
                "E_UNIQUE_CONFLICT",
                f"批次存在唯一键冲突: {batch_id}",
                context={
                    "batch_id": batch_id,
                    "conflicts": conflicts["conflicts"],
                    "recommendation": conflicts["recommendation"],
                },
            )

        stage = fetch_stage_catalog(self.connection, batch_id)
        if stage is None:
            raise KernelError(
                "E_BATCH_NOT_STAGED",
                f"批次临时表不存在: {batch_id}",
                context={"batch_id": batch_id},
            )
        old_partition = active_partition_for_date(
            self.connection, spec.target_date
        )
        if old_partition is None:
            raise KernelError(
                "E_PARTITION_NOT_FOUND",
                f"目标分区不存在: {spec.target_date}",
                context={"target_date": spec.target_date},
            )

        old_target_rows = fetch_table_rows(
            self.connection, str(old_partition["table_name"])
        )
        expected_new_rows = normalise_rows(spec.records)
        before_catalog = fetch_all_catalog_rows(self.connection)
        before_index_entries = fetch_index_entries(self.connection)
        before_count = len(before_index_entries)
        fault_keys = self._resolve_fault_keys(spec, old_target_rows)
        duplicate_key = fault_keys.get("duplicate_key")
        missing_key = fault_keys.get("missing_key")
        orphan_key = fault_keys.get("orphan_key")
        backup_table = "backup_" + str(old_partition["table_name"])
        target_table = str(old_partition["table_name"])
        stage_table = str(stage["table_name"])
        unique_index_before = self.capture_index_snapshot(
            "exchange_before"
        )["unique_index_present"]

        operation_log: list[dict[str, Any]] = []
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            self.connection.execute(
                f"ALTER TABLE {quote_ident(target_table)} RENAME TO "
                f"{quote_ident(backup_table)}"
            )
            operation_log.append(
                {
                    "sequence": 1,
                    "operation": "rename_old_partition_to_backup",
                    "from": target_table,
                    "to": backup_table,
                }
            )
            self.connection.execute(
                f"ALTER TABLE {quote_ident(stage_table)} RENAME TO "
                f"{quote_ident(target_table)}"
            )
            operation_log.append(
                {
                    "sequence": 2,
                    "operation": "rename_stage_to_target",
                    "from": stage_table,
                    "to": target_table,
                }
            )
            self.connection.execute(
                """
                UPDATE partition_catalog
                SET table_name = ?, partition_kind = 'backup', state = 'backup'
                WHERE table_name = ?
                """,
                (backup_table, target_table),
            )
            self.connection.execute(
                """
                UPDATE partition_catalog
                SET table_name = ?, partition_date = ?, partition_kind = 'partition',
                    state = 'active'
                WHERE table_name = ?
                """,
                (target_table, spec.target_date, stage_table),
            )
            operation_log.append(
                {
                    "sequence": 3,
                    "operation": "update_partition_catalog",
                    "batch_id": batch_id,
                }
            )

            if simulate_index_fault:
                dropped_indexes = drop_all_preview_indexes(self.connection)
                operation_log.append(
                    {
                        "sequence": 4,
                        "operation": "drop_global_unique_index",
                        "dropped_indexes": dropped_indexes,
                    }
                )
                current_entries = fetch_index_entries(self.connection)
                target_entries = [
                    entry
                    for entry in current_entries
                    if str(entry["partition_date"]) == spec.target_date
                ]
                keep_keys = {
                    key for key in (duplicate_key, orphan_key) if key is not None
                }
                removed_entry_ids: list[int] = []
                kept_stale_entry_ids: list[int] = []
                for entry in target_entries:
                    key = (str(entry["part_no"]), entry["version"])
                    if key in keep_keys:
                        self.connection.execute(
                            "UPDATE preview_index SET entry_state = 'stale' "
                            "WHERE entry_id = ?",
                            (entry["entry_id"],),
                        )
                        kept_stale_entry_ids.append(int(entry["entry_id"]))
                    else:
                        self.connection.execute(
                            "DELETE FROM preview_index WHERE entry_id = ?",
                            (entry["entry_id"],),
                        )
                        removed_entry_ids.append(int(entry["entry_id"]))
                next_id = next_index_entry_id(self.connection)
                inserted_entry_ids: list[int] = []
                omitted_key = missing_key
                for row in expected_new_rows:
                    key = (str(row["part_no"]), row["version"])
                    index_row = {
                        **row_from_mapping(row),
                        "partition_date": spec.target_date,
                        "source_batch": batch_id,
                    }
                    entry = self._expected_entry_for_row(
                        index_row, entry_id=next_id
                    )
                    if key == omitted_key:
                        continue
                    insert_index_entries(self.connection, [entry])
                    inserted_entry_ids.append(next_id)
                    next_id += 1
                operation_log.append(
                    {
                        "sequence": 5,
                        "operation": "partial_global_index_maintenance",
                        "removed_entry_ids": removed_entry_ids,
                        "kept_stale_entry_ids": kept_stale_entry_ids,
                        "inserted_entry_ids": inserted_entry_ids,
                        "missing_key": (
                            None
                            if missing_key is None
                            else {
                                "part_no": missing_key[0],
                                "version": missing_key[1],
                            }
                        ),
                    }
                )
            else:
                drop_all_preview_indexes(self.connection)
                self.connection.execute(
                    "DELETE FROM preview_index WHERE partition_date = ?",
                    (spec.target_date,),
                )
                next_id = next_index_entry_id(self.connection)
                for row in expected_new_rows:
                    index_row = {
                        **row_from_mapping(row),
                        "partition_date": spec.target_date,
                        "source_batch": batch_id,
                    }
                    entry = self._expected_entry_for_row(
                        index_row, entry_id=next_id
                    )
                    insert_index_entries(self.connection, [entry])
                    next_id += 1
                create_unique_index(self.connection)
                operation_log.append(
                    {
                        "sequence": 4,
                        "operation": "healthy_global_index_maintenance",
                    }
                )

            self.connection.execute(f"DROP TABLE {quote_ident(backup_table)}")
            self.connection.execute(
                "DELETE FROM partition_catalog WHERE table_name = ?",
                (backup_table,),
            )
            operation_log.append(
                {
                    "sequence": 6,
                    "operation": "drop_replaced_partition_backup",
                    "table_name": backup_table,
                }
            )
            self.connection.execute("COMMIT")
        except Exception:
            self.connection.execute("ROLLBACK")
            raise

        after_target = active_partition_for_date(
            self.connection, spec.target_date
        )
        after_rows = fetch_table_rows(self.connection, target_table)
        after_index_entries = fetch_index_entries(self.connection)
        after_catalog = fetch_all_catalog_rows(self.connection)
        stage_table_removed = not self._table_exists(stage_table)
        target_catalog_matches = (
            after_target is not None
            and str(after_target["table_name"]) == target_table
            and str(after_target["batch_id"]) == batch_id
            and str(after_target["state"]) == "active"
        )
        rows_match = canonical_json(after_rows) == canonical_json(expected_new_rows)
        old_row_payloads = {
            canonical_json(row_from_mapping(row)) for row in old_target_rows
        }
        new_row_payloads = {
            canonical_json(row_from_mapping(row)) for row in after_rows
        }
        old_rows_absent = not (old_row_payloads & new_row_payloads)
        landed = bool(
            stage_table_removed
            and target_catalog_matches
            and rows_match
            and old_rows_absent
        )
        after_index_snapshot = self.capture_index_snapshot("exchange_after")
        return {
            "batch_id": batch_id,
            "committed": True,
            "simulated_index_fault": simulate_index_fault,
            "transaction": {
                "atomic_for_partition_swap": True,
                "operations": operation_log,
            },
            "partition": {
                "target_date": spec.target_date,
                "target_table": target_table,
                "stage_table_before": stage_table,
                "backup_table_during_swap": backup_table,
                "old_batch_id": old_partition["batch_id"],
                "new_batch_id": batch_id,
                "old_row_count": len(old_target_rows),
                "new_row_count": len(after_rows),
                "expected_new_row_count": len(expected_new_rows),
                "old_rows": old_target_rows,
                "new_rows": after_rows,
                "old_row_digest": digest_value(old_target_rows),
                "new_row_digest": digest_value(after_rows),
                "exchange_landed": landed,
                "landing_checks": {
                    "stage_table_removed": stage_table_removed,
                    "target_catalog_points_to_batch": target_catalog_matches,
                    "target_rows_match_batch": rows_match,
                    "replaced_old_keys_absent": old_rows_absent,
                },
                "catalog_before": before_catalog,
                "catalog_after": after_catalog,
            },
            "global_index": {
                "entry_count_before": before_count,
                "entry_count_after": len(after_index_entries),
                "unique_index_present_before": unique_index_before,
                "unique_index_present_after": after_index_snapshot[
                    "unique_index_present"
                ],
                "fault_plan": {
                    "duplicate_key": (
                        None
                        if duplicate_key is None
                        else {"part_no": duplicate_key[0], "version": duplicate_key[1]}
                    ),
                    "missing_key": (
                        None
                        if missing_key is None
                        else {"part_no": missing_key[0], "version": missing_key[1]}
                    ),
                    "orphan_key": (
                        None
                        if orphan_key is None
                        else {"part_no": orphan_key[0], "version": orphan_key[1]}
                    ),
                },
                "before_entries": before_index_entries,
                "after_entries": after_index_entries,
            },
        }

    def _table_exists(self, table_name: str) -> bool:
        row = self.connection.execute(
            "SELECT 1 AS present FROM sqlite_master "
            "WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        return row is not None

    def detect_index_faults(self, *, phase: str = "after_exchange") -> dict[str, Any]:
        active_rows = fetch_active_rows(self.connection)
        data_groups = rows_by_key(active_rows)
        index_entries = fetch_index_entries(self.connection)
        index_groups: dict[tuple[str, Any], list[dict[str, Any]]] = defaultdict(list)
        for entry in index_entries:
            index_groups[(str(entry["part_no"]), entry["version"])].append(entry)
        indexes = table_indexes(self.connection, "preview_index")
        unique_index_present = any(
            index["name"] == INDEX_NAME and int(index["unique"]) == 1
            for index in indexes
        )
        all_keys = sorted(
            set(data_groups) | set(index_groups),
            key=_key_sort,
        )
        issues: list[dict[str, Any]] = []
        unique_conflicts: list[dict[str, Any]] = []
        missing_entry_count = 0
        extra_entry_count = 0
        stale_entry_count = 0
        for key in all_keys:
            data_rows = data_groups.get(key, [])
            entries = index_groups.get(key, [])
            data_count = len(data_rows)
            entry_count = len(entries)
            if data_count > 1:
                unique_conflicts.append(
                    {
                        "part_no": key[0],
                        "version": key[1],
                        "conflict_type": "active_partition_data_duplicate",
                        "sources": [
                            {
                                "partition_date": row["partition_date"],
                                "source_batch": row["source_batch"],
                                "preview_status": row["preview_status"],
                            }
                            for row in data_rows
                        ],
                        "occurrence_count": data_count,
                    }
                )
            issue_types: list[str] = []
            invalid_entry_ids: list[int] = []
            if data_count == 0 and entry_count > 0:
                issue_types.append("orphan_index_entries")
                invalid_entry_ids = [
                    int(entry["entry_id"]) for entry in entries
                ]
                extra_entry_count += entry_count
            elif data_count == 1 and entry_count == 0:
                issue_types.append("missing_index_entry")
                missing_entry_count += 1
            elif data_count == 1 and entry_count > 1:
                issue_types.append("duplicate_index_entries")
                extra_entry_count += entry_count - 1
                expected_row = data_rows[0]
                expected_uid = row_uid(expected_row)
                matching = [
                    entry
                    for entry in entries
                    if str(entry["row_uid"]) == expected_uid
                    and str(entry["preview_status"])
                    == str(expected_row["preview_status"])
                    and str(entry["geometry_hash"])
                    == str(expected_row["geometry_hash"])
                ]
                invalid_entry_ids = [
                    int(entry["entry_id"])
                    for entry in entries
                    if entry not in matching
                ]
                if len(matching) > 1:
                    invalid_entry_ids = [
                        int(entry["entry_id"]) for entry in matching[1:]
                    ] + [
                        int(entry["entry_id"])
                        for entry in entries
                        if entry not in matching
                    ]
            elif data_count == 1 and entry_count == 1:
                expected_row = data_rows[0]
                entry = entries[0]
                expected = self._expected_entry_for_row(
                    expected_row, entry_id=int(entry["entry_id"])
                )
                comparable_fields = (
                    "part_no",
                    "version",
                    "partition_date",
                    "preview_status",
                    "geometry_hash",
                    "source_batch",
                    "row_uid",
                )
                if any(
                    entry.get(field) != expected.get(field)
                    for field in comparable_fields
                ):
                    issue_types.append("stale_index_metadata")
                    stale_entry_count += 1
                    invalid_entry_ids = [int(entry["entry_id"])]
            if issue_types:
                issues.append(
                    {
                        "part_no": key[0],
                        "version": key[1],
                        "issue_types": issue_types,
                        "authoritative_data_row_count": data_count,
                        "index_entry_count": entry_count,
                        "authoritative_rows": data_rows,
                        "index_entries": entries,
                        "invalid_entry_ids": sorted(set(invalid_entry_ids)),
                        "missing_entry_count": max(0, data_count - entry_count),
                        "extra_entry_count": max(0, entry_count - data_count),
                        "reason": issue_types[0],
                    }
                )
        affected_count = (
            missing_entry_count + extra_entry_count + stale_entry_count
        )
        return {
            "phase": phase,
            "unique_index_present": unique_index_present,
            "index_entry_count": len(index_entries),
            "affected_key_count": len(issues),
            "affected_index_entry_count": affected_count,
            "missing_entry_count": missing_entry_count,
            "extra_entry_count": extra_entry_count,
            "stale_entry_count": stale_entry_count,
            "issues": issues,
            "unique_conflicts": unique_conflicts,
            "healthy": not issues and unique_index_present and not unique_conflicts,
        }

    def rebuild_global_index(self) -> dict[str, Any]:
        before_faults = self.detect_index_faults(phase="before_rebuild")
        before_entries = fetch_index_entries(self.connection)
        active_rows = fetch_active_rows(self.connection)
        expected_entries = expected_index_entries(active_rows, starting_id=1)
        if before_faults["unique_conflicts"]:
            return {
                "rebuilt": False,
                "blocked": True,
                "reason": "authoritative_unique_conflict",
                "before_faults": before_faults,
                "unique_conflicts": before_faults["unique_conflicts"],
                "rebuild_details": [],
                "direct_hit_verified": False,
            }
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            drop_all_preview_indexes(self.connection)
            replace_all_index_entries(self.connection, expected_entries)
            create_unique_index(self.connection)
            self.connection.execute("COMMIT")
        except Exception:
            self.connection.execute("ROLLBACK")
            raise

        after_groups = rows_by_key(active_rows)
        rebuild_details: list[dict[str, Any]] = []
        for issue in before_faults["issues"]:
            key = (issue["part_no"], issue["version"])
            expected_row = after_groups.get(key) or issue["authoritative_rows"]
            after_entry = None
            if expected_row:
                after_entry = self._expected_entry_for_row(expected_row[0])
                matching_entries = [
                    entry
                    for entry in expected_entries
                    if (str(entry["part_no"]), entry["version"]) == key
                ]
                if matching_entries:
                    after_entry = matching_entries[0]
            action = {
                "missing_index_entry": "add_missing_index_entry",
                "duplicate_index_entries": "deduplicate_index_entries",
                "orphan_index_entries": "remove_orphan_index_entry",
                "stale_index_metadata": "refresh_index_metadata",
            }.get(issue["issue_types"][0], "rebuild_index_entry")
            rebuild_details.append(
                {
                    "part_no": issue["part_no"],
                    "version": issue["version"],
                    "issue_types": issue["issue_types"],
                    "action": action,
                    "before_entry_count": issue["index_entry_count"],
                    "before_entry_ids": issue["invalid_entry_ids"],
                    "before_entries": issue["index_entries"],
                    "after_entry_count": (
                        len(after_groups.get(key, []))
                    ),
                    "after_entry": after_entry,
                    "unique_conflict": False,
                }
            )
        direct_hit_failures: list[dict[str, Any]] = []
        direct_hits: list[dict[str, Any]] = []
        for key, rows in sorted(after_groups.items(), key=lambda item: _key_sort(item[0])):
            if len(rows) != 1:
                continue
            expected = row_from_mapping(rows[0])
            lookup = query_by_key(self.connection, key[0], key[1])
            if (
                lookup["row_count"] != 1
                or canonical_json(lookup["rows"][0]) != canonical_json(expected)
            ):
                direct_hit_failures.append(
                    {
                        "part_no": key[0],
                        "version": key[1],
                        "row_count": lookup["row_count"],
                        "reason": "index_rebuild_not_directly_queryable",
                    }
                )
            else:
                direct_hits.append({"part_no": key[0], "version": key[1]})
        after_snapshot = self.capture_index_snapshot("after_rebuild")
        return {
            "rebuilt": True,
            "blocked": False,
            "before_faults": before_faults,
            "affected_key_count": before_faults["affected_key_count"],
            "affected_index_entry_count": before_faults[
                "affected_index_entry_count"
            ],
            "rebuild_details": rebuild_details,
            "unique_conflicts": [],
            "entry_count_before": len(before_entries),
            "entry_count_after": len(expected_entries),
            "unique_index_present_after": after_snapshot[
                "unique_index_present"
            ],
            "direct_hit_verified": not direct_hit_failures,
            "direct_hit_checked_key_count": len(direct_hits)
            + len(direct_hit_failures),
            "direct_hit_failed_keys": direct_hit_failures,
            "after_entries": expected_entries,
        }

    def simulate_failure_rollback(
        self,
        *,
        rollback_db_path: str | Path,
        journal_path: str | Path,
        batch_id: str,
    ) -> dict[str, Any]:
        spec = self.get_spec(batch_id)
        definition = self.target_definition(batch_id)
        rollback_path = Path(rollback_db_path)
        journal_file = Path(journal_path)
        rollback_path.parent.mkdir(parents=True, exist_ok=True)
        journal_file.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = Path(str(rollback_path) + suffix)
            if candidate.exists():
                candidate.unlink()
        rollback_connection = connect(rollback_path)
        self.connection.backup(rollback_connection)
        try:
            target = active_partition_for_date(
                rollback_connection, spec.target_date
            )
            stage = fetch_stage_catalog(rollback_connection, batch_id)
            if target is None or stage is None:
                raise KernelError(
                    "E_PARTITION_NOT_FOUND",
                    "回滚演练缺少目标分区或临时表",
                    context={
                        "target_date": spec.target_date,
                        "batch_id": batch_id,
                    },
                )
            target_table = str(target["table_name"])
            backup_table = "rollback_backup_" + target_table
            stage_table = str(stage["table_name"])
            stage_rows = fetch_table_rows(rollback_connection, stage_table)
            baseline_rows = fetch_table_rows(rollback_connection, target_table)
            baseline_entries = fetch_index_entries(rollback_connection)
            baseline_catalog = fetch_all_catalog_rows(rollback_connection)
            baseline_schema = table_sql(rollback_connection, target_table)
            baseline_unique_index = any(
                index["name"] == INDEX_NAME and int(index["unique"]) == 1
                for index in table_indexes(rollback_connection, "preview_index")
            )
            journal: dict[str, Any] = {
                "schema_version": SCHEMA_VERSION,
                "kernel": KERNEL_NAME,
                "seed": self.seed,
                "batch_id": batch_id,
                "before": {
                    "target_partition": target,
                    "target_table": target_table,
                    "target_rows": baseline_rows,
                    "target_schema_sql": baseline_schema,
                    "stage_table": stage_table,
                    "stage_rows": stage_rows,
                    "index_entries": baseline_entries,
                    "catalog": baseline_catalog,
                    "unique_index_present": baseline_unique_index,
                },
                "operations": [],
                "failure": None,
            }
            self._write_json(journal_file, journal)
            operations = journal["operations"]

            self._append_journal_operation(
                rollback_connection,
                operations,
                {
                    "sequence": 1,
                    "operation": "rename_partition_to_backup",
                    "before": {"table_name": target_table},
                    "after": {"table_name": backup_table},
                },
                lambda: self._rollback_step_rename(
                    rollback_connection, target_table, backup_table
                ),
            )
            self._write_json(journal_file, journal)

            self._append_journal_operation(
                rollback_connection,
                operations,
                {
                    "sequence": 2,
                    "operation": "create_partial_target_and_insert_rows",
                    "inserted_row_count": max(1, len(stage_rows) // 2),
                },
                lambda: self._rollback_step_insert_half(
                    rollback_connection,
                    target_table,
                    definition,
                    stage_rows,
                ),
            )
            self._write_json(journal_file, journal)

            self._append_journal_operation(
                rollback_connection,
                operations,
                {
                    "sequence": 3,
                    "operation": "partial_index_maintenance_then_crash",
                },
                lambda: self._rollback_step_partial_index(
                    rollback_connection,
                    target_table,
                    spec.target_date,
                    batch_id,
                    stage_rows,
                ),
            )
            journal["failure"] = {
                "failed_at_operation": 3,
                "failure_code": "E_SIMULATED_EXCHANGE_CRASH",
                "message": "模拟交换工作进程在分区写入与索引维护之间异常退出",
                "partial_state": {
                    "target_row_count": row_count(
                        rollback_connection, target_table
                    ),
                    "index_entry_count": fetch_index_entry_count(
                        rollback_connection
                    ),
                    "unique_index_present": any(
                        index["name"] == INDEX_NAME
                        and int(index["unique"]) == 1
                        for index in table_indexes(
                            rollback_connection, "preview_index"
                        )
                    ),
                },
            }
            self._write_json(journal_file, journal)

            journal_on_disk = json.loads(journal_file.read_text(encoding="utf-8"))
            before = journal_on_disk["before"]
            self._restore_from_journal(
                rollback_connection,
                before,
                backup_table=backup_table,
                target_table=target_table,
            )
            after_rows = fetch_table_rows(rollback_connection, target_table)
            after_entries = fetch_index_entries(rollback_connection)
            after_catalog = fetch_all_catalog_rows(rollback_connection)
            after_schema = table_sql(rollback_connection, target_table)
            unique_index_restored = any(
                index["name"] == INDEX_NAME and int(index["unique"]) == 1
                for index in table_indexes(rollback_connection, "preview_index")
            )
            row_differences = self._diff_partition_rows(
                before["target_rows"], after_rows
            )
            index_differences = self._diff_index_entries(
                before["index_entries"], after_entries
            )
            catalog_differences = self._diff_catalog(
                before["catalog"], after_catalog
            )
            schema_match = (
                before["target_schema_sql"].strip()
                == after_schema.strip()
            )
            restored = not (
                row_differences
                or index_differences
                or catalog_differences
                or not unique_index_restored
                or not schema_match
            )
            result = {
                "simulated_failure": journal_on_disk["failure"],
                "transaction_log": str(journal_file),
                "rollback_database": str(rollback_path),
                "restore_strategy": "journal_before_image_compensation",
                "restored": restored,
                "verification": {
                    "partition_row_count_before": len(before["target_rows"]),
                    "partition_row_count_after": len(after_rows),
                    "index_entry_count_before": len(before["index_entries"]),
                    "index_entry_count_after": len(after_entries),
                    "catalog_entry_count_before": len(before["catalog"]),
                    "catalog_entry_count_after": len(after_catalog),
                    "partition_rows_identical": not row_differences,
                    "index_entries_identical": not index_differences,
                    "catalog_identical": not catalog_differences,
                    "schema_identical": schema_match,
                    "unique_index_restored": unique_index_restored,
                    "partition_rows_sha256": digest_value(after_rows),
                    "index_entries_sha256": digest_value(after_entries),
                },
                "unrestored_entries": (
                    row_differences
                    + index_differences
                    + catalog_differences
                ),
                "unrestored_row_entries": row_differences,
                "unrestored_index_entries": index_differences,
                "unrestored_catalog_entries": catalog_differences,
                "recovery_conclusion": (
                    "分区、全局索引与目录元数据已逐条恢复到交换前状态"
                    if restored
                    else "回滚后仍有条目不一致，见 unrestored_entries"
                ),
            }
            return result
        finally:
            rollback_connection.close()

    def _append_journal_operation(
        self,
        connection: sqlite3.Connection,
        operations: list[dict[str, Any]],
        operation: dict[str, Any],
        action: Any,
    ) -> None:
        connection.execute("BEGIN IMMEDIATE")
        try:
            action()
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise
        operations.append(operation)

    def _rollback_step_rename(
        self,
        connection: sqlite3.Connection,
        target_table: str,
        backup_table: str,
    ) -> None:
        connection.execute(
            f"ALTER TABLE {quote_ident(target_table)} RENAME TO "
            f"{quote_ident(backup_table)}"
        )
        connection.execute(
            """
            UPDATE partition_catalog
            SET table_name = ?, partition_kind = 'backup',
                state = 'partial_backup'
            WHERE table_name = ?
            """,
            (backup_table, target_table),
        )

    def _rollback_step_insert_half(
        self,
        connection: sqlite3.Connection,
        target_table: str,
        definition: Any,
        stage_rows: Sequence[Mapping[str, Any]],
    ) -> None:
        connection.execute(
            create_partition_sql(target_table, definition, "exact")
        )
        for row in stage_rows[: max(1, len(stage_rows) // 2)]:
            mapping = row_from_mapping(row)
            connection.execute(
                f"INSERT INTO {quote_ident(target_table)} "
                "(part_no, version, preview_status, geometry_hash, submitted_date) "
                "VALUES (?, ?, ?, ?, ?)",
                tuple(mapping[field] for field in ROW_FIELDS),
            )

    def _rollback_step_partial_index(
        self,
        connection: sqlite3.Connection,
        target_table: str,
        target_date: str,
        batch_id: str,
        stage_rows: Sequence[Mapping[str, Any]],
    ) -> None:
        drop_all_preview_indexes(connection)
        connection.execute(
            "DELETE FROM preview_index WHERE partition_date = ?",
            (target_date,),
        )
        partial_rows = stage_rows[: max(1, len(stage_rows) // 2)]
        next_id = next_index_entry_id(connection)
        for row in partial_rows:
            enriched = dict(row)
            enriched["partition_date"] = target_date
            enriched["source_batch"] = batch_id
            entry = self._expected_entry_for_row(enriched, entry_id=next_id)
            insert_index_entries(connection, [entry])
            next_id += 1

    def _restore_from_journal(
        self,
        connection: sqlite3.Connection,
        before: Mapping[str, Any],
        *,
        backup_table: str,
        target_table: str,
    ) -> None:
        connection.execute("BEGIN IMMEDIATE")
        try:
            if self._table_exists_in(connection, target_table):
                connection.execute(f"DROP TABLE {quote_ident(target_table)}")
            if self._table_exists_in(connection, backup_table):
                connection.execute(
                    f"ALTER TABLE {quote_ident(backup_table)} RENAME TO "
                    f"{quote_ident(target_table)}"
                )
            drop_all_preview_indexes(connection)
            connection.execute("DELETE FROM preview_index")
            insert_index_entries(connection, before["index_entries"])
            create_unique_index(connection)
            connection.execute("DELETE FROM partition_catalog")
            for row in before["catalog"]:
                connection.execute(
                    """
                    INSERT INTO partition_catalog
                      (table_name, partition_date, partition_kind, batch_id,
                       start_date, end_date, state, schema_variant,
                       schema_signature, description)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["table_name"],
                        row["partition_date"],
                        row["partition_kind"],
                        row["batch_id"],
                        row["start_date"],
                        row["end_date"],
                        row["state"],
                        row["schema_variant"],
                        row["schema_signature"],
                        row["description"],
                    ),
                )
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise

    def _table_exists_in(
        self,
        connection: sqlite3.Connection,
        table_name: str,
    ) -> bool:
        row = connection.execute(
            "SELECT 1 AS present FROM sqlite_master "
            "WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        return row is not None

    def _diff_partition_rows(
        self,
        before_rows: Sequence[Mapping[str, Any]],
        after_rows: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        before_groups = rows_by_key([row_from_mapping(row) for row in before_rows])
        after_groups = rows_by_key([row_from_mapping(row) for row in after_rows])
        differences: list[dict[str, Any]] = []
        for key in sorted(set(before_groups) | set(after_groups), key=_key_sort):
            before_group = normalise_rows(before_groups.get(key, []))
            after_group = normalise_rows(after_groups.get(key, []))
            if canonical_json(before_group) == canonical_json(after_group):
                continue
            if not after_group:
                reason = "missing_after_rollback"
            elif not before_group:
                reason = "extra_after_rollback"
            else:
                reason = "row_content_differs_after_rollback"
            differences.append(
                {
                    "entry_type": "partition_row",
                    "part_no": key[0],
                    "version": key[1],
                    "difference_reason": reason,
                    "before_rows": before_group,
                    "after_rows": after_group,
                }
            )
        return differences

    def _diff_index_entries(
        self,
        before_entries: Sequence[Mapping[str, Any]],
        after_entries: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        before_by_id = {
            int(entry["entry_id"]): {field: entry.get(field) for field in INDEX_FIELDS}
            for entry in before_entries
        }
        after_by_id = {
            int(entry["entry_id"]): {field: entry.get(field) for field in INDEX_FIELDS}
            for entry in after_entries
        }
        differences: list[dict[str, Any]] = []
        for entry_id in sorted(set(before_by_id) | set(after_by_id)):
            before_entry = before_by_id.get(entry_id)
            after_entry = after_by_id.get(entry_id)
            if before_entry == after_entry:
                continue
            if after_entry is None:
                reason = "missing_index_entry_after_rollback"
            elif before_entry is None:
                reason = "extra_index_entry_after_rollback"
            else:
                reason = "index_entry_content_differs_after_rollback"
            source = before_entry or after_entry or {}
            differences.append(
                {
                    "entry_type": "global_index_entry",
                    "entry_id": entry_id,
                    "part_no": source.get("part_no"),
                    "version": source.get("version"),
                    "difference_reason": reason,
                    "before_entry": before_entry,
                    "after_entry": after_entry,
                }
            )
        return differences

    def _diff_catalog(
        self,
        before_catalog: Sequence[Mapping[str, Any]],
        after_catalog: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        before_by_name = {
            str(row["table_name"]): dict(row) for row in before_catalog
        }
        after_by_name = {
            str(row["table_name"]): dict(row) for row in after_catalog
        }
        differences: list[dict[str, Any]] = []
        for table_name in sorted(set(before_by_name) | set(after_by_name)):
            before_row = before_by_name.get(table_name)
            after_row = after_by_name.get(table_name)
            if before_row == after_row:
                continue
            if after_row is None:
                reason = "missing_catalog_entry_after_rollback"
            elif before_row is None:
                reason = "extra_catalog_entry_after_rollback"
            else:
                reason = "catalog_entry_content_differs_after_rollback"
            source = before_row or after_row or {}
            differences.append(
                {
                    "entry_type": "partition_catalog_entry",
                    "table_name": table_name,
                    "part_no": None,
                    "version": None,
                    "difference_reason": reason,
                    "before_entry": before_row,
                    "after_entry": after_row,
                }
            )
        return differences

    def _write_json(self, path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(pretty_json(payload) + "\n", encoding="utf-8")
