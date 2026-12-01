"""Urgency scoring and deterministic candidate ordering."""

from __future__ import annotations

import math
from typing import Any

from .model import stable_json


SIZE_WEIGHT_POINTS_PER_MIB = 2.0
SIZE_POINTS_CAP = 40.0
DURATION_POINTS_PER_MINUTE = 0.5
DURATION_POINTS_CAP = 30.0
NEW_TERMINAL_POINTS = 25.0
FAILED_TERMINAL_POINTS = 50.0


def effective_terminals(scenario: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Build terminal state after baseline events (at_batch == 0)."""

    terminals = {item["id"]: dict(item) for item in scenario.get("terminals", [])}
    for event in scenario.get("events", []):
        if int(event.get("at_batch", 0)) != 0:
            continue
        event_type = event.get("type")
        terminal_id = event.get("terminal_id")
        if event_type == "terminal_added" and terminal_id:
            terminal = terminals.setdefault(
                terminal_id, {"id": terminal_id, "is_new": True, "failed": False}
            )
            terminal["is_new"] = True
            terminal["added_at_batch"] = 0
        elif event_type == "terminal_failed" and terminal_id:
            terminal = terminals.setdefault(
                terminal_id, {"id": terminal_id, "is_new": False, "failed": True}
            )
            terminal["failed"] = True
            terminal["failed_at_batch"] = 0
    return terminals


def urgency_for_chunk(
    chunk: dict[str, Any], terminal: dict[str, Any] | None
) -> dict[str, Any]:
    """Compute a transparent, stable urgency score and its rationale."""

    size_bytes = int(chunk["size_bytes"])
    duration_seconds = int(chunk.get("duration_seconds", 0))
    size_mib = size_bytes / (1024 * 1024)
    duration_minutes = duration_seconds / 60.0
    size_points = min(SIZE_POINTS_CAP, size_mib * SIZE_WEIGHT_POINTS_PER_MIB)
    duration_points = min(
        DURATION_POINTS_CAP, duration_minutes * DURATION_POINTS_PER_MINUTE
    )
    terminal = terminal or {}
    failed = bool(terminal.get("failed"))
    is_new = bool(terminal.get("is_new"))
    if failed:
        event_points = FAILED_TERMINAL_POINTS
        event_reason = "所属终端已有失败事件（+50.0 分）"
    elif is_new:
        event_points = NEW_TERMINAL_POINTS
        event_reason = "所属终端为新接入终端（+25.0 分）"
    else:
        event_points = 0.0
        event_reason = "所属终端无新增或失败事件（+0.0 分）"

    score = round(size_points + duration_points + event_points, 4)
    if score >= 70:
        level, label = "critical", "极高"
    elif score >= 45:
        level, label = "high", "高"
    elif score >= 20:
        level, label = "medium", "中"
    else:
        level, label = "low", "低"

    reasons = [
        (
            f"分片大小 {size_mib:.4f} MiB，按 2.0 分/MiB 折算为 "
            f"{size_points:.2f} 分（封顶 40 分）"
        ),
        (
            f"录音时长 {duration_minutes:.2f} 分钟，按 0.5 分/分钟折算为 "
            f"{duration_points:.2f} 分（封顶 30 分）"
        ),
        event_reason,
        f"总分 {score:.2f}，按阈值 20/45/70 归为{label}紧迫度",
    ]
    return {
        "chunk_id": chunk["id"],
        "priority": score,
        "urgency_score": score,
        "urgency_level": level,
        "urgency_label": label,
        "size_bytes": size_bytes,
        "duration_seconds": duration_seconds,
        "terminal_id": chunk.get("terminal_id"),
        "terminal_is_new": is_new,
        "terminal_failed": failed,
        "reasons": reasons,
        "sort_key": ["urgency_score_desc", "chunk_id_asc"],
    }


def _deterministic_sort(item: dict[str, Any]) -> tuple[float, str]:
    return (-float(item["urgency_score"]), str(item["chunk_id"]))


def priority_records(
    scenario: dict[str, Any],
    terminals: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    terminal_map = terminals or effective_terminals(scenario)
    records = [
        urgency_for_chunk(chunk, terminal_map.get(chunk.get("terminal_id")))
        for chunk in scenario["chunks"]
    ]
    records.sort(key=_deterministic_sort)
    return records


def priority_fingerprint(records: list[dict[str, Any]]) -> str:
    return stable_json(
        [
            {
                "chunk_id": record["chunk_id"],
                "urgency_score": record["urgency_score"],
                "urgency_level": record["urgency_level"],
            }
            for record in records
        ]
    )


def score_for_terminal_change(
    chunk: dict[str, Any],
    terminal: dict[str, Any] | None,
) -> dict[str, Any]:
    return urgency_for_chunk(chunk, terminal)


def level_rank(level: str) -> int:
    return {"critical": 4, "high": 3, "medium": 2, "low": 1}.get(level, 0)


def finite_number(value: float) -> float:
    if math.isfinite(value):
        return value
    return 0.0

