"""Deterministic per-session adjudication and ledger generation."""

from __future__ import annotations

import json
import resource
import time
import hashlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .contract import (
    EVENT_FIELDS,
    EXISTING_FIELDS,
    REQUEST_FIELDS,
    SESSION_FIELDS,
    canonical_fields,
    as_int,
    field_value,
    iter_records,
    parse_time_ms,
    read_json,
)
from .discovery import InputPaths, load_clock, write_json


DECISION_FILE = "decision_ledger.jsonl"
COMPOSITION_FILE = "composition_shards.jsonl"
RECLAIM_FILE = "reclaimed_shards.jsonl"
DISPOSITION_FILE = "dispositions.jsonl"
ACCOUNTING_FILE = "accounting_by_shard.jsonl"
QUERY_INDEX_FILE = "terminal_session_index.jsonl"
TERMINAL_VIEWS_FILE = "terminal_views.json"
ATTRIBUTION_FILE = "attribution_summary.json"
MANIFEST_FILE = "run_manifest.json"
METRICS_FILE = "run_metrics.json"
ANOMALY_FILE = "input_anomalies.jsonl"

STATUS_MERGED = "merged"
STATUS_ABORTED = "aborted"
STATUS_RECLAIMED = "reclaimed"
STATUS_IN_PROGRESS = "in_progress"

STATUS_LABELS = {
    STATUS_MERGED: "已合并",
    STATUS_ABORTED: "已放弃",
    STATUS_RECLAIMED: "超期回收",
    STATUS_IN_PROGRESS: "进行中",
}

MERGE_TOKENS = ("merge", "commit", "complete", "finalize", "合并", "提交", "完成")
ABORT_TOKENS = ("abort", "cancel", "abandon", "discard", "terminate", "放弃", "取消", "中止", "废弃")


class DataContractError(ValueError):
    pass


@dataclass(slots=True)
class SessionState:
    session_id: str
    object_key: str
    terminal_id: str
    created_raw: Any
    created_t: int
    declared_count: int
    declared_bytes: int
    explicit_start: int | None
    source_line: int
    events: list[tuple[int, int, int, int]]
    requests: list[tuple[int, int, str, str, Any]]
    event_count: int = 0
    event_bytes: int = 0
    last_key: tuple[int, int] | None = None
    last_raw: Any = None
    resolved_start: int = 1
    first_key: dict[int, tuple[int, int]] | None = None
    winner_order: dict[int, int] | None = None
    winner_size: dict[int, int] | None = None
    valid_event_count: int = 0
    duplicate_count: int = 0
    out_of_range_count: int = 0
    out_of_range_bytes: int = 0
    composition_bytes: int = 0
    decision: dict[str, Any] | None = None


def classify_request_kind(value: Any) -> str:
    text = str(value if value is not None else "").strip().lower()
    if not text:
        return "unknown"
    if any(token in text for token in ABORT_TOKENS):
        return "abort"
    if any(token in text for token in MERGE_TOKENS):
        return "merge"
    return "unknown"


def normalize_session(record: dict[str, Any], sequence: int, clock: Any) -> SessionState:
    fields = canonical_fields(record, SESSION_FIELDS)
    session_id = str(fields["session_id"] or "").strip()
    if not session_id:
        raise DataContractError(f"session record {sequence} has no session id: {record!r:.500}")
    declared_count = as_int(fields["declared_count"])
    if not declared_count or declared_count <= 0:
        raise DataContractError(f"session {session_id} has invalid declared shard count: {fields['declared_count']!r}")
    declared_bytes = as_int(fields["declared_bytes"], 0) or 0
    start_raw = as_int(fields["shard_start"], None)
    if start_raw is not None and start_raw not in (0, 1):
        # Numbering may be expressed as first label rather than zero/one flag.
        explicit_start = start_raw if start_raw > 1 else start_raw
    else:
        explicit_start = start_raw
    created_t = clock.time(fields["created_at"])
    return SessionState(
        session_id=session_id,
        object_key=str(fields["object_key"] or session_id),
        terminal_id=str(fields["terminal_id"] or "UNKNOWN_TERMINAL"),
        created_raw=fields["created_at"],
        created_t=created_t or 0,
        declared_count=declared_count,
        declared_bytes=declared_bytes,
        explicit_start=explicit_start,
        source_line=int(record.get("_source_line", sequence)),
        events=[],
        requests=[],
    )


