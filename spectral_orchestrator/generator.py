from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np


FORMAT_VERSION = 1
DEVICE_TYPES = ("vis-nir", "nir", "raman")
BASE_CAPACITY_MB = {"vis-nir": 4096, "nir": 3072, "raman": 3584}
BASE_STEP_LIMIT = {"vis-nir": 128, "nir": 96, "raman": 64}


@dataclass(slots=True)
class GeneratorConfig:
    seed: int = 20261203
    member_count: int = 18
    device_count: int = 6
    failure_count: int = 5
    join_count: int = 3
    requested_sample_stream_size: int = 0
    capacity_scale_percent: int = 100


def _json_bytes(value: Any) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_devices(rng: np.random.Generator, config: GeneratorConfig) -> list[dict[str, Any]]:
    devices: list[dict[str, Any]] = []
    scale = max(1, config.capacity_scale_percent)
    for index in range(config.device_count):
        instrument_type = DEVICE_TYPES[index % len(DEVICE_TYPES)]
        capacity = (
            BASE_CAPACITY_MB[instrument_type]
            + int(rng.integers(0, 5)) * 512
        ) * scale
        capacity = max(512, capacity // 100)
        max_step = BASE_STEP_LIMIT[instrument_type] + int(rng.integers(0, 3)) * 16
        devices.append(
            {
                "device_id": f"spec-{instrument_type}-{index + 1:02d}",
                "instrument_type": instrument_type,
                "gpu_capacity_mb": capacity,
                "max_step_samples": max_step,
                "status": "online",
            }
        )
    return devices


def _make_members(
    rng: np.random.Generator,
    config: GeneratorConfig,
    devices: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    max_capacity: dict[str, int] = {}
    max_step: dict[str, int] = {}
    for device in devices:
        instrument_type = device["instrument_type"]
        max_capacity[instrument_type] = max(
            max_capacity.get(instrument_type, 0),
            device["gpu_capacity_mb"],
        )
        max_step[instrument_type] = max(
            max_step.get(instrument_type, 0),
            device["max_step_samples"],
        )

    members: list[dict[str, Any]] = []
    for index in range(config.member_count):
        instrument_type = DEVICE_TYPES[int(rng.integers(0, len(DEVICE_TYPES)))]
        type_capacity = max_capacity.get(instrument_type, 2048)
        low_quota = max(128, type_capacity // 8)
        high_quota = max(low_quota + 1, type_capacity // 2)
        quota = int(rng.integers(low_quota, high_quota + 1))
        type_step_limit = max_step.get(instrument_type, 128)
        step_samples = int(rng.integers(8, type_step_limit + 1))
        members.append(
            {
                "member_id": f"member-{index + 1:04d}",
                "instrument_type": instrument_type,
                "step_samples": step_samples,
                "gpu_quota_mb": quota,
            }
        )

    if len(members) >= 2:
        members[1]["member_id"] = members[0]["member_id"]
    if len(members) >= 4:
        members[3]["instrument_type"] = "unknown-spectral-type"
    if len(members) >= 5:
        instrument_type = members[4]["instrument_type"]
        members[4]["gpu_quota_mb"] = max_capacity[instrument_type] + 512
    if len(members) >= 6:
        instrument_type = members[5]["instrument_type"]
        members[5]["step_samples"] = max_step[instrument_type] + 16
    if len(members) >= 7:
        members[6]["gpu_quota_mb"] = 0

    return members


def _make_events(
    rng: np.random.Generator,
    config: GeneratorConfig,
    initial_devices: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    known_device_ids = [device["device_id"] for device in initial_devices]
    logical_time = 10
    failures_remaining = config.failure_count
    joins_remaining = config.join_count
    first_failed_device: str | None = None
    failure_ordinal = 0

    total = config.failure_count + config.join_count
    for index in range(total):
        if joins_remaining > 0 and (
            failures_remaining == 0
            or index == 0
            or bool(rng.integers(0, 2))
        ):
            joins_remaining -= 1
            instrument_type = DEVICE_TYPES[int(rng.integers(0, len(DEVICE_TYPES)))]
            scale = max(1, config.capacity_scale_percent)
            capacity = (
                BASE_CAPACITY_MB[instrument_type]
                + int(rng.integers(0, 6)) * 512
            ) * scale
            capacity = max(512, capacity // 100)
            max_step = BASE_STEP_LIMIT[instrument_type] + int(rng.integers(0, 3)) * 16
            device_id = f"spec-candidate-{config.join_count - joins_remaining:02d}"
            known_device_ids.append(device_id)
            logical_time += int(rng.integers(2, 6))
            events.append(
                {
                    "event_id": f"evt-{index + 1:04d}",
                    "logical_time": logical_time,
                    "type": "device_join",
                    "device_id": device_id,
                    "instrument_type": instrument_type,
                    "gpu_capacity_mb": capacity,
                    "max_step_samples": max_step,
                    "steps_after_event": int(rng.integers(1, 4)),
                }
            )
        else:
            failures_remaining -= 1
            failure_ordinal += 1
            if first_failed_device is not None and failure_ordinal == 2:
                device_id = first_failed_device
            else:
                device_id = known_device_ids[int(rng.integers(0, len(known_device_ids)))]
            if first_failed_device is None:
                first_failed_device = device_id
            logical_time += int(rng.integers(1, 5))
            events.append(
                {
                    "event_id": f"evt-{index + 1:04d}",
                    "logical_time": logical_time,
                    "type": "device_failure",
                    "device_id": device_id,
                    "steps_after_event": int(rng.integers(1, 4)),
                }
            )

    return events


def _make_sample_stream(
    rng: np.random.Generator,
    size: int,
) -> bytes:
    sample_indices = rng.permutation(size)
    lines = []
    for position, sample_index in enumerate(sample_indices):
        lines.append(
            json.dumps(
                {
                    "position": position,
                    "sample_index": int(sample_index),
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
    return ("\n".join(lines) + "\n").encode("utf-8")


def generate_inputs(
    out_dir: str | Path,
    config: GeneratorConfig | None = None,
) -> dict[str, Any]:
    config = config or GeneratorConfig()
    if config.member_count < 1:
        raise ValueError("member_count must be positive")
    if config.device_count < 1:
        raise ValueError("device_count must be positive")
    if config.capacity_scale_percent < 1:
        raise ValueError("capacity_scale_percent must be positive")

    rng = np.random.Generator(np.random.PCG64(config.seed))
    devices = _make_devices(rng, config)
    members = _make_members(rng, config, devices)
    events = _make_events(rng, config, devices)

    max_step = max((int(member["step_samples"]) for member in members), default=1)
    total_event_steps = sum(int(event["steps_after_event"]) for event in events)
    minimum_stream_size = len(members) * max(1, max_step) * max(1, total_event_steps) + 64
    effective_size = max(config.requested_sample_stream_size, minimum_stream_size)
    stream_bytes = _make_sample_stream(rng, effective_size)

    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    effective_config = asdict(config)
    effective_config["effective_sample_stream_size"] = effective_size
    effective_config["format_version"] = FORMAT_VERSION

    payloads: dict[str, bytes] = {
        "members.json": _json_bytes(members),
        "devices.json": _json_bytes(devices),
        "events.json": _json_bytes(events),
        "sample_stream.jsonl": stream_bytes,
        "config.json": _json_bytes(effective_config),
    }
    for name, content in payloads.items():
        (output / name).write_bytes(content)

    manifest = {
        "format_version": FORMAT_VERSION,
        "algorithm": "sha256",
        "files": {
            name: _sha256(content)
            for name, content in sorted(payloads.items())
        },
    }
    manifest_bytes = _json_bytes(manifest)
    (output / "manifest.json").write_bytes(manifest_bytes)

    return {
        "out_dir": str(output),
        "seed": config.seed,
        "member_entries": len(members),
        "device_entries": len(devices),
        "event_entries": len(events),
        "sample_stream_size": effective_size,
        "manifest_sha256": _sha256(manifest_bytes),
    }

