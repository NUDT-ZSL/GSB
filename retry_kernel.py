#!/usr/bin/env python3
"""Offline retry decision kernel for build-artifact proxy failures."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional


SCHEMA_VERSION = "1.0"
ENGINE_NAME = "offline-build-retry-kernel"

TRANSIENT_EVENT_TYPES = {
    "connection_reset",
    "read_timeout",
    "http_502",
    "http_503",
}

REASON_ORDER = (
    "non_idempotent",
    "suspected_partial_execution",
    "retry_limit_reached",
    "persistent_failure",
)

REASON_LABELS = {
    "non_idempotent": "非幂等",
    "suspected_partial_execution": "疑似部分执行",
    "retry_limit_reached": "已达重试上限",
    "persistent_failure": "持久故障",
}

SUMMARY_METRICS = (
    "request_count",
    "retryable_count",
    "non_retryable_count",
    "initial_success_count",
    "transient_count",
    "persistent_count",
    "retry_success_count",
    "final_failure_count",
)


class KernelInputError(ValueError):
    """Raised when input documents do not satisfy the kernel contract."""


@dataclass
class BuildRequest:
    request_id: str
    sequence: int
    input_index: int
    method: str
    artifact_url: str
    body_sha256: str
    idempotency_key: str
    body_total_bytes: int
    method_semantics_allowed: Optional[bool]
    method_semantics_source: str


@dataclass
class ProxyLog:
    log_id: str
    request_id: str
    attempt: int
    input_index: int
    timestamp_ms: int
    sent_bytes: int
    body_total_bytes: Optional[int]
    status_code: Optional[int]
    outcome: str
    response_headers_complete: Optional[bool]
    response_header_bytes: int
    connection_interrupted: bool
    event_id: Optional[str]
    error_type: Optional[str]


@dataclass
class FaultEvent:
    event_id: str
    request_id: Optional[str]
    artifact_url: str
    attempt: Optional[int]
    event_type: str
    timestamp_ms: int
    status_code: Optional[int]
    fault_group_id: str
    input_index: int
    source: str = "event_file"

    @property
    def is_success(self) -> bool:
        return self.event_type in {"success", "ok", "none"}


@dataclass
class GroupInfo:
    group_id: str
    representative_event_id: str
    window_index: int
    failure_sequence: int
    base_classification: str
    classification: str
    basis_event_ids: list[str]
    threshold_basis_event_ids: list[str]
    group_event_ids: list[str] = field(default_factory=list)


@dataclass
class Attribution:
    event: FaultEvent
    group: GroupInfo
    own_window_index: int
    own_window_start_ms: int
    own_window_end_ms: int
    base_classification: str
    classification: str
    classification_basis: str
    counted_for_threshold: bool
    window_failure_count: int


@dataclass
class AttemptEvaluation:
    attempt: int
    log_id: Optional[str]
    outcome: str
    status_code: Optional[int]
    evidence_source: str
    event: Optional[FaultEvent]
    attribution: Optional[Attribution]


@dataclass
class RequestResult:
    request: BuildRequest
    idempotency: dict[str, Any]
    partial: dict[str, Any]
    initial_attempt: AttemptEvaluation
    attempts: list[AttemptEvaluation]
    baseline_status: str
    final_status: str
    retry_eligible: bool
    retry_allowed: bool
    retry_attempt_count: int
    retry_denial_reasons: list[str]
    review_reason_codes: list[str]
    reason_evidence: dict[str, dict[str, list[str]]]
    last_failure_event: Optional[FaultEvent]
    last_failure_attribution: Optional[Attribution]

    @property
    def initial_failed(self) -> bool:
        return self.initial_attempt.outcome == "failure"

    @property
    def fault_classification(self) -> str:
        if self.last_failure_attribution is None:
            return "none"
        return self.last_failure_attribution.classification

    @property
    def fault_event_type(self) -> str:
        if self.last_failure_event is None:
            return "none"
        return self.last_failure_event.event_type


@dataclass
class PipelineResult:
    records: list[dict[str, Any]]
    request_results: list[RequestResult]
    attributions: dict[str, Attribution]
    policy: dict[str, Any]
    log_count: int
    event_count: int
    synthetic_event_count: int


def _first(mapping: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return default


def _as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    try:
        return int(str(value).strip())
    except ValueError:
        return default


def _as_optional_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def _as_bool(value: Any, default: Optional[bool] = None) -> Optional[bool]:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "y", "success", "succeeded", "ok"}:
        return True
    if text in {"false", "0", "no", "n", "failure", "failed", "error"}:
        return False
    return default


def _as_string(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def parse_timestamp_ms(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        number = float(value)
        if abs(number) < 100_000_000_000:
            number *= 1000.0
        return int(round(number))
    text = str(value).strip()
    try:
        number = float(text)
    except ValueError:
        pass
    else:
        if abs(number) < 100_000_000_000:
            number *= 1000.0
        return int(round(number))
    iso_text = text
    if iso_text.endswith("Z"):
        iso_text = iso_text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(iso_text)
    except ValueError as exc:
        raise KernelInputError(f"invalid timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(round(parsed.timestamp() * 1000.0))


def iso_timestamp(timestamp_ms: int) -> str:
    return (
        datetime.fromtimestamp(timestamp_ms / 1000.0, tz=timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _normalize_event_type(value: Any, status_code: Optional[int] = None) -> str:
    text = _as_string(value).lower()
    if not text and status_code is not None:
        return f"http_{status_code}"
    text = text.replace("-", "_").replace(" ", "_")
    aliases = {
        "reset": "connection_reset",
        "tcp_reset": "connection_reset",
        "connectionreset": "connection_reset",
        "timeout": "read_timeout",
        "readtimeout": "read_timeout",
        "gateway_timeout": "http_504",
        "service_unavailable": "http_503",
        "bad_gateway": "http_502",
        "502": "http_502",
        "503": "http_503",
        "occasional_502": "http_502",
        "occasional_503": "http_503",
        "occasional_http_502": "http_502",
        "occasional_http_503": "http_503",
        "transient_502": "http_502",
        "transient_503": "http_503",
        "sporadic_502": "http_502",
        "sporadic_503": "http_503",
        "success": "success",
        "ok": "success",
    }
    normalized = aliases.get(text, text)
    if normalized in {
        "http_error",
        "upstream_error",
        "server_error",
        "gateway_error",
        "5xx",
    } and status_code is not None:
        return f"http_{status_code}"
    return normalized


def _normalize_method(value: Any) -> str:
    return _as_string(value).upper()


def read_records(path: Path) -> list[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise KernelInputError(f"cannot read {path}: {exc}") from exc
    stripped = text.lstrip()
    if not stripped:
        return []
    if stripped.startswith("["):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise KernelInputError(f"invalid JSON array in {path}: {exc}") from exc
        if not isinstance(payload, list) or not all(
            isinstance(item, dict) for item in payload
        ):
            raise KernelInputError(f"{path} must contain an array of JSON objects")
        return payload
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise KernelInputError(f"invalid JSONL in {path}:{line_number}: {exc}") from exc
        if not isinstance(record, dict):
            raise KernelInputError(f"{path}:{line_number} must be a JSON object")
        records.append(record)
    return records


def read_policy(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise KernelInputError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise KernelInputError(f"invalid policy JSON in {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise KernelInputError(f"{path} must contain a JSON object")
    nested = payload.get("retry_policy")
    if isinstance(nested, dict):
        payload = nested
    return payload


def normalize_policy(raw: dict[str, Any]) -> dict[str, Any]:
    max_retries_value = _first(raw, "max_retries", "max_retry_count")
    if max_retries_value is None and "max_attempts" in raw:
        max_retries_value = max(0, _as_int(raw["max_attempts"], 1) - 1)
    max_retries = _as_int(max_retries_value, 0)
    window_seconds = _as_int(
        _first(raw, "failure_window_seconds", "window_seconds", "failure_window_sec"),
        300,
    )
    threshold = _as_int(
        _first(raw, "persistent_failure_threshold", "failure_threshold"), 3
    )
    origin_raw = _first(raw, "window_origin_epoch_ms", "window_origin", default=0)
    origin_ms = parse_timestamp_ms(origin_raw, 0)
    if max_retries < 0:
        raise KernelInputError("max_retries must be >= 0")
    if window_seconds <= 0:
        raise KernelInputError("failure_window_seconds must be > 0")
    if threshold <= 0:
        raise KernelInputError("persistent_failure_threshold must be > 0")

    configured_transient = _first(
        raw, "transient_event_types", "transient_fault_types", default=[]
    )
    if configured_transient is None:
        configured_transient = []
    if not isinstance(configured_transient, list):
        raise KernelInputError("transient_event_types must be a list")
    transient_types = set(TRANSIENT_EVENT_TYPES)
    transient_types.update(
        _normalize_event_type(item) for item in configured_transient if _as_string(item)
    )

    semantic_map = _first(
        raw, "method_semantics", "idempotent_method_semantics", default={}
    )
    if semantic_map is None:
        semantic_map = {}
    semantics: dict[str, bool] = {"PUT": True, "DELETE": True}
    if isinstance(semantic_map, list):
        for method in semantic_map:
            semantics[_normalize_method(method)] = True
    elif isinstance(semantic_map, dict):
        for method, allowed in semantic_map.items():
            semantics[_normalize_method(method)] = bool(_as_bool(allowed, False))
    else:
        raise KernelInputError("method_semantics must be an object or a list")

    return {
        "seed": _as_int(raw.get("seed"), 0),
        "max_retries": max_retries,
        "failure_window_seconds": window_seconds,
        "failure_window_ms": window_seconds * 1000,
        "persistent_failure_threshold": threshold,
        "window_origin_epoch_ms": origin_ms,
        "transient_event_types": sorted(transient_types),
        "transient_event_type_set": transient_types,
        "method_semantics": semantics,
    }


def _derive_semantics(
    raw: dict[str, Any], method: str, policy: dict[str, Any]
) -> tuple[Optional[bool], str]:
    if method in {"GET", "HEAD"}:
        return True, "http_method"
    if method not in {"PUT", "DELETE"}:
        return None, "not_applicable"
    explicit = _first(
        raw,
        "method_semantics_allowed",
        "method_semantics_allow_idempotent",
        "allow_idempotent_retry",
        default=None,
    )
    if explicit is not None:
        return bool(_as_bool(explicit, False)), "request"
    semantics = policy["method_semantics"]
    if method in semantics:
        return bool(semantics[method]), "policy"
    return True, "default"


def parse_requests(
    raw_records: list[dict[str, Any]], policy: dict[str, Any]
) -> list[BuildRequest]:
    requests: list[BuildRequest] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_records):
        request_id = _as_string(
            _first(raw, "request_id", "id", "build_request_id")
        )
        if not request_id:
            raise KernelInputError(f"request record {index + 1} has no request_id")
        if request_id in seen_ids:
            raise KernelInputError(f"duplicate request_id: {request_id}")
        seen_ids.add(request_id)
        method = _normalize_method(_first(raw, "method", "http_method"))
        if not method:
            raise KernelInputError(f"request {request_id} has no method")
        artifact_url = _as_string(
            _first(raw, "artifact_url", "url", "upstream_url")
        )
        if not artifact_url:
            raise KernelInputError(f"request {request_id} has no artifact_url")
        body_sha256 = _as_string(
            _first(raw, "body_sha256", "body_digest", "content_sha256")
        )
        idempotency_key = _as_string(
            _first(raw, "idempotency_key", "idempotency_token", "idempotency_id")
        )
        body_total_bytes = max(
            0,
            _as_int(
                _first(raw, "body_total_bytes", "body_bytes", "content_length"), 0
            ),
        )
        semantics_allowed, semantics_source = _derive_semantics(raw, method, policy)
        sequence = _as_int(_first(raw, "sequence", "seq", "order"), index + 1)
        requests.append(
            BuildRequest(
                request_id=request_id,
                sequence=sequence,
                input_index=index,
                method=method,
                artifact_url=artifact_url,
                body_sha256=body_sha256,
                idempotency_key=idempotency_key,
                body_total_bytes=body_total_bytes,
                method_semantics_allowed=semantics_allowed,
                method_semantics_source=semantics_source,
            )
        )
    return sorted(requests, key=lambda item: (item.sequence, item.input_index))


def _infer_log_outcome(
    raw: dict[str, Any], status_code: Optional[int], event_id: Optional[str]
) -> str:
    raw_outcome = _as_string(
        _first(raw, "outcome", "result", "status", "attempt_outcome")
    ).lower()
    if raw_outcome in {"success", "succeeded", "ok", "pass", "passed"}:
        return "success"
    if raw_outcome in {"failure", "failed", "error", "fail"}:
        return "failure"
    success_flag = _as_bool(raw.get("success"), None)
    if success_flag is not None:
        return "success" if success_flag else "failure"
    if status_code is not None:
        return "success" if 200 <= status_code < 400 else "failure"
    if event_id or _as_string(_first(raw, "error_type", "failure_type")):
        return "failure"
    return "failure"


def parse_logs(
    raw_records: list[dict[str, Any]], requests_by_id: dict[str, BuildRequest]
) -> list[ProxyLog]:
    logs: list[ProxyLog] = []
    seen_ids: set[str] = set()
    seen_attempts: set[tuple[str, int]] = set()
    per_request_attempt_counter: dict[str, int] = {}
    for index, raw in enumerate(raw_records):
        log_id = _as_string(_first(raw, "log_id", "id", "proxy_log_id"))
        if not log_id:
            raise KernelInputError(f"log record {index + 1} has no log_id")
        if log_id in seen_ids:
            raise KernelInputError(f"duplicate log_id: {log_id}")
        seen_ids.add(log_id)
        request_id = _as_string(
            _first(raw, "request_id", "build_request_id", "idempotency_id")
        )
        if request_id not in requests_by_id:
            raise KernelInputError(f"log {log_id} references unknown request {request_id}")
        attempt_raw = _first(raw, "attempt", "attempt_number", "attempt_no")
        if attempt_raw is None:
            attempt = per_request_attempt_counter.get(request_id, 0)
            per_request_attempt_counter[request_id] = attempt + 1
        else:
            attempt = _as_int(attempt_raw, 0)
            per_request_attempt_counter[request_id] = max(
                per_request_attempt_counter.get(request_id, 0), attempt + 1
            )
        if (request_id, attempt) in seen_attempts:
            raise KernelInputError(
                f"duplicate attempt {attempt} for request {request_id}"
            )
        seen_attempts.add((request_id, attempt))
        status_code = _as_optional_int(
            _first(raw, "status_code", "http_status", "response_status")
        )
        event_id_raw = _first(raw, "event_id", "fault_event_id")
        event_id = _as_string(event_id_raw) or None
        body_total_raw = _first(
            raw,
            "body_total_bytes",
            "request_body_bytes",
            "request_body_total_bytes",
            "content_length",
        )
        body_total_bytes = (
            max(0, _as_int(body_total_raw, 0))
            if body_total_raw is not None
            else None
        )
        headers_complete = _as_bool(
            _first(
                raw,
                "response_headers_complete",
                "headers_complete",
                "response_header_complete",
            ),
            None,
        )
        header_bytes = max(
            0,
            _as_int(
                _first(
                    raw,
                    "response_header_bytes",
                    "received_header_bytes",
                    "headers_received_bytes",
                    "response_bytes_received",
                    "received_bytes",
                ),
                0,
            ),
        )
        interrupted = bool(
            _as_bool(
                _first(
                    raw,
                    "connection_interrupted",
                    "connection_reset",
                    "reset",
                ),
                False,
            )
        )
        logs.append(
            ProxyLog(
                log_id=log_id,
                request_id=request_id,
                attempt=attempt,
                input_index=index,
                timestamp_ms=parse_timestamp_ms(
                    _first(raw, "timestamp_ms", "timestamp", "time"), 0
                ),
                sent_bytes=max(
                    0,
                    _as_int(
                        _first(
                            raw,
                            "sent_bytes",
                            "request_bytes_sent",
                            "forwarded_bytes",
                            "bytes_sent",
                        ),
                        0,
                    ),
                ),
                body_total_bytes=body_total_bytes,
                status_code=status_code,
                outcome=_infer_log_outcome(raw, status_code, event_id),
                response_headers_complete=headers_complete,
                response_header_bytes=header_bytes,
                connection_interrupted=interrupted,
                event_id=event_id,
                error_type=(
                    _as_string(_first(raw, "error_type", "failure_type")) or None
                ),
            )
        )
    return sorted(
        logs, key=lambda item: (item.request_id, item.attempt, item.input_index)
    )


def parse_events(
    raw_records: list[dict[str, Any]], requests_by_id: dict[str, BuildRequest]
) -> list[FaultEvent]:
    events: list[FaultEvent] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_records):
        event_id = _as_string(_first(raw, "event_id", "id", "fault_event_id"))
        if not event_id:
            raise KernelInputError(f"event record {index + 1} has no event_id")
        if event_id in seen_ids:
            raise KernelInputError(f"duplicate event_id: {event_id}")
        seen_ids.add(event_id)
        request_id = _as_string(
            _first(raw, "request_id", "build_request_id", "affected_request_id")
        ) or None
        request = requests_by_id.get(request_id) if request_id else None
        artifact_url = _as_string(
            _first(raw, "artifact_url", "url", "upstream_url")
        )
        if not artifact_url and request is not None:
            artifact_url = request.artifact_url
        if not artifact_url:
            raise KernelInputError(f"event {event_id} has no artifact_url")
        status_code = _as_optional_int(
            _first(raw, "status_code", "http_status", "response_status")
        )
        event_type = _normalize_event_type(
            _first(raw, "event_type", "fault_type", "type"), status_code
        )
        if not event_type:
            raise KernelInputError(f"event {event_id} has no event_type")
        attempt_raw = _first(raw, "attempt", "attempt_number", "attempt_no")
        attempt = _as_optional_int(attempt_raw)
        fault_group_id = _as_string(
            _first(raw, "fault_group_id", "failure_group_id", "logical_request_id")
        )
        if not fault_group_id:
            fault_group_id = request_id or f"event:{event_id}"
        events.append(
            FaultEvent(
                event_id=event_id,
                request_id=request_id,
                artifact_url=artifact_url,
                attempt=attempt,
                event_type=event_type,
                timestamp_ms=parse_timestamp_ms(
                    _first(raw, "timestamp_ms", "timestamp", "occurred_at", "time"), 0
                ),
                status_code=status_code,
                fault_group_id=fault_group_id,
                input_index=index,
            )
        )
    return events


def _attach_events_to_logs(
    logs: list[ProxyLog],
    events: list[FaultEvent],
    requests_by_id: dict[str, BuildRequest],
) -> tuple[list[FaultEvent], dict[str, FaultEvent], dict[tuple[str, int], FaultEvent]]:
    events = [event for event in events]
    by_id = {event.event_id: event for event in events}
    by_attempt: dict[tuple[str, int], FaultEvent] = {}
    logs_by_event: dict[str, ProxyLog] = {
        log.event_id: log for log in logs if log.event_id
    }
    for log in logs:
        if log.event_id and log.event_id in by_id:
            event = by_id[log.event_id]
            if not event.request_id:
                event.request_id = log.request_id
            if not event.artifact_url:
                event.artifact_url = requests_by_id[log.request_id].artifact_url
            if event.attempt is None:
                event.attempt = log.attempt
            by_attempt[(log.request_id, log.attempt)] = event
    for event in events:
        if event.request_id and event.attempt is not None:
            by_attempt.setdefault((event.request_id, event.attempt), event)
        if event.source == "event_file" and event.event_id in logs_by_event:
            log = logs_by_event[event.event_id]
            if not event.request_id:
                event.request_id = log.request_id
            if event.attempt is None:
                event.attempt = log.attempt

    synthetic_count = 0
    for log in logs:
        if log.outcome != "failure":
            continue
        existing = None
        if log.event_id:
            existing = by_id.get(log.event_id)
        if existing is None:
            existing = by_attempt.get((log.request_id, log.attempt))
        if existing is not None:
            if not existing.request_id:
                existing.request_id = log.request_id
            by_attempt[(log.request_id, log.attempt)] = existing
            continue
        event_id = log.event_id or f"evt-auto:{log.log_id}"
        if event_id in by_id:
            by_attempt[(log.request_id, log.attempt)] = by_id[event_id]
            continue
        request = requests_by_id[log.request_id]
        event = FaultEvent(
            event_id=event_id,
            request_id=log.request_id,
            artifact_url=request.artifact_url,
            attempt=log.attempt,
            event_type=(
                _normalize_event_type(log.error_type, log.status_code)
                or "unknown_failure"
            ),
            timestamp_ms=log.timestamp_ms,
            status_code=log.status_code,
            fault_group_id=log.request_id,
            input_index=10**9 + log.input_index,
            source="log_fallback",
        )
        events.append(event)
        by_id[event_id] = event
        by_attempt[(log.request_id, log.attempt)] = event
        synthetic_count += 1
    return events, by_id, by_attempt


def classify_events(
    events: list[FaultEvent], policy: dict[str, Any]
) -> dict[str, Attribution]:
    window_ms = policy["failure_window_ms"]
    origin_ms = policy["window_origin_epoch_ms"]
    threshold = policy["persistent_failure_threshold"]
    transient_types = policy["transient_event_type_set"]
    by_artifact: dict[str, list[FaultEvent]] = {}
    for event in events:
        if event.is_success:
            continue
        by_artifact.setdefault(event.artifact_url, []).append(event)

    attributions: dict[str, Attribution] = {}
    for artifact_url in sorted(by_artifact):
        sorted_events = sorted(
            by_artifact[artifact_url],
            key=lambda item: (item.timestamp_ms, item.event_id, item.input_index),
        )
        window_groups: dict[int, list[str]] = {}
        group_info: dict[str, GroupInfo] = {}
        counted_groups: set[str] = set()
        draft: dict[str, tuple[FaultEvent, GroupInfo, int, bool]] = {}
        for event in sorted_events:
            window_index = (event.timestamp_ms - origin_ms) // window_ms
            group_id = event.fault_group_id
            if group_id in counted_groups:
                info = group_info[group_id]
                info.group_event_ids.append(event.event_id)
                base_classification = (
                    "transient"
                    if event.event_type in transient_types
                    else "persistent"
                )
                threshold_reached = info.failure_sequence >= threshold
                classification = (
                    "persistent"
                    if base_classification == "persistent" or threshold_reached
                    else "transient"
                )
                if base_classification == "persistent":
                    classification_basis = "event_type_persistent"
                elif threshold_reached:
                    classification_basis = "threshold_reached"
                else:
                    classification_basis = "event_type_transient_below_threshold"
                draft[event.event_id] = (
                    event,
                    info,
                    window_index,
                    False,
                    base_classification,
                    classification,
                    classification_basis,
                )
                continue

            counted_groups.add(group_id)
            groups = window_groups.setdefault(window_index, [])
            groups.append(group_id)
            sequence = len(groups)
            base_classification = (
                "transient" if event.event_type in transient_types else "persistent"
            )
            classification = (
                "persistent"
                if base_classification == "persistent" or sequence >= threshold
                else "transient"
            )
            representatives = [
                group_info[item].representative_event_id for item in groups[:-1]
            ] + [event.event_id]
            if base_classification == "transient" and sequence >= threshold:
                threshold_basis = representatives[-threshold:]
            else:
                threshold_basis = []
            if base_classification == "persistent":
                classification_basis = "event_type_persistent"
            elif sequence >= threshold:
                classification_basis = "threshold_reached"
            else:
                classification_basis = "event_type_transient_below_threshold"
            info = GroupInfo(
                group_id=group_id,
                representative_event_id=event.event_id,
                window_index=window_index,
                failure_sequence=sequence,
                base_classification=base_classification,
                classification=classification,
                basis_event_ids=representatives,
                threshold_basis_event_ids=threshold_basis,
                group_event_ids=[event.event_id],
            )
            group_info[group_id] = info
            draft[event.event_id] = (
                event,
                info,
                window_index,
                True,
                base_classification,
                classification,
                classification_basis,
            )

        for event_id, (
            event,
            info,
            own_window_index,
            counted,
            base_classification,
            classification,
            classification_basis,
        ) in draft.items():
            own_start = origin_ms + own_window_index * window_ms
            attributions[event_id] = Attribution(
                event=event,
                group=info,
                own_window_index=own_window_index,
                own_window_start_ms=own_start,
                own_window_end_ms=own_start + window_ms,
                base_classification=base_classification,
                classification=classification,
                classification_basis=classification_basis,
                counted_for_threshold=counted,
                window_failure_count=len(window_groups.get(info.window_index, [])),
            )
    return attributions


def assess_idempotency(
    request: BuildRequest, policy: dict[str, Any]
) -> dict[str, Any]:
    method = request.method
    digest_present = bool(request.body_sha256)
    key_present = bool(request.idempotency_key)
    key_matches = (
        digest_present
        and key_present
        and request.idempotency_key == request.body_sha256
    )
    if method in {"GET", "HEAD"}:
        idempotent = True
        rule = "get_head_always_idempotent"
        semantics = True
    elif method in {"PUT", "DELETE"}:
        idempotent = bool(
            digest_present and request.method_semantics_allowed is True
        )
        rule = "put_delete_require_digest_and_allowed_semantics"
        semantics = request.method_semantics_allowed
    elif method in {"POST", "PATCH"}:
        idempotent = key_matches
        rule = "post_patch_require_matching_idempotency_key"
        semantics = None
    else:
        idempotent = False
        rule = "method_not_retryable"
        semantics = None
    return {
        "method": method,
        "method_rule": rule,
        "method_semantics_allowed": semantics,
        "method_semantics_source": request.method_semantics_source,
        "body_digest_present": digest_present,
        "idempotency_key_present": key_present,
        "idempotency_key_matches_body_digest": key_matches,
        "idempotent": idempotent,
    }


def assess_partial_execution(
    request: BuildRequest, log: ProxyLog
) -> dict[str, Any]:
    body_total = (
        log.body_total_bytes
        if log.body_total_bytes is not None
        else request.body_total_bytes
    )
    bytes_incomplete = (
        log.sent_bytes > 0 and body_total > 0 and log.sent_bytes < body_total
    )
    headers_complete = log.response_headers_complete
    header_bytes = log.response_header_bytes
    headers_incomplete_after_interrupt = bool(
        log.connection_interrupted
        and headers_complete is not True
        and (header_bytes > 0 or log.status_code is not None)
    )
    return {
        "log_id": log.log_id,
        "sent_bytes": log.sent_bytes,
        "body_total_bytes": body_total,
        "response_headers_complete": headers_complete,
        "response_header_bytes": header_bytes,
        "connection_interrupted": log.connection_interrupted,
        "bytes_incomplete": bytes_incomplete,
        "headers_incomplete_after_interrupt": headers_incomplete_after_interrupt,
        "partially_executed": bytes_incomplete
        or headers_incomplete_after_interrupt,
    }


def _attempt_from_log(
    log: ProxyLog,
    event: Optional[FaultEvent],
    attributions: dict[str, Attribution],
) -> AttemptEvaluation:
    attribution = None
    if event is not None:
        attribution = attributions.get(event.event_id)
    return AttemptEvaluation(
        attempt=log.attempt,
        log_id=log.log_id,
        outcome=log.outcome,
        status_code=log.status_code,
        evidence_source="proxy_log",
        event=event,
        attribution=attribution,
    )


def _attempt_without_log(
    request_id: str,
    attempt: int,
    events_by_attempt: dict[tuple[str, int], FaultEvent],
    attributions: dict[str, Attribution],
) -> AttemptEvaluation:
    event = events_by_attempt.get((request_id, attempt))
    if event is None:
        return AttemptEvaluation(
            attempt=attempt,
            log_id=None,
            outcome="success",
            status_code=None,
            evidence_source="absence_of_failure_event",
            event=None,
            attribution=None,
        )
    return AttemptEvaluation(
        attempt=attempt,
        log_id=None,
        outcome="failure",
        status_code=event.status_code,
        evidence_source="failure_event_without_log",
        event=event,
        attribution=attributions.get(event.event_id),
    )


def _stable_unique(values: Iterable[Optional[str]]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if value is None or value == "" or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def _reason_evidence(
    code: str,
    initial: AttemptEvaluation,
    evaluated: list[AttemptEvaluation],
    partial: dict[str, Any],
) -> dict[str, list[str]]:
    if code in {"non_idempotent", "suspected_partial_execution"}:
        relevant = [initial]
    elif code == "retry_limit_reached":
        relevant = [attempt for attempt in evaluated if attempt.outcome == "failure"]
    else:
        relevant = [
            attempt
            for attempt in evaluated
            if attempt.outcome == "failure"
            and attempt.attribution is not None
            and attempt.attribution.classification == "persistent"
        ]
    if code == "suspected_partial_execution" and partial.get("log_id"):
        relevant = [
            attempt
            for attempt in evaluated
            if attempt.log_id == partial.get("log_id")
            or (
                attempt.log_id is not None
                and attempt.outcome == "failure"
                and attempt is initial
            )
        ]
    return {
        "log_ids": _stable_unique(attempt.log_id for attempt in relevant),
        "event_ids": _stable_unique(
            attempt.event.event_id if attempt.event else None for attempt in relevant
        ),
    }


def evaluate_request(
    request: BuildRequest,
    logs_by_request: dict[str, list[ProxyLog]],
    events_by_attempt: dict[tuple[str, int], FaultEvent],
    attributions: dict[str, Attribution],
    policy: dict[str, Any],
) -> RequestResult:
    request_logs = logs_by_request.get(request.request_id, [])
    if not request_logs:
        raise KernelInputError(f"request {request.request_id} has no proxy log")
    idempotency = assess_idempotency(request, policy)
    initial_log = next(
        (log for log in request_logs if log.attempt == 0), request_logs[0]
    )
    initial_event = events_by_attempt.get(
        (request.request_id, initial_log.attempt)
    )
    if initial_event is None and initial_log.event_id:
        initial_event = next(
            (
                event
                for event in events_by_attempt.values()
                if event.event_id == initial_log.event_id
            ),
            None,
        )
    initial = _attempt_from_log(initial_log, initial_event, attributions)
    partial = assess_partial_execution(request, initial_log)
    baseline_status = initial.outcome
    structural_denials: list[str] = []
    if not idempotency["idempotent"]:
        structural_denials.append("non_idempotent")
    if partial["partially_executed"]:
        structural_denials.append("suspected_partial_execution")

    evaluated: list[AttemptEvaluation] = [initial]
    retry_allowed = False
    retry_denial_reasons = list(structural_denials)
    final_status = initial.outcome
    max_retries = policy["max_retries"]
    stop_reason: Optional[str] = None

    if initial.outcome == "failure":
        initial_classification = (
            initial.attribution.classification
            if initial.attribution is not None
            else "persistent"
        )
        if initial_classification == "persistent":
            retry_denial_reasons.append("persistent_failure")
        if structural_denials or initial_classification == "persistent":
            stop_reason = "denied"
        elif max_retries <= 0:
            retry_denial_reasons.append("retry_limit_reached")
            stop_reason = "limit"
        else:
            retry_allowed = True
            logs_by_attempt = {log.attempt: log for log in request_logs}
            initial_attempt_number = initial_log.attempt
            for retry_index in range(1, max_retries + 1):
                retry_attempt = initial_attempt_number + retry_index
                log = logs_by_attempt.get(retry_attempt)
                if log is not None:
                    event = events_by_attempt.get((request.request_id, retry_attempt))
                    if event is None and log.event_id:
                        event = next(
                            (
                                item
                                for item in events_by_attempt.values()
                                if item.event_id == log.event_id
                            ),
                            None,
                        )
                    attempt_result = _attempt_from_log(log, event, attributions)
                else:
                    attempt_result = _attempt_without_log(
                        request.request_id,
                        retry_attempt,
                        events_by_attempt,
                        attributions,
                    )
                evaluated.append(attempt_result)
                if attempt_result.outcome == "success":
                    final_status = "success"
                    break
                classification = (
                    attempt_result.attribution.classification
                    if attempt_result.attribution is not None
                    else "persistent"
                )
                if classification == "persistent":
                    stop_reason = "persistent"
                    if retry_index == max_retries:
                        stop_reason = "persistent_and_limit"
                    break
                if retry_index == max_retries:
                    stop_reason = "limit"
                    break
            else:
                stop_reason = "limit"

    review_codes: set[str] = set()
    if final_status == "failure":
        review_codes.update(structural_denials)
        for attempt in evaluated:
            if (
                attempt.outcome == "failure"
                and attempt.attribution is not None
                and attempt.attribution.classification == "persistent"
            ):
                review_codes.add("persistent_failure")
        if stop_reason in {"limit", "persistent_and_limit"}:
            review_codes.add("retry_limit_reached")

    ordered_review_codes = [code for code in REASON_ORDER if code in review_codes]
    reason_evidence = {
        code: _reason_evidence(code, initial, evaluated, partial)
        for code in ordered_review_codes
    }
    failure_attempts = [
        attempt for attempt in evaluated if attempt.outcome == "failure"
    ]
    last_failure = failure_attempts[-1] if failure_attempts else None
    retry_attempt_count = max(0, len(evaluated) - 1)
    retry_eligible = not structural_denials
    return RequestResult(
        request=request,
        idempotency=idempotency,
        partial=partial,
        initial_attempt=initial,
        attempts=evaluated,
        baseline_status=baseline_status,
        final_status=final_status,
        retry_eligible=retry_eligible,
        retry_allowed=retry_allowed,
        retry_attempt_count=retry_attempt_count,
        retry_denial_reasons=retry_denial_reasons,
        review_reason_codes=ordered_review_codes,
        reason_evidence=reason_evidence,
        last_failure_event=last_failure.event if last_failure else None,
        last_failure_attribution=last_failure.attribution if last_failure else None,
    )


def _evidence_for_result(result: RequestResult) -> tuple[list[str], list[str]]:
    log_ids: list[Optional[str]] = []
    event_ids: list[Optional[str]] = []
    for attempt in result.attempts:
        log_ids.append(attempt.log_id)
        if attempt.event is not None:
            event_ids.append(attempt.event.event_id)
    return _stable_unique(log_ids), _stable_unique(event_ids)


def decision_record(result: RequestResult) -> dict[str, Any]:
    log_ids, event_ids = _evidence_for_result(result)
    last_attempt = result.attempts[-1]
    return {
        "record_type": "request_decision",
        "request_id": result.request.request_id,
        "sequence": result.request.sequence,
        "method": result.request.method,
        "artifact_url": result.request.artifact_url,
        "body_sha256": result.request.body_sha256,
        "idempotency_key": result.request.idempotency_key,
        "body_total_bytes": result.request.body_total_bytes,
        "idempotent": result.idempotency["idempotent"],
        "idempotency_basis": result.idempotency,
        "partially_executed": result.partial["partially_executed"],
        "partial_execution_basis": result.partial,
        "initial_log_id": result.initial_attempt.log_id,
        "initial_outcome": result.initial_attempt.outcome,
        "initial_status_code": result.initial_attempt.status_code,
        "terminal_attempt": last_attempt.attempt,
        "terminal_log_id": last_attempt.log_id,
        "last_failure_event_id": (
            result.last_failure_event.event_id
            if result.last_failure_event is not None
            else None
        ),
        "last_failure_event_type": result.fault_event_type,
        "fault_classification": result.fault_classification,
        "fault_event_ids": event_ids,
        "retry_eligible": result.retry_eligible,
        "retry_allowed": result.retry_allowed,
        "retry_attempt_count": result.retry_attempt_count,
        "retry_denial_reasons": result.retry_denial_reasons,
        "review_reason_codes": result.review_reason_codes,
        "final_status": result.final_status,
        "evidence_log_ids": log_ids,
        "evidence_event_ids": event_ids,
    }


def attribution_record(
    attribution: Attribution, window_origin_ms: int, window_ms: int
) -> dict[str, Any]:
    group = attribution.group
    class_start = window_origin_ms + group.window_index * window_ms
    return {
        "record_type": "fault_attribution",
        "event_id": attribution.event.event_id,
        "request_id": attribution.event.request_id,
        "artifact_url": attribution.event.artifact_url,
        "attempt": attribution.event.attempt,
        "event_type": attribution.event.event_type,
        "status_code": attribution.event.status_code,
        "timestamp_epoch_ms": attribution.event.timestamp_ms,
        "timestamp": iso_timestamp(attribution.event.timestamp_ms),
        "window_index": attribution.own_window_index,
        "window_start_epoch_ms": attribution.own_window_start_ms,
        "window_end_epoch_ms": attribution.own_window_end_ms,
        "window_start": iso_timestamp(attribution.own_window_start_ms),
        "window_end": iso_timestamp(attribution.own_window_end_ms),
        "fault_group_id": group.group_id,
        "group_event_ids": group.group_event_ids,
        "counted_for_threshold": attribution.counted_for_threshold,
        "retry_suppressed_as_duplicate": not attribution.counted_for_threshold,
        "failure_sequence": group.failure_sequence,
        "window_failure_count": attribution.window_failure_count,
        "classification_window_index": group.window_index,
        "classification_window_start_epoch_ms": class_start,
        "classification_window_end_epoch_ms": class_start + window_ms,
        "base_classification": attribution.base_classification,
        "persistent_threshold": None,
        "classification": attribution.classification,
        "classification_basis": attribution.classification_basis,
        "basis_event_ids": group.basis_event_ids,
        "threshold_basis_event_ids": group.threshold_basis_event_ids,
    }


def attempt_record(result: RequestResult, attempt: AttemptEvaluation) -> dict[str, Any]:
    attribution = attempt.attribution
    return {
        "record_type": "retry_attempt",
        "request_id": result.request.request_id,
        "method": result.request.method,
        "artifact_url": result.request.artifact_url,
        "attempt": attempt.attempt,
        "attempt_kind": "initial" if attempt is result.initial_attempt else "retry",
        "log_id": attempt.log_id,
        "evidence_source": attempt.evidence_source,
        "outcome": attempt.outcome,
        "status_code": attempt.status_code,
        "event_id": attempt.event.event_id if attempt.event else None,
        "event_type": attempt.event.event_type if attempt.event else None,
        "fault_classification": (
            attribution.classification if attribution is not None else None
        ),
    }


def comparison_record(result: RequestResult) -> dict[str, Any]:
    baseline = result.baseline_status
    limited = result.final_status
    difference = baseline != limited
    if baseline == "success" and limited == "success":
        category = "unchanged_success"
    elif baseline == "failure" and limited == "success" and result.retry_allowed:
        category = "retry_to_success"
    elif baseline == "failure" and limited == "failure" and result.retry_allowed:
        category = "still_failed_after_retry"
    elif baseline == "failure" and limited == "failure":
        category = "retry_prohibited"
    elif baseline == "success" and limited == "failure":
        category = "unexpected_regression"
    else:
        category = "unexpected_change"
    conflict_reason: Optional[str] = None
    if difference and not result.retry_allowed:
        conflict_reason = "status_changed_without_retry_permission"
    elif result.retry_attempt_count > 0 and not result.retry_eligible:
        conflict_reason = "retry_attempted_on_non_retryable_request"
    conflict = conflict_reason is not None
    return {
        "record_type": "baseline_comparison",
        "request_id": result.request.request_id,
        "method": result.request.method,
        "artifact_url": result.request.artifact_url,
        "baseline_status": baseline,
        "limited_retry_status": limited,
        "retry_eligible": result.retry_eligible,
        "retry_allowed": result.retry_allowed,
        "retry_attempt_count": result.retry_attempt_count,
        "difference": difference,
        "difference_allowed": (not difference) or result.retry_allowed,
        "difference_category": category,
        "conflict": conflict,
        "conflict_reason": conflict_reason,
    }


def review_record(result: RequestResult) -> dict[str, Any]:
    reasons = []
    all_log_ids: list[Optional[str]] = []
    all_event_ids: list[Optional[str]] = []
    for code in result.review_reason_codes:
        evidence = result.reason_evidence[code]
        all_log_ids.extend(evidence["log_ids"])
        all_event_ids.extend(evidence["event_ids"])
        reasons.append(
            {
                "reason_code": code,
                "reason_label": REASON_LABELS[code],
                "evidence_log_ids": evidence["log_ids"],
                "evidence_event_ids": evidence["event_ids"],
            }
        )
    return {
        "record_type": "manual_review",
        "request_id": result.request.request_id,
        "method": result.request.method,
        "artifact_url": result.request.artifact_url,
        "final_status": result.final_status,
        "reasons": reasons,
        "evidence_log_ids": _stable_unique(all_log_ids),
        "evidence_event_ids": _stable_unique(all_event_ids),
    }


def _empty_metrics() -> dict[str, int]:
    return {metric: 0 for metric in SUMMARY_METRICS}


def _add_result_metrics(metrics: dict[str, int], result: RequestResult) -> None:
    metrics["request_count"] += 1
    if result.retry_allowed:
        metrics["retryable_count"] += 1
    if result.initial_failed and not result.retry_allowed:
        metrics["non_retryable_count"] += 1
    if not result.initial_failed:
        metrics["initial_success_count"] += 1
    if result.fault_classification == "transient":
        metrics["transient_count"] += 1
    elif result.fault_classification == "persistent":
        metrics["persistent_count"] += 1
    if (
        result.initial_failed
        and result.final_status == "success"
        and result.retry_attempt_count > 0
    ):
        metrics["retry_success_count"] += 1
    if result.final_status == "failure":
        metrics["final_failure_count"] += 1


def summary_record(
    dimension: str, key: str, metrics: dict[str, int]
) -> dict[str, Any]:
    return {
        "record_type": "summary",
        "dimension": dimension,
        "key": key,
        **{metric: metrics[metric] for metric in SUMMARY_METRICS},
    }


def _summaries(
    results: list[RequestResult],
) -> tuple[
    list[dict[str, Any]],
    dict[str, dict[str, int]],
    dict[tuple[str, str], dict[str, int]],
    dict[str, dict[str, int]],
    dict[str, dict[str, int]],
    dict[str, dict[str, int]],
]:
    artifact_metrics: dict[str, dict[str, int]] = {}
    artifact_method_metrics: dict[tuple[str, str], dict[str, int]] = {}
    method_metrics: dict[str, dict[str, int]] = {}
    fault_class_metrics: dict[str, dict[str, int]] = {}
    event_type_metrics: dict[str, dict[str, int]] = {}
    total_metrics = _empty_metrics()
    for result in results:
        artifact = result.request.artifact_url
        method = result.request.method
        fault_class = result.fault_classification
        event_type = result.fault_event_type
        for bucket, key in (
            (artifact_metrics, artifact),
            (artifact_method_metrics, (artifact, method)),
            (method_metrics, method),
            (fault_class_metrics, fault_class),
            (event_type_metrics, event_type),
        ):
            bucket.setdefault(key, _empty_metrics())
            _add_result_metrics(bucket[key], result)
        _add_result_metrics(total_metrics, result)

    records: list[dict[str, Any]] = []
    for key in sorted(artifact_metrics):
        records.append(summary_record("artifact_url", key, artifact_metrics[key]))
    for (artifact, method) in sorted(artifact_method_metrics):
        records.append(
            summary_record(
                "artifact_url_method",
                f"{artifact}|{method}",
                artifact_method_metrics[(artifact, method)],
            )
        )
    for key in sorted(method_metrics):
        records.append(summary_record("method", key, method_metrics[key]))
    for key in sorted(fault_class_metrics):
        records.append(
            summary_record("fault_classification", key, fault_class_metrics[key])
        )
    for key in sorted(event_type_metrics):
        records.append(summary_record("fault_type", key, event_type_metrics[key]))
    records.append(summary_record("total", "total", total_metrics))
    return (
        records,
        artifact_metrics,
        artifact_method_metrics,
        method_metrics,
        fault_class_metrics,
        event_type_metrics,
    )


def summary_consistency_record(
    artifact_metrics: dict[str, dict[str, int]],
    artifact_method_metrics: dict[tuple[str, str], dict[str, int]],
    method_metrics: dict[str, dict[str, int]],
    fault_class_metrics: dict[str, dict[str, int]],
    event_type_metrics: dict[str, dict[str, int]],
    total_metrics: dict[str, int],
) -> dict[str, Any]:
    differences: list[dict[str, Any]] = []
    for artifact in sorted(artifact_metrics):
        method_sum = _empty_metrics()
        for (item_artifact, _method), metrics in artifact_method_metrics.items():
            if item_artifact != artifact:
                continue
            for metric in SUMMARY_METRICS:
                method_sum[metric] += metrics[metric]
        for metric in SUMMARY_METRICS:
            primary = artifact_metrics[artifact][metric]
            comparison = method_sum[metric]
            if primary != comparison:
                differences.append(
                    {
                        "scope": "artifact_vs_method",
                        "key": artifact,
                        "metric": metric,
                        "primary_value": primary,
                        "comparison_value": comparison,
                        "difference": primary - comparison,
                    }
                )
    artifact_sum = _empty_metrics()
    for metrics in artifact_metrics.values():
        for metric in SUMMARY_METRICS:
            artifact_sum[metric] += metrics[metric]
    for metric in SUMMARY_METRICS:
        if artifact_sum[metric] != total_metrics[metric]:
            differences.append(
                {
                    "scope": "artifact_vs_total",
                    "key": "total",
                    "metric": metric,
                    "primary_value": total_metrics[metric],
                    "comparison_value": artifact_sum[metric],
                    "difference": total_metrics[metric] - artifact_sum[metric],
                }
            )
    method_sum = _empty_metrics()
    for metrics in method_metrics.values():
        for metric in SUMMARY_METRICS:
            method_sum[metric] += metrics[metric]
    for metric in SUMMARY_METRICS:
        if method_sum[metric] != total_metrics[metric]:
            differences.append(
                {
                    "scope": "method_vs_total",
                    "key": "total",
                    "metric": metric,
                    "primary_value": total_metrics[metric],
                    "comparison_value": method_sum[metric],
                    "difference": total_metrics[metric] - method_sum[metric],
                }
            )
    fault_sum = _empty_metrics()
    for metrics in fault_class_metrics.values():
        for metric in SUMMARY_METRICS:
            fault_sum[metric] += metrics[metric]
    for metric in SUMMARY_METRICS:
        if fault_sum[metric] != total_metrics[metric]:
            differences.append(
                {
                    "scope": "fault_classification_vs_total",
                    "key": "total",
                    "metric": metric,
                    "primary_value": total_metrics[metric],
                    "comparison_value": fault_sum[metric],
                    "difference": total_metrics[metric] - fault_sum[metric],
                }
            )
    event_type_sum = _empty_metrics()
    for metrics in event_type_metrics.values():
        for metric in SUMMARY_METRICS:
            event_type_sum[metric] += metrics[metric]
    for metric in SUMMARY_METRICS:
        if event_type_sum[metric] != total_metrics[metric]:
            differences.append(
                {
                    "scope": "fault_type_vs_total",
                    "key": "total",
                    "metric": metric,
                    "primary_value": total_metrics[metric],
                    "comparison_value": event_type_sum[metric],
                    "difference": total_metrics[metric] - event_type_sum[metric],
                }
            )
    return {
        "record_type": "summary_consistency",
        "consistent": not differences,
        "differences": differences,
    }


def baseline_consistency_record(
    comparisons: list[dict[str, Any]],
) -> dict[str, Any]:
    conflicts = []
    for comparison in comparisons:
        if not comparison["conflict"]:
            continue
        conflicts.append(
            {
                "request_id": comparison["request_id"],
                "baseline_status": comparison["baseline_status"],
                "limited_retry_status": comparison["limited_retry_status"],
                "retry_eligible": comparison["retry_eligible"],
                "retry_allowed": comparison["retry_allowed"],
                "conflict_reason": comparison["conflict_reason"],
            }
        )
    return {
        "record_type": "baseline_consistency",
        "consistent": not conflicts,
        "conflict_request_ids": [item["request_id"] for item in conflicts],
        "conflicts": conflicts,
    }


def difference_summary_record(comparisons: list[dict[str, Any]]) -> dict[str, Any]:
    buckets = {
        "retry_to_success": [],
        "still_failed_after_retry": [],
        "retry_prohibited": [],
        "unchanged_success": [],
        "unexpected_regression": [],
        "unexpected_change": [],
    }
    for comparison in comparisons:
        buckets[comparison["difference_category"]].append(comparison["request_id"])
    return {
        "record_type": "retry_difference_summary",
        "retry_to_success_request_ids": buckets["retry_to_success"],
        "still_failed_request_ids": buckets["still_failed_after_retry"],
        "retry_prohibited_request_ids": buckets["retry_prohibited"],
        "unchanged_success_request_ids": buckets["unchanged_success"],
        "unexpected_regression_request_ids": buckets["unexpected_regression"],
        "unexpected_change_request_ids": buckets["unexpected_change"],
    }


def build_pipeline(
    request_records: list[dict[str, Any]],
    log_records: list[dict[str, Any]],
    event_records: list[dict[str, Any]],
    raw_policy: dict[str, Any],
) -> PipelineResult:
    policy = normalize_policy(raw_policy)
    requests = parse_requests(request_records, policy)
    requests_by_id = {request.request_id: request for request in requests}
    logs = parse_logs(log_records, requests_by_id)
    events = parse_events(event_records, requests_by_id)
    events, events_by_id, events_by_attempt = _attach_events_to_logs(
        logs, events, requests_by_id
    )
    attributions = classify_events(events, policy)
    logs_by_request: dict[str, list[ProxyLog]] = {}
    for log in logs:
        logs_by_request.setdefault(log.request_id, []).append(log)
    for request_logs in logs_by_request.values():
        request_logs.sort(key=lambda item: (item.attempt, item.input_index))

    results = [
        evaluate_request(
            request,
            logs_by_request,
            events_by_attempt,
            attributions,
            policy,
        )
        for request in requests
    ]

    records: list[dict[str, Any]] = []
    synthetic_event_count = sum(
        1 for event in events if event.source == "log_fallback"
    )
    records.append(
        {
            "record_type": "run_metadata",
            "schema_version": SCHEMA_VERSION,
            "engine": ENGINE_NAME,
            "seed": policy["seed"],
            "max_retries": policy["max_retries"],
            "failure_window_seconds": policy["failure_window_seconds"],
            "persistent_failure_threshold": policy[
                "persistent_failure_threshold"
            ],
            "window_origin_epoch_ms": policy["window_origin_epoch_ms"],
            "request_count": len(requests),
            "proxy_log_count": len(logs),
            "fault_event_count": len(events),
            "synthetic_fault_event_count": synthetic_event_count,
        }
    )
    records.extend(decision_record(result) for result in results)

    sorted_attributions = sorted(
        attributions.values(),
        key=lambda item: (
            item.event.artifact_url,
            item.event.timestamp_ms,
            item.event.event_id,
            item.event.input_index,
        ),
    )
    for attribution in sorted_attributions:
        record = attribution_record(
            attribution,
            policy["window_origin_epoch_ms"],
            policy["failure_window_ms"],
        )
        record["persistent_threshold"] = policy["persistent_failure_threshold"]
        records.append(record)

    for result in results:
        for attempt in result.attempts:
            records.append(attempt_record(result, attempt))

    comparisons = [comparison_record(result) for result in results]
    records.extend(comparisons)
    records.append(difference_summary_record(comparisons))
    reviews = [
        review_record(result)
        for result in sorted(results, key=lambda item: item.request.request_id)
        if result.review_reason_codes
    ]
    records.extend(reviews)

    (
        summary_records,
        artifact_metrics,
        artifact_method_metrics,
        method_metrics,
        fault_class_metrics,
        event_type_metrics,
    ) = _summaries(results)
    records.extend(summary_records)
    total_metrics = next(
        record
        for record in summary_records
        if record["dimension"] == "total" and record["key"] == "total"
    )
    records.append(
        summary_consistency_record(
            artifact_metrics,
            artifact_method_metrics,
            method_metrics,
            fault_class_metrics,
            event_type_metrics,
            {metric: total_metrics[metric] for metric in SUMMARY_METRICS},
        )
    )
    records.append(baseline_consistency_record(comparisons))
    return PipelineResult(
        records=records,
        request_results=results,
        attributions=attributions,
        policy=policy,
        log_count=len(logs),
        event_count=len(events),
        synthetic_event_count=synthetic_event_count,
    )


def serialize_records(records: list[dict[str, Any]]) -> bytes:
    lines = [
        json.dumps(
            record,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        for record in records
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def write_records(records: list[dict[str, Any]], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(serialize_records(records))


def run_files(
    requests_path: Path,
    logs_path: Path,
    events_path: Path,
    policy_path: Path,
) -> PipelineResult:
    return build_pipeline(
        read_records(Path(requests_path)),
        read_records(Path(logs_path)),
        read_records(Path(events_path)),
        read_policy(Path(policy_path)),
    )


def _default_paths() -> tuple[Path, Path, Path, Path, Path]:
    base = Path(__file__).resolve().parent
    sample = base / "sample_data"
    return (
        sample / "requests.jsonl",
        sample / "proxy_logs.jsonl",
        sample / "failure_events.jsonl",
        sample / "retry_policy.json",
        base / "result.jsonl",
    )


def build_argument_parser() -> argparse.ArgumentParser:
    defaults = _default_paths()
    parser = argparse.ArgumentParser(
        description="Offline build-artifact retry decision kernel"
    )
    parser.add_argument("--requests", type=Path, default=defaults[0])
    parser.add_argument("--logs", type=Path, default=defaults[1])
    parser.add_argument("--events", type=Path, default=defaults[2])
    parser.add_argument("--policy", type=Path, default=defaults[3])
    parser.add_argument("--output", type=Path, default=defaults[4])
    parser.add_argument(
        "--fail-on-conflict",
        action="store_true",
        help="exit with status 3 when baseline or summary consistency fails",
    )
    return parser


def _has_consistency_conflict(records: list[dict[str, Any]]) -> bool:
    return any(
        record.get("record_type") in {"baseline_consistency", "summary_consistency"}
        and record.get("consistent") is False
        for record in records
    )


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_argument_parser()
    args = parser.parse_args(argv)
    try:
        result = run_files(args.requests, args.logs, args.events, args.policy)
    except KernelInputError as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    payload = serialize_records(result.records)
    if str(args.output) == "-":
        sys.stdout.buffer.write(payload)
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(payload)
        print(
            f"wrote {len(result.records)} records to {args.output}",
            file=sys.stderr,
        )
    if args.fail_on_conflict and _has_consistency_conflict(result.records):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