def normalize_event(record: dict[str, Any], sequence: int, clock: Any) -> dict[str, Any]:
    fields = canonical_fields(record, EVENT_FIELDS)
    shard_no = as_int(fields["shard_no"])
    size = as_int(fields["size_bytes"], 0) or 0
    event_time = clock.time(fields["arrival_time"])
    order = as_int(fields["sequence"], sequence)
    content_hash = str(fields["content_hash"] or "")
    if not content_hash:
        inline_content = field_value(record, ("content", "data", "payload", "body", "content_base64", "内容"))
        if isinstance(inline_content, str) and inline_content:
            content_hash = "sha256:" + hashlib.sha256(inline_content.encode("utf-8")).hexdigest()
    return {
        "event_id": str(fields["event_id"] or f"EVENT-{sequence:08d}"),
        "session_id": str(fields["session_id"] or "").strip(),
        "shard_no": shard_no if shard_no is not None else -1,
        "size_bytes": max(0, size),
        "arrival_time": fields["arrival_time"],
        "arrival_time_ms": event_time if event_time is not None else 0,
        "sequence": order if order is not None else sequence,
        "content_hash": content_hash,
        "source_line": int(record.get("_source_line", sequence)),
    }


def normalize_request(record: dict[str, Any], sequence: int, clock: Any) -> tuple[str, int, int, str, str, Any]:
    fields = canonical_fields(record, REQUEST_FIELDS)
    session_id = str(fields["session_id"] or "").strip()
    request_id = str(fields["request_id"] or f"REQUEST-{sequence:08d}")
    request_t = clock.time(fields["request_time"])
    order = as_int(fields["sequence"], sequence)
    kind = classify_request_kind(fields["request_type"])
    return (
        session_id,
        order if order is not None else sequence,
        request_t if request_t is not None else 0,
        kind,
        request_id,
        fields["request_type"],
    )


def load_existing_objects(path: Path | None) -> dict[str, Any]:
    if not path or not path.exists():
        return {"count": 0, "bytes": 0, "duplicate_keys": [], "objects": []}
    objects: list[dict[str, Any]] = []
    seen: Counter[str] = Counter()
    total_bytes = 0
    for _, record in iter_records(path):
        fields = canonical_fields(record, EXISTING_FIELDS)
        key = str(fields["object_key"] or "").strip()
        if not key:
            continue
        size = as_int(fields["bytes"], 0) or 0
        seen[key] += 1
        total_bytes += size
        objects.append({
            "object_key": key,
            "session_id": str(fields["session_id"] or ""),
            "bytes": size,
            "status": str(fields["status"] or ""),
        })
    return {
        "count": len(objects),
        "bytes": total_bytes,
        "duplicate_keys": [key for key, count in seen.items() if count > 1],
        "objects": objects,
    }


def _resolve_shard_start(state: SessionState, config_start: int | None) -> int:
    if state.explicit_start is not None:
        return state.explicit_start
    if config_start is not None:
        return config_start
    numbers = [event[2] for event in state.events]
    if not numbers:
        return 1
    scores: dict[int, int] = {}
    for start in (0, 1):
        upper = start + state.declared_count
        scores[start] = sum(1 for number in numbers if start <= number < upper)
    if scores[0] == scores[1]:
        return 1
    return 0 if scores[0] > scores[1] else 1


