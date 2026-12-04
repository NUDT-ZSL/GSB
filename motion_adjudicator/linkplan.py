"""确定性链路注入脚本。

生成器把该脚本写入 ``link_truth.jsonl``；裁决引擎用同一函数按相同配置重建
脚本，因此裁决过程不读取真值文件，而归因阶段再用真值逐条核对。
"""

from __future__ import annotations

import random
from typing import Any


def plan(
    attempt: int,
    data_outcome: str,
    data_delay_ms: int,
    ack_outcome: str = "delivered",
    ack_delay_ms: int = 0,
    plan_tag: str = "deterministic_injection",
    root_hint: str = "",
    reorder_delay_ms: int = 0,
) -> dict[str, Any]:
    return {
        "attempt": attempt,
        "data_outcome": data_outcome,
        "data_delay_ms": int(data_delay_ms),
        "ack_outcome": ack_outcome,
        "ack_delay_ms": int(ack_delay_ms),
        "plan_tag": plan_tag,
        "root_hint": root_hint,
        "reorder_delay_ms": int(reorder_delay_ms),
    }


def _random_plan(
    rng: random.Random,
    attempt: int,
    config: dict[str, Any],
) -> dict[str, Any]:
    if rng.random() < float(config["loss_rate"]):
        return plan(
            attempt,
            "lost",
            rng.randint(4, 12),
            ack_outcome="not_generated",
            ack_delay_ms=0,
            plan_tag="seeded_data_loss",
            root_hint="true_link_loss",
        )

    data_delay = int(config["base_latency_ms"]) + rng.randint(0, int(config["latency_jitter_ms"]))
    reorder_delay = (
        rng.randint(0, int(config["reorder_depth"]))
        * max(1, int(config.get("send_interval_ms", 1)))
    )
    data_delay += reorder_delay
    ack_lost = rng.random() < float(config["ack_loss_rate"])
    ack_delay = int(config["base_latency_ms"]) + rng.randint(0, int(config["latency_jitter_ms"]))
    if ack_lost:
        return plan(
            attempt,
            "delivered",
            data_delay,
            ack_outcome="lost",
            ack_delay_ms=ack_delay,
            plan_tag="seeded_ack_loss",
            root_hint="ack_loss_pseudo_timeout",
            reorder_delay_ms=reorder_delay,
        )
    return plan(
        attempt,
        "delivered",
        data_delay,
        ack_outcome="delivered",
        ack_delay_ms=ack_delay,
        plan_tag="seeded_normal",
        root_hint="normal",
        reorder_delay_ms=reorder_delay,
    )


def _anchor_plan(event: dict[str, Any], attempt: int, config: dict[str, Any]) -> dict[str, Any] | None:
    tag = str(event.get("scenario_tag", ""))
    seq = int(event["device_seq"])
    max_attempt = int(config["max_retransmissions"])

    if tag == "rto_short" and seq == 1:
        if attempt == 0:
            return plan(
                attempt,
                "delivered",
                34,
                "delivered",
                10,
                "rto_short_slow_round_trip",
                "rto_too_short_pseudo_retransmit",
            )
        return plan(
            attempt, "delivered", 6 + attempt % 3, "delivered", 6 + attempt % 2,
            "rto_anchor_retransmission_recovery", "retransmission_recovery",
        )

    if tag == "ack_loss" and seq == 1:
        if attempt == 0:
            return plan(
                attempt, "delivered", 8, "lost", 8,
                "first_ack_injected_loss", "ack_loss_pseudo_timeout",
            )
        return plan(
            attempt, "delivered", 8, "delivered", 8,
            "ack_loss_anchor_retransmission_recovery", "retransmission_recovery",
        )

    if tag == "consecutive_loss_recovered" and seq == 1:
        if attempt in (0, 1, 2):
            return plan(
                attempt, "lost", 8 + attempt * 2, "not_generated", 0,
                f"consecutive_data_loss_{attempt + 1}", "true_link_loss",
            )
        if attempt == 3:
            return plan(
                attempt, "delivered", 8, "delivered", 8,
                "third_retransmission_recovers", "retransmission_recovery",
            )
        return plan(
            attempt, "delivered", 8, "delivered", 8,
            "consecutive_loss_extra_slot", "retransmission_recovery",
        )

    if tag in ("loss_abandoned", "persistent_loss"):
        return plan(
            attempt, "lost", 8 + attempt, "not_generated", 0,
            f"persistent_data_loss_attempt_{attempt}", "true_link_loss",
        )

    if tag == "reorder_block" and 1 <= seq <= 6:
        if seq == 1 and attempt == 0:
            return plan(
                attempt, "delivered", 30, "delivered", 4,
                "delayed_gap_segment", "reorder_within_window",
            )
        if attempt == 0:
            root_hint = "reorder_out_of_window" if seq == 5 else "reorder_within_window"
            return plan(
                attempt, "delivered", 3, "delivered", 3,
                f"reordered_block_seq_{seq}", root_hint,
            )
        return plan(
            attempt, "delivered", 3, "delivered", 3,
            "reorder_block_retransmission", "retransmission_recovery",
        )

    return None


def build_link_script(events: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """返回以 ``event_id`` 为键、包含全部可能尝试脚本的确定性注入表。"""
    max_attempts = int(config["max_retransmissions"]) + 1
    script: dict[str, dict[str, Any]] = {}
    seed = int(config["seed"])

    for event in events:
        event_id = str(event["event_id"])
        attempts: list[dict[str, Any]] = []
        for attempt in range(max_attempts):
            anchor = _anchor_plan(event, attempt, config)
            if anchor is not None:
                attempts.append(anchor)
                continue
            rng = random.Random(seed + int(event["send_seq"]) * 100003 + attempt * 97)
            attempts.append(_random_plan(rng, attempt, config))

        script[event_id] = {
            "event_id": event_id,
            "send_seq": int(event["send_seq"]),
            "device_id": event["device_id"],
            "device_seq": int(event["device_seq"]),
            "segment_id": event["segment_id"],
            "send_time_ms": int(event["send_time_ms"]),
            "scenario_tag": event.get("scenario_tag", "filler"),
            "attempts": attempts,
        }
    return script


def build_truth_rows(events: list[dict[str, Any]], config: dict[str, Any]) -> list[dict[str, Any]]:
    script = build_link_script(events, config)
    rows: list[dict[str, Any]] = []
    for event in events:
        entry = script[str(event["event_id"])]
        first = entry["attempts"][0]
        rows.append({
            "event_key": f"{event['device_id']}:{event['device_seq']}",
            "event_id": event["event_id"],
            "send_seq": event["send_seq"],
            "device_id": event["device_id"],
            "device_seq": event["device_seq"],
            "segment_id": event["segment_id"],
            "payload_bytes": event["payload_bytes"],
            "send_time_ms": event["send_time_ms"],
            "marker_id": event.get("marker_id"),
            "frame_index": event.get("frame_index"),
            "scenario_tag": event.get("scenario_tag", "filler"),
            "anchor_cause": first.get("root_hint", "normal"),
            "first_attempt_truth": {
                "data_outcome": first["data_outcome"],
                "data_delay_ms": first["data_delay_ms"],
                "ack_outcome": first["ack_outcome"],
                "ack_delay_ms": first["ack_delay_ms"],
                "plan_tag": first["plan_tag"],
                "root_hint": first["root_hint"],
            },
            "attempts": entry["attempts"],
        })
    return rows
