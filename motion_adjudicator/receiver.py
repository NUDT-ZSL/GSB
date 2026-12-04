"""分析主机接收端：按设备序号去重、有限窗口乱序缓存与顺序交付。"""

from __future__ import annotations

from typing import Any


class ReceiverStream:
    def __init__(self, device_id: str, segment_id: str, window_size: int):
        self.device_id = device_id
        self.segment_id = segment_id
        self.window_size = window_size
        self.next_seq = 1
        self.delivered_through = 0
        self.delivered: dict[int, dict[str, Any]] = {}
        self.buffer: dict[int, dict[str, Any]] = {}
        self.out_of_window_seqs: set[int] = set()
        self.delivery_count = 0

    @property
    def stream_key(self) -> str:
        return f"{self.segment_id}|{self.device_id}"

    def window_end(self) -> int:
        return self.next_seq + self.window_size - 1


def _append_receiver_event(result: dict[str, Any], row: dict[str, Any]) -> None:
    result["receiver_events"].append(row)


def _deliver(
    stream: ReceiverStream,
    event: dict[str, Any],
    arrival_time_ms: int,
    attempt: int,
    now_ms: int,
    batch_id: str,
    result: dict[str, Any],
) -> dict[str, Any]:
    seq = int(event["device_seq"])
    stream.delivery_count += 1
    delivery = {
        "delivery_id": f"DEL-{len(result['deliveries']) + 1:05d}",
        "event_id": event["event_id"],
        "send_seq": event["send_seq"],
        "device_id": stream.device_id,
        "device_seq": seq,
        "segment_id": stream.segment_id,
        "payload_bytes": event["payload_bytes"],
        "arrival_time_ms": int(arrival_time_ms),
        "delivery_time_ms": int(now_ms),
        "attempt": int(attempt),
        "delivery_order_stream": stream.delivery_count,
        "buffer_wait_ms": int(now_ms - arrival_time_ms),
        "flush_batch_id": batch_id,
        "ledger_writes": 1,
    }
    result["deliveries"].append(delivery)
    stream.delivered[seq] = event
    stream.delivered_through = seq
    stream.next_seq = seq + 1
    _append_receiver_event(result, {
        "time_ms": now_ms,
        "event_id": event["event_id"],
        "device_id": stream.device_id,
        "device_seq": seq,
        "attempt": attempt,
        "action": "deliver_in_order",
        "delivery_time_ms": now_ms,
        "flush_batch_id": batch_id,
    })
    return delivery


