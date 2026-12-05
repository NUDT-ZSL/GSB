"""Event validation and idempotent batch loading."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from .model import ACTION_ALIASES, is_non_negative_int


@dataclass
class Issue:
    business_code: str
    message: str
    batch_id: str | None = None
    event_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "business_code": self.business_code,
            "message": self.message,
            "batch_id": self.batch_id,
            "event_id": self.event_id,
        }


@dataclass
class LoadResult:
    batches: list[dict[str, Any]]
    phase_events: list[dict[str, Any]]
    issues: list[Issue]
    load_traces: list[dict[str, Any]]
    phase_traces: list[dict[str, Any]]


def event_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _normalize_frame_type(raw: dict[str, Any]) -> str:
    frame_type = raw.get("frame_type") or raw.get("frame_type_id") or "unknown"
    if not isinstance(frame_type, str) or not frame_type.strip():
        return "unknown"
    return frame_type.strip()


def validate_batch_event(raw: Any) -> tuple[dict[str, Any] | None, Issue | None]:
    if not isinstance(raw, dict):
        return None, Issue(
            "BATCH_FRAME_COUNT_INVALID",
            "批次事件必须是 JSON 对象",
            batch_id="<missing>",
            raw={"raw": str(raw)[:200]},
        )

    batch_id = raw.get("batch_id") or raw.get("batch_no")
    if not isinstance(batch_id, str) or not batch_id.strip():
        return None, Issue(
            "BATCH_ID_MISSING",
            "批次事件缺少非空 batch_id",
            batch_id="<missing>",
            raw=raw,
        )
    batch_id = batch_id.strip()

    total = raw.get("total_frames", raw.get("frame_count"))
    success = raw.get("success_frames", raw.get("success_count"))
    failed = raw.get("failed_frames", raw.get("failed_count"))

    if not all(is_non_negative_int(value) for value in (total, success, failed)):
        return None, Issue(
            "BATCH_FRAME_COUNT_INVALID",
            "总帧数、成功帧数、失败帧数都必须是非负整数；布尔值不视为整数",
            batch_id=batch_id,
            raw=raw,
        )

    if success + failed != total:
        return None, Issue(
            "BATCH_FRAME_SUM_MISMATCH",
            f"成功 {success} + 失败 {failed} = {success + failed}，不等于总帧数 {total}",
            batch_id=batch_id,
            raw=raw,
        )

    start_time = raw.get("logical_start", raw.get("start_time"))
    if not is_non_negative_int(start_time):
        return None, Issue(
            "BATCH_TIME_INVALID",
            "logical_start/start_time 必须是非负整数逻辑时刻",
            batch_id=batch_id,
            raw=raw,
        )

    logical_end = raw.get("logical_end", raw.get("end_time"))
    if logical_end is not None:
        if not is_non_negative_int(logical_end):
            return None, Issue(
                "BATCH_TIME_INVALID",
                "logical_end/end_time 必须是非负整数逻辑时刻",
                batch_id=batch_id,
                raw=raw,
            )
        if logical_end != start_time + total:
            return None, Issue(
                "BATCH_TIME_INVALID",
                f"逻辑结束时刻 {logical_end} 不等于开始 {start_time} + 总帧数 {total}",
                batch_id=batch_id,
                raw=raw,
            )
    else:
        logical_end = start_time + total

    batch = {
        "batch_id": batch_id,
        "asset_id": str(raw.get("asset_id") or raw.get("material_id") or batch_id),
        "frame_type": _normalize_frame_type(raw),
        "frame_type_label": str(raw.get("frame_type_label") or ""),
        "phase_id": str(raw.get("phase_id") or raw.get("release_phase") or "UNASSIGNED"),
        "logical_start": int(start_time),
        "logical_end": int(logical_end),
        "total_frames": int(total),
        "success_frames": int(success),
        "failed_frames": int(failed),
        "source_index": int(raw.get("_source_index", -1)),
    }
    return batch, None


def validate_phase_event(raw: Any) -> tuple[dict[str, Any] | None, Issue | None]:
    if not isinstance(raw, dict):
        return None, Issue(
            "PHASE_ACTION_INVALID",
            "发布阶段事件必须是 JSON 对象",
            event_id="<missing>",
            raw={"raw": str(raw)[:200]},
        )

    event_id = raw.get("event_id") or raw.get("phase_event_id") or raw.get("id")
    if not isinstance(event_id, str) or not event_id.strip():
        return None, Issue(
            "PHASE_EVENT_ID_MISSING",
            "发布阶段事件缺少非空 event_id",
            event_id="<missing>",
            raw=raw,
        )
    event_id = event_id.strip()

    raw_action = raw.get("action", raw.get("stage_action", raw.get("operation")))
    action = ACTION_ALIASES.get(str(raw_action).strip().lower() if raw_action is not None else "")
    if action is None:
        return None, Issue(
            "PHASE_ACTION_INVALID",
            f"阶段动作 {raw_action!r} 非法；只允许 advance/推进 或 rollback/回滚",
            event_id=event_id,
            raw=raw,
        )

    logical_time = raw.get("logical_time", raw.get("time"))
    if not is_non_negative_int(logical_time):
        return None, Issue(
            "PHASE_TIME_INVALID",
            "发布阶段事件 logical_time/time 必须是非负整数",
            event_id=event_id,
            raw=raw,
        )

    phase_id = raw.get("phase_id") or raw.get("stage_id") or raw.get("phase")
    if not isinstance(phase_id, str) or not phase_id.strip():
        return None, Issue(
            "PHASE_EVENT_ID_MISSING",
            "发布阶段事件缺少非空 phase_id",
            event_id=event_id,
            raw=raw,
        )

    event = {
        "event_id": event_id,
        "action": action,
        "action_label": "推进" if action == "advance" else "回滚",
        "phase_id": phase_id.strip(),
        "target_phase_id": str(raw.get("target_phase_id") or phase_id.strip()),
        "logical_time": int(logical_time),
        "reason": str(raw.get("reason") or ""),
        "source_index": int(raw.get("_source_index", -1)),
    }
    return event, None


def load_events(dataset: dict[str, Any]) -> LoadResult:
    issues: list[Issue] = []
    traces: list[dict[str, Any]] = []
    current_by_id: dict[str, dict[str, Any]] = {}
    version_by_id: dict[str, int] = {}
    hash_by_id: dict[str, str] = {}

    raw_batches = dataset.get("batch_events", [])
    if not isinstance(raw_batches, list):
        raw_batches = []
        issues.append(Issue("BATCH_FRAME_COUNT_INVALID", "batch_events 必须是数组", "<dataset>"))

    for index, raw in enumerate(raw_batches):
        if isinstance(raw, dict):
            raw = dict(raw)
            raw["_source_index"] = index
        batch, issue = validate_batch_event(raw)
        if issue is not None:
            issues.append(issue)
            traces.append(
                {
                    "source_index": index,
                    "batch_id": issue.batch_id,
                    "accepted": False,
                    "business_code": issue.business_code,
                    "version": None,
                    "change_type": "REJECTED",
                    "event_hash": None,
                }
            )
            continue

        assert batch is not None
        digest = event_hash({k: v for k, v in batch.items() if k != "source_index"})
        previous_version = version_by_id.get(batch["batch_id"], 0)
        version = previous_version + 1
        if previous_version == 0:
            change_type = "INSERT"
        elif hash_by_id.get(batch["batch_id"]) == digest:
            change_type = "RELOAD_IDENTICAL"
        else:
            change_type = "REPLACE_CHANGED"

        batch["record_version"] = version
        batch["event_hash"] = digest
        current_by_id[batch["batch_id"]] = batch
        version_by_id[batch["batch_id"]] = version
        hash_by_id[batch["batch_id"]] = digest
        traces.append(
            {
                "source_index": index,
                "batch_id": batch["batch_id"],
                "accepted": True,
                "business_code": None,
                "version": version,
                "change_type": change_type,
                "event_hash": digest,
                "logical_start": batch["logical_start"],
                "logical_end": batch["logical_end"],
            }
        )

    phase_events: list[dict[str, Any]] = []
    phase_traces: list[dict[str, Any]] = []
    raw_phases = dataset.get("phase_events", [])
    if not isinstance(raw_phases, list):
        raw_phases = []
        issues.append(Issue("PHASE_ACTION_INVALID", "phase_events 必须是数组", event_id="<dataset>"))

    for index, raw in enumerate(raw_phases):
        if isinstance(raw, dict):
            raw = dict(raw)
            raw["_source_index"] = index
        event, issue = validate_phase_event(raw)
        if issue is not None:
            issues.append(issue)
            phase_traces.append(
                {"source_index": index, "event_id": issue.event_id, "accepted": False,
                 "business_code": issue.business_code}
            )
            continue
        phase_events.append(event)
        phase_traces.append(
            {"source_index": index, "event_id": event["event_id"], "accepted": True,
             "business_code": None, "action": event["action"], "logical_time": event["logical_time"]}
        )

    phase_events.sort(key=lambda event: (event["logical_time"], event["event_id"]))
    batches = sorted(
        current_by_id.values(),
        key=lambda batch: (batch["logical_start"], batch["batch_id"]),
    )
    return LoadResult(
        batches=batches,
        phase_events=phase_events,
        issues=issues,
        load_traces=traces,
        phase_traces=phase_traces,
    )
