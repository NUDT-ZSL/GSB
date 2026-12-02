from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def canonical_json_bytes(value: Any) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            separators=(",", ": "),
        )
        + "\n"
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _fraction(seed: int, label: str, index: int) -> float:
    material = f"gate-wheel:{seed}:{label}:{index}".encode("utf-8")
    digest = hashlib.sha256(material).digest()
    return int.from_bytes(digest[:8], "big") / float(1 << 64)


def _numbers(seed: int, index: int) -> tuple[float, float]:
    threshold = round(3.0 + _fraction(seed, "threshold", index) * 1.2, 2)
    reading = round(threshold + 0.15 + _fraction(seed, "reading", index) * 0.65, 2)
    return threshold, reading


def build_scenario(seed: int) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    spec = {
        "schema_version": 1,
        "slots": 8,
        "tick_minutes": 5,
        "start_minute": 0,
        "initial_pointer": 0,
    }

    definitions = [
        (0, "OVERLIMIT", "ALM-0001", "S01", "WL-01", 10),
        (0, "OVERLIMIT", "ALM-0002", "S02", "WL-01", 20),
        (0, "OVERLIMIT", "ALM-0003", "S03", "WL-01", 45),
        (0, "OVERLIMIT", "ALM-0004", "S01", "WL-02", 10),
        (0, "OVERLIMIT", "ALM-0005", "S04", "WL-01", 5),
        (5, "CANCEL", "ALM-0004", "S01", "WL-02", None),
        (5, "OVERLIMIT", "ALM-0006", "S05", "WL-01", 15),
        (15, "CANCEL", "ALM-0002", "S02", "WL-01", None),
        (20, "OVERLIMIT", "ALM-0007", "S02", "WL-02", 25),
        (30, "OVERLIMIT", "ALM-0008", "S05", "WL-02", 55),
    ]

    alarm_inputs: dict[str, dict[str, Any]] = {}
    events: list[dict[str, Any]] = []
    event_number = 0
    alarm_number = 0
    for logical_minute, event_type, subject, station, sensor, delay in definitions:
        event_number += 1
        event_id = f"EVT-{event_number:04d}"
        if event_type == "OVERLIMIT":
            threshold, reading = _numbers(seed, alarm_number)
            alarm_number += 1
            event: dict[str, Any] = {
                "event_id": event_id,
                "event_type": "OVERLIMIT",
                "event_order": event_number,
                "logical_minute": logical_minute,
                "station_id": station,
                "sensor_id": sensor,
                "alarm_id": subject,
                "threshold_m": threshold,
                "reading_m": reading,
                "delay_minutes": delay,
            }
            alarm_inputs[subject] = event
        else:
            target = alarm_inputs[subject]
            threshold = target["threshold_m"]
            reading = round(threshold - 0.1 - _fraction(seed, "recovery", event_number) * 0.4, 2)
            event = {
                "event_id": event_id,
                "event_type": "CANCEL",
                "event_order": event_number,
                "logical_minute": logical_minute,
                "station_id": station,
                "sensor_id": sensor,
                "target_alarm_id": subject,
                "reason": "recovery",
                "reading_m": reading,
            }
        events.append(event)

    stream = {
        "schema_version": 1,
        "seed": seed,
        "generator": "gate_wheel.generator/v1",
        "events": events,
    }
    manifest = {
        "schema_version": 1,
        "generator": "gate_wheel.generator/v1",
        "seed": seed,
        "files": {},
        "counts": {
            "events": len(events),
            "alarms": sum(item["event_type"] == "OVERLIMIT" for item in events),
            "cancellations": sum(item["event_type"] == "CANCEL" for item in events),
        },
        "coverage": {
            "same_due_slot": ["ALM-0001", "ALM-0004"],
            "cross_rotation": ["ALM-0003", "ALM-0008"],
            "same_slot_different_rotations": ["ALM-0005", "ALM-0003"],
            "cancelled": ["ALM-0002", "ALM-0004"],
        },
    }
    return spec, stream, manifest


def generate_files(out_dir: str | Path, seed: int = 20261203) -> dict[str, Path]:
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("seed must be an integer")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    spec, stream, manifest = build_scenario(seed)
    spec_bytes = canonical_json_bytes(spec)
    stream_bytes = canonical_json_bytes(stream)
    manifest["files"] = {
        "wheel_spec.json": {
            "sha256": sha256_bytes(spec_bytes),
            "bytes": len(spec_bytes),
        },
        "event_stream.json": {
            "sha256": sha256_bytes(stream_bytes),
            "bytes": len(stream_bytes),
        },
    }
    manifest_bytes = canonical_json_bytes(manifest)

    paths = {
        "spec": out / "wheel_spec.json",
        "events": out / "event_stream.json",
        "manifest": out / "manifest.json",
    }
    paths["spec"].write_bytes(spec_bytes)
    paths["events"].write_bytes(stream_bytes)
    paths["manifest"].write_bytes(manifest_bytes)
    return paths

