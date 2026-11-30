from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from .config import AppConfig, DatabaseRoute
from .util import utc_now


def _get_path(value: Any, path: str) -> Any:
    current = value
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _matches(condition: dict[str, Any], context: dict[str, Any]) -> bool:
    actual = _get_path(context, str(condition.get("field", "")))
    operation = condition.get("op")
    expected = condition.get("value")
    if operation == "exists":
        return actual is not None and actual != ""
    if operation == "eq":
        return actual == expected
    if operation == "neq":
        return actual != expected
    if operation == "in":
        return isinstance(expected, list) and actual in expected
    if operation == "regex":
        return actual is not None and re.fullmatch(str(expected), str(actual)) is not None
    return False


def _rule_matches(rule: dict[str, Any], context: dict[str, Any]) -> bool:
    match = rule.get("match", {})
    if "all" in match:
        return all(_matches(condition, context) for condition in match["all"])
    if "any" in match:
        return any(_matches(condition, context) for condition in match["any"])
    return False


def route_context(
    service: str,
    operation: str,
    *,
    is_stress: bool,
    stress_id: str | None,
    id_valid: bool,
    stress_expected: bool,
    batch_id: str | None,
    request_seq: int | None,
    business_request_id: str | None,
    instance_id: str | None = None,
) -> dict[str, Any]:
    return {
        "service": service,
        "operation": operation,
        "request": {
            "is_stress": bool(is_stress),
            "stress_id": stress_id,
            "has_stress_id": bool(stress_id),
            "stress_id_valid": bool(id_valid),
            "stress_expected": bool(stress_expected),
            "batch_id": batch_id,
            "request_seq": request_seq,
            "business_request_id": business_request_id,
            "instance_id": instance_id,
        },
    }


def choose_route(
    config: AppConfig, service: str, operation: str, context: dict[str, Any]
) -> DatabaseRoute:
    candidates = [
        rule
        for rule in config.routing["rules"]
        if rule.get("service") == service
        and rule.get("operation") == operation
        and _rule_matches(rule, context)
    ]
    if not candidates:
        raise RuntimeError(
            f"routing_rules.json: 服务 {service} 的 {operation} 操作没有匹配路由规则"
        )
    candidates.sort(key=lambda item: (-int(item["priority"]), str(item["id"])))
    top_priority = int(candidates[0]["priority"])
    top = [item for item in candidates if int(item["priority"]) == top_priority]
    targets = {
        (item["target"]["database"], item["target"]["table"])
        for item in top
    }
    if len(targets) > 1:
        rule_ids = ", ".join(str(item["id"]) for item in top)
        raise RuntimeError(
            f"routing_rules.json: 服务 {service} 的 {operation} 操作存在同优先级冲突规则: "
            f"{rule_ids}"
        )
    selected = top[0]
    database_name = selected["target"]["database"]
    return DatabaseRoute(
        name=database_name,
        role=config.database_role(database_name),
        path=config.database_path(database_name),
        table=selected["target"]["table"],
        rule_id=str(selected["id"]),
    )


def _connect(path: Path, read_only: bool = False) -> sqlite3.Connection:
    if read_only:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10.0)
    else:
        connection = sqlite3.connect(path, timeout=10.0)
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA synchronous = NORMAL")
    connection.row_factory = sqlite3.Row
    return connection


def table_columns(path: Path, table: str) -> list[str]:
    connection = _connect(path, read_only=True)
    try:
        return [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]
    finally:
        connection.close()


