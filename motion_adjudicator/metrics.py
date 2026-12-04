"""吞吐、有效载荷占比与重传额外字节统计。"""

from __future__ import annotations

from typing import Any


def _rate(bytes_value: int, span_ms: int) -> float:
    return round(bytes_value * 1000.0 / max(1, span_ms), 2)


def _scope_metrics(
    scope_type: str,
    scope_id: str,
    events: list[dict[str, Any]],
    result: dict[str, Any],
) -> dict[str, Any]:
    event_ids = {str(event["event_id"]) for event in events}
    attempts = [row for row in result["send_attempts"] if row["event_id"] in event_ids]
    deliveries = [row for row in result["deliveries"] if row["event_id"] in event_ids]
    duplicates = [row for row in result["duplicates"] if row["event_id"] in event_ids]
    out_of_window = [row for row in result["out_of_window"] if row["event_id"] in event_ids]

    first_send_bytes = sum(int(event["payload_bytes"]) for event in events)
    retransmit_bytes = sum(int(row["payload_bytes"]) for row in attempts if int(row["attempt"]) > 0)
    total_sent_bytes = sum(int(row["payload_bytes"]) for row in attempts)
    lost_attempt_bytes = sum(
        int(row["payload_bytes"]) for row in attempts if row["planned_data_outcome"] == "lost"
    )
    delivered_bytes = sum(int(row["payload_bytes"]) for row in deliveries)
    duplicate_arrival_bytes = sum(int(row["payload_bytes"]) for row in duplicates)
    out_of_window_bytes = sum(int(row["payload_bytes"]) for row in out_of_window)

    send_times = [int(row["send_time_ms"]) for row in attempts]
    delivery_times = [int(row["delivery_time_ms"]) for row in deliveries]
    original_send_times = [int(event["send_time_ms"]) for event in events]

    sender_span_ms = max(1, (max(send_times) - min(send_times)) if send_times else 1)
    receiver_span_ms = max(1, (max(delivery_times) - min(delivery_times)) if delivery_times else 1)
    observation_end = max(send_times + delivery_times + original_send_times)
    observation_start = min(original_send_times + send_times)
    observation_span_ms = max(1, observation_end - observation_start)

    return {
        "scope_type": scope_type,
        "scope_id": scope_id,
        "event_count": len(events),
        "unique_delivered_count": len(deliveries),
        "first_send_bytes": first_send_bytes,
        "retransmit_bytes": retransmit_bytes,
        "total_sent_bytes": total_sent_bytes,
        "lost_attempt_bytes": lost_attempt_bytes,
        "delivered_unique_payload_bytes": delivered_bytes,
        "duplicate_arrival_bytes": duplicate_arrival_bytes,
        "out_of_window_bytes": out_of_window_bytes,
        "extra_retransmit_bytes": retransmit_bytes,
        "sender_active_span_ms": sender_span_ms,
        "receiver_delivery_span_ms": receiver_span_ms,
        "observation_span_ms": observation_span_ms,
        "sender_throughput_Bps": _rate(total_sent_bytes, sender_span_ms),
        "receiver_delivery_throughput_Bps": _rate(delivered_bytes, receiver_span_ms),
        "end_to_end_goodput_Bps": _rate(delivered_bytes, observation_span_ms),
        "payload_efficiency": round(delivered_bytes / total_sent_bytes, 4) if total_sent_bytes else 0.0,
        "first_payload_share_of_wire": round(first_send_bytes / total_sent_bytes, 4) if total_sent_bytes else 0.0,
        "retransmit_overhead_ratio": round(retransmit_bytes / first_send_bytes, 4) if first_send_bytes else 0.0,
        "retransmit_overhead_percent": round(100.0 * retransmit_bytes / first_send_bytes, 2) if first_send_bytes else 0.0,
    }


def compute_throughput(events: list[dict[str, Any]], result: dict[str, Any]) -> dict[str, Any]:
    by_device: dict[str, list[dict[str, Any]]] = {}
    by_segment: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        by_device.setdefault(str(event["device_id"]), []).append(event)
        by_segment.setdefault(str(event["segment_id"]), []).append(event)

    overall = _scope_metrics("overall", "ALL", events, result)
    return {
        "overall": overall,
        "by_device": [_scope_metrics("device", device_id, rows, result) for device_id, rows in sorted(by_device.items())],
        "by_segment": [_scope_metrics("segment", segment_id, rows, result) for segment_id, rows in sorted(by_segment.items())],
    }
