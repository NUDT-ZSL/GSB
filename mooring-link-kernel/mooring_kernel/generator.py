"""Deterministic offline generator for probes, tide and rope events.

The generator embeds four known degradation blocks covering the three required
truth classes: uplink bottleneck, downlink bottleneck and bidirectional common
cause.  It also emits repeat arrivals, malformed records and one missing
direction cycle for validation/alignment exercises.
"""

from __future__ import annotations

import hashlib
import math
import random
from pathlib import Path
from typing import Any

from .reportio import write_json, write_jsonl
from .timeutils import cycle_logical_time


GENERATOR_VERSION = "1.0.0"


def tide_height(cycle_index: int) -> float:
    """Deterministic synthetic port tide used by both generator and tests."""
    value = (
        1.5
        + 1.1 * math.sin(2.0 * math.pi * (cycle_index - 6) / 48.0)
        + 0.02 * math.sin(cycle_index * 1.7)
    )
    return round(value, 2)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _scenario_for(
    scenarios: list[dict[str, Any]], link_id: str, cycle_index: int, direction: str
) -> dict[str, Any] | None:
    for scenario in scenarios:
        if scenario["link_id"] != link_id:
            continue
        if not (int(scenario["start_cycle"]) <= cycle_index <= int(scenario["end_cycle"])):
            continue
        scenario_direction = scenario["direction"]
        if scenario_direction == "both" or scenario_direction == direction:
            return scenario
    return None


