from __future__ import annotations

import heapq
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

from .io_utils import ensure_dir, write_json
from .model import GroupConfig, bounded_weighted_allocation

PRESETS: dict[str, dict[str, int | bool]] = {
    "smoke": {"messages": 12_000, "partitions": 8, "groups": 3, "duration_min": 2, "burst": False, "stress": False},
    "normal": {"messages": 600_000, "partitions": 16, "groups": 3, "duration_min": 20, "burst": True, "stress": False},
    "burst": {"messages": 600_000, "partitions": 16, "groups": 3, "duration_min": 20, "burst": True, "stress": False},
    "full": {"messages": 1_200_000, "partitions": 24, "groups": 6, "duration_min": 45, "burst": True, "stress": False},
    "max": {"messages": 2_500_000, "partitions": 48, "groups": 12, "duration_min": 90, "burst": False, "stress": False},
    "stress": {"messages": 700_000, "partitions": 24, "groups": 4, "duration_min": 30, "burst": False, "stress": True},
}

CANONICAL_GROUPS: list[dict[str, Any]] = [
    {
        "group_id": "online_judge", "role": "online", "weight": 5.0, "share": 0.42,
        "quota_min": 6, "quota_max": 110, "capacity_per_round": 100, "threshold": 700,
        "heartbeat_interval_ms": 10_000, "sla_latency": True,
    },
    {
        "group_id": "batch_archive", "role": "archive", "weight": 4.0, "share": 0.32,
        "quota_min": 4, "quota_max": 95, "capacity_per_round": 85, "threshold": 1_200,
        "heartbeat_interval_ms": 10_000, "sla_latency": False,
    },
    {
        "group_id": "dashboard", "role": "dashboard", "weight": 2.0, "share": 0.18,
        "quota_min": 4, "quota_max": 70, "capacity_per_round": 60, "threshold": 1_000,
        "heartbeat_interval_ms": 10_000, "sla_latency": False,
    },
]

EXTRA_GROUPS: list[dict[str, Any]] = [
    {"group_id": "quality_review", "role": "quality", "weight": 2.0, "share": 0.10, "quota_min": 4, "quota_max": 60, "capacity_per_round": 55, "threshold": 900, "heartbeat_interval_ms": 10_000, "sla_latency": False},
    {"group_id": "device_health", "role": "monitor", "weight": 2.0, "share": 0.08, "quota_min": 3, "quota_max": 55, "capacity_per_round": 50, "threshold": 900, "heartbeat_interval_ms": 10_000, "sla_latency": False},
    {"group_id": "trace_archive", "role": "archive", "weight": 1.5, "share": 0.07, "quota_min": 3, "quota_max": 45, "capacity_per_round": 42, "threshold": 800, "heartbeat_interval_ms": 10_000, "sla_latency": False},
    {"group_id": "line_analytics", "role": "analytics", "weight": 1.5, "share": 0.06, "quota_min": 3, "quota_max": 45, "capacity_per_round": 40, "threshold": 800, "heartbeat_interval_ms": 10_000, "sla_latency": False},
    {"group_id": "maintenance_desk", "role": "support", "weight": 1.0, "share": 0.05, "quota_min": 2, "quota_max": 35, "capacity_per_round": 32, "threshold": 700, "heartbeat_interval_ms": 10_000, "sla_latency": False},
    {"group_id": "energy_monitor", "role": "monitor", "weight": 1.0, "share": 0.04, "quota_min": 2, "quota_max": 32, "capacity_per_round": 30, "threshold": 700, "heartbeat_interval_ms": 10_000, "sla_latency": False},
    {"group_id": "safety_guard", "role": "safety", "weight": 1.2, "share": 0.04, "quota_min": 2, "quota_max": 36, "capacity_per_round": 34, "threshold": 700, "heartbeat_interval_ms": 5_000, "sla_latency": False},
    {"group_id": "reporting_warehouse", "role": "archive", "weight": 0.8, "share": 0.03, "quota_min": 2, "quota_max": 28, "capacity_per_round": 26, "threshold": 600, "heartbeat_interval_ms": 10_000, "sla_latency": False},
    {"group_id": "edge_cache", "role": "cache", "weight": 0.8, "share": 0.03, "quota_min": 2, "quota_max": 28, "capacity_per_round": 26, "threshold": 600, "heartbeat_interval_ms": 10_000, "sla_latency": False},
]


