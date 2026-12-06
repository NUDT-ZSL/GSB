from __future__ import annotations

from typing import Any

from .domain import (
    ALLOWED_STREAM_STATES,
    DECISION_COMPLETE,
    DECISION_INTERRUPTED,
    DECISION_PENDING,
    DECISION_RESUMABLE,
    FAILED,
    PASSED,
    REASON_FULLY_ACKNOWLEDGED,
    REASON_NEW_STREAM_DURING_VALIDATION,
    REASON_PASSED_RESUME,
    REASON_PENDING_VALIDATION,
    REASON_STREAM_STATE_NOT_ALLOWED,
    REASON_VALIDATION_FAILED,
    REASON_VALIDATION_TIMEOUT,
    TIMEOUT,
    VALIDATING,
)
from .loader import Bundle


def reference_adjudicate(sample: dict[str, Any], change_event: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    timeout_ms = int(sample.get("timeout_ms") or config["validation_timeout_ms"])
    challenge_time = int(sample["challenge_time"])
    deadline = challenge_time + timeout_ms
    verdict = str(sample.get("reported_verdict", "pending")).lower()
    response_time = sample.get("response_time")
    result = {"status": VALIDATING, "reason_code": "awaiting_response", "terminal_time": None, "deadline_time": deadline}

    if verdict == TIMEOUT:
        result.update(status=TIMEOUT, reason_code="reported_timeout_sample", terminal_time=sample.get("observed_at_ms") or deadline)
        return result
    if response_time is None:
        return result

    response_at = int(response_time)
    if response_at > deadline or response_at < challenge_time:
        result.update(status=TIMEOUT, reason_code="response_after_timeout", terminal_time=deadline)
        return result

    token_expected = sample.get("challenge_token") or sample.get("token")
    token_actual = sample.get("challenge_echo") or sample.get("echo_token") or sample.get("response_token")
    if token_expected is not None and token_actual != token_expected:
        result.update(status=FAILED, reason_code="challenge_echo_mismatch", terminal_time=response_at)
        return result

    response_path = sample.get("response_path")
    new_path = change_event.get("new_path", {})
    if isinstance(response_path, dict):
        for field_name in ("local_address", "remote_address"):
            if response_path.get(field_name) is not None and response_path[field_name] != new_path.get(field_name):
                result.update(status=FAILED, reason_code="response_path_mismatch", terminal_time=response_at)
                return result

    if verdict in {"invalid", "failed", "rejected", "reject"}:
        result.update(status=FAILED, reason_code="sample_reported_invalid", terminal_time=response_at)
        return result

    result.update(status=PASSED, reason_code="challenge_response_accepted", terminal_time=response_at)
    return result


def reference_bytes_at(bundle: Bundle, stream: dict[str, Any], logical_time: int) -> tuple[int, int]:
    rows = [
        event
        for event in bundle.events_by_connection.get(stream["connection_id"], [])
        if event["type"] == "stream_progress"
        and event.get("stream_id") == stream["stream_id"]
        and int(event["logical_time"]) <= logical_time
    ]
    rows.sort(key=lambda event: int(event["logical_time"]))
    if rows:
        return int(rows[-1]["sent_bytes"]), int(rows[-1]["acked_bytes"])
    return int(stream["sent_bytes"]), int(stream["acked_bytes"])


def reference_analysis(bundle: Bundle) -> dict[str, Any]:
    horizon = int(bundle.config["logical_horizon_ms"])
    connections: list[dict[str, Any]] = []
    for connection in bundle.connections:
        conn_id = connection["connection_id"]
        change_events = [
            event
            for event in bundle.events_by_connection.get(conn_id, [])
            if event["type"] == "address_change"
        ]
        change_events.sort(key=lambda event: (int(event["logical_time"]), int(event.get("sequence", 0)), event["change_id"]))
        migrations: list[dict[str, Any]] = []
        for event in change_events:
            change_id = event["change_id"]
            sample = bundle.validation_by_change.get(change_id)
            validation = reference_adjudicate(sample, event, bundle.config) if sample else None
            if validation is not None and validation["status"] == VALIDATING:
                deadline = int(validation["deadline_time"])
                if deadline <= horizon:
                    validation = dict(validation)
                    validation.update(status=TIMEOUT, reason_code="validation_response_timeout", terminal_time=deadline)
            snapshot = []
            for stream in bundle.streams_by_connection.get(conn_id, []):
                if int(stream["opened_at"]) <= int(event["logical_time"]):
                    sent, acked = reference_bytes_at(bundle, stream, int(event["logical_time"]))
                    snapshot.append({"stream_id": stream["stream_id"], "state": stream["state"], "sent_bytes": sent, "acked_bytes": acked})
            snapshot.sort(key=lambda row: row["stream_id"])
            seq = int(event.get("sequence") or len(migrations) + 1)
            migrations.append(
                {
                    "migration_id": event.get("migration_id") or f"mig-{conn_id}-{seq:03d}",
                    "connection_id": conn_id,
                    "seq": seq,
                    "change_id": change_id,
                    "trigger": "client_address_change",
                    "cause": event.get("cause", "network_change"),
                    "logical_time": int(event["logical_time"]),
                    "old_path": event.get("old_path") or connection["initial_path"],
                    "new_path": event["new_path"],
                    "session_parameters": connection["session_parameters"],
                    "confirmed_bytes_snapshot": snapshot,
                    "validation": validation,
                    "status": validation["status"] if validation else VALIDATING,
                }
            )
        decisions = [reference_decide_stream(bundle, stream, migrations, horizon) for stream in bundle.streams_by_connection.get(conn_id, [])]
        latest_status = migrations[-1]["status"] if migrations else "initial_path"
        final_state = {
            PASSED: "migration_verified",
            VALIDATING: "path_validation_pending",
            FAILED: "path_validation_failed",
            TIMEOUT: "path_validation_timeout",
        }.get(latest_status, "initial_path_ready" if not migrations else latest_status)
        connections.append(
            {
                "connection_id": conn_id,
                "initial_path": connection["initial_path"],
                "session_parameters": connection["session_parameters"],
                "final_state": final_state,
                "migrations": migrations,
                "stream_decisions": decisions,
            }
        )
    return {"connections": connections}


def reference_window_end(migration: dict[str, Any], horizon: int) -> int:
    validation = migration.get("validation") or {}
    if migration["status"] in {PASSED, FAILED, TIMEOUT}:
        return int(validation.get("terminal_time") or validation.get("response_time") or validation.get("deadline_time") or migration["logical_time"])
    return horizon


def reference_decide_stream(bundle: Bundle, stream: dict[str, Any], migrations: list[dict[str, Any]], horizon: int) -> dict[str, Any]:
    shard = stream["shard"]
    length = int(shard["length"])
    acked = int(stream["acked_bytes"])
    opened_at = int(stream["opened_at"])
    governing = migrations[-1] if migrations else None
    violation_migration = None
    for migration in migrations:
        start = int(migration["logical_time"])
        end = reference_window_end(migration, horizon)
        if start < opened_at < end:
            violation_migration = migration["migration_id"]
            break

    if acked >= length:
        return _expected_decision(stream, DECISION_COMPLETE, REASON_FULLY_ACKNOWLEDGED, None, None)

    if violation_migration is not None and not bundle.config["policy"]["allow_new_streams_while_validating"]:
        decision = _expected_decision(
            stream,
            DECISION_INTERRUPTED,
            REASON_STREAM_STATE_NOT_ALLOWED,
            None,
            REASON_STREAM_STATE_NOT_ALLOWED,
        )
        decision["detail_code"] = REASON_NEW_STREAM_DURING_VALIDATION
        decision["violation_migration_id"] = violation_migration
        return decision

    if stream["state"] not in ALLOWED_STREAM_STATES:
        decision = _expected_decision(
            stream,
            DECISION_INTERRUPTED,
            REASON_STREAM_STATE_NOT_ALLOWED,
            None,
            REASON_STREAM_STATE_NOT_ALLOWED,
        )
        decision["detail_code"] = f"stream_state_{stream['state']}"
        return decision

    offset = acked
    absolute = int(shard["start"]) + acked
    if governing is None:
        return _expected_decision(stream, DECISION_RESUMABLE, "initial_path_ready", offset)

    status = governing["status"]
    if status == PASSED:
        return _expected_decision(stream, DECISION_RESUMABLE, REASON_PASSED_RESUME, offset)
    if status == VALIDATING:
        return _expected_decision(stream, DECISION_PENDING, REASON_PENDING_VALIDATION, None, None)
    if status == TIMEOUT:
        return _expected_decision(stream, DECISION_INTERRUPTED, REASON_VALIDATION_TIMEOUT, None, REASON_VALIDATION_TIMEOUT)
    return _expected_decision(stream, DECISION_INTERRUPTED, REASON_VALIDATION_FAILED, None, REASON_VALIDATION_FAILED)


def _expected_decision(
    stream: dict[str, Any],
    decision: str,
    reason_code: str,
    resume_offset: int | None,
    interruption_reason: str | None = None,
) -> dict[str, Any]:
    return {
        "connection_id": stream["connection_id"],
        "stream_id": stream["stream_id"],
        "artifact_id": stream["artifact_id"],
        "shard_id": stream["shard"]["shard_id"],
        "decision": decision,
        "reason_code": reason_code,
        "resume_offset_bytes": resume_offset,
        "resume_absolute_bytes": (int(stream["shard"]["start"]) + resume_offset) if resume_offset is not None else None,
        "interruption_reason": interruption_reason,
    }


def compare_analysis(bundle: Bundle, analysis: dict[str, Any]) -> dict[str, Any]:
    expected = reference_analysis(bundle)
    trajectory = analysis.get("trajectory", {})
    decisions_report = analysis.get("decisions", {})
    actual_connections = {item["connection_id"]: item for item in trajectory.get("connections", [])}
    actual_decisions = {item["stream_id"]: item for item in decisions_report.get("streams", [])}

    mismatches: list[dict[str, Any]] = []
    checked_migrations = 0
    checked_streams = 0

    def add(
        connection_id: str,
        field_path: str,
        expected_value: Any,
        actual_value: Any,
        basis: str,
        *,
        migration_id: str | None = None,
        stream_id: str | None = None,
    ) -> None:
        mismatches.append(
            {
                "connection_id": connection_id,
                "migration_id": migration_id,
                "stream_id": stream_id,
                "field_path": field_path,
                "expected": expected_value,
                "actual": actual_value,
                "basis": basis,
            }
        )

    for expected_conn in expected["connections"]:
        conn_id = expected_conn["connection_id"]
        actual_conn = actual_connections.get(conn_id)
        if actual_conn is None:
            add(conn_id, "connections[*].connection_id", "存在连接轨迹", "缺失连接轨迹", "参考状态机要求每个已声明连接都有结果")
            continue
        expected_migrations = expected_conn["migrations"]
        actual_migrations = actual_conn.get("migrations", [])
        if [item["migration_id"] for item in actual_migrations] != [item["migration_id"] for item in expected_migrations]:
            add(
                conn_id,
                "migrations[*].migration_id",
                [item["migration_id"] for item in expected_migrations],
                [item["migration_id"] for item in actual_migrations],
                "迁移 ID、顺序和次数必须与逻辑事件链一致",
            )
        actual_migration_by_id = {item["migration_id"]: item for item in actual_migrations}
        for expected_migration in expected_migrations:
            checked_migrations += 1
            migration_id = expected_migration["migration_id"]
            actual_migration = actual_migration_by_id.get(migration_id)
            if actual_migration is None:
                add(conn_id, "migrations[*]", expected_migration, None, "缺少迁移记录", migration_id=migration_id)
                continue
            for field_path in ("seq", "change_id", "trigger", "cause", "logical_time"):
                if actual_migration.get(field_path) != expected_migration.get(field_path):
                    add(
                        conn_id,
                        f"migrations[*].{field_path}",
                        expected_migration.get(field_path),
                        actual_migration.get(field_path),
                        "迁移触因与逻辑时刻必须一致",
                        migration_id=migration_id,
                    )
            for field_path in ("old_path", "new_path", "session_parameters"):
                if actual_migration.get(field_path) != expected_migration.get(field_path):
                    add(
                        conn_id,
                        f"migrations[*].{field_path}",
                        expected_migration.get(field_path),
                        actual_migration.get(field_path),
                        "迁移必须保留路径与会话参数",
                        migration_id=migration_id,
                    )
            expected_snapshot = {row["stream_id"]: row for row in expected_migration["confirmed_bytes_snapshot"]}
            actual_snapshot = {row["stream_id"]: row for row in actual_migration.get("confirmed_bytes_snapshot", [])}
            if expected_snapshot != actual_snapshot:
                add(
                    conn_id,
                    "migrations[*].confirmed_bytes_snapshot",
                    expected_snapshot,
                    actual_snapshot,
                    "迁移时刻必须逐流保留已确认字节",
                    migration_id=migration_id,
                )
            expected_validation = expected_migration.get("validation") or {}
            actual_validation = actual_migration.get("validation") or {}
            for field_path in ("status", "reason_code", "deadline_time"):
                if actual_validation.get(field_path) != expected_validation.get(field_path):
                    add(
                        conn_id,
                        f"migrations[*].validation.{field_path}",
                        expected_validation.get(field_path),
                        actual_validation.get(field_path),
                        "验证阶段、裁决依据或超时时刻必须一致",
                        migration_id=migration_id,
                    )

        for expected_decision in expected_conn["stream_decisions"]:
            checked_streams += 1
            stream_id = expected_decision["stream_id"]
            actual_decision = actual_decisions.get(stream_id)
            if actual_decision is None:
                add(conn_id, "streams[*].stream_id", expected_decision, None, "缺少流裁决", stream_id=stream_id)
                continue
            for field_path in ("decision", "resume_offset_bytes", "resume_absolute_bytes", "reason_code", "interruption_reason"):
                if actual_decision.get(field_path) != expected_decision.get(field_path):
                    add(
                        conn_id,
                        f"streams[*].{field_path}",
                        expected_decision.get(field_path),
                        actual_decision.get(field_path),
                        "流分类、续传起点或中断原因必须与参考状态机一致",
                        stream_id=stream_id,
                    )

    first_mismatch = mismatches[0] if mismatches else None
    return {
        "ok": not mismatches,
        "checked_connections": len(expected["connections"]),
        "checked_migrations": checked_migrations,
        "checked_streams": checked_streams,
        "mismatch_count": len(mismatches),
        "first_mismatch": first_mismatch,
        "mismatches": mismatches[:20],
    }


def check_embedded_truth(bundle: Bundle, analysis: dict[str, Any]) -> dict[str, Any]:
    expected = bundle.expected or {}
    actual_decisions = {item["stream_id"]: item for item in analysis.get("decisions", {}).get("streams", [])}
    mismatches: list[dict[str, Any]] = []
    for expected_stream in expected.get("streams", []):
        stream_id = expected_stream["stream_id"]
        actual = actual_decisions.get(stream_id)
        if actual is None:
            mismatches.append({"stream_id": stream_id, "field_path": "streams[*]", "expected": expected_stream, "actual": None})
            continue
        checks = {
            "expected_decision": actual.get("decision") == expected_stream["expected_decision"],
            "expected_resume_offset_bytes": actual.get("resume_offset_bytes") == expected_stream.get("expected_resume_offset_bytes"),
            "expected_interruption_reason": actual.get("interruption_reason") == expected_stream.get("expected_interruption_reason"),
            "expected_reason_code": actual.get("reason_code") == expected_stream.get("expected_reason_code"),
        }
        failed = [name for name, ok in checks.items() if not ok]
        if failed:
            mismatches.append(
                {
                    "connection_id": expected_stream.get("connection_id"),
                    "stream_id": stream_id,
                    "field_path": ",".join(failed),
                    "expected": expected_stream,
                    "actual": {key: actual.get(key) for key in ("decision", "resume_offset_bytes", "interruption_reason", "reason_code")},
                    "basis": "生成器内嵌真值与管线裁决不一致",
                }
            )
    return {"ok": not mismatches, "checked_truth_streams": len(expected.get("streams", [])), "mismatches": mismatches}


def check_manual_case(bundle: Bundle, analysis: dict[str, Any]) -> dict[str, Any]:
    expected = bundle.expected or {}
    actual_decisions = {item["stream_id"]: item for item in analysis.get("decisions", {}).get("streams", [])}
    checks: list[dict[str, Any]] = []
    expected_streams = expected.get("expected_streams")
    if expected_streams is None:
        expected_streams = [
            {
                "stream_id": expected.get("stream_id"),
                "expected_decision": expected.get("expected_decision"),
                "expected_resume_offset_bytes": expected.get("expected_resume_offset_bytes"),
                "expected_interruption_reason": expected.get("expected_interruption_reason"),
                "expected_reason_code": expected.get("expected_reason_code"),
            }
        ]
    ok = True
    for expected_stream in expected_streams:
        stream_id = expected_stream["stream_id"]
        actual = actual_decisions.get(stream_id) or {}
        comparison = {
            "case_id": expected.get("case_id"),
            "category": expected.get("category"),
            "stream_id": stream_id,
            "expected": {
                "decision": expected_stream.get("expected_decision"),
                "resume_offset_bytes": expected_stream.get("expected_resume_offset_bytes"),
                "interruption_reason": expected_stream.get("expected_interruption_reason"),
                "reason_code": expected_stream.get("expected_reason_code"),
            },
            "actual": {
                "decision": actual.get("decision"),
                "resume_offset_bytes": actual.get("resume_offset_bytes"),
                "interruption_reason": actual.get("interruption_reason"),
                "reason_code": actual.get("reason_code"),
            },
            "ok": True,
        }
        for field_name, actual_key in (
            ("expected_decision", "decision"),
            ("expected_resume_offset_bytes", "resume_offset_bytes"),
            ("expected_interruption_reason", "interruption_reason"),
            ("expected_reason_code", "reason_code"),
        ):
            expected_value = expected_stream.get(field_name)
            if expected_value is not None and actual.get(actual_key) != expected_value:
                comparison["ok"] = False
        checks.append(comparison)
        ok = ok and comparison["ok"]
    return {"case_id": expected.get("case_id"), "category": expected.get("category"), "ok": ok, "stream_checks": checks}