def generate_dataset(config: dict[str, Any], output_dir: str | Path) -> dict[str, Any]:
    """Generate all deterministic input and truth files into ``output_dir``."""
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    gen = config["generator"]
    seed = int(config["seed"])
    start_time = gen["start_time"]
    cycle_count = int(gen["cycle_count"])
    period_seconds = int(gen["cycle_period_seconds"])
    packet_count = int(gen.get("packet_count", 20))
    rng = random.Random(seed)
    anomalies = gen["quality_anomalies"]
    missing = anomalies["missing_direction_cycle"]

    probe_records: list[dict[str, Any]] = []
    canonical_by_key: dict[tuple[str, int, str], dict[str, Any]] = {}
    source_seq_counters: dict[str, int] = {}

    def next_source_seq(source_id: str) -> int:
        source_seq_counters[source_id] = source_seq_counters.get(source_id, 0) + 1
        return source_seq_counters[source_id]

    direction_source = {"uplink": "SHIP_PROBE", "downlink": "SHORE_PROBE"}
    direction_code = {"uplink": "UL", "downlink": "DL"}

    for link in gen["links"]:
        link_id = link["link_id"]
        link_code = link_id.split("-")[-1]
        for cycle_index in range(1, cycle_count + 1):
            cycle_id = f"C{cycle_index:04d}"
            logical_time = cycle_logical_time(start_time, cycle_index, period_seconds)
            for direction in ("uplink", "downlink"):
                if (
                    link_id == missing["link_id"]
                    and cycle_index == int(missing["cycle"])
                    and direction == missing["missing_direction"]
                ):
                    continue

                source_id = direction_source[direction]
                base_latency = float(link["base_latency_ms"][direction])
                base_jitter = float(link["base_jitter_ms"][direction])
                latency = base_latency + rng.uniform(-5.0, 8.0)
                jitter = base_jitter + rng.uniform(0.0, 4.0)
                # Normal baseline samples are loss-free; all loss evidence is
                # injected by the documented degradation scenarios so that the
                # acceptance truth is unambiguous.
                lost_packets = 0

                scenario = _scenario_for(gen["scenarios"], link_id, cycle_index, direction)
                if scenario is not None:
                    lat_range = scenario["latency_add_ms"]
                    jit_range = scenario["jitter_add_ms"]
                    loss_range = scenario["extra_lost_packets"]
                    latency += rng.uniform(float(lat_range[0]), float(lat_range[1]))
                    jitter += rng.uniform(float(jit_range[0]), float(jit_range[1]))
                    lost_packets += rng.randint(int(loss_range[0]), int(loss_range[1]))

                lost_packets = min(lost_packets, packet_count)
                record = {
                    "record_id": f"PRB-{link_code}-{direction_code[direction]}-{cycle_id}",
                    "business_key": f"{link_id}|{cycle_id}|{direction}",
                    "link_id": link_id,
                    "cycle_id": cycle_id,
                    "cycle_index": cycle_index,
                    "logical_time": logical_time,
                    "direction": direction,
                    "source_id": source_id,
                    "source_seq": next_source_seq(source_id),
                    "latency_ms": round(latency, 1),
                    "jitter_ms": round(jitter, 2),
                    "packet_count": packet_count,
                    "lost_packets": lost_packets,
                    "loss_rate": round(lost_packets / packet_count, 4),
                }
                probe_records.append(record)
                canonical_by_key[(link_id, cycle_index, direction)] = record

    duplicate_spec = anomalies["duplicate_cycle"]
    duplicate_key = (
        duplicate_spec["link_id"],
        int(duplicate_spec["cycle"]),
        duplicate_spec["direction"],
    )
    original_duplicate = canonical_by_key[duplicate_key]
    retained_duplicate = dict(original_duplicate)
    retained_duplicate["record_id"] = (
        f"{original_duplicate['record_id']}-RTX-{duplicate_spec['retained_source_seq']}"
    )
    retained_duplicate["source_seq"] = int(duplicate_spec["retained_source_seq"])
    probe_records.append(retained_duplicate)

    bad_direction_cycle = 31
    probe_records.append(
        {
            "record_id": anomalies["bad_direction_record"]["record_id"],
            "business_key": f"MOOR-A07|C{bad_direction_cycle:04d}|sideways",
            "link_id": "MOOR-A07",
            "cycle_id": f"C{bad_direction_cycle:04d}",
            "cycle_index": bad_direction_cycle,
            "logical_time": cycle_logical_time(
                start_time, bad_direction_cycle, period_seconds
            ),
            "direction": "sideways",
            "source_id": "SHIP_PROBE",
            "source_seq": int(anomalies["bad_direction_record"]["source_seq"]),
            "latency_ms": 88.0,
            "jitter_ms": 3.0,
            "packet_count": packet_count,
            "lost_packets": 0,
            "loss_rate": 0.0,
        }
    )

    missing_time_cycle = 35
    probe_records.append(
        {
            "record_id": anomalies["missing_time_record"]["record_id"],
            "business_key": f"MOOR-A07|C{missing_time_cycle:04d}|uplink",
            "link_id": "MOOR-A07",
            "cycle_id": f"C{missing_time_cycle:04d}",
            "cycle_index": missing_time_cycle,
            "logical_time": None,
            "direction": "uplink",
            "source_id": "SHIP_PROBE",
            "source_seq": int(anomalies["missing_time_record"]["source_seq"]),
            "latency_ms": 79.0,
            "jitter_ms": 4.0,
            "packet_count": packet_count,
            "lost_packets": 0,
            "loss_rate": 0.0,
        }
    )

    bad_seq_cycle = 22
    probe_records.append(
        {
            "record_id": anomalies["non_increasing_seq_record"]["record_id"],
            "business_key": f"MOOR-A07|C{bad_seq_cycle:04d}|uplink",
            "link_id": "MOOR-A07",
            "cycle_id": f"C{bad_seq_cycle:04d}",
            "cycle_index": bad_seq_cycle,
            "logical_time": cycle_logical_time(
                start_time, bad_seq_cycle, period_seconds
            ),
            "direction": "uplink",
            "source_id": "SHIP_PROBE",
            "source_seq": int(anomalies["non_increasing_seq_record"]["source_seq"]),
            "latency_ms": 91.0,
            "jitter_ms": 4.5,
            "packet_count": packet_count,
            "lost_packets": 0,
            "loss_rate": 0.0,
        }
    )

    tide_records: list[dict[str, Any]] = []
    tide_seq = 0
    for link in gen["links"]:
        link_code = link["link_id"].split("-")[-1]
        for cycle_index in range(1, cycle_count + 1):
            tide_seq += 1
            tide_records.append(
                {
                    "record_id": f"TIDE-{link_code}-C{cycle_index:04d}",
                    "link_id": link["link_id"],
                    "cycle_id": f"C{cycle_index:04d}",
                    "cycle_index": cycle_index,
                    "logical_time": cycle_logical_time(
                        start_time, cycle_index, period_seconds
                    ),
                    "source_id": "PORT_TIDE_GAUGE",
                    "source_seq": tide_seq,
                    "tide_height_m": tide_height(cycle_index),
                }
            )

    event_records: list[dict[str, Any]] = []
    for event_index, operation in enumerate(gen["rope_operations"], start=1):
        cycle_index = int(operation["cycle"])
        event_records.append(
            {
                "record_id": f"ROPE-EVT-{event_index:03d}",
                "event_id": f"ROPE-EVT-{event_index:03d}",
                "link_id": operation["link_id"],
                "rope_id": operation["rope_id"],
                "event_type": operation["event_type"],
                "cycle_id": f"C{cycle_index:04d}",
                "cycle_index": cycle_index,
                "logical_time": cycle_logical_time(start_time, cycle_index, period_seconds),
                "source_id": "ROPE_CONTROL_SYSTEM",
                "source_seq": event_index,
            }
        )

    probes_path = output / "probes.jsonl"
    tide_path = output / "tide.jsonl"
    events_path = output / "rope_events.jsonl"
    write_jsonl(probes_path, probe_records)
    write_jsonl(tide_path, tide_records)
    write_jsonl(events_path, event_records)

    truth = {
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "parameters": {
            "cycle_count": cycle_count,
            "cycle_period_seconds": period_seconds,
            "packet_count": packet_count,
            "start_time": start_time,
            "window_cycles": int(config["window"]["window_cycles"]),
            "step_cycles": int(config["window"]["step_cycles"]),
        },
        "input_files": {
            "probes.jsonl": {
                "record_count": len(probe_records),
                "sha256": _sha256_file(probes_path),
            },
            "tide.jsonl": {
                "record_count": len(tide_records),
                "sha256": _sha256_file(tide_path),
            },
            "rope_events.jsonl": {
                "record_count": len(event_records),
                "sha256": _sha256_file(events_path),
            },
        },
        "scenarios": gen["scenarios"],
        "data_quality_truth": {
            "probe_received_total": len(probe_records),
            "expected_structural_rejections": [
                {
                    "record_id": anomalies["bad_direction_record"]["record_id"],
                    "reason_code": "illegal_direction",
                },
                {
                    "record_id": anomalies["missing_time_record"]["record_id"],
                    "reason_code": "missing_or_invalid_logical_time",
                },
                {
                    "record_id": anomalies["non_increasing_seq_record"]["record_id"],
                    "reason_code": "source_seq_non_increasing",
                },
            ],
            "expected_duplicate_replacement": {
                "link_id": duplicate_spec["link_id"],
                "cycle_index": int(duplicate_spec["cycle"]),
                "direction": duplicate_spec["direction"],
                "retained_record_id": retained_duplicate["record_id"],
                "replaced_record_id": original_duplicate["record_id"],
                "retained_source_seq": int(duplicate_spec["retained_source_seq"]),
            },
            "expected_unpaired_cycle": {
                "link_id": missing["link_id"],
                "cycle_index": int(missing["cycle"]),
                "missing_direction": missing["missing_direction"],
                "available_record_id": canonical_by_key[
                    (
                        missing["link_id"],
                        int(missing["cycle"]),
                        "uplink" if missing["missing_direction"] == "downlink" else "downlink",
                    )
                ]["record_id"],
            },
        },
    }
    write_json(output / "truth.json", truth)
    return truth