def receive_data(
    stream: ReceiverStream,
    event: dict[str, Any],
    attempt: int,
    now_ms: int,
    config: dict[str, Any],
    result: dict[str, Any],
) -> dict[str, Any]:
    seq = int(event["device_seq"])
    window_end = stream.window_end()
    base_ack = {
        "stream_key": stream.stream_key,
        "device_id": stream.device_id,
        "segment_id": stream.segment_id,
        "time_ms": now_ms,
        "ack_seq": stream.next_seq,
        "acked_event_ids": [],
        "acked_device_seqs": [],
    }

    if seq <= stream.delivered_through:
        row = {
            "duplicate_id": f"DUP-{len(result['duplicates']) + 1:05d}",
            "event_id": event["event_id"],
            "send_seq": event["send_seq"],
            "device_id": stream.device_id,
            "device_seq": seq,
            "segment_id": stream.segment_id,
            "payload_bytes": event["payload_bytes"],
            "arrival_time_ms": now_ms,
            "attempt": attempt,
            "duplicate_type": "already_delivered",
            "receiver_next_seq": stream.next_seq,
            "window_start_seq": stream.next_seq,
            "window_end_seq": window_end,
            "suppressed_delivery": 1,
            "ledger_writes": 0,
            "reason": "重复到达事件已按序号交付，接收端去重且不重复写入台账",
        }
        result["duplicates"].append(row)
        _append_receiver_event(result, {
            "time_ms": now_ms,
            "event_id": event["event_id"],
            "device_id": stream.device_id,
            "device_seq": seq,
            "attempt": attempt,
            "action": "duplicate_suppressed",
            "duplicate_id": row["duplicate_id"],
        })
        return {
            **base_ack,
            "ack_kind": "duplicate_after_delivery",
            "dup_reason": "duplicate_arrival_after_delivery",
            "missing_seq": stream.next_seq,
        }

    if seq > window_end:
        stream.out_of_window_seqs.add(seq)
        row = {
            "out_of_window_id": f"OOW-{len(result['out_of_window']) + 1:05d}",
            "event_id": event["event_id"],
            "send_seq": event["send_seq"],
            "device_id": stream.device_id,
            "device_seq": seq,
            "segment_id": stream.segment_id,
            "payload_bytes": event["payload_bytes"],
            "arrival_time_ms": now_ms,
            "attempt": attempt,
            "receiver_next_seq": stream.next_seq,
            "window_start_seq": stream.next_seq,
            "window_end_seq": window_end,
            "window_size": int(config["reorder_window"]),
            "action": "discard_out_of_window",
            "reason": "序号超出有限重组窗口，接收端丢弃并计入越界记录",
        }
        result["out_of_window"].append(row)
        _append_receiver_event(result, {
            "time_ms": now_ms,
            "event_id": event["event_id"],
            "device_id": stream.device_id,
            "device_seq": seq,
            "attempt": attempt,
            "action": "out_of_window_discard",
            "out_of_window_id": row["out_of_window_id"],
        })
        return {
            **base_ack,
            "ack_kind": "duplicate_gap",
            "dup_reason": "reorder_out_of_window",
            "missing_seq": stream.next_seq,
        }

    if seq == stream.next_seq:
        batch_id = f"FLUSH-{now_ms}-{stream.device_id}-{len(result['deliveries']) + 1:05d}"
        delivered_events: list[dict[str, Any]] = []
        _deliver(stream, event, now_ms, attempt, now_ms, batch_id, result)
        delivered_events.append(event)

        while stream.next_seq in stream.buffer:
            buffered = stream.buffer.pop(stream.next_seq)
            buffered_event = buffered["event"]
            _deliver(
                stream,
                buffered_event,
                int(buffered["arrival_time_ms"]),
                int(buffered["attempt"]),
                now_ms,
                batch_id,
                result,
            )
            delivered_events.append(buffered_event)

        return {
            **base_ack,
            "ack_seq": stream.next_seq,
            "ack_kind": "cumulative_new",
            "dup_reason": "none",
            "acked_event_ids": [item["event_id"] for item in delivered_events],
            "acked_device_seqs": [int(item["device_seq"]) for item in delivered_events],
            "missing_seq": None,
        }

    if seq in stream.buffer:
        duplicate_type = "buffered_repeat"
        result["duplicates"].append({
            "duplicate_id": f"DUP-{len(result['duplicates']) + 1:05d}",
            "event_id": event["event_id"],
            "send_seq": event["send_seq"],
            "device_id": stream.device_id,
            "device_seq": seq,
            "segment_id": stream.segment_id,
            "payload_bytes": event["payload_bytes"],
            "arrival_time_ms": now_ms,
            "attempt": attempt,
            "duplicate_type": duplicate_type,
            "receiver_next_seq": stream.next_seq,
            "window_start_seq": stream.next_seq,
            "window_end_seq": window_end,
            "suppressed_delivery": 1,
            "ledger_writes": 0,
            "reason": "同一乱序段已在重组缓存中，重复到达不重复缓存/交付",
        })
    else:
        stream.buffer[seq] = {
            "event": event,
            "arrival_time_ms": now_ms,
            "attempt": attempt,
        }
        _append_receiver_event(result, {
            "time_ms": now_ms,
            "event_id": event["event_id"],
            "device_id": stream.device_id,
            "device_seq": seq,
            "attempt": attempt,
            "action": "buffer_out_of_order",
            "window_end_seq": window_end,
        })

    return {
        **base_ack,
        "ack_kind": "duplicate_gap",
        "dup_reason": "out_of_order_gap",
        "missing_seq": stream.next_seq,
    }
