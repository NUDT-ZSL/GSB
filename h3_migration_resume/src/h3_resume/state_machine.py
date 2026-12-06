from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable

from .adjudicator import adjudicate_validation, timeout_validation
from .domain import (
    ALLOWED_STREAM_STATES,
    DECISION_COMPLETE,
    DECISION_INTERRUPTED,
    DECISION_PENDING,
    DECISION_RESUMABLE,
    FAILED,
    PASSED,
    REASON_FULLY_ACKNOWLEDGED,
    REASON_INITIAL_PATH_READY,
    REASON_NEW_STREAM_DURING_VALIDATION,
    REASON_PASSED_RESUME,
    REASON_PENDING_VALIDATION,
    REASON_STREAM_STATE_NOT_ALLOWED,
    REASON_VALIDATION_FAILED,
    REASON_VALIDATION_TIMEOUT,
    TIMEOUT,
    VALIDATING,
    deep_copy,
)
from .loader import Bundle

MigrationCallback = Callable[[dict[str, Any]], None]


class ConnectionStateMachine:
    def __init__(self, bundle: Bundle, connection: dict[str, Any], on_migration_update: MigrationCallback | None = None):
        self.bundle = bundle
        self.connection = connection
        self.conn_id = connection["connection_id"]
        self.config = bundle.config
        self.horizon = int(self.config["logical_horizon_ms"])
        self.on_migration_update = on_migration_update
        self.streams = bundle.streams_by_connection.get(self.conn_id, [])
        self.stream_by_id = {stream["stream_id"]: stream for stream in self.streams}
        self.events = bundle.events_by_connection.get(self.conn_id, [])
        self.progress_by_stream: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for event in self.events:
            if event["type"] == "stream_progress":
                self.progress_by_stream[event["stream_id"]].append(event)
        for rows in self.progress_by_stream.values():
            rows.sort(key=lambda row: (row["logical_time"], row.get("_input_index", 0)))
        self.current_path = deep_copy(connection["initial_path"])
        self.migrations: list[dict[str, Any]] = []
        self.migration_by_change: dict[str, dict[str, Any]] = {}

    def run(self) -> dict[str, Any]:
        timeline = self._build_timeline()
        for logical_time, rank, kind, payload in timeline:
            if logical_time > self.horizon:
                break
            if kind == "address_change":
                self._handle_address_change(payload)
            elif kind == "validation_response":
                self._handle_validation_response(payload)
            elif kind == "validation_deadline":
                self._handle_deadline(payload)

        decisions = [self._decide_stream(stream) for stream in self.streams]
        return {
            "connection_id": self.conn_id,
            "declared_time_ms": self.connection.get("declared_time_ms", 0),
            "initial_path": deep_copy(self.connection["initial_path"]),
            "session_parameters": deep_copy(self.connection["session_parameters"]),
            "logical_horizon_ms": self.horizon,
            "final_state": self._final_state(),
            "migrations": self.migrations,
            "stream_decisions": decisions,
        }

    def _build_timeline(self) -> list[tuple[int, int, str, dict[str, Any]]]:
        timeline: list[tuple[int, int, str, dict[str, Any]]] = []
        for event in self.events:
            if event["type"] == "address_change":
                timeline.append((event["logical_time"], 10, "address_change", event))
            elif event["type"] == "stream_progress":
                timeline.append((event["logical_time"], 5, "progress", event))

        for event in self.events:
            if event["type"] != "address_change":
                continue
            change_id = event["change_id"]
            sample = self.bundle.validation_by_change.get(change_id)
            if sample is None:
                continue
            timeout_ms = int(sample["timeout_ms"])
            challenge_time = int(sample["challenge_time"])
            timeline.append(
                (
                    challenge_time + timeout_ms,
                    40,
                    "validation_deadline",
                    {"change_id": change_id, "deadline_time": challenge_time + timeout_ms, "timeout_ms": timeout_ms},
                )
            )
            if sample.get("response_time") is not None:
                timeline.append((int(sample["response_time"]), 30, "validation_response", sample))
            if sample.get("response_time") is None and sample.get("reported_verdict") == TIMEOUT:
                terminal_time = int(
                    sample.get("observed_at_ms")
                    or (int(sample["challenge_time"]) + int(sample["timeout_ms"]))
                )
                timeline.append((terminal_time, 25, "validation_response", sample))

        timeline.append((self.horizon, 99, "horizon", {"time": self.horizon}))
        return sorted(timeline, key=lambda item: (item[0], item[1], item[2]))

    def _bytes_at(self, stream_id: str, logical_time: int, stream: dict[str, Any]) -> tuple[int, int]:
        applicable = [
            event
            for event in self.progress_by_stream.get(stream_id, [])
            if event["logical_time"] <= logical_time
        ]
        if applicable:
            latest = applicable[-1]
            return int(latest["sent_bytes"]), int(latest["acked_bytes"])
        return int(stream["sent_bytes"]), int(stream["acked_bytes"])

    def _handle_address_change(self, event: dict[str, Any]) -> None:
        logical_time = int(event["logical_time"])
        seq = int(event.get("sequence") or len(self.migrations) + 1)
        migration_id = event.get("migration_id") or f"mig-{self.conn_id}-{seq:03d}"
        old_path = deep_copy(event.get("old_path") or self.current_path)
        new_path = deep_copy(event["new_path"])
        self.current_path = deep_copy(new_path)

        snapshot: list[dict[str, Any]] = []
        for stream in self.streams:
            if int(stream["opened_at"]) <= logical_time:
                sent_bytes, acked_bytes = self._bytes_at(stream["stream_id"], logical_time, stream)
                snapshot.append(
                    {
                        "stream_id": stream["stream_id"],
                        "state": stream["state"],
                        "sent_bytes": sent_bytes,
                        "acked_bytes": acked_bytes,
                    }
                )
        snapshot.sort(key=lambda row: row["stream_id"])

        sample = self.bundle.validation_by_change.get(event["change_id"])
        validation = None
        if sample is not None:
            deadline_time = int(sample["challenge_time"]) + int(sample["timeout_ms"])
            validation = {
                "validation_id": sample["validation_id"],
                "challenge_id": sample.get("challenge_id"),
                "challenge_token_present": bool(sample.get("challenge_token") or sample.get("token")),
                "challenge_time": int(sample["challenge_time"]),
                "deadline_time": deadline_time,
                "timeout_ms": int(sample["timeout_ms"]),
                "response_time": None,
                "reported_verdict": sample.get("reported_verdict"),
                "status": VALIDATING,
                "reason_code": "awaiting_response",
                "reason_message": "地址迁移后已发起路径验证挑战，等待响应",
                "timed_out": False,
                "terminal_time": None,
                "checks": {},
            }

        migration = {
            "migration_id": migration_id,
            "connection_id": self.conn_id,
            "seq": seq,
            "change_id": event["change_id"],
            "event_id": event.get("event_id"),
            "trigger": "client_address_change",
            "cause": event.get("cause", "network_change"),
            "logical_time": logical_time,
            "old_path": old_path,
            "new_path": new_path,
            "session_parameters": deep_copy(self.connection["session_parameters"]),
            "confirmed_bytes_snapshot": snapshot,
            "validation": validation,
            "status": VALIDATING if validation is None else VALIDATING,
        }
        self.migrations.append(migration)
        self.migration_by_change[event["change_id"]] = migration
        self._emit(migration)

    def _handle_validation_response(self, sample: dict[str, Any]) -> None:
        migration = self.migration_by_change.get(sample["change_id"])
        if migration is None:
            return
        result = adjudicate_validation(sample, migration, self.config)
        migration["validation"] = result
        migration["status"] = result["status"]
        self._emit(migration)

    def _handle_deadline(self, payload: dict[str, Any]) -> None:
        migration = self.migration_by_change.get(payload["change_id"])
        if migration is None:
            return
        timeout_validation(migration, int(payload["deadline_time"]), int(payload["timeout_ms"]))
        self._emit(migration)

    def _emit(self, migration: dict[str, Any]) -> None:
        if self.on_migration_update is not None:
            self.on_migration_update(deep_copy(migration))

    def _final_state(self) -> str:
        if not self.migrations:
            return "initial_path_ready"
        status = self.migrations[-1]["status"]
        return {
            PASSED: "migration_verified",
            VALIDATING: "path_validation_pending",
            FAILED: "path_validation_failed",
            TIMEOUT: "path_validation_timeout",
        }.get(status, status)

    def _validation_window_end(self, migration: dict[str, Any]) -> int:
        validation = migration.get("validation") or {}
        if migration["status"] in {PASSED, FAILED, TIMEOUT}:
            terminal = validation.get("terminal_time")
            if terminal is not None:
                return int(terminal)
            if validation.get("response_time") is not None:
                return int(validation["response_time"])
            return int(validation.get("deadline_time", migration["logical_time"]))
        return self.horizon

    def _new_stream_during_validation(self, stream: dict[str, Any]) -> dict[str, Any] | None:
        opened_at = int(stream["opened_at"])
        for migration in self.migrations:
            start = int(migration["logical_time"])
            end = self._validation_window_end(migration)
            if start < opened_at < end:
                return {
                    "migration_id": migration["migration_id"],
                    "change_id": migration["change_id"],
                    "validation_status_at_attempt": VALIDATING,
                    "window_start_ms": start,
                    "window_end_ms": end,
                }
        return None

    def _decide_stream(self, stream: dict[str, Any]) -> dict[str, Any]:
        shard = stream["shard"]
        shard_length = int(shard["length"])
        acked = int(stream["acked_bytes"])
        sent = int(stream["sent_bytes"])
        state = str(stream["state"])
        governing = self.migrations[-1] if self.migrations else None
        validation_status = governing["status"] if governing else "initial_path"
        violation = self._new_stream_during_validation(stream)

        decision = {
            "decision_id": f"{self.conn_id}:{stream['stream_id']}",
            "connection_id": self.conn_id,
            "stream_id": stream["stream_id"],
            "artifact_id": stream["artifact_id"],
            "artifact_name": self.bundle.artifact_by_id[stream["artifact_id"]].get("name", stream["artifact_id"]),
            "shard_id": shard["shard_id"],
            "shard_index": int(shard["index"]),
            "shard_start": int(shard["start"]),
            "shard_end": int(shard["end"]),
            "shard_length": shard_length,
            "stream_state": state,
            "opened_at_ms": int(stream["opened_at"]),
            "sent_bytes": sent,
            "acked_bytes": acked,
            "resume_offset_bytes": None,
            "resume_absolute_bytes": None,
            "candidate_resume_offset_bytes": None,
            "candidate_resume_absolute_bytes": None,
            "decision": None,
            "reason_code": None,
            "reason_message": None,
            "reason_class": None,
            "governing_migration_id": governing["migration_id"] if governing else None,
            "validation_status": validation_status,
            "new_stream_validation_violation": violation,
            "needs_restart": False,
            "waiting_for_validation": False,
            "direct_resumable": False,
        }

        if acked >= shard_length:
            decision.update(
                decision=DECISION_COMPLETE,
                reason_code=REASON_FULLY_ACKNOWLEDGED,
                reason_message="分片字节已全部确认，无需续传或重新发起",
                reason_class="completion",
            )
            return decision

        if violation is not None and not self.config["policy"]["allow_new_streams_while_validating"]:
            decision.update(
                decision=DECISION_INTERRUPTED,
                reason_code=REASON_STREAM_STATE_NOT_ALLOWED,
                reason_message=(
                    f"流在迁移 {violation['migration_id']} 验证窗口内新建；"
                    "配置禁止验证中新发流，该请求流不允许继续"
                ),
                reason_class="stream_state",
                detail_code=REASON_NEW_STREAM_DURING_VALIDATION,
                interruption_reason=REASON_STREAM_STATE_NOT_ALLOWED,
                interruption_class="stream_state",
                needs_restart=True,
            )
            return decision

        if state not in ALLOWED_STREAM_STATES:
            decision.update(
                decision=DECISION_INTERRUPTED,
                reason_code=REASON_STREAM_STATE_NOT_ALLOWED,
                reason_message=f"请求流状态 {state!r} 不允许在迁移后继续使用",
                reason_class="stream_state",
                detail_code=f"stream_state_{state}",
                interruption_reason=REASON_STREAM_STATE_NOT_ALLOWED,
                interruption_class="stream_state",
                needs_restart=True,
            )
            return decision

        candidate_relative = acked
        candidate_absolute = int(shard["start"]) + acked
        decision["candidate_resume_offset_bytes"] = candidate_relative
        decision["candidate_resume_absolute_bytes"] = candidate_absolute

        if governing is None:
            decision.update(
                decision=DECISION_RESUMABLE,
                reason_code=REASON_INITIAL_PATH_READY,
                reason_message="连接未发生地址迁移，初始路径可用，可从已确认前缀续传",
                reason_class="path",
                resume_offset_bytes=candidate_relative,
                resume_absolute_bytes=candidate_absolute,
                direct_resumable=True,
            )
            return decision

        if validation_status == PASSED:
            decision.update(
                decision=DECISION_RESUMABLE,
                reason_code=REASON_PASSED_RESUME,
                reason_message="新路径验证通过，保留会话与已确认字节，可从下一未确认字节续传",
                reason_class="validation",
                resume_offset_bytes=candidate_relative,
                resume_absolute_bytes=candidate_absolute,
                direct_resumable=True,
            )
            return decision

        if validation_status == VALIDATING:
            decision.update(
                decision=DECISION_PENDING,
                reason_code=REASON_PENDING_VALIDATION,
                reason_message="新路径仍在验证中；既有流可继续接收已确认字节，未完成流等待终局裁决",
                reason_class="validation",
                waiting_for_validation=True,
            )
            return decision

        if validation_status == TIMEOUT:
            decision.update(
                decision=DECISION_INTERRUPTED,
                reason_code=REASON_VALIDATION_TIMEOUT,
                reason_message="路径验证响应超时；未完成流不能直接迁移续传，需按已确认字节重新发起任务",
                reason_class="validation",
                detail_code="validation_response_timeout",
                interruption_reason=REASON_VALIDATION_TIMEOUT,
                interruption_class="validation_timeout",
                needs_restart=True,
            )
            return decision

        decision.update(
            decision=DECISION_INTERRUPTED,
            reason_code=REASON_VALIDATION_FAILED,
            reason_message="新路径验证失败；该连接上未完成流的迁移续传范围中断，需重新发起任务",
            reason_class="validation",
            detail_code=governing.get("validation", {}).get("reason_code", "validation_failed"),
            interruption_reason=REASON_VALIDATION_FAILED,
            interruption_class="validation_failed",
            needs_restart=True,
        )
        return decision


def analyze_connection(
    bundle: Bundle,
    connection: dict[str, Any],
    on_migration_update: MigrationCallback | None = None,
) -> dict[str, Any]:
    return ConnectionStateMachine(bundle, connection, on_migration_update).run()
