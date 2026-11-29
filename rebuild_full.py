#!/usr/bin/env python3
"""Independent full rebuild and comparison entry point.

This implementation deliberately does not import the incremental pipeline.
It re-reads the raw event stream, declarations, and reconnect events, derives
the complete version history in memory, and compares that baseline with the
SQLite database key by key and version by version.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import sys
from collections import OrderedDict, defaultdict
from pathlib import Path
from typing import Any, Iterable


ALIASES = {
    "c": "C",
    "degc": "C",
    "degreec": "C",
    "celsius": "C",
    "摄氏度": "C",
    "kpa": "kPa",
    "千帕": "kPa",
    "mv": "mV",
    "millivolt": "mV",
    "毫伏": "mV",
    "mm": "mm",
    "millimeter": "mm",
    "毫米": "mm",
}


def stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def unit_for(raw_unit: str, declared_unit: str) -> str:
    token = raw_unit.strip().lower().replace(" ", "").replace("_", "")
    candidate = ALIASES.get(token, raw_unit.strip())
    if candidate.lower() != declared_unit.lower():
        raise ValueError(f"unit {raw_unit!r} is not compatible with {declared_unit!r}")
    return declared_unit


def version_key(instrument_id: str, tick: int) -> str:
    return stable_json([instrument_id, tick])


def duplicate_key(
    scheme: str, instrument_id: str, gateway_id: str, tick: int
) -> str:
    key = {
        "instrument_id": instrument_id,
        "measurement_tick": tick,
        "scheme": scheme,
    }
    if scheme == "A":
        key["gateway_id"] = gateway_id
    return stable_json(key)


def read_declarations(path: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for item in read_json(path):
        result[str(item["instrument_id"])] = {
            "instrument_id": str(item["instrument_id"]),
            "canonical_unit": str(item["canonical_unit"]),
            "dedup_scheme": str(item["dedup_scheme"]).upper(),
            "late_window_ticks": int(item["late_window_ticks"]),
        }
    return result


def read_reconnects(path: Path) -> list[dict[str, Any]]:
    events = read_json(path)
    for event in events:
        event["after_arrival_seq"] = int(event["after_arrival_seq"])
        event["gap_ticks"] = int(event["gap_ticks"])
    return sorted(events, key=lambda event: event["after_arrival_seq"])


def logical_tick(arrival_seq: int, reconnects: list[dict[str, Any]]) -> int:
    elapsed_gap = 0
    for event in reconnects:
        if event["after_arrival_seq"] < arrival_seq:
            elapsed_gap += event["gap_ticks"]
    return arrival_seq + elapsed_gap


def build_baseline(
    records: list[dict[str, Any]],
    declarations: dict[str, dict[str, Any]],
    reconnects: list[dict[str, Any]],
) -> dict[str, Any]:
    ordered = sorted(records, key=lambda row: int(row["arrival_seq"]))
    seen_arrivals: set[int] = set()
    versions_by_key: dict[str, list[dict[str, Any]]] = defaultdict(list)
    accepted_dedup: dict[str, dict[str, Any]] = {}
    all_versions: list[dict[str, Any]] = []
    isolations: list[dict[str, Any]] = []

    for source_record in ordered:
        arrival_seq = int(source_record["arrival_seq"])
        if arrival_seq in seen_arrivals:
            raise ValueError(f"duplicate arrival_seq: {arrival_seq}")
        seen_arrivals.add(arrival_seq)

        instrument_id = str(source_record["instrument_id"])
        if instrument_id not in declarations:
            raise ValueError(f"undeclared instrument: {instrument_id}")
        declaration = declarations[instrument_id]
        gateway_id = str(source_record["gateway_id"])
        tick = int(source_record["measurement_tick"])
        raw_unit = str(source_record["unit"])
        normalized_unit = unit_for(raw_unit, declaration["canonical_unit"])
        raw_value = source_record.get("measurement_value")
        value = None if raw_value is None else float(raw_value)
        vkey = version_key(instrument_id, tick)
        dkey = duplicate_key(
            declaration["dedup_scheme"], instrument_id, gateway_id, tick
        )
        logical = logical_tick(arrival_seq, reconnects)
        late = logical - tick
        window = declaration["late_window_ticks"]
        boundary = late == window
        prior_versions = versions_by_key[vkey]
        previous_arrival = (
            prior_versions[-1]["arrival_seq"] if prior_versions else None
        )
        prior_visible = next(
            (
                version
                for version in reversed(prior_versions)
                if version["is_visible_candidate"]
            ),
            None,
        )

        if late > window:
            decision = "isolated"
            over = late - window
            visible_candidate = False
            merged_into = None
            merged_into_arrival = None
            basis_kind = "over_window"
        else:
            over = 0
            visible_candidate = True
            duplicate_target = accepted_dedup.get(dkey)
            if duplicate_target is None:
                decision = "accepted"
                merged_into = None
                merged_into_arrival = None
                basis_kind = "boundary_accept" if boundary else "accept"
            else:
                decision = "merged_redundant"
                merged_into = duplicate_target["version_id"]
                merged_into_arrival = duplicate_target["arrival_seq"]
                basis_kind = "boundary_merge" if boundary else "merge"

        version = {
            "version_id": len(all_versions) + 1,
            "arrival_seq": arrival_seq,
            "batch_id": str(source_record["batch_id"]),
            "version_key": vkey,
            "version_seq": len(prior_versions) + 1,
            "instrument_id": instrument_id,
            "gateway_id": gateway_id,
            "measurement_tick": tick,
            "logical_arrival_tick": logical,
            "late_ticks": late,
            "dedup_scheme": declaration["dedup_scheme"],
            "dedup_key_normalized": dkey,
            "decision": decision,
            "is_visible_candidate": 1 if visible_candidate else 0,
            "measurement_value": value,
            "raw_unit": raw_unit,
            "unit": normalized_unit,
            "original_arrival_seq": source_record.get("original_arrival_seq"),
            "source_type": source_record.get("source_type"),
            "previous_version_id": (
                prior_versions[-1]["version_id"] if prior_versions else None
            ),
            "previous_version_arrival_seq": previous_arrival,
            "previous_visible_version_id": (
                prior_visible["version_id"] if prior_visible else None
            ),
            "previous_visible_arrival_seq": (
                prior_visible["arrival_seq"] if prior_visible else None
            ),
            "merged_into_version_id": merged_into,
            "merged_into_arrival_seq": merged_into_arrival,
            "over_window_ticks": over,
            "is_boundary": 1 if boundary else 0,
            "basis_kind": basis_kind,
        }
        versions_by_key[vkey].append(version)
        all_versions.append(version)
        if visible_candidate:
            accepted_dedup[dkey] = version
        if decision == "isolated":
            isolations.append(
                {
                    "arrival_seq": arrival_seq,
                    "version_id": version["version_id"],
                    "batch_id": version["batch_id"],
                    "instrument_id": instrument_id,
                    "measurement_tick": tick,
                    "gateway_id": gateway_id,
                    "logical_arrival_tick": logical,
                    "late_ticks": late,
                    "window_ticks": window,
                    "over_window_ticks": over,
                }
            )

    visible: dict[str, dict[str, Any]] = {}
    field_provenance: dict[str, dict[str, dict[str, Any]]] = {}
    for vkey, versions in versions_by_key.items():
        candidates = [
            version for version in versions if version["is_visible_candidate"]
        ]
        if not candidates:
            continue
        first = candidates[0]
        primary = candidates[-1]
        value_source = next(
            (
                version
                for version in reversed(candidates)
                if version["measurement_value"] is not None
            ),
            None,
        )
        unit_source = next(
            (
                version
                for version in reversed(candidates)
                if version["unit"] is not None
            ),
            None,
        )
        value_version = value_source or primary
        unit_version = unit_source or primary
        owning = value_version
        visible[vkey] = {
            "version_key": vkey,
            "instrument_id": primary["instrument_id"],
            "measurement_tick": primary["measurement_tick"],
            "gateway_id": owning["gateway_id"],
            "measurement_value": (
                value_source["measurement_value"] if value_source else None
            ),
            "measurement_unit": unit_source["unit"] if unit_source else None,
            "batch_id": owning["batch_id"],
            "value_source_version_id": (
                value_source["version_id"] if value_source else None
            ),
            "value_source_batch_id": (
                value_source["batch_id"] if value_source else None
            ),
            "unit_source_version_id": (
                unit_source["version_id"] if unit_source else None
            ),
            "unit_source_batch_id": (
                unit_source["batch_id"] if unit_source else None
            ),
            "source_version_id": primary["version_id"],
            "source_arrival_seq": primary["arrival_seq"],
            "source_logical_arrival_tick": primary["logical_arrival_tick"],
        }
        field_provenance[vkey] = {
            "instrument_id": {
                "field_value": primary["instrument_id"],
                "source_version_id": first["version_id"],
                "source_batch_id": first["batch_id"],
                "source_arrival_seq": first["arrival_seq"],
                "source_logical_arrival_tick": first["logical_arrival_tick"],
            },
            "measurement_tick": {
                "field_value": str(primary["measurement_tick"]),
                "source_version_id": first["version_id"],
                "source_batch_id": first["batch_id"],
                "source_arrival_seq": first["arrival_seq"],
                "source_logical_arrival_tick": first["logical_arrival_tick"],
            },
            "gateway_id": {
                "field_value": owning["gateway_id"],
                "source_version_id": owning["version_id"],
                "source_batch_id": owning["batch_id"],
                "source_arrival_seq": owning["arrival_seq"],
                "source_logical_arrival_tick": owning["logical_arrival_tick"],
            },
            "measurement_value": {
                "field_value": (
                    str(value_source["measurement_value"])
                    if value_source
                    else None
                ),
                "source_version_id": value_version["version_id"],
                "source_batch_id": value_version["batch_id"],
                "source_arrival_seq": value_version["arrival_seq"],
                "source_logical_arrival_tick": value_version[
                    "logical_arrival_tick"
                ],
            },
            "unit": {
                "field_value": unit_source["unit"] if unit_source else None,
                "source_version_id": unit_version["version_id"],
                "source_batch_id": unit_version["batch_id"],
                "source_arrival_seq": unit_version["arrival_seq"],
                "source_logical_arrival_tick": unit_version["logical_arrival_tick"],
            },
            "batch_id": {
                "field_value": owning["batch_id"],
                "source_version_id": owning["version_id"],
                "source_batch_id": owning["batch_id"],
                "source_arrival_seq": owning["arrival_seq"],
                "source_logical_arrival_tick": owning["logical_arrival_tick"],
            },
        }

    metrics = calculate_metrics(all_versions, visible)
    return {
        "records": ordered,
        "versions": all_versions,
        "versions_by_key": versions_by_key,
        "visible": visible,
        "field_provenance": field_provenance,
        "isolations": isolations,
        "metrics": metrics,
    }


def calculate_metrics(
    versions: list[dict[str, Any]], visible: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    key_groups: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for version in versions:
        key_groups[
            (version["instrument_id"], version["measurement_tick"])
        ].append(version)

    key_metrics: dict[tuple[str, int], dict[str, Any]] = {}
    instrument_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for (instrument_id, tick), group in key_groups.items():
        vkey = version_key(instrument_id, tick)
        observed = len(group)
        accepted = sum(1 for row in group if row["decision"] == "accepted")
        merged = sum(
            1 for row in group if row["decision"] == "merged_redundant"
        )
        isolated = sum(1 for row in group if row["decision"] == "isolated")
        visible_count = 1 if vkey in visible else 0
        metric = {
            "instrument_id": instrument_id,
            "measurement_tick": tick,
            "version_key": vkey,
            "observed_count": observed,
            "accepted_count": accepted,
            "merged_count": merged,
            "isolated_count": isolated,
            "visible_count": visible_count,
            "completeness_ratio": float(visible_count),
            "retention_ratio": (accepted + merged) / observed,
            "duplicate_rate": merged / observed,
            "late_isolation_rate": isolated / observed,
        }
        key_metrics[(instrument_id, tick)] = metric
        instrument_groups[instrument_id].append(metric)

    instrument_metrics: dict[str, dict[str, Any]] = {}
    for instrument_id, rows in instrument_groups.items():
        observed_keys = len(rows)
        visible_keys = sum(row["visible_count"] for row in rows)
        observed_records = sum(row["observed_count"] for row in rows)
        accepted = sum(row["accepted_count"] for row in rows)
        merged = sum(row["merged_count"] for row in rows)
        isolated = sum(row["isolated_count"] for row in rows)
        instrument_metrics[instrument_id] = {
            "instrument_id": instrument_id,
            "observed_key_count": observed_keys,
            "visible_key_count": visible_keys,
            "observed_record_count": observed_records,
            "accepted_count": accepted,
            "merged_count": merged,
            "isolated_count": isolated,
            "completeness_rate": visible_keys / observed_keys,
            "duplicate_rate": merged / observed_records,
            "late_isolation_rate": isolated / observed_records,
        }
    return {
        "keys": key_metrics,
        "instruments": instrument_metrics,
    }


def comparable(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 12)
    return value


def differs(left: Any, right: Any) -> bool:
    if isinstance(left, float) or isinstance(right, float):
        if left is None or right is None:
            return left is not right
        return not math.isclose(
            float(left), float(right), rel_tol=1e-12, abs_tol=1e-12
        )
    return left != right


def compare_mapping(
    *,
    expected: dict[Any, dict[str, Any]],
    actual: dict[Any, dict[str, Any]],
    fields: list[str],
    kind: str,
    mismatch_limit: int,
) -> tuple[list[dict[str, Any]], int]:
    mismatches: list[dict[str, Any]] = []
    mismatch_count = 0
    for key in sorted(set(expected) | set(actual), key=str):
        expected_row = expected.get(key)
        actual_row = actual.get(key)
        if expected_row is None:
            mismatch_count += 1
            if len(mismatches) < mismatch_limit:
                mismatches.append(
                    {
                        "kind": kind,
                        "key": key,
                        "difference": "unexpected_in_database",
                        "expected": None,
                        "actual": actual_row,
                    }
                )
            continue
        if actual_row is None:
            mismatch_count += 1
            if len(mismatches) < mismatch_limit:
                mismatches.append(
                    {
                        "kind": kind,
                        "key": key,
                        "difference": "missing_in_database",
                        "expected": expected_row,
                        "actual": None,
                    }
                )
            continue
        changed_fields = [
            field
            for field in fields
            if differs(expected_row.get(field), actual_row.get(field))
        ]
        if changed_fields:
            mismatch_count += 1
            if len(mismatches) < mismatch_limit:
                mismatches.append(
                    {
                        "kind": kind,
                        "key": key,
                        "difference": changed_fields,
                        "expected": {
                            field: expected_row.get(field) for field in fields
                        },
                        "actual": {
                            field: actual_row.get(field) for field in fields
                        },
                    }
                )
    return mismatches, mismatch_count


def connect_readonly(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path.resolve()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=30.0)
    connection.row_factory = sqlite3.Row
    return connection


def rows_as_dict(
    connection: sqlite3.Connection, sql: str
) -> list[dict[str, Any]]:
    return [
        {key: row[key] for key in row.keys()}
        for row in connection.execute(sql).fetchall()
    ]


def compare_database(
    db_path: Path,
    baseline: dict[str, Any],
    *,
    mismatch_limit: int = 100,
) -> dict[str, Any]:
    if not db_path.exists():
        raise FileNotFoundError(f"database not found: {db_path}")
    connection = connect_readonly(db_path)
    try:
        table_names = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        required = {
            "arrivals",
            "record_versions",
            "visible_measurements",
            "visible_field_provenance",
            "late_isolations",
            "key_metrics",
            "instrument_metrics",
            "batches",
        }
        missing_tables = sorted(required - table_names)
        if missing_tables:
            return {
                "ok": False,
                "difference_count": len(missing_tables),
                "missing_tables": missing_tables,
                "visible_mismatches": [],
                "field_provenance_mismatches": [],
                "version_mismatches": [],
                "arrival_mismatches": [],
                "isolation_mismatches": [],
                "metric_mismatches": [],
                "batch_mismatches": [],
            }

        arrival_rows = rows_as_dict(
            connection,
            """
            SELECT
                a.arrival_seq, a.batch_id, a.instrument_id, a.gateway_id,
                a.measurement_tick, a.measurement_value, a.raw_unit,
                a.normalized_unit, a.logical_arrival_tick, a.late_ticks,
                a.dedup_scheme, a.dedup_key_normalized, a.version_key,
                a.decision, a.is_boundary, a.over_window_ticks
            FROM arrivals AS a
            ORDER BY a.arrival_seq
            """,
        )
        version_rows = rows_as_dict(
            connection,
            """
            SELECT *
            FROM record_versions
            ORDER BY arrival_seq
            """,
        )
        visible_rows = rows_as_dict(
            connection,
            "SELECT * FROM visible_measurements",
        )
        provenance_rows = rows_as_dict(
            connection,
            "SELECT * FROM visible_field_provenance",
        )
        isolation_rows = rows_as_dict(
            connection,
            "SELECT * FROM late_isolations ORDER BY arrival_seq",
        )
        key_metric_rows = rows_as_dict(
            connection,
            "SELECT * FROM key_metrics",
        )
        instrument_metric_rows = rows_as_dict(
            connection,
            "SELECT * FROM instrument_metrics",
        )
        batch_rows = rows_as_dict(
            connection,
            "SELECT * FROM batches ORDER BY first_arrival_seq",
        )
        connection.close()
    except Exception:
        connection.close()
        raise

    expected_arrivals = {
        int(version["arrival_seq"]): {
            "arrival_seq": version["arrival_seq"],
            "batch_id": version["batch_id"],
            "instrument_id": version["instrument_id"],
            "gateway_id": version["gateway_id"],
            "measurement_tick": version["measurement_tick"],
            "measurement_value": version["measurement_value"],
            "raw_unit": version["raw_unit"],
            "normalized_unit": version["unit"],
            "logical_arrival_tick": version["logical_arrival_tick"],
            "late_ticks": version["late_ticks"],
            "dedup_scheme": version["dedup_scheme"],
            "dedup_key_normalized": version["dedup_key_normalized"],
            "version_key": version["version_key"],
            "decision": version["decision"],
            "is_boundary": version["is_boundary"],
            "over_window_ticks": version["over_window_ticks"],
        }
        for version in baseline["versions"]
    }
    actual_arrivals = {
        int(row["arrival_seq"]): row for row in arrival_rows
    }
    arrival_mismatches, arrival_mismatch_count = compare_mapping(
        expected=expected_arrivals,
        actual=actual_arrivals,
        fields=[
            "batch_id",
            "instrument_id",
            "gateway_id",
            "measurement_tick",
            "measurement_value",
            "raw_unit",
            "normalized_unit",
            "logical_arrival_tick",
            "late_ticks",
            "dedup_scheme",
            "dedup_key_normalized",
            "version_key",
            "decision",
            "is_boundary",
            "over_window_ticks",
        ],
        kind="arrival",
        mismatch_limit=mismatch_limit,
    )

    actual_version_by_arrival = {
        int(row["arrival_seq"]): row for row in version_rows
    }
    arrival_to_actual_version = {
        int(row["arrival_seq"]): int(row["version_id"])
        for row in version_rows
    }
    version_id_to_arrival = {
        int(row["version_id"]): int(row["arrival_seq"])
        for row in version_rows
    }
    expected_versions: dict[int, dict[str, Any]] = {}
    for version in baseline["versions"]:
        expected_versions[int(version["arrival_seq"])] = {
            "version_key": version["version_key"],
            "version_seq": version["version_seq"],
            "instrument_id": version["instrument_id"],
            "gateway_id": version["gateway_id"],
            "measurement_tick": version["measurement_tick"],
            "logical_arrival_tick": version["logical_arrival_tick"],
            "late_ticks": version["late_ticks"],
            "dedup_scheme": version["dedup_scheme"],
            "dedup_key_normalized": version["dedup_key_normalized"],
            "decision": version["decision"],
            "is_visible_candidate": version["is_visible_candidate"],
            "measurement_value": version["measurement_value"],
            "raw_unit": version["raw_unit"],
            "unit": version["unit"],
            "previous_version_id": version["previous_version_arrival_seq"],
            "previous_visible_version_id": version[
                "previous_visible_arrival_seq"
            ],
            "merged_into_version_id": version["merged_into_arrival_seq"],
            "over_window_ticks": version["over_window_ticks"],
        }
    actual_versions: dict[int, dict[str, Any]] = {}
    for row in version_rows:
        mapped = dict(row)
        mapped["previous_version_id"] = version_id_to_arrival.get(
            row["previous_version_id"]
        )
        mapped["previous_visible_version_id"] = version_id_to_arrival.get(
            row["previous_visible_version_id"]
        )
        mapped["merged_into_version_id"] = version_id_to_arrival.get(
            row["merged_into_version_id"]
        )
        actual_versions[int(row["arrival_seq"])] = mapped
    version_mismatches, version_mismatch_count = compare_mapping(
        expected=expected_versions,
        actual=actual_versions,
        fields=[
            "version_key",
            "version_seq",
            "instrument_id",
            "gateway_id",
            "measurement_tick",
            "logical_arrival_tick",
            "late_ticks",
            "dedup_scheme",
            "dedup_key_normalized",
            "decision",
            "is_visible_candidate",
            "measurement_value",
            "raw_unit",
            "unit",
            "previous_version_id",
            "previous_visible_version_id",
            "merged_into_version_id",
            "over_window_ticks",
        ],
        kind="version",
        mismatch_limit=mismatch_limit,
    )

    expected_visible: dict[str, dict[str, Any]] = {}
    for key, row in baseline["visible"].items():
        mapped = dict(row)
        mapped["value_source_version_id"] = next(
            (
                version["arrival_seq"]
                for version in baseline["versions"]
                if version["version_id"] == row["value_source_version_id"]
            ),
            None,
        )
        mapped["unit_source_version_id"] = next(
            (
                version["arrival_seq"]
                for version in baseline["versions"]
                if version["version_id"] == row["unit_source_version_id"]
            ),
            None,
        )
        mapped["source_version_id"] = next(
            (
                version["arrival_seq"]
                for version in baseline["versions"]
                if version["version_id"] == row["source_version_id"]
            ),
            None,
        )
        expected_visible[key] = mapped
    actual_visible: dict[str, dict[str, Any]] = {}
    for row in visible_rows:
        mapped = dict(row)
        mapped["value_source_version_id"] = version_id_to_arrival.get(
            row["value_source_version_id"]
        )
        mapped["unit_source_version_id"] = version_id_to_arrival.get(
            row["unit_source_version_id"]
        )
        mapped["source_version_id"] = version_id_to_arrival.get(
            row["source_version_id"]
        )
        actual_visible[row["version_key"]] = mapped
    visible_mismatches, visible_mismatch_count = compare_mapping(
        expected=expected_visible,
        actual=actual_visible,
        fields=[
            "instrument_id",
            "measurement_tick",
            "gateway_id",
            "measurement_value",
            "measurement_unit",
            "batch_id",
            "value_source_version_id",
            "value_source_batch_id",
            "unit_source_version_id",
            "unit_source_batch_id",
            "source_version_id",
            "source_arrival_seq",
            "source_logical_arrival_tick",
        ],
        kind="visible",
        mismatch_limit=mismatch_limit,
    )

    expected_version_ids = {
        version["version_id"]: version["arrival_seq"]
        for version in baseline["versions"]
    }
    expected_provenance: dict[tuple[str, str], dict[str, Any]] = {}
    for vkey, fields in baseline["field_provenance"].items():
        for field_name, field in fields.items():
            mapped = dict(field)
            mapped["source_version_id"] = expected_version_ids.get(
                field["source_version_id"]
            )
            expected_provenance[(vkey, field_name)] = mapped
    actual_provenance: dict[tuple[str, str], dict[str, Any]] = {}
    for row in provenance_rows:
        mapped = dict(row)
        mapped["source_version_id"] = version_id_to_arrival.get(
            row["source_version_id"]
        )
        actual_provenance[(row["version_key"], row["field_name"])] = mapped
    provenance_mismatches, provenance_mismatch_count = compare_mapping(
        expected=expected_provenance,
        actual=actual_provenance,
        fields=[
            "field_value",
            "source_version_id",
            "source_batch_id",
            "source_arrival_seq",
            "source_logical_arrival_tick",
        ],
        kind="field_provenance",
        mismatch_limit=mismatch_limit,
    )

    expected_isolations = {
        int(row["arrival_seq"]): row for row in baseline["isolations"]
    }
    actual_isolations = {
        int(row["arrival_seq"]): row for row in isolation_rows
    }
    isolation_mismatches, isolation_mismatch_count = compare_mapping(
        expected=expected_isolations,
        actual=actual_isolations,
        fields=[
            "batch_id",
            "instrument_id",
            "measurement_tick",
            "gateway_id",
            "logical_arrival_tick",
            "late_ticks",
            "window_ticks",
            "over_window_ticks",
        ],
        kind="isolation",
        mismatch_limit=mismatch_limit,
    )

    expected_key_metrics = baseline["metrics"]["keys"]
    actual_key_metrics = {
        (row["instrument_id"], int(row["measurement_tick"])): row
        for row in key_metric_rows
    }
    metric_mismatches, metric_mismatch_count = compare_mapping(
        expected=expected_key_metrics,
        actual=actual_key_metrics,
        fields=[
            "version_key",
            "observed_count",
            "accepted_count",
            "merged_count",
            "isolated_count",
            "visible_count",
            "completeness_ratio",
            "retention_ratio",
            "duplicate_rate",
            "late_isolation_rate",
        ],
        kind="key_metric",
        mismatch_limit=mismatch_limit,
    )
    instrument_mismatches, instrument_mismatch_count = compare_mapping(
        expected=baseline["metrics"]["instruments"],
        actual={
            row["instrument_id"]: row for row in instrument_metric_rows
        },
        fields=[
            "observed_key_count",
            "visible_key_count",
            "observed_record_count",
            "accepted_count",
            "merged_count",
            "isolated_count",
            "completeness_rate",
            "duplicate_rate",
            "late_isolation_rate",
        ],
        kind="instrument_metric",
        mismatch_limit=mismatch_limit,
    )
    metric_mismatches.extend(instrument_mismatches)
    metric_mismatch_count += instrument_mismatch_count

    batch_mismatches: list[dict[str, Any]] = []
    batch_mismatch_count = 0
    records_by_batch: "OrderedDict[str, list[dict[str, Any]]]" = OrderedDict()
    for record in baseline["records"]:
        records_by_batch.setdefault(str(record["batch_id"]), []).append(record)
    actual_batches = {row["batch_id"]: row for row in batch_rows}
    for batch_id, records in records_by_batch.items():
        expected_fp = hashlib.sha256(
            stable_json(
                [
                    {
                        key: record.get(key)
                        for key in (
                            "arrival_seq",
                            "batch_id",
                            "gateway_id",
                            "instrument_id",
                            "measurement_tick",
                            "measurement_value",
                            "original_arrival_seq",
                            "source_type",
                            "unit",
                        )
                    }
                    for record in records
                ]
            ).encode("utf-8")
        ).hexdigest()
        expected_batch = {
            "first_arrival_seq": int(records[0]["arrival_seq"]),
            "last_arrival_seq": int(records[-1]["arrival_seq"]),
            "record_count": len(records),
            "fingerprint": expected_fp,
            "status": "committed",
        }
        actual_batch = actual_batches.get(batch_id)
        if actual_batch is None:
            batch_mismatch_count += 1
            batch_mismatches.append(
                {
                    "kind": "batch",
                    "batch_id": batch_id,
                    "difference": "missing_in_database",
                    "expected": expected_batch,
                    "actual": None,
                }
            )
            continue
        changed_fields = [
            field
            for field in (
                "first_arrival_seq",
                "last_arrival_seq",
                "record_count",
                "fingerprint",
                "status",
            )
            if actual_batch.get(field) != expected_batch.get(field)
        ]
        if changed_fields:
            batch_mismatch_count += 1
            if len(batch_mismatches) < mismatch_limit:
                batch_mismatches.append(
                    {
                        "kind": "batch",
                        "batch_id": batch_id,
                        "difference": changed_fields,
                        "expected": expected_batch,
                        "actual": actual_batch,
                    }
                )
    for batch_id in sorted(set(actual_batches) - set(records_by_batch)):
        batch_mismatch_count += 1
        if len(batch_mismatches) < mismatch_limit:
            batch_mismatches.append(
                {
                    "kind": "batch",
                    "batch_id": batch_id,
                    "difference": "unexpected_in_database",
                    "expected": None,
                    "actual": actual_batches[batch_id],
                }
            )

    difference_count = (
        arrival_mismatch_count
        + version_mismatch_count
        + visible_mismatch_count
        + provenance_mismatch_count
        + isolation_mismatch_count
        + metric_mismatch_count
        + batch_mismatch_count
    )
    return {
        "ok": difference_count == 0,
        "difference_count": difference_count,
        "counts": {
            "expected_arrivals": len(expected_arrivals),
            "actual_arrivals": len(actual_arrivals),
            "checked_versions": len(expected_versions),
            "expected_visible_keys": len(expected_visible),
            "actual_visible_keys": len(actual_visible),
            "expected_isolations": len(expected_isolations),
            "expected_batches": len(records_by_batch),
            "mismatched_arrivals": arrival_mismatch_count,
            "mismatched_versions": version_mismatch_count,
            "mismatched_visible_keys": visible_mismatch_count,
            "mismatched_field_provenance": provenance_mismatch_count,
            "mismatched_isolations": isolation_mismatch_count,
            "mismatched_metrics": metric_mismatch_count,
            "mismatched_batches": batch_mismatch_count,
        },
        "arrival_mismatches": arrival_mismatches,
        "version_mismatches": version_mismatches,
        "visible_mismatches": visible_mismatches,
        "field_provenance_mismatches": provenance_mismatches,
        "isolation_mismatches": isolation_mismatches,
        "metric_mismatches": metric_mismatches,
        "batch_mismatches": batch_mismatches,
    }


def baseline_export(baseline: dict[str, Any]) -> dict[str, Any]:
    return {
        "versions": baseline["versions"],
        "visible": list(baseline["visible"].values()),
        "isolations": baseline["isolations"],
        "key_metrics": list(baseline["metrics"]["keys"].values()),
        "instrument_metrics": list(baseline["metrics"]["instruments"].values()),
    }


def rebuild_and_compare(
    *,
    db_path: Path,
    records_path: Path,
    declarations_path: Path,
    events_path: Path,
    output_path: Path | None = None,
    baseline_path: Path | None = None,
    mismatch_limit: int = 100,
) -> dict[str, Any]:
    records = read_jsonl(records_path)
    declarations = read_declarations(declarations_path)
    reconnects = read_reconnects(events_path)
    baseline = build_baseline(records, declarations, reconnects)
    result = compare_database(
        db_path,
        baseline,
        mismatch_limit=mismatch_limit,
    )
    result["inputs"] = {
        "records": str(records_path),
        "declarations": str(declarations_path),
        "events": str(events_path),
        "database": str(db_path),
    }
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    if baseline_path is not None:
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_text(
            json.dumps(
                baseline_export(baseline),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "从原始事件流独立全量重建版本链，并与增量 SQLite 逐键逐版本比对"
        )
    )
    parser.add_argument("--db", default="artifacts/platform.db")
    parser.add_argument("--records", default="artifacts/records.jsonl")
    parser.add_argument(
        "--declarations",
        default="artifacts/instrument_declarations.json",
    )
    parser.add_argument("--events", default="artifacts/reconnect_events.json")
    parser.add_argument(
        "--output",
        default="artifacts/full_rebuild_compare.json",
        help="比对报告输出路径",
    )
    parser.add_argument(
        "--baseline-output",
        default="artifacts/full_rebuild_baseline.json",
        help="全量重建基准快照输出路径",
    )
    parser.add_argument(
        "--mismatch-limit",
        type=int,
        default=100,
        help="每类明细最多保留条数",
    )
    parser.add_argument(
        "--allow-mismatch",
        action="store_true",
        help="存在差异时仍以退出码 0 结束",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = rebuild_and_compare(
            db_path=Path(args.db),
            records_path=Path(args.records),
            declarations_path=Path(args.declarations),
            events_path=Path(args.events),
            output_path=Path(args.output),
            baseline_path=Path(args.baseline_output),
            mismatch_limit=args.mismatch_limit,
        )
    except Exception as exc:
        print(f"全量重建失败: {exc}", file=sys.stderr)
        return 2

    counts = result["counts"]
    print(
        "全量重建比对: "
        f"{'通过' if result['ok'] else '失败'}; "
        f"版本={counts['checked_versions']}, "
        f"可见键={counts['expected_visible_keys']}, "
        f"隔离={counts['expected_isolations']}, "
        f"差异={result['difference_count']}"
    )
    if not result["ok"]:
        print(f"明细: {Path(args.output)}", file=sys.stderr)
        return 0 if args.allow_mismatch else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