def _largest_remainder(total: int, weights: list[float], rng: random.Random) -> list[int]:
    weight_sum = sum(weights) or 1.0
    raw = [total * weight / weight_sum for weight in weights]
    base = [int(value) for value in raw]
    remainder = total - sum(base)
    order = sorted(range(len(weights)), key=lambda index: (-(raw[index] - base[index]), rng.random(), index))
    for index in order[:remainder]:
        base[index] += 1
    return base


def generate_workload(
    out: str | Path,
    *,
    scale: str = "smoke",
    seed: int = 20261212,
    messages: int | None = None,
    partitions: int | None = None,
    groups_count: int | None = None,
    duration_min: int | None = None,
    scenario: str | None = None,
    round_interval_ms: int = 250,
) -> dict[str, Any]:
    preset = dict(PRESETS.get(scale, PRESETS["smoke"]))
    scenario_name = scenario or scale
    message_total = int(messages if messages is not None else preset["messages"])
    partition_count = int(partitions if partitions is not None else preset["partitions"])
    group_count = int(groups_count if groups_count is not None else preset["groups"])
    duration_minutes = int(duration_min if duration_min is not None else preset["duration_min"])
    if not 3 <= group_count <= 12:
        raise ValueError("groups_count must be between 3 and 12")
    if not 8 <= partition_count <= 48:
        raise ValueError("partitions must be between 8 and 48")
    output = ensure_dir(out)
    rng = random.Random(seed)
    partition_ids = [f"cam-{index:02d}" for index in range(partition_count)]
    specs = [dict(item) for item in CANONICAL_GROUPS[: min(3, group_count)]]
    if group_count > 3:
        specs.extend(dict(item) for item in EXTRA_GROUPS[: group_count - 3])
    group_rows: list[dict[str, Any]] = []
    group_objects: list[GroupConfig] = []
    for spec in specs:
        row = {
            "group_id": spec["group_id"],
            "group_name": spec["group_id"],
            "role": spec["role"],
            "weight": spec["weight"],
            "quota_min": spec["quota_min"],
            "quota_max": spec["quota_max"],
            "capacity_per_round": spec["capacity_per_round"],
            "threshold": spec["threshold"],
            "heartbeat_interval_ms": spec["heartbeat_interval_ms"],
            "sla_latency": spec["sla_latency"],
            "partitions": partition_ids,
            "initial_offsets": {},
        }
        group_rows.append(row)
        group_objects.append(
            GroupConfig(
                group_id=spec["group_id"], weight=spec["weight"], quota_min=spec["quota_min"],
                quota_max=spec["quota_max"], capacity_per_round=spec["capacity_per_round"],
                threshold=spec["threshold"], heartbeat_interval_ms=spec["heartbeat_interval_ms"],
                role=spec["role"], sla_latency=spec["sla_latency"], partitions=tuple(partition_ids),
            )
        )
    duration_ms = duration_minutes * 60_000
    round_ms = round_interval_ms
    round_count = duration_ms // round_ms
    hb_interval = 10_000
    hb_round_step = max(1, hb_interval // round_ms)
    heartbeat_count = len(specs) * partition_count * ((round_count + hb_round_step - 1) // hb_round_step)
    business_total = max(1_000, message_total - heartbeat_count)
    arrival_windows: list[dict[str, Any]] = []
    capacity_windows: list[dict[str, Any]] = []
    if scenario_name == "stress" or preset.get("stress"):
        arrival_windows.append({"start_ms": 600_000, "end_ms": 1_200_000, "multiplier": 2.0, "name": "frame_rate_double"})
        capacity_windows.append({
            "start_ms": 600_000, "end_ms": 1_200_000,
            "group_id": "batch_archive", "capacity_factor": 0.6, "name": "archive_capacity_0_6",
        })
    elif preset.get("burst") or scenario_name == "burst":
        start = min(600_000, max(0, duration_ms - 120_000))
        end = min(duration_ms, start + 120_000)
        arrival_windows.append({"start_ms": start, "end_ms": end, "multiplier": 1.8, "name": "online_burst"})
    round_multipliers: list[float] = []
    for round_index in range(round_count):
        time_ms = round_index * round_ms
        multiplier = 1.0
        for window in arrival_windows:
            if int(window["start_ms"]) <= time_ms < int(window["end_ms"]):
                multiplier = float(window["multiplier"])
        round_multipliers.append(multiplier)
    round_weights = [round_ms / 1000.0 * multiplier for multiplier in round_multipliers]
    business_counts = _largest_remainder(business_total, round_weights, rng)
    average_arrival_per_s = message_total / max(1, duration_minutes * 60)
    slots_per_second = 1000 if scenario_name == "stress" else max(120.0, average_arrival_per_s * 1.15)
    total_slots = max(
        sum(int(spec["quota_min"]) for spec in specs),
        int(math.ceil(slots_per_second * round_ms / 1000.0)),
    )
    config = {
        "schema_version": "delivery-kernel-config-1.0",
        "time_unit": "ms",
        "round_interval_ms": round_ms,
        "timeline_interval_ms": 1_000,
        "total_slots": total_slots,
        "policy_mode": "adaptive",
        "heartbeat_interval_ms": hb_interval,
        "heartbeat_guard": True,
        "retry_delay_ms": 500,
        "drain_window_ms": 600_000,
        "recovery_deadline_ms": 180_000,
        "memory_profile": "balanced",
        "default_threshold": 1_000,
        "partitions": partition_ids,
        "arrival_windows": arrival_windows,
        "stress_windows": capacity_windows,
    }
    write_json(output / "groups.json", {"groups": group_rows})
    write_json(output / "delivery_config.json", config)
    scenario = {
        "schema_version": "delivery-kernel-scenario-1.0",
        "scenario": scenario_name,
        "seed": seed,
        "scale": scale,
        "message_target": message_total,
        "business_messages": business_total,
        "heartbeat_messages": heartbeat_count,
        "partitions": partition_count,
        "groups": [spec["group_id"] for spec in specs],
        "duration_minutes": duration_minutes,
        "round_interval_ms": round_ms,
        "arrival_windows": arrival_windows,
        "capacity_windows": capacity_windows,
        "failure_rate": 0.006,
    }
    write_json(output / "scenario.json", scenario)
    offset_counters: dict[tuple[str, str], int] = defaultdict(int)
    arrival_count = 0
    confirmation_count = 0
    failure_generated = 0
    rollback_generated = 0
    duplicate_ack_generated = 0
    ref_queues: dict[str, list[Any]] = {spec["group_id"]: [] for spec in specs}
    ref_retries: dict[str, list[Any]] = {spec["group_id"]: [] for spec in specs}
    ref_acked: dict[tuple[str, str], list[dict[str, Any]]] = {
        (spec["group_id"], partition): [] for spec in specs for partition in partition_ids
    }
    rolled_sites: set[tuple[str, str, int]] = set()
    first_online_ack: dict[str, Any] | None = None
    rollback_round = 2_640 if scenario_name == "stress" and round_count > 2_700 else int(round_count * 0.35)
    duplicate_round = int(round_count * 0.2)

    def group_for_choice(choice: float) -> dict[str, Any]:
        total_share = sum(float(spec["share"]) for spec in specs)
        cursor = choice * total_share
        for spec in specs:
            cursor -= float(spec["share"])
            if cursor <= 0:
                return spec
        return specs[-1]

    def make_item(seq: int, spec: dict[str, Any], partition: str, timestamp: int, message_type: str) -> dict[str, Any]:
        key = (spec["group_id"], partition)
        offset_counters[key] += 1
        offset = offset_counters[key]
        message_id = f"{spec['group_id']}-{partition}-{offset:08d}"
        priority = 100 if message_type == "heartbeat" else (90 if message_type == "frame_event" else (50 if "summary" in message_type else 30))
        payload = 256 + (seq * 37) % 4096
        return {
            "message_id": message_id,
            "group_id": spec["group_id"],
            "partition": partition,
            "offset": offset,
            "ts": timestamp,
            "message_type": message_type,
            "priority": priority,
            "payload_bytes": payload,
            "camera_channel": partition,
            "seq": seq,
        }

    def push_main(queue: list[Any], item: dict[str, Any]) -> None:
        rank = 0 if item["message_type"] == "heartbeat" else 1
        heapq.heappush(
            queue,
            (rank, -int(item["priority"]), int(item["ts"]), int(item["seq"]), item),
        )

    def write_confirmation(event: dict[str, Any]) -> None:
        nonlocal confirmation_count
        event.setdefault("schema", "delivery-kernel-confirmation-1.0")
        confirmation_handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
        confirmation_count += 1

    with (output / "arrivals.jsonl").open("w", encoding="utf-8") as arrival_handle, (
        output / "confirmation_events.jsonl"
    ).open("w", encoding="utf-8") as confirmation_handle:
        for round_index in range(round_count):
            start = round_index * round_ms
            end = start + round_ms
            if round_index % hb_round_step == 0:
                for spec in specs:
                    for partition in partition_ids:
                        arrival_count += 1
                        item = make_item(arrival_count, spec, partition, start, "heartbeat")
                        arrival_handle.write(json.dumps({k: v for k, v in item.items() if k != "seq"}, ensure_ascii=False, separators=(",", ":")) + "\n")
                        push_main(ref_queues[spec["group_id"]], item)
            for _ in range(business_counts[round_index]):
                arrival_count += 1
                choice = ((arrival_count * 2654435761 + seed) & 0x7FFFFFFF) / 0x7FFFFFFF
                spec = group_for_choice(choice)
                partition_index = rng.randrange(partition_count)
                partition = partition_ids[partition_index]
                type_choice = rng.random()
                if spec["role"] == "online":
                    message_type = "frame_event" if type_choice < 0.86 else ("quality_summary" if type_choice < 0.96 else "batch_manifest")
                elif spec["role"] == "archive":
                    message_type = "quality_summary" if type_choice < 0.72 else ("batch_manifest" if type_choice < 0.92 else "frame_event")
                else:
                    message_type = "dashboard_stat" if type_choice < 0.62 else "quality_summary"
                timestamp = start + ((arrival_count * 1103515245 + seed) & 0x7FFFFFFF) % max(1, round_ms)
                item = make_item(arrival_count, spec, partition, timestamp, message_type)
                arrival_handle.write(json.dumps({k: v for k, v in item.items() if k != "seq"}, ensure_ascii=False, separators=(",", ":")) + "\n")
                push_main(ref_queues[spec["group_id"]], item)
            failure_generated += _reference_round(
                round_index, end, specs, group_objects, config, capacity_windows,
                ref_queues, ref_retries, ref_acked, rolled_sites,
                write_confirmation,
            )
            if first_online_ack is None:
                first_online_ack = _first_online_ack(ref_acked)
            if round_index == rollback_round and scenario_name == "stress":
                target_spec = next(spec for spec in specs if spec["group_id"] == "batch_archive")
                partition = partition_ids[3 % partition_count]
                key = ("batch_archive", partition)
                current_offset = offset_counters[key]
                to_offset = max(0, current_offset - 160)
                affected = [entry for entry in ref_acked[key] if int(entry["offset"]) > to_offset]
                reopened = 0
                for entry in affected:
                    site = (key[0], key[1], int(entry["offset"]))
                    if site in rolled_sites:
                        continue
                    rolled_sites.add(site)
                    reopened += 1
                    item = dict(entry["item"])
                    heapq.heappush(ref_retries["batch_archive"], (round_index + 1, 0 if item["message_type"] == "heartbeat" else 1, -item["priority"], item["ts"], item["seq"], item))
                rollback_generated += 1
                write_confirmation({
                    "event_type": "rollback", "result": "rollback", "time_ms": end,
                    "group_id": "batch_archive", "partition": partition,
                    "from_offset": current_offset, "to_offset": to_offset,
                    "reopened_sites": reopened, "reason": "deterministic_pressure_rollback",
                })
            if round_index == duplicate_round and first_online_ack is not None and duplicate_ack_generated == 0:
                entry = first_online_ack
                duplicate_ack_generated += 1
                write_confirmation({
                    "event_type": "ack", "result": "ack", "time_ms": end,
                    "group_id": entry["group_id"], "partition": entry["partition"],
                    "offset": entry["offset"], "message_id": entry["message_id"],
                    "attempt": entry.get("attempt", 1), "reason": "duplicate_confirmation_fixture",
                })
        tail_rounds = 24
        for tail_index in range(tail_rounds):
            round_index = round_count + tail_index
            end = (round_index + 1) * round_ms
            start = round_index * round_ms
            if tail_index % hb_round_step == 0:
                for spec in specs:
                    for partition in partition_ids:
                        arrival_count += 1
                        item = make_item(arrival_count, spec, partition, start, "heartbeat")
                        arrival_handle.write(json.dumps({k: v for k, v in item.items() if k != "seq"}, ensure_ascii=False, separators=(",", ":")) + "\n")
                        push_main(ref_queues[spec["group_id"]], item)
            failure_generated += _reference_round(
                round_index, end, specs, group_objects, config, capacity_windows,
                ref_queues, ref_retries, ref_acked, rolled_sites, write_confirmation,
            )
            if tail_index > 120 and all(not queue and not retries for queue, retries in zip(ref_queues.values(), ref_retries.values())):
                continue
    manifest = {
        "schema_version": "delivery-kernel-manifest-1.0",
        "root": ".",
        "files": {
            "arrivals": "arrivals.jsonl",
            "groups": "groups.json",
            "config": "delivery_config.json",
            "events": "confirmation_events.jsonl",
            "scenario": "scenario.json",
        },
        "seed": seed,
        "generated_at_logical_rounds": round_count + tail_rounds,
        "counts": {
            "arrivals_written": arrival_count,
            "heartbeats_written": heartbeat_count,
            "business_target": business_total,
            "confirmation_events_written": confirmation_count,
            "failures_generated": failure_generated,
            "rollbacks_generated": rollback_generated,
            "duplicate_acks_generated": duplicate_ack_generated,
        },
    }
    write_json(output / "manifest.json", manifest)
    return {
        "output_dir": str(output),
        "arrivals": arrival_count,
        "confirmation_events": confirmation_count,
        "heartbeats": heartbeat_count,
        "failures": failure_generated,
        "rollbacks": rollback_generated,
        "duplicate_acks": duplicate_ack_generated,
        "rounds": round_count + tail_rounds,
    }

def _first_online_ack(acked: dict[tuple[str, str], list[dict[str, Any]]]) -> dict[str, Any] | None:
    for entries in acked.values():
        for entry in entries:
            event = entry.get("item", entry)
            if event.get("group_id") == "online_judge" and event.get("message_type") == "frame_event":
                return entry
    return None


def _window_factor(capacity_windows: list[dict[str, Any]], group_id: str, time_ms: int) -> float:
    factor = 1.0
    for window in capacity_windows:
        if int(window["start_ms"]) <= time_ms < int(window["end_ms"]) and window.get("group_id") == group_id:
            factor = min(factor, float(window.get("capacity_factor", 1.0)))
    return factor


def _reference_round(
    round_index: int,
    end_ms: int,
    specs: list[dict[str, Any]],
    group_objects: list[GroupConfig],
    config: dict[str, Any],
    capacity_windows: list[dict[str, Any]],
    queues: dict[str, list[Any]],
    retries: dict[str, list[Any]],
    acked: dict[tuple[str, str], list[dict[str, Any]]],
    rolled_sites: set[tuple[str, str, int]],
    write_event: Any,
    ) -> int:
    failures = 0
    allocations = bounded_weighted_allocation(int(config["total_slots"]), group_objects)
    for spec, group in zip(specs, group_objects):
        group_id = spec["group_id"]
        retry_queue = retries[group_id]
        while retry_queue and retry_queue[0][0] <= round_index:
            _, rank, neg_priority, ts, seq, item = heapq.heappop(retry_queue)
            heapq.heappush(queues[group_id], (rank, neg_priority, ts, seq, item))
        factor = _window_factor(capacity_windows, group_id, end_ms)
        capacity = int(float(spec["capacity_per_round"]) * factor)
        limit = min(int(allocations[group_id]), capacity)
        queue = queues[group_id]
        for _ in range(limit):
            if not queue:
                break
            _, _, _, _, item = heapq.heappop(queue)
            is_heartbeat = item["message_type"] == "heartbeat"
            attempt = int(item.get("ref_attempt", 0)) + 1
            item["ref_attempt"] = attempt
            hash_value = (item["seq"] * 1103515245 + attempt * 2654435761 + 17) & 0xFFFF
            failure_hit = (not is_heartbeat) and attempt < 6 and hash_value / 0xFFFF < 0.006
            outcome_delay = 20 + (int(item["seq"]) * 13) % 180
            if failure_hit:
                failures += 1
                heapq.heappush(
                    retry_queue,
                    (round_index + 2, 0 if is_heartbeat else 1, -item["priority"], item["ts"], item["seq"], item),
                )
                write_event({
                    "event_type": "failure", "result": "failure",
                    "time_ms": end_ms + outcome_delay,
                    "group_id": group_id, "partition": item["partition"], "offset": item["offset"],
                    "message_id": item["message_id"], "attempt": 1,
                    "attempt": attempt,
                    "retry_after_ms": 500, "reason": "deterministic_consumer_failure",
                })
                continue
            event = {
                "event_type": "ack", "result": "ack", "time_ms": end_ms,
                "time_ms": end_ms + outcome_delay,
                "group_id": group_id, "partition": item["partition"], "offset": item["offset"],
                "message_id": item["message_id"], "attempt": 1,
            }
            write_event(event)
            acked[(group_id, item["partition"])].append({"item": item, **event})
    return failures
