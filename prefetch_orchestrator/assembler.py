"""Fault-tolerant assembly of survey fragments into a stable batch queue."""

from __future__ import annotations

from collections import Counter
from typing import Any

from .model import AssembledQueue, Batch, Sample, stable_unique


_REQUIRED_TEXT_FIELDS = ("terminal_id", "segment_id", "recording_id")


def _record_identifier(record: dict[str, Any]) -> str:
    return str(record.get("segment_id") or "<missing-segment-id>")


def _anomaly(
    record: dict[str, Any],
    reason: str,
    action: str,
    detail: str,
    effective_arrival: int | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "manifest_index": record.get("manifest_index"),
        "terminal_id": str(record.get("terminal_id") or "<missing-terminal-id>"),
        "segment_id": _record_identifier(record),
        "recording_id": str(record.get("recording_id") or "<missing-recording-id>"),
        "declared_arrival": record.get("declared_arrival"),
        "reason": reason,
        "action": action,
        "detail": detail,
    }
    if effective_arrival is not None:
        item["effective_arrival"] = effective_arrival
    return item


def assemble_queue(
    manifest: list[dict[str, Any]],
    batch_size: int,
    load_time_per_sample: int,
) -> AssembledQueue:
    """Validate and assemble records without aborting on individual failures.

    Duplicate fragment identifiers and records without usable annotations are
    dropped. A record whose declared arrival is behind the accepted frontier
    is deferred by assigning it the current frontier arrival. Valid records
    continue to assemble in deterministic arrival order.
    """

    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    if load_time_per_sample <= 0:
        raise ValueError("load_time_per_sample must be positive")

    accepted: list[Sample] = []
    anomalies: list[dict[str, Any]] = []
    seen_segment_ids: set[str] = set()
    frontier = 0

    for position, record in enumerate(manifest):
        record = dict(record)
        record.setdefault("manifest_index", position)
        segment_id = str(record.get("segment_id") or "")
        terminal_id = str(record.get("terminal_id") or "")
        declared_arrival = record.get("declared_arrival")

        missing_text = [
            field
            for field in _REQUIRED_TEXT_FIELDS
            if not str(record.get(field) or "").strip()
        ]
        if missing_text:
            anomalies.append(
                _anomaly(
                    record,
                    "missing_required_field",
                    "drop",
                    "缺少必填字段: " + ", ".join(missing_text),
                )
            )
            if segment_id:
                seen_segment_ids.add(segment_id)
            continue

        if not str(record.get("annotation") or "").strip():
            anomalies.append(
                _anomaly(
                    record,
                    "missing_annotation",
                    "drop",
                    "平行语句标注为空",
                )
            )
            seen_segment_ids.add(segment_id)
            continue

        if not isinstance(declared_arrival, int) or declared_arrival < 0:
            anomalies.append(
                _anomaly(
                    record,
                    "invalid_arrival",
                    "drop",
                    "到达时刻必须是非负整数",
                )
            )
            seen_segment_ids.add(segment_id)
            continue

        if segment_id in seen_segment_ids:
            anomalies.append(
                _anomaly(
                    record,
                    "duplicate_segment_id",
                    "drop",
                    "片段标识已在前序记录中出现，保留首个合法记录",
                )
            )
            continue
        seen_segment_ids.add(segment_id)

        effective_arrival = declared_arrival
        if declared_arrival < frontier:
            effective_arrival = frontier
            anomalies.append(
                _anomaly(
                    record,
                    "arrival_before_frontier",
                    "defer",
                    (
                        f"声明到达时刻 {declared_arrival} 早于已接受队列前沿 "
                        f"{frontier}，顺延至 {frontier}"
                    ),
                    effective_arrival=effective_arrival,
                )
            )
        else:
            frontier = declared_arrival

        sample = Sample(
            manifest_index=int(record["manifest_index"]),
            terminal_id=terminal_id,
            segment_id=segment_id,
            recording_id=str(record["recording_id"]),
            annotation=str(record["annotation"]),
            declared_arrival=declared_arrival,
            effective_arrival=effective_arrival,
        )
        accepted.append(sample)
        frontier = max(frontier, effective_arrival)

    ordered = sorted(
        accepted,
        key=lambda sample: (
            sample.effective_arrival,
            sample.manifest_index,
            sample.segment_id,
        ),
    )

    batches: list[Batch] = []
    for start in range(0, len(ordered), batch_size):
        chunk = tuple(ordered[start : start + batch_size])
        readiness = max(sample.effective_arrival for sample in chunk)
        batch = Batch(
            batch_id=f"B{len(batches):03d}",
            index=len(batches),
            samples=chunk,
            readiness=readiness,
            source_terminal_ids=stable_unique(
                sample.terminal_id for sample in chunk
            ),
            load_duration=len(chunk) * load_time_per_sample,
        )
        batches.append(batch)

    action_counts = Counter(anomaly["action"] for anomaly in anomalies)
    reason_counts = Counter(anomaly["reason"] for anomaly in anomalies)
    summary = {
        "manifest_record_count": len(manifest),
        "accepted_sample_count": len(ordered),
        "dropped_sample_count": sum(
            1 for anomaly in anomalies if anomaly["action"] == "drop"
        ),
        "deferred_sample_count": sum(
            1 for anomaly in anomalies if anomaly["action"] == "defer"
        ),
        "batch_count": len(batches),
        "batch_size": batch_size,
        "last_batch_sample_count": len(batches[-1].samples) if batches else 0,
        "undersized_last_batch": bool(batches and len(batches[-1].samples) < batch_size),
        "action_counts": dict(sorted(action_counts.items())),
        "reason_counts": dict(sorted(reason_counts.items())),
        "anomaly_count": len(anomalies),
    }
    return AssembledQueue(
        batches=tuple(batches),
        samples=tuple(ordered),
        anomalies=tuple(
            sorted(
                anomalies,
                key=lambda anomaly: (
                    anomaly["manifest_index"]
                    if isinstance(anomaly["manifest_index"], int)
                    else 10**9,
                    anomaly["segment_id"],
                ),
            )
        ),
        summary=summary,
    )
