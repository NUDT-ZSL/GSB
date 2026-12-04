"""Deterministic local generator for bridge monitoring samples."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .config import DEFAULT_PARAMS, SENSOR_TYPES
from .timewin import locate_half_open_window, strict_coverage_window


GENERATOR_VERSION = "1.0.0"

TYPE_CODES = {
    "strain": "STR",
    "displacement": "DIS",
    "vibration": "VIB",
}

DEVICE_PROFILES: list[dict[str, Any]] = [
    {
        "device_id": "STRAIN-S01",
        "sensor_type": "strain",
        "name": "主梁应变计 S01",
        "location": "主梁 L1 跨中",
        "bias_ms": 1250,
        "drift_ppm": 1.2,
        "anchor_count": 12,
        "rtt_base": 6,
        "rtt_jitter": 18,
        "path_asymmetry": 2,
        "expected_confidence": "high",
    },
    {
        "device_id": "STRAIN-S02",
        "sensor_type": "strain",
        "name": "主梁应变计 S02",
        "location": "主梁 L2 1/4 跨",
        "bias_ms": -2370,
        "drift_ppm": 0.0,
        "anchor_count": 10,
        "rtt_base": 8,
        "rtt_jitter": 12,
        "path_asymmetry": 1,
        "expected_confidence": "high",
        "revision_target": True,
    },
    {
        "device_id": "DISP-D01",
        "sensor_type": "displacement",
        "name": "位移计 D01",
        "location": "桥墩 P3 塔顶",
        "bias_ms": 480,
        "drift_ppm": 0.0,
        "anchor_count": 10,
        "rtt_base": 5,
        "rtt_jitter": 10,
        "path_asymmetry": 1,
        "expected_confidence": "high",
    },
    {
        "device_id": "DISP-D02",
        "sensor_type": "displacement",
        "name": "位移计 D02",
        "location": "桥墩 P5 支座",
        "bias_ms": -910,
        "drift_ppm": 6.0,
        "anchor_count": 3,
        "rtt_base": 80,
        "rtt_jitter": 220,
        "path_asymmetry": 90,
        "expected_confidence": "low",
    },
    {
        "device_id": "VIB-V01",
        "sensor_type": "vibration",
        "name": "振动加速度计 V01",
        "location": "主梁 L1 支座",
        "bias_ms": 3200,
        "drift_ppm": 1.8,
        "anchor_count": 12,
        "rtt_base": 7,
        "rtt_jitter": 20,
        "path_asymmetry": 2,
        "expected_confidence": "high",
    },
    {
        "device_id": "VIB-V02",
        "sensor_type": "vibration",
        "name": "振动加速度计 V02",
        "location": "斜拉索 C12",
        "bias_ms": -150,
        "drift_ppm": -1.0,
        "anchor_count": 8,
        "rtt_base": 10,
        "rtt_jitter": 25,
        "path_asymmetry": 3,
        "expected_confidence": "high",
    },
]

NORMAL_WINDOW_INDEXES = (0, 1, 2, 7, 8, 9)

DUPLICATE_SPECS = [
    ("STRAIN-S01", 60_000),
    ("STRAIN-S02", 220_000),
    ("DISP-D01", 420_000),
    ("DISP-D02", 1_320_000),
    ("VIB-V01", 1_500_000),
    ("VIB-V02", 1_680_000),
]

SPECIAL_EVENT_SPECS = [
    ("STRAIN-S01", -45_000, ["no_window_outside"]),
    ("DISP-D01", 0, ["boundary_start"]),
    ("VIB-V01", 150_000, ["no_window_gap"]),
    ("DISP-D01", 300_000, ["boundary_end"]),
    ("DISP-D01", 330_000, ["no_window_gap"]),
    ("DISP-D01", 360_000, ["boundary_start"]),
    ("STRAIN-S01", 510_000, ["no_window_gap"]),
    ("STRAIN-S02", 540_000, ["boundary_start", "revision_sentinel"]),
    ("DISP-D01", 720_000, ["boundary_start", "boundary_ruling_fixture"]),
    ("VIB-V02", 870_000, ["no_window_gap"]),
    ("DISP-D02", 1_019_850, ["low_confidence_cross_boundary"]),
    ("DISP-D02", 1_050_000, ["no_window_gap", "low_confidence_device"]),
    ("DISP-D01", 1_260_000, ["boundary_start"]),
    ("STRAIN-S02", 1_410_000, ["no_window_gap"]),
    ("VIB-V01", 1_590_000, ["no_window_gap"]),
    ("DISP-D01", 1_740_000, ["boundary_end"]),
    ("VIB-V02", 1_810_000, ["no_window_outside"]),
]

DECISION_SPECS = [
    ("DEC-001", "bridge-replica-group-a", "scale_out", 25_000, 3, 4, "operator-li", "冷却窗口内触发扩容"),
    ("DEC-002", "bridge-replica-group-a", "scale_in", 55_000, 4, 3, "operator-li", "冷却窗口内重复缩容"),
    ("DEC-003", "bridge-replica-group-a", "scale_out", 195_000, 3, 4, "operator-wang", "位移峰值升高后扩容"),
    ("DEC-004", "bridge-replica-group-b", "scale_in", 285_000, 4, 3, "operator-wang", "振动回落请求缩容"),
    ("DEC-005", "bridge-replica-group-a", "scale_out", 375_000, 3, 5, "operator-zhao", "应变持续上传后扩容"),
    ("DEC-006", "bridge-replica-group-b", "scale_out", 455_000, 2, 4, "operator-zhao", "副本组 B 振动扩容"),
    ("DEC-007", "bridge-replica-group-a", "scale_in", 540_000, 5, 3, "operator-li", "稳定窗口起点重复缩容"),
    ("DEC-008", "bridge-replica-group-b", "scale_in", 610_000, 4, 2, "operator-li", "冷却后再次缩容"),
    ("DEC-009", "bridge-replica-group-a", "scale_out", 735_000, 3, 4, "operator-wang", "边界事件待核实仍申请扩容"),
    ("DEC-010", "bridge-replica-group-b", "scale_out", 960_000, 2, 4, "operator-zhao", "低置信度位移样本引发扩容"),
    ("DEC-011", "bridge-replica-group-a", "scale_in", 1_110_000, 4, 2, "operator-li", "稳定窗口无事件请求回滚决策"),
    ("DEC-012", "bridge-replica-group-b", "scale_in", 1_170_000, 3, 1, "operator-li", "空窗口内连续缩容"),
    ("DEC-013", "bridge-replica-group-a", "scale_out", 1_290_000, 2, 4, "operator-wang", "边界后恢复事件覆盖"),
    ("DEC-014", "bridge-replica-group-b", "scale_out", 1_500_000, 3, 5, "operator-zhao", "三类传感器均有事件"),
    ("DEC-015", "bridge-replica-group-a", "scale_in", 1_680_000, 5, 3, "operator-li", "窗口覆盖充足请求缩容"),
]


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def jsonl_text(records: list[dict[str, Any]]) -> str:
    return "".join(
        json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
        for record in records
    )


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    records = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def device_raw_timestamp(profile: dict[str, Any], true_time_ms: int, origin_ms: int) -> int:
    drift_error_ms = profile["drift_ppm"] * (true_time_ms - origin_ms) / 1_000_000.0
    return true_time_ms + profile["bias_ms"] + int(round(drift_error_ms))


def _payload_value(rng: random.Random, sensor_type: str) -> tuple[Any, str]:
    if sensor_type == "strain":
        return round(rng.uniform(45.0, 240.0), 3), "microstrain"
    if sensor_type == "displacement":
        return round(rng.uniform(0.20, 12.50), 3), "mm"
    return round(rng.uniform(0.05, 4.80), 4), "m/s^2"


def build_windows_from_params(params: dict[str, Any]) -> list[dict[str, Any]]:
    from .timewin import build_windows

    return build_windows(params)


def generate_dataset(
    seed: int = DEFAULT_PARAMS.get("seed", 20261205),
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    resolved_params = json.loads(json.dumps(params or DEFAULT_PARAMS))
    resolved_params["seed"] = int(seed)
    rng = random.Random(int(seed))
    windows = build_windows_from_params(resolved_params)
    origin_ms = int(resolved_params["origin_ms"])
    duration_ms = int(resolved_params["window_duration_ms"])

    profiles = [dict(profile) for profile in DEVICE_PROFILES]
    profile_by_id = {profile["device_id"]: profile for profile in profiles}
    device_order = [profile["device_id"] for profile in profiles]

    anchors: list[dict[str, Any]] = []
    anchor_ids_by_device: dict[str, list[str]] = {}
    for profile in profiles:
        device_code = TYPE_CODES[profile["sensor_type"]]
        suffix = profile["device_id"].split("-")[1]
        ids = []
        anchor_count = int(profile["anchor_count"])
        for index in range(anchor_count):
            if anchor_count == 1:
                relative_reference = 900_000
            else:
                linear_relative = 20_000 + index * (1_700_000 / (anchor_count - 1))
                relative_reference = int(linear_relative + rng.randint(-4_000, 4_000))
            relative_reference = max(5_000, min(1_780_000, relative_reference))
            reference_receive_ms = origin_ms + relative_reference

            forward_delay = max(
                1,
                int(profile["rtt_base"])
                + rng.randint(0, int(profile["rtt_jitter"]))
                + rng.randint(0, int(profile["path_asymmetry"])),
            )
            backward_delay = max(
                1,
                int(profile["rtt_base"])
                + rng.randint(0, int(profile["rtt_jitter"]))
                + rng.randint(0, int(profile["path_asymmetry"])),
            )
            device_send_ms = reference_receive_ms - forward_delay + int(profile["bias_ms"])
            reference_send_ms = reference_receive_ms
            device_receive_ms = reference_send_ms + backward_delay + int(profile["bias_ms"])
            rtt_ms = device_receive_ms - device_send_ms
            if index == 0 and profile["expected_confidence"] == "high":
                forward_delay = 4
                backward_delay = 4
                device_send_ms = reference_receive_ms - forward_delay + int(profile["bias_ms"])
                device_receive_ms = reference_send_ms + backward_delay + int(profile["bias_ms"])
                rtt_ms = device_receive_ms - device_send_ms
            anchor_id = f"ANC-{device_code}-{suffix}-{index + 1:03d}"
            ids.append(anchor_id)
            anchors.append(
                {
                    "anchor_id": anchor_id,
                    "device_id": profile["device_id"],
                    "anchor_index": index + 1,
                    "reference_time_ms": reference_receive_ms,
                    "device_send_ms": device_send_ms,
                    "reference_receive_ms": reference_receive_ms,
                    "reference_send_ms": reference_send_ms,
                    "device_receive_ms": device_receive_ms,
                    "rtt_ms": rtt_ms,
                    "anchor_kind": "reference_rtt_exchange",
                }
            )
        anchor_ids_by_device[profile["device_id"]] = ids

    events_by_device: dict[str, list[dict[str, Any]]] = {
        device_id: [] for device_id in device_order
    }
    truth_events: list[dict[str, Any]] = []
    counters = {device_id: 0 for device_id in device_order}

    def add_event(
        profile: dict[str, Any],
        relative_true_ms: int,
        tags: list[str],
        payload_value: Any = None,
    ) -> dict[str, Any]:
        device_id = profile["device_id"]
        counters[device_id] += 1
        sensor_type = profile["sensor_type"]
        suffix = device_id.split("-")[1]
        event_id = f"EVT-{TYPE_CODES[sensor_type]}-{suffix}-{counters[device_id]:04d}"
        true_time_ms = origin_ms + int(relative_true_ms)
        raw_timestamp_ms = device_raw_timestamp(profile, true_time_ms, origin_ms)
        if payload_value is None:
            value, unit = _payload_value(rng, sensor_type)
        else:
            value = payload_value
            unit = {
                "strain": "microstrain",
                "displacement": "mm",
                "vibration": "m/s^2",
            }[sensor_type]
        anchor_ids = anchor_ids_by_device[device_id]
        event = {
            "event_id": event_id,
            "schema_version": GENERATOR_VERSION,
            "device_id": device_id,
            "sensor_type": sensor_type,
            "sensor_type_zh": SENSOR_TYPES[sensor_type],
            "device_timestamp_ms": raw_timestamp_ms,
            "payload": {"metric": sensor_type, "value": value, "unit": unit},
            "rtt_ms": int(profile["rtt_base"]) + rng.randint(0, int(profile["rtt_jitter"])),
            "anchor_id": rng.choice(anchor_ids),
            "quality": "good",
            "_true_time_ms": true_time_ms,
            "_scenario_tags": list(tags),
        }
        events_by_device[device_id].append(event)
        truth_events.append(
            {
                "event_id": event_id,
                "device_id": device_id,
                "sensor_type": sensor_type,
                "true_time_ms": true_time_ms,
                "raw_timestamp_ms": raw_timestamp_ms,
                "scenario_tags": list(tags),
            }
        )
        return event

    for window_index in NORMAL_WINDOW_INDEXES:
        window_relative_start = windows[window_index]["relative_start_ms"]
        for profile in profiles:
            sensor_type = profile["sensor_type"]
            if sensor_type == "strain":
                event_count = rng.randint(3, 5)
            elif sensor_type == "displacement":
                event_count = rng.randint(2, 4)
            else:
                event_count = rng.randint(8, 12)
            for event_index in range(event_count):
                interior_span = duration_ms - 4_000
                center_offset = 2_000 + (event_index + 0.5) * interior_span / event_count
                offset_ms = int(center_offset + rng.randint(-800, 800))
                offset_ms = max(1_200, min(duration_ms - 1_200, offset_ms))
                add_event(profile, window_relative_start + offset_ms, ["regular"])

    for device_id, relative_time in DUPLICATE_SPECS:
        profile = profile_by_id[device_id]
        first = add_event(profile, relative_time, ["duplicate_timestamp"])
        add_event(
            profile,
            relative_time,
            ["duplicate_timestamp"],
            payload_value=first["payload"]["value"],
        )

    for device_id, relative_time, tags in SPECIAL_EVENT_SPECS:
        add_event(profile_by_id[device_id], relative_time, tags)

    arrival_queues: dict[str, list[dict[str, Any]]] = {}
    for device_id in device_order:
        ordered = sorted(
            events_by_device[device_id],
            key=lambda event: (event["_true_time_ms"], event["event_id"]),
        )
        queue = list(ordered)
        length = len(queue)
        for position in (max(0, length // 4), max(1, (2 * length) // 3)):
            if position + 1 < length:
                queue[position], queue[position + 1] = queue[position + 1], queue[position]
        arrival_queues[device_id] = queue

    global_events: list[dict[str, Any]] = []
    cursors = {device_id: 0 for device_id in device_order}
    total_events = sum(len(queue) for queue in arrival_queues.values())
    while len(global_events) < total_events:
        for device_id in device_order:
            cursor = cursors[device_id]
            queue = arrival_queues[device_id]
            if cursor < len(queue):
                event = queue[cursor]
                cursors[device_id] += 1
                event["arrival_seq"] = len(global_events) + 1
                global_events.append(event)

    raw_events = []
    for event in global_events:
        raw_events.append(
            {key: value for key, value in event.items() if not key.startswith("_")}
        )

    decisions = []
    for index, spec in enumerate(DECISION_SPECS, start=1):
        (
            decision_id,
            replica_group,
            action,
            relative_time_ms,
            current_replicas,
            requested_replicas,
            operator,
            reason,
        ) = spec
        decisions.append(
            {
                "decision_id": decision_id,
                "arrival_seq": index,
                "replica_group": replica_group,
                "action": action,
                "decision_time_ms": origin_ms + relative_time_ms,
                "current_replicas": current_replicas,
                "requested_replicas": requested_replicas,
                "cooldown_ms": int(resolved_params["cooldown_ms"]),
                "operator": operator,
                "reason": reason,
            }
        )

    sorted_truth_events = sorted(
        truth_events, key=lambda item: (item["true_time_ms"], item["event_id"])
    )
    for truth_event in sorted_truth_events:
        strict_window = strict_coverage_window(truth_event["true_time_ms"], windows)
        half_open_window = locate_half_open_window(
            truth_event["true_time_ms"], windows
        )
        truth_event["strict_window_id"] = (
            strict_window["window_id"] if strict_window else None
        )
        truth_event["half_open_window_id"] = (
            half_open_window["window_id"] if half_open_window else None
        )

    window_truth = []
    for window in windows:
        member_events = [
            event
            for event in sorted_truth_events
            if event["strict_window_id"] == window["window_id"]
        ]
        type_counts = {sensor_type: 0 for sensor_type in SENSOR_TYPES}
        device_counts: dict[str, int] = {}
        for event in member_events:
            type_counts[event["sensor_type"]] += 1
            device_counts[event["device_id"]] = device_counts.get(event["device_id"], 0) + 1
        window_truth.append(
            {
                "window_id": window["window_id"],
                "start_ms": window["start_ms"],
                "end_ms": window["end_ms"],
                "strict_event_count": len(member_events),
                "type_counts": type_counts,
                "device_counts": dict(sorted(device_counts.items())),
                "event_ids": [event["event_id"] for event in member_events],
            }
        )

    clock_truth = {
        profile["device_id"]: {
            "bias_ms": profile["bias_ms"],
            "drift_ppm": profile["drift_ppm"],
            "raw_model": (
                "device_timestamp_ms = true_time_ms + bias_ms + "
                "round(drift_ppm * (true_time_ms - origin_ms) / 1000000)"
            ),
            "anchor_count": profile["anchor_count"],
            "expected_confidence": profile["expected_confidence"],
        }
        for profile in profiles
    }

    revision_config = resolved_params.get("revision", {})
    revision_device = revision_config.get("device_id", "STRAIN-S02")
    revision_case = {
        "device_id": revision_device,
        "baseline_bias_ms": profile_by_id[revision_device]["bias_ms"],
        "revised_bias_ms": revision_config.get("bias_ms", -2520),
        "expected_first_divergent_window": "W03",
        "expected_only_count_changed_window": "W03",
        "expected_delta": {"W03": 1},
    }

    ground_truth = {
        "generator_version": GENERATOR_VERSION,
        "seed": int(seed),
        "time_base": resolved_params["time_base"],
        "origin_ms": origin_ms,
        "clock_truth": clock_truth,
        "event_truth": sorted_truth_events,
        "window_truth": window_truth,
        "revision_case": revision_case,
        "expected_baseline_verdicts": {
            "retain": [
                "DEC-001", "DEC-002", "DEC-003", "DEC-004",
                "DEC-005", "DEC-006", "DEC-013", "DEC-014", "DEC-015",
            ],
            "insufficient_evidence": ["DEC-007", "DEC-008", "DEC-009", "DEC-010"],
            "rollback": ["DEC-011", "DEC-012"],
        },
    }

    device_registry = {
        "schema_version": GENERATOR_VERSION,
        "devices": [
            {
                "device_id": profile["device_id"],
                "sensor_type": profile["sensor_type"],
                "sensor_type_zh": SENSOR_TYPES[profile["sensor_type"]],
                "name": profile["name"],
                "location": profile["location"],
                "expected_confidence": profile["expected_confidence"],
            }
            for profile in profiles
        ],
    }

    window_spec = {
        "schema_version": GENERATOR_VERSION,
        "seed": int(seed),
        "time_base": resolved_params["time_base"],
        "origin_ms": origin_ms,
        "window_duration_ms": duration_ms,
        "window_start_interval_ms": int(resolved_params["window_start_interval_ms"]),
        "window_count": int(resolved_params["window_count"]),
        "cooldown_ms": int(resolved_params["cooldown_ms"]),
        "windows": windows,
    }

    manifest = {
        "generator_version": GENERATOR_VERSION,
        "seed": int(seed),
        "params": resolved_params,
        "counts": {
            "events": len(raw_events),
            "anchors": len(anchors),
            "decisions": len(decisions),
            "windows": len(windows),
            "devices": len(profiles),
        },
        "output_files": [
            "parameters.json",
            "device_registry.json",
            "stable_windows.json",
            "sensor_events.jsonl",
            "clock_anchors.jsonl",
            "scaling_decisions.jsonl",
            "ground_truth.json",
            "generation_manifest.json",
        ],
        "deterministic": True,
    }

    files = {
        "parameters.json": canonical_json(resolved_params),
        "device_registry.json": canonical_json(device_registry),
        "stable_windows.json": canonical_json(window_spec),
        "sensor_events.jsonl": jsonl_text(raw_events),
        "clock_anchors.jsonl": jsonl_text(anchors),
        "scaling_decisions.jsonl": jsonl_text(decisions),
        "ground_truth.json": canonical_json(ground_truth),
        "generation_manifest.json": canonical_json(manifest),
    }

    return {
        "seed": int(seed),
        "params": resolved_params,
        "windows": windows,
        "devices": device_registry["devices"],
        "events": raw_events,
        "anchors": anchors,
        "decisions": decisions,
        "ground_truth": ground_truth,
        "files": files,
    }


def write_dataset(dataset: dict[str, Any], data_dir: str | Path) -> Path:
    directory = Path(data_dir)
    directory.mkdir(parents=True, exist_ok=True)
    for filename, content in dataset["files"].items():
        (directory / filename).write_text(content, encoding="utf-8")
    return directory


def load_dataset(data_dir: str | Path) -> dict[str, Any]:
    directory = Path(data_dir)
    params = json.loads((directory / "parameters.json").read_text(encoding="utf-8"))
    window_spec = json.loads((directory / "stable_windows.json").read_text(encoding="utf-8"))
    device_registry = json.loads((directory / "device_registry.json").read_text(encoding="utf-8"))
    ground_truth_path = directory / "ground_truth.json"
    ground_truth = (
        json.loads(ground_truth_path.read_text(encoding="utf-8"))
        if ground_truth_path.exists()
        else None
    )
    return {
        "seed": params.get("seed", DEFAULT_PARAMS["seed"]),
        "params": params,
        "windows": window_spec["windows"],
        "devices": device_registry["devices"],
        "events": read_jsonl(directory / "sensor_events.jsonl"),
        "anchors": read_jsonl(directory / "clock_anchors.jsonl"),
        "decisions": read_jsonl(directory / "scaling_decisions.jsonl"),
        "ground_truth": ground_truth,
        "files": None,
    }