def _decide_session(state: SessionState, clock: Any) -> dict[str, Any]:
    state.events.sort(key=lambda event: (event[1], event[0]))
    state.resolved_start = _resolve_shard_start(state, getattr(clock, "_config_shard_start", None))
    start = state.resolved_start
    count = state.declared_count
    expected = list(range(start, start + count))

    first_key: dict[int, tuple[int, int]] = {}
    winner_order: dict[int, int] = {}
    winner_size: dict[int, int] = {}
    valid_count = 0
    duplicate_count = 0
    oor_count = 0
    oor_bytes = 0

    for order, event_t, shard_no, size in state.events:
        if start <= shard_no < start + count:
            valid_count += 1
            previous = first_key.get(shard_no)
            key = (event_t, order)
            if previous is None or key < previous:
                first_key[shard_no] = key
            winner_order[shard_no] = order
            winner_size[shard_no] = size
        else:
            oor_count += 1
            oor_bytes += size

    # Sorted replay makes the final assignment the last arrival for each number.
    for shard_no in expected:
        if shard_no in winner_order:
            continue
    duplicate_count = valid_count - len(winner_order)
    composition_bytes = sum(winner_size.get(shard_no, 0) for shard_no in expected if shard_no in winner_size)

    state.first_key = first_key
    state.winner_order = winner_order
    state.winner_size = winner_size
    state.valid_event_count = valid_count
    state.duplicate_count = duplicate_count
    state.out_of_range_count = oor_count
    state.out_of_range_bytes = oor_bytes
    state.composition_bytes = composition_bytes

    if state.events:
        last_order, last_t, _, _ = state.events[-1]
        state.last_key = (last_t, last_order)
        last_raw = None
        # The numeric tuple is enough for adjudication; raw display value is
        # recovered from the source stream during ledger writing.
        state.last_raw = last_t
    else:
        state.last_key = (state.created_t, 0)
        state.last_raw = state.created_raw

    state.requests.sort(key=lambda request: (request[1], request[0]))
    status = STATUS_IN_PROGRESS
    decisive_request: dict[str, Any] | None = None
    basis: dict[str, Any] = {"rule": "no_terminal_request"}
    merge_attempts: list[dict[str, Any]] = []
    ignored_requests: list[dict[str, Any]] = []
    seen_request_ids: set[str] = set()

    for order, request_t, kind, request_id, raw_type in state.requests:
        duplicate_request = request_id in seen_request_ids
        seen_request_ids.add(request_id)
        request_view = {
            "request_id": request_id,
            "request_type": raw_type,
            "normalized_type": kind,
            "request_time_ms": request_t,
            "sequence": order,
            "duplicate_request_id": duplicate_request,
        }
        if status in (STATUS_MERGED, STATUS_ABORTED):
            request_view["ignored_reason"] = (
                "late_request_after_merge" if status == STATUS_MERGED else "late_request_after_abort"
            )
            ignored_requests.append(request_view)
            continue

        if kind == "abort":
            status = STATUS_ABORTED
            decisive_request = request_view
            later_merge = [
                item for item in state.requests
                if item[2] == "merge" and (item[1], item[0]) > (request_t, order)
            ]
            basis = {
                "rule": "abort_precedes_effective_merge",
                "decisive_request_id": request_id,
                "decisive_request_type": raw_type,
                "decisive_request_time_ms": request_t,
                "decisive_sequence": order,
                "later_merge_request_count": len(later_merge),
                "explanation": "放弃请求在时间/稳定序号上先于任何后续合并请求，会话不产出成品对象。",
            }
            continue

        if kind == "merge":
            missing: list[int] = []
            completing: tuple[int, tuple[int, int]] | None = None
            for shard_no in expected:
                first = first_key.get(shard_no)
                if first is None or first[0] > request_t:
                    missing.append(shard_no)
                elif completing is None or first > completing[1]:
                    completing = (shard_no, first)
            attempt = {
                **request_view,
                "missing_shards": missing,
                "missing_count": len(missing),
            }
            if missing:
                merge_attempts.append(attempt)
                continue

            status = STATUS_MERGED
            decisive_request = request_view
            completing_shard, completing_key = completing or (expected[-1], (request_t, order))
            basis = {
                "rule": "merge_request_with_complete_declared_range",
                "decisive_request_id": request_id,
                "decisive_request_type": raw_type,
                "decisive_request_time_ms": request_t,
                "decisive_sequence": order,
                "required_shard_count": count,
                "shard_start": start,
                "completing_shard_no": completing_shard,
                "completing_event_sequence": completing_key[1],
                "completing_arrival_time_ms": completing_key[0],
                "ready_at_ms": max((first_key[index][0] for index in expected if index in first_key), default=request_t),
                "merge_attempt_count_before_success": len(merge_attempts) + 1,
                "explanation": "合并请求到达时，声明范围内每个分片号均已有到达事件；最后补齐的分片条件使集合齐备。",
            }
            continue

        ignored_requests.append({**request_view, "ignored_reason": "unknown_request_type"})

    last_arrival_ms = state.last_key[0] if state.last_key else None
    expiry_candidate = clock.is_expired(last_arrival_ms)
    if status == STATUS_IN_PROGRESS:
        if expiry_candidate:
            status = STATUS_RECLAIMED
            age_ms = (clock.cutoff_ms or 0) - (last_arrival_ms or 0)
            basis = {
                "rule": "idle_timeout_reclamation",
                "cutoff_time_ms": clock.cutoff_ms,
                "idle_timeout_ms": clock.timeout_ms,
                "boundary": clock.boundary,
                "last_arrival_time_ms": last_arrival_ms,
                "last_arrival_sequence": state.last_key[1] if state.last_key else None,
                "idle_age_ms": age_ms,
                "comparison": "age >= timeout" if clock.boundary == "gte" else "age > timeout",
                "explanation": "没有已生效合并或放弃请求；最近一次分片到达距批量截止时刻达到过期时限，进入回收集合。",
            }
        else:
            age_ms = (clock.cutoff_ms - last_arrival_ms) if clock.cutoff_ms is not None and last_arrival_ms is not None else None
            basis = {
                "rule": "within_idle_window",
                "cutoff_time_ms": clock.cutoff_ms,
                "idle_timeout_ms": clock.timeout_ms,
                "last_arrival_time_ms": last_arrival_ms,
                "idle_age_ms": age_ms,
                "remaining_idle_ms": (clock.timeout_ms - age_ms) if clock.timeout_ms is not None and age_ms is not None else None,
                "explanation": "最近到达仍在过期时限内，保留为进行中，不得误回收。",
            }

    decision = {
        "session_id": state.session_id,
        "object_key": state.object_key,
        "terminal_id": state.terminal_id,
        "created_at": state.created_raw,
        "created_time_ms": state.created_t,
        "declared_shard_count": count,
        "declared_target_bytes": state.declared_bytes,
        "shard_start": start,
        "final_status": status,
        "final_status_label": STATUS_LABELS[status],
        "catalog_source_line": state.source_line,
        "event_count": state.event_count,
        "input_shard_bytes": state.event_bytes,
        "latest_arrival_time_ms": last_arrival_ms,
        "latest_arrival_sequence": state.last_key[1] if state.last_key else None,
        "expiry_candidate_by_arrival": expiry_candidate,
        "composition_shard_count": len(winner_order) if status == STATUS_MERGED else 0,
        "composition_bytes": composition_bytes if status == STATUS_MERGED else 0,
        "composition_matches_declared_bytes": (
            status == STATUS_MERGED and composition_bytes == state.declared_bytes
        ),
        "reclaim_row_count": state.event_count if status == STATUS_RECLAIMED else 0,
        "reclaim_bytes": state.event_bytes if status == STATUS_RECLAIMED else 0,
        "aborted_bytes": state.event_bytes if status == STATUS_ABORTED else 0,
        "active_received_bytes": state.event_bytes if status == STATUS_IN_PROGRESS else 0,
        "duplicate_disposition_count": duplicate_count,
        "out_of_range_disposition_count": oor_count,
        "disposition_count": duplicate_count + oor_count,
        "duplicate_disposition_bytes": _sum_event_bytes(state.events, winner_order, start, count, duplicate=True),
        "out_of_range_disposition_bytes": oor_bytes,
        "decisive_request": decisive_request,
        "decision_basis": basis,
        "merge_attempts": merge_attempts,
        "ignored_requests": ignored_requests,
    }
    state.decision = decision
    return decision


