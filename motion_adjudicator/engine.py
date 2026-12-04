"""按发送时刻推进的确定性端状态裁决引擎。"""

from __future__ import annotations

import heapq
from typing import Any

from .linkplan import build_link_script
from .receiver import ReceiverStream, receive_data

EVENT_KIND_ORDER = {
    "send": 0,
    "data": 1,
    "ack": 2,
    "timeout": 3,
}


class RtoState:
    """每个设备流独立维护 Jacobson/Karn RTO 估计。"""

    def __init__(self, config: dict[str, Any]):
        self.initial_ms = int(config["rto_initial_ms"])
        self.min_ms = int(config["rto_min_ms"])
        self.max_ms = int(config["rto_max_ms"])
        self.srtt_ms: float | None = None
        self.rttvar_ms: float | None = None
        self.estimated_rto_ms = self.initial_ms
        self.current_rto_ms = self.initial_ms
        self.initial_logged = False

    def update_sample(self, rtt_ms: int) -> tuple[int, float, float]:
        if self.srtt_ms is None or self.rttvar_ms is None:
            self.srtt_ms = float(rtt_ms)
            self.rttvar_ms = rtt_ms / 2.0
        else:
            self.rttvar_ms = 0.75 * self.rttvar_ms + 0.25 * abs(self.srtt_ms - rtt_ms)
            self.srtt_ms = 0.875 * self.srtt_ms + 0.125 * rtt_ms
        estimated = int(round(self.srtt_ms + 4.0 * self.rttvar_ms))
        self.estimated_rto_ms = max(self.min_ms, min(self.max_ms, estimated))
        self.current_rto_ms = self.estimated_rto_ms
        return self.estimated_rto_ms, self.srtt_ms, self.rttvar_ms