def write_record(
    config: AppConfig,
    service: str,
    context: dict[str, Any],
    row: dict[str, Any],
) -> dict[str, Any]:
    route = choose_route(config, service, "write", context)
    allowed_columns = set(table_columns(route.path, route.table))
    filtered = {key: value for key, value in row.items() if key in allowed_columns}
    filtered.setdefault("created_at", utc_now())
    stress_id = context["request"].get("stress_id")
    instance_id = context["request"].get("instance_id")
    if stress_id and "stress_id" in allowed_columns:
        filtered["stress_id"] = stress_id
    if "stress_batch" in allowed_columns:
        filtered["stress_batch"] = (
            context["request"].get("batch_id")
            if context["request"].get("is_stress")
            or context["request"].get("stress_expected")
            else None
        )
    if "is_stress" in allowed_columns:
        filtered["is_stress"] = 1 if context["request"].get("is_stress") else 0
    if "source_service" in allowed_columns:
        filtered["source_service"] = service
    if "payload_json" in allowed_columns:
        filtered["payload_json"] = json.dumps(
            row.get("payload", {}), ensure_ascii=False, sort_keys=True
        )
    if instance_id and "instance_id" in allowed_columns:
        filtered["instance_id"] = instance_id

    columns = ", ".join(f'"{column}"' for column in filtered)
    placeholders = ", ".join("?" for _ in filtered)
    sql = f'INSERT INTO "{route.table}" ({columns}) VALUES ({placeholders})'
    connection = _connect(route.path)
    try:
        if stress_id:
            existing = connection.execute(
                f'SELECT "id" FROM "{route.table}" WHERE "stress_id" = ? LIMIT 1',
                (stress_id,),
            ).fetchone()
            if existing:
                return {
                    "status": "deduplicated",
                    "row_id": existing["id"],
                    "database": route.name,
                    "role": route.role,
                    "table": route.table,
                    "rule_id": route.rule_id,
                }
        if instance_id:
            existing = connection.execute(
                f'SELECT "id" FROM "{route.table}" WHERE "instance_id" = ? LIMIT 1',
                (instance_id,),
            ).fetchone()
            if existing:
                return {
                    "status": "deduplicated_instance",
                    "row_id": existing["id"],
                    "database": route.name,
                    "role": route.role,
                    "table": route.table,
                    "rule_id": route.rule_id,
                }
        try:
            cursor = connection.execute(sql, tuple(filtered.values()))
            connection.commit()
        except sqlite3.IntegrityError:
            connection.rollback()
            if stress_id:
                existing = connection.execute(
                    f'SELECT "id" FROM "{route.table}" WHERE "stress_id" = ? LIMIT 1',
                    (stress_id,),
                ).fetchone()
                if existing:
                    return {
                        "status": "deduplicated",
                        "row_id": existing["id"],
                        "database": route.name,
                        "role": route.role,
                        "table": route.table,
                        "rule_id": route.rule_id,
                    }
            if instance_id:
                existing = connection.execute(
                    f'SELECT "id" FROM "{route.table}" WHERE "instance_id" = ? LIMIT 1',
                    (instance_id,),
                ).fetchone()
                if existing:
                    return {
                        "status": "deduplicated_instance",
                        "row_id": existing["id"],
                        "database": route.name,
                        "role": route.role,
                        "table": route.table,
                        "rule_id": route.rule_id,
                    }
            raise
        return {
            "status": "inserted",
            "row_id": cursor.lastrowid,
            "database": route.name,
            "role": route.role,
            "table": route.table,
            "rule_id": route.rule_id,
        }
    finally:
        connection.close()


def read_timetable(
    config: AppConfig,
    context: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, Any]:
    route = choose_route(config, "timetable", "read", context)
    connection = _connect(route.path, read_only=True)
    try:
        business_request_id = context["request"].get("business_request_id")
        stress_id = context["request"].get("stress_id")
        rows = connection.execute(
            f'SELECT * FROM "{route.table}" '
            'WHERE "business_request_id" = ? OR (? IS NOT NULL AND "stress_id" = ?) '
            "ORDER BY id DESC LIMIT 20",
            (business_request_id, stress_id, stress_id),
        ).fetchall()
    finally:
        connection.close()
    return {
        "database": route.name,
        "role": route.role,
        "table": route.table,
        "rule_id": route.rule_id,
        "matching_rows": [dict(row) for row in rows],
        "query": {
            "train_no": payload.get("train_no"),
            "station_code": payload.get("station_code"),
        },
    }


def shadow_write_offsets(config: AppConfig) -> dict[str, int]:
    shadow_name = config.database_for_role("shadow")
    path = config.database_path(shadow_name)
    offsets: dict[str, int] = {}
    connection = _connect(path, read_only=True)
    try:
        for table in config.app["known_tables"]:
            row = connection.execute(f'SELECT COALESCE(MAX("id"), 0) AS max_id FROM "{table}"').fetchone()
            offsets[table] = int(row["max_id"])
    finally:
        connection.close()
    return offsets