def _sum_event_bytes(
    events: list[tuple[int, int, int, int]],
    winner_order: dict[int, int],
    start: int,
    count: int,
    *,
    duplicate: bool,
) -> int:
    total = 0
    for order, _time, shard_no, size in events:
        valid = start <= shard_no < start + count
        is_winner = valid and winner_order.get(shard_no) == order
        if duplicate and valid and not is_winner:
            total += size
    return total


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
            handle.write("\n")


def _terminal_views(decisions: list[dict[str, Any]]) -> dict[str, Any]:
    terminals: dict[str, dict[str, Any]] = {}
    for decision in decisions:
        terminal_id = decision["terminal_id"]
        view = terminals.setdefault(terminal_id, {
            "terminal_id": terminal_id,
            "session_count": 0,
            "merged_session_count": 0,
            "aborted_session_count": 0,
            "reclaimed_session_count": 0,
            "in_progress_session_count": 0,
            "reclaimed_bytes": 0,
            "in_progress_received_bytes": 0,
            "merged_object_bytes": 0,
            "created_min_ms": None,
            "created_max_ms": None,
            "last_arrival_min_ms": None,
            "last_arrival_max_ms": None,
        })
        view["session_count"] += 1
        status = decision["final_status"]
        view[f"{status}_session_count"] += 1
        view["reclaimed_bytes"] += decision["reclaim_bytes"]
        view["in_progress_received_bytes"] += decision["active_received_bytes"]
        view["merged_object_bytes"] += decision["composition_bytes"]
        created = decision["created_time_ms"]
        view["created_min_ms"] = created if view["created_min_ms"] is None else min(view["created_min_ms"], created)
        view["created_max_ms"] = created if view["created_max_ms"] is None else max(view["created_max_ms"], created)
        last = decision["latest_arrival_time_ms"]
        if last is not None:
            view["last_arrival_min_ms"] = last if view["last_arrival_min_ms"] is None else min(view["last_arrival_min_ms"], last)
            view["last_arrival_max_ms"] = last if view["last_arrival_max_ms"] is None else max(view["last_arrival_max_ms"], last)
    return {
        "time_basis_default": "created_at",
        "query_cli": "python3 main.py query --output-dir <output-dir> --terminal <TERMINAL_ID> --start <TIME> --end <TIME>",
        "terminal_count": len(terminals),
        "terminals": dict(sorted(terminals.items())),
    }