class AdjudicationEngine:
    def __init__(self, events: list[dict[str, Any]], config: dict[str, Any]):
        self.events = events
        self.config = config
        self.events_by_id = {str(event["event_id"]): event for event in events}
        self.script = build_link_script(events, config)
        self.result: dict[str, Any] = {
            "send_attempts": [],
            "rto_events": [],
            "ack_events": [],
            "timeout_events": [],
            "retransmissions": [],
            "link_events": [],
            "deliveries": [],
            "duplicates": [],
            "out_of_window": [],
            "receiver_events": [],
            "segment_outcomes": [],
            "sequence_comparison": [],
            "throughput": {},
            "summary": {},
        }
        self.segments: dict[str, dict[str, Any]] = {}
        self.segments_by_stream_seq: dict[tuple[str, str, int], dict[str, Any]] = {}
        self.receivers: dict[tuple[str, str], ReceiverStream] = {}
        self.rto_states: dict[str, RtoState] = {}
        self.heap: list[tuple[int, int, int, dict[str, Any]]] = []
        self.tie_counter = 0
        self.ack_counter = 0
        self.time_horizon_ms = 0

    def _push(self, time_ms: int, kind: str, payload: dict[str, Any]) -> None:
        self.tie_counter += 1
        heapq.heappush(
            self.heap,
            (int(time_ms), EVENT_KIND_ORDER[kind], self.tie_counter, payload),
        )

    def _receiver(self, event: dict[str, Any]) -> ReceiverStream:
        key = (event["segment_id"], event["device_id"])
        if key not in self.receivers:
            self.receivers[key] = ReceiverStream(
                device_id=event["device_id"],
                segment_id=event["segment_id"],
                window_size=int(self.config["reorder_window"]),
            )
        return self.receivers[key]

    def _rto_state(self, segment_id: str, device_id: str) -> RtoState:
        key = f"{segment_id}|{device_id}"
        if key not in self.rto_states:
            self.rto_states[key] = RtoState(self.config)
        return self.rto_states[key]

    def _segment(self, event: dict[str, Any]) -> dict[str, Any]:
        event_id = str(event["event_id"])
        if event_id in self.segments:
            return self.segments[event_id]
        rto_state = self._rto_state(event["segment_id"], event["device_id"])
        segment = {
            "event": event,
            "status": "outstanding",
            "first_send_time_ms": None,
            "last_send_time_ms": None,
            "send_count": 0,
            "retransmit_count": 0,
            "timeout_count": 0,
            "fast_retrans_count": 0,
            "dup_ack_count": 0,
            "max_dup_ack_count": 0,
            "fast_retrans_done": False,
            "rto_ms": rto_state.current_rto_ms,
            "timer_generation": 0,
            "deadline_ms": None,
            "last_ack_time_ms": None,
            "delivery_time_ms": None,
            "delivery_attempt": None,
            "failure_reason": "",
        }
        self.segments[event_id] = segment
        self.segments_by_stream_seq[(event["segment_id"], event["device_id"], int(event["device_seq"]))] = segment
        return segment

    def _add_rto_event(
        self,
        *,
        time_ms: int,
        scope_type: str,
        scope_id: str,
        before_ms: int | float | None,
        after_ms: int | float | None,
        trigger_kind: str,
        trigger_ref: str,
        sample_attribution: str,
        event_id: str | None = None,
        rtt_ms: int | None = None,
        srtt_ms: float | None = None,
        rttvar_ms: float | None = None,
        detail: str = "",
    ) -> dict[str, Any]:
        row = {
            "rto_event_id": f"RTO-{len(self.result['rto_events']) + 1:05d}",
            "time_ms": int(time_ms),
            "scope_type": scope_type,
            "scope_id": scope_id,
            "event_id": event_id,
            "before_rto_ms": before_ms,
            "after_rto_ms": after_ms,
            "change_delta_ms": (None if before_ms is None or after_ms is None else round(float(after_ms) - float(before_ms), 3)),
            "trigger_kind": trigger_kind,
            "trigger_ref": trigger_ref,
            "sample_attribution": sample_attribution,
            "rtt_sample_ms": rtt_ms,
            "smoothed_rtt_ms": None if srtt_ms is None else round(srtt_ms, 3),
            "rtt_variance_ms": None if rttvar_ms is None else round(rttvar_ms, 3),
            "detail": detail,
        }
        self.result["rto_events"].append(row)
        return row

    def _add_link_event(self, row: dict[str, Any]) -> None:
        row["link_event_id"] = f"LNK-{len(self.result['link_events']) + 1:05d}"
        self.result["link_events"].append(row)

    def _schedule_timer(self, segment: dict[str, Any], now_ms: int) -> None:
        segment["timer_generation"] += 1
        generation = int(segment["timer_generation"])
        deadline = int(now_ms + int(segment["rto_ms"]))
        segment["deadline_ms"] = deadline
        self._push(deadline, "timeout", {
            "kind": "timeout",
            "event_id": segment["event"]["event_id"],
            "generation": generation,
            "rto_ms": segment["rto_ms"],
        })

    def _transmit(
        self,
        segment: dict[str, Any],
        attempt_index: int,
        now_ms: int,
        trigger_kind: str,
        trigger_ref: str,
    ) -> dict[str, Any]:
        event = segment["event"]
        event_id = str(event["event_id"])
        plan = self.script[event_id]["attempts"][attempt_index]

        segment["send_count"] = attempt_index + 1
        segment["last_send_time_ms"] = now_ms
        if segment["first_send_time_ms"] is None:
            segment["first_send_time_ms"] = now_ms

        attempt_row = {
            "attempt_id": f"ATT-{len(self.result['send_attempts']) + 1:05d}",
            "event_id": event_id,
            "send_seq": int(event["send_seq"]),
            "device_id": event["device_id"],
            "device_seq": int(event["device_seq"]),
            "segment_id": event["segment_id"],
            "attempt": attempt_index,
            "attempt_kind": "initial" if attempt_index == 0 else "retransmission",
            "send_time_ms": now_ms,
            "rto_snapshot_ms": int(segment["rto_ms"]),
            "deadline_ms": None,
            "payload_bytes": int(event["payload_bytes"]),
            "trigger_kind": trigger_kind,
            "trigger_ref": trigger_ref,
            "planned_data_outcome": plan["data_outcome"],
            "planned_data_delay_ms": plan["data_delay_ms"],
            "planned_ack_outcome": plan["ack_outcome"],
            "planned_ack_delay_ms": plan["ack_delay_ms"],
            "plan_tag": plan["plan_tag"],
        }
        self.result["send_attempts"].append(attempt_row)
        self._add_link_event({
            "time_ms": now_ms,
            "event_id": event_id,
            "device_id": event["device_id"],
            "device_seq": int(event["device_seq"]),
            "attempt": attempt_index,
            "packet_type": "data",
            "direction": "sender_to_receiver",
            "outcome": plan["data_outcome"],
            "delay_ms": plan["data_delay_ms"],
            "detail": plan["plan_tag"],
        })

        self._schedule_timer(segment, now_ms)
        attempt_row["deadline_ms"] = segment["deadline_ms"]

        if plan["data_outcome"] == "delivered":
            arrival_time = now_ms + int(plan["data_delay_ms"])
            self._push(arrival_time, "data", {
                "kind": "data_arrival",
                "event_id": event_id,
                "attempt": attempt_index,
            })
        return attempt_row

    def _sync_delivery(self, event_id: str, segment: dict[str, Any]) -> None:
        for delivery in reversed(self.result["deliveries"]):
            if delivery["event_id"] == event_id:
                segment["delivery_time_ms"] = delivery["delivery_time_ms"]
                segment["delivery_attempt"] = delivery["attempt"]
                return

    def _handle_original_send(self, payload: dict[str, Any], now_ms: int) -> None:
        event = self.events_by_id[str(payload["event_id"])]
        segment = self._segment(event)
        rto_state = self._rto_state(event["segment_id"], event["device_id"])
        if not rto_state.initial_logged:
            self._add_rto_event(
                time_ms=now_ms,
                scope_type="stream",
                scope_id=f"{event['segment_id']}|{event['device_id']}",
                before_ms=None,
                after_ms=rto_state.initial_ms,
                trigger_kind="config_initial",
                trigger_ref="injection_config.json",
                sample_attribution="configured_rto_initial",
                event_id=str(event["event_id"]),
                detail="案例配置给出的 RTO 初值；首个段使用该值装载定时器",
            )
            rto_state.initial_logged = True
        self._transmit(segment, 0, now_ms, "original_schedule", "event_stream")

    def _handle_data_arrival(self, payload: dict[str, Any], now_ms: int) -> None:
        event_id = str(payload["event_id"])
        attempt = int(payload["attempt"])
        event = self.events_by_id[event_id]
        segment = self.segments[event_id]
        stream = self._receiver(event)
        ack = receive_data(stream, event, attempt, now_ms, self.config, self.result)
        self._sync_delivery(event_id, segment)

        plan = self.script[event_id]["attempts"][attempt]
        if plan["ack_outcome"] == "lost":
            self._add_link_event({
                "time_ms": now_ms,
                "event_id": event_id,
                "device_id": event["device_id"],
                "device_seq": int(event["device_seq"]),
                "attempt": attempt,
                "packet_type": "ack",
                "direction": "receiver_to_sender",
                "outcome": "lost",
                "delay_ms": plan["ack_delay_ms"],
                "detail": plan["plan_tag"],
            })
            return

        self._add_link_event({
            "time_ms": now_ms,
            "event_id": event_id,
            "device_id": event["device_id"],
            "device_seq": int(event["device_seq"]),
            "attempt": attempt,
            "packet_type": "ack",
            "direction": "receiver_to_sender",
            "outcome": "delivered_scheduled",
            "delay_ms": plan["ack_delay_ms"],
            "detail": plan["plan_tag"],
        })
        self._push(now_ms + int(plan["ack_delay_ms"]), "ack", {
            "kind": "ack_arrival",
            "ack": ack,
            "data_attempt": attempt,
        })

    def _record_ack(self, ack: dict[str, Any], now_ms: int) -> dict[str, Any]:
        self.ack_counter += 1
        ack_id = f"ACK-{self.ack_counter:05d}"
        row = {
            "ack_id": ack_id,
            "generated_time_ms": int(ack["time_ms"]),
            "received_time_ms": now_ms,
            "stream_key": ack["stream_key"],
            "device_id": ack["device_id"],
            "segment_id": ack["segment_id"],
            "ack_seq": int(ack["ack_seq"]),
            "ack_kind": ack["ack_kind"],
            "dup_reason": ack["dup_reason"],
            "acked_event_ids": list(ack.get("acked_event_ids", [])),
            "acked_device_seqs": list(ack.get("acked_device_seqs", [])),
            "missing_seq": ack.get("missing_seq"),
            "target_event_id": None,
            "duplicate_count_after": None,
        }
        self.result["ack_events"].append(row)
        return row

    def _handle_ack_arrival(self, payload: dict[str, Any], now_ms: int) -> None:
        ack = payload["ack"]
        ack_row = self._record_ack(ack, now_ms)
        rto_state = self._rto_state(ack["segment_id"], ack["device_id"])
        stream_key = ack["stream_key"]
        ack_seq = int(ack["ack_seq"])

        acknowledged = [
            segment
            for (segment_id, device_id, device_seq), segment in self.segments_by_stream_seq.items()
            if segment_id == ack["segment_id"]
            and device_id == ack["device_id"]
            and device_seq < ack_seq
            and segment["status"] == "outstanding"
        ]
        acknowledged.sort(key=lambda item: int(item["event"]["device_seq"]))
        for segment in acknowledged:
            self._acknowledge_segment(segment, now_ms, ack_row, rto_state, stream_key)

        ack_row["acked_event_ids"] = [str(segment["event"]["event_id"]) for segment in acknowledged]
        ack_row["acked_device_seqs"] = [int(segment["event"]["device_seq"]) for segment in acknowledged]

        if ack["ack_kind"] not in ("duplicate_gap", "duplicate_after_delivery"):
            return

        target_key = (ack["segment_id"], ack["device_id"], ack_seq)
        target = self.segments_by_stream_seq.get(target_key)
        if target is None or target["status"] != "outstanding":
            ack_row["target_event_id"] = None if target is None else target["event"]["event_id"]
            return

        target["dup_ack_count"] = int(target["dup_ack_count"]) + 1
        target["max_dup_ack_count"] = max(int(target["max_dup_ack_count"]), int(target["dup_ack_count"]))
        ack_row["target_event_id"] = target["event"]["event_id"]
        ack_row["duplicate_count_after"] = int(target["dup_ack_count"])
        threshold = int(self.config["fast_retransmit_threshold"])

        if int(target["dup_ack_count"]) >= threshold and not target["fast_retrans_done"]:
            self._trigger_fast_retransmit(target, now_ms, ack_row, ack)

    def _acknowledge_segment(
        self,
        segment: dict[str, Any],
        now_ms: int,
        ack_row: dict[str, Any],
        rto_state: RtoState,
        stream_key: str,
    ) -> None:
        event_id = str(segment["event"]["event_id"])
        segment["status"] = "acked"
        segment["last_ack_time_ms"] = now_ms
        self._sync_delivery(event_id, segment)

        if int(segment["retransmit_count"]) > 0:
            self._add_rto_event(
                time_ms=now_ms,
                scope_type="segment",
                scope_id=event_id,
                before_ms=int(segment["rto_ms"]),
                after_ms=int(rto_state.estimated_rto_ms),
                trigger_kind="ack_karn_excluded",
                trigger_ref=ack_row["ack_id"],
                sample_attribution="retransmitted_segment_karn_skip",
                event_id=event_id,
                detail="确认覆盖重传段，RTT 样本归属重传，不更新平滑 RTT/偏差",
            )
        else:
            rtt_ms = int(now_ms - int(segment["first_send_time_ms"]))
            before_estimate = int(rto_state.estimated_rto_ms)
            estimated, srtt, rttvar = rto_state.update_sample(rtt_ms)
            self._add_rto_event(
                time_ms=now_ms,
                scope_type="stream",
                scope_id=stream_key,
                before_ms=before_estimate,
                after_ms=estimated,
                trigger_kind="ack_rtt_sample",
                trigger_ref=ack_row["ack_id"],
                sample_attribution="non_retransmission_first_send_sample",
                event_id=event_id,
                rtt_ms=rtt_ms,
                srtt_ms=srtt,
                rttvar_ms=rttvar,
                detail="Karn 算法允许首次发送样本更新 SRTT/RTTVAR 与 RTO",
            )

        if int(segment["timeout_count"]) > 0 or int(segment["retransmit_count"]) > 0:
            self._add_rto_event(
                time_ms=now_ms,
                scope_type="segment",
                scope_id=event_id,
                before_ms=int(segment["rto_ms"]),
                after_ms=int(rto_state.estimated_rto_ms),
                trigger_kind="valid_ack_fallback",
                trigger_ref=ack_row["ack_id"],
                sample_attribution="valid_ack_resets_backoff",
                event_id=event_id,
                detail="有效确认到达后退出连续超时退避，段计时 RTO 回落至估计值",
            )

        segment["dup_ack_count"] = 0
        segment["fast_retrans_done"] = False

    def _trigger_fast_retransmit(
        self,
        segment: dict[str, Any],
        now_ms: int,
        ack_row: dict[str, Any],
        ack: dict[str, Any],
    ) -> None:
        event = segment["event"]
        event_id = str(event["event_id"])
        old_rto = int(segment["rto_ms"])
        retrans_number = int(segment["retransmit_count"]) + 1
        retrans_id = f"RET-{len(self.result['retransmissions']) + 1:05d}"

        segment["fast_retrans_done"] = True
        segment["fast_retrans_count"] = int(segment["fast_retrans_count"]) + 1
        segment["retransmit_count"] = retrans_number

        row = {
            "retrans_id": retrans_id,
            "event_id": event_id,
            "send_seq": int(event["send_seq"]),
            "device_id": event["device_id"],
            "device_seq": int(event["device_seq"]),
            "segment_id": event["segment_id"],
            "retransmit_number": retrans_number,
            "retransmit_time_ms": now_ms,
            "trigger_basis": "fast_retransmit",
            "trigger_reason": "duplicate_ack_threshold_reached",
            "duplicate_ack_reason": ack.get("dup_reason", "unknown"),
            "dup_ack_count_at_trigger": int(segment["dup_ack_count"]),
            "threshold": int(self.config["fast_retransmit_threshold"]),
            "rto_at_trigger_ms": old_rto,
            "rto_for_retransmit_ms": old_rto,
            "trigger_ack_id": ack_row["ack_id"],
            "previous_attempt_failure_reason": "乱序缺口产生重复确认，阈值先于 RTO 超时达成",
            "failure_reason": "",
        }
        self.result["retransmissions"].append(row)
        self._add_rto_event(
            time_ms=now_ms,
            scope_type="segment",
            scope_id=event_id,
            before_ms=old_rto,
            after_ms=old_rto,
            trigger_kind="fast_retransmit_rearm",
            trigger_ref=retrans_id,
            sample_attribution="fast_retransmit_no_backoff_increase",
            event_id=event_id,
            detail="快速重传不执行超时退避倍增，但重新装载该段 RTO 定时器",
        )
        self._transmit(segment, int(segment["send_count"]), now_ms, "fast_retransmit", retrans_id)

    def _timeout_cause_hint(self, segment: dict[str, Any], plan: dict[str, Any], now_ms: int) -> str:
        if plan["data_outcome"] == "lost":
            return "true_data_loss"
        if plan["ack_outcome"] == "lost":
            return "ack_injected_loss"
        if plan["data_outcome"] == "delivered" and plan["ack_outcome"] == "delivered":
            receiver = self.receivers.get((segment["event"]["segment_id"], segment["event"]["device_id"]))
            device_seq = int(segment["event"]["device_seq"])
            if receiver is not None and device_seq in receiver.out_of_window_seqs:
                return "receiver_out_of_window_discard"
            if receiver is not None and device_seq in receiver.buffer:
                return "buffered_behind_earlier_gap"
            if receiver is not None and device_seq <= receiver.delivered_through:
                return "delivered_waiting_cumulative_ack"
            latest_send = int(segment["last_send_time_ms"] or now_ms)
            planned_ack_arrival = latest_send + int(plan["data_delay_ms"]) + int(plan["ack_delay_ms"])
            if planned_ack_arrival > now_ms:
                return "rto_shorter_than_planned_round_trip"
            return "ack_after_deadline_ordering"
        return "unknown"

    def _handle_timeout(self, payload: dict[str, Any], now_ms: int) -> None:
        event_id = str(payload["event_id"])
        generation = int(payload["generation"])
        segment = self.segments.get(event_id)
        if segment is None or segment["status"] != "outstanding":
            return
        if int(segment["timer_generation"]) != generation:
            return

        expired_attempt = int(segment["send_count"]) - 1
        plan = self.script[event_id]["attempts"][max(0, expired_attempt)]
        cause_hint = self._timeout_cause_hint(segment, plan, now_ms)
        timeout_id = f"TIM-{len(self.result['timeout_events']) + 1:05d}"
        timeout_row = {
            "timeout_id": timeout_id,
            "event_id": event_id,
            "send_seq": int(segment["event"]["send_seq"]),
            "device_id": segment["event"]["device_id"],
            "device_seq": int(segment["event"]["device_seq"]),
            "segment_id": segment["event"]["segment_id"],
            "timeout_time_ms": now_ms,
            "expired_attempt": expired_attempt,
            "rto_ms": int(segment["rto_ms"]),
            "deadline_ms": segment["deadline_ms"],
            "dup_ack_count_at_timeout": int(segment["dup_ack_count"]),
            "cause_hint": cause_hint,
            "action": "",
            "reason": "",
            "retrans_id": None,
        }
        self.result["timeout_events"].append(timeout_row)

        max_retrans = int(self.config["max_retransmissions"])
        if int(segment["retransmit_count"]) >= max_retrans:
            segment["status"] = "abandoned"
            segment["failure_reason"] = (
                f"已完成 {segment['retransmit_count']} 次重传，达到 max_retransmissions={max_retrans}；"
                "最后一次 RTO 到期仍无有效确认，段标记为已放弃"
            )
            timeout_row["action"] = "abandon"
            timeout_row["reason"] = "max_retransmissions_exceeded"
            timeout_row["failure_reason"] = segment["failure_reason"]
            return

        old_rto = int(segment["rto_ms"])
        new_rto = int(round(old_rto * float(self.config["backoff_factor"])))
        new_rto = max(int(self.config["rto_min_ms"]), min(int(self.config["rto_max_ms"]), new_rto))
        retrans_number = int(segment["retransmit_count"]) + 1
        retrans_id = f"RET-{len(self.result['retransmissions']) + 1:05d}"

        segment["timeout_count"] = int(segment["timeout_count"]) + 1
        segment["retransmit_count"] = retrans_number
        retrans_row = {
            "retrans_id": retrans_id,
            "event_id": event_id,
            "send_seq": int(segment["event"]["send_seq"]),
            "device_id": segment["event"]["device_id"],
            "device_seq": int(segment["event"]["device_seq"]),
            "segment_id": segment["event"]["segment_id"],
            "retransmit_number": retrans_number,
            "retransmit_time_ms": now_ms,
            "trigger_basis": "timeout_retransmit",
            "trigger_reason": "rto_deadline_expired",
            "duplicate_ack_reason": "none",
            "dup_ack_count_at_trigger": int(segment["dup_ack_count"]),
            "threshold": int(self.config["fast_retransmit_threshold"]),
            "rto_at_trigger_ms": old_rto,
            "rto_after_backoff_ms": new_rto,
            "trigger_timeout_id": timeout_id,
            "previous_attempt_failure_reason": cause_hint,
            "failure_reason": f"上一发送尝试 attempt={expired_attempt} 未获确认；注入/计时线索={cause_hint}",
        }
        self.result["retransmissions"].append(retrans_row)
        timeout_row["action"] = "retransmit"
        timeout_row["reason"] = cause_hint
        timeout_row["retrans_id"] = retrans_id

        self._add_rto_event(
            time_ms=now_ms,
            scope_type="segment",
            scope_id=event_id,
            before_ms=old_rto,
            after_ms=new_rto,
            trigger_kind="timeout_backoff",
            trigger_ref=retrans_id,
            sample_attribution="timeout_exponential_backoff",
            event_id=event_id,
            detail=(
                f"超时触发第 {retrans_number} 次重传；RTO 按 backoff_factor="
                f"{self.config['backoff_factor']} 上调并限制在 [{self.config['rto_min_ms']},"
                f"{self.config['rto_max_ms']}]"
            ),
        )
        segment["rto_ms"] = new_rto
        self._transmit(segment, int(segment["send_count"]), now_ms, "timeout_retransmit", retrans_id)

    def _finalize_segments(self) -> None:
        retrans_by_event: dict[str, list[dict[str, Any]]] = {}
        for row in self.result["retransmissions"]:
            retrans_by_event.setdefault(row["event_id"], []).append(row)
        delivery_by_event = {row["event_id"]: row for row in self.result["deliveries"]}
        duplicate_counts: dict[str, int] = {}
        out_counts: dict[str, int] = {}
        for row in self.result["duplicates"]:
            duplicate_counts[row["event_id"]] = duplicate_counts.get(row["event_id"], 0) + 1
        for row in self.result["out_of_window"]:
            out_counts[row["event_id"]] = out_counts.get(row["event_id"], 0) + 1

        for event in self.events:
            event_id = str(event["event_id"])
            segment = self.segments[event_id]
            retrans_rows = retrans_by_event.get(event_id, [])
            if segment["status"] == "abandoned":
                trigger_basis = "abandoned"
            elif not retrans_rows:
                trigger_basis = "no_retransmission"
            else:
                trigger_basis = str(retrans_rows[0]["trigger_basis"])

            delivery = delivery_by_event.get(event_id)
            outcome = {
                "event_id": event_id,
                "send_seq": int(event["send_seq"]),
                "device_id": event["device_id"],
                "device_seq": int(event["device_seq"]),
                "segment_id": event["segment_id"],
                "scenario_tag": event.get("scenario_tag", "filler"),
                "status": segment["status"],
                "trigger_basis": trigger_basis,
                "trigger_history": "|".join(str(row["trigger_basis"]) for row in retrans_rows),
                "first_send_time_ms": segment["first_send_time_ms"],
                "last_send_time_ms": segment["last_send_time_ms"],
                "first_delivery_time_ms": delivery["delivery_time_ms"] if delivery else segment["delivery_time_ms"],
                "delivery_attempt": delivery["attempt"] if delivery else segment["delivery_attempt"],
                "send_attempt_count": int(segment["send_count"]),
                "retransmit_count": int(segment["retransmit_count"]),
                "timeout_count": int(segment["timeout_count"]),
                "fast_retrans_count": int(segment["fast_retrans_count"]),
                "max_dup_ack_count": int(segment["max_dup_ack_count"]),
                "duplicate_arrival_count": duplicate_counts.get(event_id, 0),
                "out_of_window_count": out_counts.get(event_id, 0),
                "failure_reason": segment["failure_reason"],
            }
            self.result["segment_outcomes"].append(outcome)

            comparison_status = "restored_unique_match" if delivery else "missing_after_adjudication"
            self.result["sequence_comparison"].append({
                "event_id": event_id,
                "send_seq": int(event["send_seq"]),
                "device_id": event["device_id"],
                "device_seq": int(event["device_seq"]),
                "segment_id": event["segment_id"],
                "original_send_order": int(event["send_seq"]),
                "original_device_seq": int(event["device_seq"]),
                "payload_bytes": int(event["payload_bytes"]),
                "original_send_time_ms": int(event["send_time_ms"]),
                "delivered_to_ledger": int(delivery is not None),
                "restored_delivery_time_ms": delivery["delivery_time_ms"] if delivery else None,
                "restored_order_stream": delivery["delivery_order_stream"] if delivery else None,
                "duplicate_arrival_count": duplicate_counts.get(event_id, 0),
                "out_of_window_count": out_counts.get(event_id, 0),
                "comparison_result": comparison_status,
                "ledger_duplicate_write": 0,
            })

    def _build_summary(self, throughput: dict[str, Any]) -> dict[str, Any]:
        retrans = self.result["retransmissions"]
        outcomes = self.result["segment_outcomes"]
        return {
            "schema_version": "motion-link-adjudicator/1.0",
            "seed": int(self.config["seed"]),
            "time_horizon_ms": int(self.time_horizon_ms),
            "event_count": len(self.events),
            "device_count": len({event["device_id"] for event in self.events}),
            "segment_count": len({event["segment_id"] for event in self.events}),
            "send_attempt_count": len(self.result["send_attempts"]),
            "ack_message_count": len(self.result["ack_events"]),
            "rto_event_count": len(self.result["rto_events"]),
            "timeout_event_count": len(self.result["timeout_events"]),
            "retransmission_count": len(retrans),
            "fast_retransmit_count": sum(1 for row in retrans if row["trigger_basis"] == "fast_retransmit"),
            "timeout_retransmit_count": sum(1 for row in retrans if row["trigger_basis"] == "timeout_retransmit"),
            "abandoned_segment_count": sum(1 for row in outcomes if row["status"] == "abandoned"),
            "delivered_unique_event_count": len(self.result["deliveries"]),
            "missing_event_count": sum(1 for row in self.result["sequence_comparison"] if not row["delivered_to_ledger"]),
            "duplicate_arrival_count": len(self.result["duplicates"]),
            "out_of_window_count": len(self.result["out_of_window"]),
            "first_send_payload_bytes": throughput["overall"]["first_send_bytes"],
            "retransmit_payload_bytes": throughput["overall"]["retransmit_bytes"],
            "total_sent_payload_bytes": throughput["overall"]["total_sent_bytes"],
            "delivered_payload_bytes": throughput["overall"]["delivered_unique_payload_bytes"],
            "payload_efficiency": throughput["overall"]["payload_efficiency"],
            "retrans_overhead_ratio": throughput["overall"]["retransmit_overhead_ratio"],
        }

    def run(self) -> dict[str, Any]:
        for event in self.events:
            self._push(int(event["send_time_ms"]), "send", {"kind": "original_send", "event_id": event["event_id"]})

        while self.heap:
            now_ms, _kind_order, _tie, payload = heapq.heappop(self.heap)
            self.time_horizon_ms = max(self.time_horizon_ms, int(now_ms))
            kind = payload["kind"]
            if kind == "original_send":
                self._handle_original_send(payload, now_ms)
            elif kind == "data_arrival":
                self._handle_data_arrival(payload, now_ms)
            elif kind == "ack_arrival":
                self._handle_ack_arrival(payload, now_ms)
            elif kind == "timeout":
                self._handle_timeout(payload, now_ms)
            else:  # pragma: no cover - defensive
                raise ValueError(f"未知事件类型：{kind}")

        from .metrics import compute_throughput

        self.result["throughput"] = compute_throughput(self.events, self.result)
        self._finalize_segments()
        self.result["summary"] = self._build_summary(self.result["throughput"])
        return self.result


def adjudicate(events: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    return AdjudicationEngine(events, config).run()