def _payload_stress_evidence(value: Any, prefix: str = "") -> list[str]:
    evidence: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key)
            key_lower = key_text.lower()
            location = f"{prefix}.{key_text}" if prefix else key_text
            if key_lower in {
                "stress_id",
                "stress_batch",
                "pressure_id",
                "pressure_batch",
                "load_test_id",
                "load_test_batch",
            } and item not in (None, "", [], {}):
                evidence.append(f"payload.{location} is non-empty")
            evidence.extend(_payload_stress_evidence(item, location))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            evidence.extend(_payload_stress_evidence(item, f"{prefix}[{index}]"))
    elif isinstance(value, str) and re.search(
        r"(?<![A-Za-z0-9])ST1-[A-Za-z0-9][A-Za-z0-9._-]{0,47}-\d{6,}-[0-9A-F]{20}",
        value,
    ):
        evidence.append(f"{prefix or 'value'} contains stress_id")
    return evidence


def _row_stress_evidence(row: sqlite3.Row) -> list[str]:
    evidence: list[str] = []
    for key in row.keys():
        try:
            value = row[key]
        except IndexError:
            continue
        if value is None:
            continue
        if key in {"stress_id", "stress_batch"} and value not in ("", 0):
            evidence.append(f"{key} is non-empty")
        elif key == "is_stress" and bool(value):
            evidence.append("is_stress is true")
        elif key == "payload_json":
            try:
                payload = json.loads(value)
            except (json.JSONDecodeError, TypeError):
                payload = None
            evidence.extend(_payload_stress_evidence(payload))
        elif key in {"detail", "work_order"}:
            evidence.extend(_payload_stress_evidence(value, key))
    return evidence


def run_audit(config: AppConfig, batch_id: str) -> dict[str, Any]:
    production_name = config.database_for_role("production")
    production_path = config.database_path(production_name)
    table_reports: list[dict[str, Any]] = []
    suspected_records: list[dict[str, Any]] = []
    total_records = 0

    connection = _connect(production_path, read_only=True)
    try:
        for table in config.app["known_tables"]:
            writer = config.app["table_writers"].get(table)
            count_row = connection.execute(f'SELECT COUNT(*) AS total FROM "{table}"').fetchone()
            table_total = int(count_row["total"])
            total_records += table_total
            rows = connection.execute(f'SELECT * FROM "{table}"').fetchall()
            table_suspects = 0
            for row in rows:
                evidence = _row_stress_evidence(row)
                stress_id = row["stress_id"] if "stress_id" in row.keys() else None
                stress_batch = row["stress_batch"] if "stress_batch" in row.keys() else None
                is_stress = row["is_stress"] if "is_stress" in row.keys() else 0
                marked = bool(stress_id) or bool(stress_batch) or bool(is_stress)
                if not marked and not evidence:
                    continue
                if stress_id:
                    evidence.append("stress_id is non-empty")
                if stress_batch:
                    evidence.append("stress_batch is non-empty")
                if is_stress:
                    evidence.append("is_stress is true")
                table_suspects += 1
                record = {
                    "database": production_name,
                    "table": table,
                    "primary_key": {"id": row["id"]},
                    "business_request_id": row["business_request_id"],
                    "request_seq": row["request_seq"],
                    "stress_id": stress_id,
                    "stress_batch": stress_batch,
                    "writer_service": row["source_service"]
                    if "source_service" in row.keys()
                    else writer,
                    "configured_writer": writer,
                    "evidence": sorted(set(evidence)),
                }
                suspected_records.append(record)
            table_reports.append(
                {
                    "table": table,
                    "total_records": table_total,
                    "suspected_records": table_suspects,
                    "writer_service": writer,
                }
            )
    finally:
        connection.close()

    suspected_records.sort(key=lambda item: (item["table"], item["primary_key"]["id"]))
    return {
        "batch_id": batch_id,
        "mode": "read_only",
        "generated_at": utc_now(),
        "production_database": str(production_path),
        "total_records": total_records,
        "suspected_count": len(suspected_records),
        "production_clean": len(suspected_records) == 0,
        "tables": table_reports,
        "suspected_records": suspected_records,
    }