def _compact_session_attribution(decision: dict[str, Any]) -> dict[str, Any]:
    return {
        "session_id": decision["session_id"],
        "object_key": decision["object_key"],
        "terminal_id": decision["terminal_id"],
        "final_status": decision["final_status"],
        "final_status_label": decision["final_status_label"],
        "declared_shard_count": decision["declared_shard_count"],
        "declared_target_bytes": decision["declared_target_bytes"],
        "shard_start": decision["shard_start"],
        "event_count": decision["event_count"],
        "input_shard_bytes": decision["input_shard_bytes"],
        "latest_arrival_time_ms": decision["latest_arrival_time_ms"],
        "composition_shard_count": decision["composition_shard_count"],
        "composition_bytes": decision["composition_bytes"],
        "composition_matches_declared_bytes": decision["composition_matches_declared_bytes"],
        "reclaim_row_count": decision["reclaim_row_count"],
        "reclaim_bytes": decision["reclaim_bytes"],
        "aborted_bytes": decision["aborted_bytes"],
        "active_received_bytes": decision["active_received_bytes"],
        "duplicate_disposition_count": decision["duplicate_disposition_count"],
        "out_of_range_disposition_count": decision["out_of_range_disposition_count"],
        "disposition_count": decision["disposition_count"],
        "duplicate_disposition_bytes": decision["duplicate_disposition_bytes"],
        "out_of_range_disposition_bytes": decision["out_of_range_disposition_bytes"],
        "decisive_request_id": (decision.get("decisive_request") or {}).get("request_id"),
        "decision_rule": decision.get("decision_basis", {}).get("rule"),
    }


def query_terminal_view(
    output_dir: str | Path,
    terminal_id: str,
    start: Any = None,
    end: Any = None,
    time_field: str = "created_at",
) -> dict[str, Any]:
    output = Path(output_dir)
    index_path = output / QUERY_INDEX_FILE
    rows: list[dict[str, Any]] = []
    if index_path.exists():
        for _, row in iter_records(index_path):
            rows.append(row)
    else:
        for _, row in iter_records(output / DECISION_FILE):
            rows.append(row)

    known_terminals = {str(row.get("terminal_id")) for row in rows}
    terminal_rows = [row for row in rows if str(row.get("terminal_id")) == terminal_id]
    start_ms = parse_time_ms(start) if start is not None else None
    end_ms = parse_time_ms(end) if end is not None else None

    def time_value(row: dict[str, Any]) -> int | None:
        if time_field == "last_arrival":
            return row.get("last_arrival_time_ms")
        if time_field == "decision_time":
            return row.get("decision_time_ms")
        return row.get("created_time_ms")

    selected: list[dict[str, Any]] = []
    for row in terminal_rows:
        value = time_value(row)
        if value is None:
            continue
        if start_ms is not None and value < start_ms:
            continue
        if end_ms is not None and value > end_ms:
            continue
        selected.append(row)

    reclaimed = [row for row in selected if row.get("final_status") == STATUS_RECLAIMED]
    active = [row for row in selected if row.get("final_status") == STATUS_IN_PROGRESS]
    result = {
        "terminal_id": terminal_id,
        "terminal_known": terminal_id in known_terminals,
        "time_field": time_field,
        "interval": {"start": start, "end": end, "start_ms": start_ms, "end_ms": end_ms},
        "empty_interval": bool(terminal_id in known_terminals and not selected),
        "matched_session_count": len(selected),
        "reclaimed_session_count": len(reclaimed),
        "reclaimed_bytes": sum(int(row.get("reclaim_bytes") or 0) for row in reclaimed),
        "in_progress_session_count": len(active),
        "in_progress_received_bytes": sum(int(row.get("input_shard_bytes") or 0) for row in active),
        "in_progress_canonical_latest_bytes": sum(int(row.get("canonical_latest_bytes") or 0) for row in active),
        "other_status_counts": dict(Counter(str(row.get("final_status")) for row in selected if row.get("final_status") not in {STATUS_RECLAIMED, STATUS_IN_PROGRESS})),
        "session_ids": [row.get("session_id") for row in sorted(selected, key=lambda row: str(row.get("session_id")))],
    }
    if not result["terminal_known"]:
        result["result_kind"] = "unknown_terminal"
    elif result["empty_interval"]:
        result["result_kind"] = "empty_interval"
    else:
        result["result_kind"] = "window_result"
    return result


def run_pipeline(paths: InputPaths, output_dir: str | Path, *, query_time_field: str = "created_at") -> dict[str, Any]:
    started = time.perf_counter()
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    clock, config_info = load_clock(paths.config)
    config_start = config_info.get("shard_start")
    if config_start is not None:
        object.__setattr__(clock, "_config_shard_start", config_start)  # type: ignore[attr-defined]
    else:
        object.__setattr__(clock, "_config_shard_start", None)  # type: ignore[attr-defined]

    states: dict[str, SessionState] = {}
    catalog_order: list[str] = []
    for sequence, record in iter_records(paths.sessions):
        state = normalize_session(record, sequence, clock)
        if state.session_id in states:
            raise DataContractError(f"duplicate session id in catalog: {state.session_id}")
        states[state.session_id] = state
        catalog_order.append(state.session_id)

    existing = load_existing_objects(paths.existing)

    request_anomalies: list[dict[str, Any]] = []
    if paths.requests and paths.requests.exists():
        for sequence, record in iter_records(paths.requests):
            sid, order, request_t, kind, request_id, raw_type = normalize_request(record, sequence, clock)
            state = states.get(sid)
            if state is None:
                request_anomalies.append({"sequence": sequence, "session_id": sid, "request_id": request_id})
                continue
            state.requests.append((order, request_t, kind, request_id, raw_type))

    orphan_event_count = 0
    orphan_event_bytes = 0
    global_max_time: int | None = None
    for sequence, record in iter_records(paths.shards):
        event = normalize_event(record, sequence, clock)
        state = states.get(event["session_id"])
        if state is None:
            orphan_event_count += 1
            orphan_event_bytes += event["size_bytes"]
            continue
        state.events.append((event["sequence"], event["arrival_time_ms"], event["shard_no"], event["size_bytes"]))
        state.event_count += 1
        state.event_bytes += event["size_bytes"]
        key = (event["arrival_time_ms"], event["sequence"])
        if state.last_key is None or key > state.last_key:
            state.last_key = key
            state.last_raw = event["arrival_time"]
        if global_max_time is None or event["arrival_time_ms"] > global_max_time:
            global_max_time = event["arrival_time_ms"]

    if clock.cutoff_ms is None or clock.timeout_ms is None:
        clock = Clock(
            time_unit=clock.time_unit,
            timeout_ms=clock.timeout_ms or 1_800_000,
            cutoff_ms=clock.cutoff_ms or global_max_time,
            boundary=clock.boundary,
        )
        object.__setattr__(clock, "_config_shard_start", config_start)  # type: ignore[attr-defined]
        config_info["fallback_clock"] = True

    decisions: list[dict[str, Any]] = []
    for session_id in sorted(catalog_order):
        decisions.append(_decide_session(states[session_id], clock))

    decisions_by_id = {decision["session_id"]: decision for decision in decisions}
    _write_jsonl(output / DECISION_FILE, decisions)

    query_index_rows = []
    for decision in decisions:
        query_index_rows.append({
            "session_id": decision["session_id"],
            "object_key": decision["object_key"],
            "terminal_id": decision["terminal_id"],
            "final_status": decision["final_status"],
            "created_time_ms": decision["created_time_ms"],
            "last_arrival_time_ms": decision["latest_arrival_time_ms"],
            "decision_time_ms": clock.cutoff_ms,
            "input_shard_bytes": decision["input_shard_bytes"],
            "reclaim_bytes": decision["reclaim_bytes"],
            "canonical_latest_bytes": decision["composition_bytes"] if decision["final_status"] == STATUS_MERGED else sum(
                states[decision["session_id"]].winner_size.values() if states[decision["session_id"]].winner_size else []
            ),
        })
    _write_jsonl(output / QUERY_INDEX_FILE, query_index_rows)
    write_json(output / TERMINAL_VIEWS_FILE, _terminal_views(decisions))

    composition_count = reclaim_count = disposition_count = accounting_count = 0
    composition_bytes_total = reclaim_bytes_total = disposition_bytes_total = 0
    disposition_type_counts = Counter()
    primary_bucket_bytes = Counter()
    anomaly_handle = (output / ANOMALY_FILE).open("w", encoding="utf-8", newline="\n")

    with (
        (output / COMPOSITION_FILE).open("w", encoding="utf-8", newline="\n") as composition_handle,
        (output / RECLAIM_FILE).open("w", encoding="utf-8", newline="\n") as reclaim_handle,
        (output / DISPOSITION_FILE).open("w", encoding="utf-8", newline="\n") as disposition_handle,
        (output / ACCOUNTING_FILE).open("w", encoding="utf-8", newline="\n") as accounting_handle,
    ):
        for sequence, record in iter_records(paths.shards):
            event = normalize_event(record, sequence, clock)
            accounting_count += 1
            state = states.get(event["session_id"])
            base = {
                "event_id": event["event_id"],
                "sequence": event["sequence"],
                "session_id": event["session_id"],
                "shard_no": event["shard_no"],
                "size_bytes": event["size_bytes"],
                "arrival_time": event["arrival_time"],
                "arrival_time_ms": event["arrival_time_ms"],
                "content_hash": event["content_hash"],
            }
            if state is None:
                anomaly = {"type": "orphan_shard_event", **base}
                anomaly_handle.write(json.dumps(anomaly, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n")
                primary_bucket_bytes["orphan_unassigned"] += event["size_bytes"]
                accounting_row = {**base, "session_status": "unknown", "primary_bucket": "orphan_unassigned"}
                accounting_handle.write(json.dumps(accounting_row, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n")
                continue

            decision = state.decision or decisions_by_id[state.session_id]
            status = decision["final_status"]
            start = state.resolved_start
            count = state.declared_count
            shard_no = event["shard_no"]
            range_valid = start <= shard_no < start + count
            is_winner = range_valid and state.winner_order is not None and state.winner_order.get(shard_no) == event["sequence"]
            is_duplicate = range_valid and not is_winner
            is_out_of_range = not range_valid
            in_composition = status == STATUS_MERGED and is_winner
            in_reclaim = status == STATUS_RECLAIMED
            in_disposition = is_duplicate or is_out_of_range

            base.update({
                "object_key": state.object_key,
                "terminal_id": state.terminal_id,
                "session_status": status,
            })

            if in_composition:
                primary_bucket = "finished_object"
            elif status == STATUS_RECLAIMED:
                primary_bucket = "reclaimed_residual"
            elif status == STATUS_ABORTED:
                primary_bucket = "aborted_residual"
            elif status == STATUS_IN_PROGRESS:
                primary_bucket = "active_received"
            elif status == STATUS_MERGED:
                primary_bucket = "merged_disposed_extra"
            else:
                primary_bucket = "unclassified"
            primary_bucket_bytes[primary_bucket] += event["size_bytes"]

            if in_composition:
                composition_count += 1
                composition_bytes_total += event["size_bytes"]
                row = {
                    **base,
                    "selection": "last_arrival_for_shard_number",
                    "retained_by_session_final_rule": True,
                    "decisive_request_id": (decision.get("decisive_request") or {}).get("request_id"),
                    "completing_shard_no": decision.get("decision_basis", {}).get("completing_shard_no"),
                }
                composition_handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n")
            elif status == STATUS_RECLAIMED:
                reclaim_count += 1
                reclaim_bytes_total += event["size_bytes"]
                row = {**base, "residual_kind": "all_input_shard_events_of_reclaimed_session"}
                reclaim_handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n")
            elif status == STATUS_ABORTED:
                pass
            elif status == STATUS_IN_PROGRESS:
                pass

            if in_disposition:
                disposition_count += 1
                disposition_bytes_total += event["size_bytes"]
                if is_out_of_range:
                    disposition_type = "out_of_range_shard"
                else:
                    disposition_type = "duplicate_same_shard_loser"
                disposition_type_counts[disposition_type] += 1
                retained_order = state.winner_order.get(shard_no) if state.winner_order else None
                row = {
                    **base,
                    "disposition_type": disposition_type,
                    "action": "discard_from_composition",
                    "retained_event_sequence": retained_order if is_duplicate else None,
                    "reason": (
                        "shard number is outside declared contiguous range"
                        if is_out_of_range
                        else "an earlier same-number arrival is superseded by the session's last arrival"
                    ),
                    "appears_in_reclaim_list": in_reclaim,
                }
                disposition_handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n")

            accounting_row = {
                **base,
                "selected_as_composition": in_composition,
                "duplicate_loser": is_duplicate,
                "out_of_range": is_out_of_range,
                "in_composition_list": in_composition,
                "in_reclaim_list": in_reclaim,
                "in_disposition_list": in_disposition,
                "primary_bucket": primary_bucket,
                "bucket_bytes": event["size_bytes"],
            }
            accounting_handle.write(json.dumps(accounting_row, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n")

    anomaly_handle.close()
    if not request_anomalies and not orphan_event_count:
        (output / ANOMALY_FILE).unlink(missing_ok=True)

    status_counts = Counter(decision["final_status"] for decision in decisions)
    input_total = sum(decision["input_shard_bytes"] for decision in decisions) + orphan_event_bytes
    finished_total = sum(decision["composition_bytes"] for decision in decisions)
    reclaim_total = sum(decision["reclaim_bytes"] for decision in decisions)
    aborted_total = sum(decision["aborted_bytes"] for decision in decisions)
    active_total = sum(decision["active_received_bytes"] for decision in decisions)
    merged_disposed_total = sum(
        decision["duplicate_disposition_bytes"] + decision["out_of_range_disposition_bytes"]
        for decision in decisions if decision["final_status"] == STATUS_MERGED
    )
    partition_sum = sum(primary_bucket_bytes.values())

    attribution = {
        "schema_version": 1,
        "output_files": {
            "decision_ledger": DECISION_FILE,
            "composition_shards": COMPOSITION_FILE,
            "reclaimed_shards": RECLAIM_FILE,
            "dispositions": DISPOSITION_FILE,
            "accounting_by_shard": ACCOUNTING_FILE,
            "terminal_views": TERMINAL_VIEWS_FILE,
        },
        "counts": {
            "sessions": len(decisions),
            "shard_events": accounting_count,
            "decisions_by_status": dict(sorted(status_counts.items())),
            "composition_rows": composition_count,
            "reclaim_rows": reclaim_count,
            "disposition_rows": disposition_count,
            "disposition_by_type": dict(sorted(disposition_type_counts.items())),
            "accounting_rows": accounting_count,
            "orphan_shard_events": orphan_event_count,
            "request_anomalies": len(request_anomalies),
            "existing_objects": existing["count"],
        },
        "bytes": {
            "input_shard_bytes_total": input_total,
            "finished_object_bytes_total": finished_total,
            "reclaimed_release_bytes_total": reclaim_total,
            "aborted_release_bytes_total": aborted_total,
            "active_in_progress_received_bytes_total": active_total,
            "merged_session_disposed_extra_bytes": merged_disposed_total,
            "composition_list_bytes": composition_bytes_total,
            "reclaim_list_bytes": reclaim_bytes_total,
            "disposition_list_bytes_all_overlapping_views": disposition_bytes_total,
            "existing_objects_bytes": existing["bytes"],
        },
        "byte_conservation": {
            "event_primary_partition": dict(sorted(primary_bucket_bytes.items())),
            "partition_sum": partition_sum,
            "partition_difference": partition_sum - input_total,
        },
        "session_attribution": [_compact_session_attribution(decision) for decision in decisions],
    }
    # The status raw partition is simply each session's complete event sum.
    status_raw_sum = sum(decision["input_shard_bytes"] for decision in decisions)
    attribution["byte_conservation"]["session_status_raw_partition"] = {
        "merged_session_raw_bytes": sum(d["input_shard_bytes"] for d in decisions if d["final_status"] == STATUS_MERGED),
        "reclaimed_session_raw_bytes": reclaim_total,
        "aborted_session_raw_bytes": aborted_total,
        "in_progress_session_raw_bytes": active_total,
    }
    attribution["byte_conservation"]["session_status_raw_partition_difference"] = status_raw_sum - (
        attribution["byte_conservation"]["session_status_raw_partition"]["merged_session_raw_bytes"]
        + reclaim_total + aborted_total + active_total
    )
    attribution["byte_conservation"]["prompt_reclaim_plus_finished_identity"] = {
        "reclaimed_release_bytes": reclaim_total,
        "finished_object_bytes": finished_total,
        "sum": reclaim_total + finished_total,
        "input_shard_bytes_total": input_total,
        "difference": reclaim_total + finished_total - input_total,
        "note": (
            "This narrow identity excludes aborted, active and extra discarded events; "
            "the event-level primary partition below gives the exact all-input zero-difference ledger."
        ),
    }
    attribution["byte_conservation"]["full_event_identity"] = {
        "finished_object": primary_bucket_bytes["finished_object"],
        "reclaimed_residual": primary_bucket_bytes["reclaimed_residual"],
        "aborted_residual": primary_bucket_bytes["aborted_residual"],
        "active_received": primary_bucket_bytes["active_received"],
        "merged_disposed_extra": primary_bucket_bytes["merged_disposed_extra"],
        "orphan_unassigned": primary_bucket_bytes["orphan_unassigned"],
        "sum": partition_sum,
        "input_shard_bytes_total": input_total,
        "difference": partition_sum - input_total,
    }
    write_json(output / ATTRIBUTION_FILE, attribution)

    elapsed = time.perf_counter() - started
    peak_rss_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    metrics = {
        "elapsed_seconds": round(elapsed, 6),
        "peak_rss_kib": peak_rss_kib,
        "peak_rss_mib": round(peak_rss_kib / 1024, 2),
        "sessions": len(decisions),
        "shard_events": accounting_count,
        "output_dir": str(output),
        "clock": {
            "time_unit": clock.time_unit,
            "timeout_ms": clock.timeout_ms,
            "cutoff_ms": clock.cutoff_ms,
            "boundary": clock.boundary,
        },
    }
    write_json(output / METRICS_FILE, metrics, indent=True)
    manifest = {
        "schema_version": 1,
        "input_paths": paths.as_dict(),
        "config_resolution": {
            key: value for key, value in config_info.items() if key != "raw"
        },
        "files": {
            DECISION_FILE: len(decisions),
            COMPOSITION_FILE: composition_count,
            RECLAIM_FILE: reclaim_count,
            DISPOSITION_FILE: disposition_count,
            ACCOUNTING_FILE: accounting_count,
            QUERY_INDEX_FILE: len(query_index_rows),
            TERMINAL_VIEWS_FILE: len(_terminal_views(decisions)["terminals"]),
            ATTRIBUTION_FILE: None,
            METRICS_FILE: None,
        },
        "counts": attribution["counts"],
        "bytes": attribution["bytes"],
        "metrics": metrics,
    }
    write_json(output / MANIFEST_FILE, manifest)
    return {"attribution": attribution, "metrics": metrics, "manifest": manifest}
