"""固定种子样本与注入配置生成器。"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from . import SCHEMA_VERSION
from .config import default_config_overrides
from .linkplan import build_truth_rows
from .scenario import SEGMENT_NAMES, device_spec_for_index
from .serialize import sha256_file, write_json, write_jsonl


def _make_event(
    *,
    device_index: int,
    device_id: str,
    device_seq: int,
    segment_id: str,
    send_time_ms: int,
    payload_bytes: int,
    scenario_tag: str,
) -> dict[str, Any]:
    return {
        "device_id": device_id,
        "device_seq": device_seq,
        "segment_id": segment_id,
        "payload_bytes": int(payload_bytes),
        "send_time_ms": int(send_time_ms),
        "marker_id": f"MK-{device_index + 1:02d}-{device_seq:03d}",
        "frame_index": 10000 + device_index * 1000 + device_seq,
        "scenario_tag": scenario_tag,
    }


def build_case(params: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    """根据参数构造事件流、配置和真值；不访问文件系统。"""
    overrides = default_config_overrides()
    overrides.update({key: value for key, value in params.items() if value is not None})
    seed = int(overrides["seed"])
    device_count = int(overrides["device_count"])
    events_per_device = int(overrides["events_per_device"])

    device_records: list[dict[str, Any]] = []
    segment_devices: dict[str, list[str]] = {}
    events: list[dict[str, Any]] = []

    for device_index in range(device_count):
        spec = device_spec_for_index(device_index)
        device_id = spec["device_id"]
        segment_id = spec["segment_id"]
        role = spec["role"]
        device_base_ms = device_index * 1000
        payload_rng = random.Random(seed + device_index * 104729)
        device_records.append({
            "device_id": device_id,
            "segment_id": segment_id,
            "role": role,
            "branch": spec["branch"],
            "description": spec["description"],
            "device_index": device_index,
        })
        segment_devices.setdefault(segment_id, []).append(device_id)

        def payload_size() -> int:
            return payload_rng.randint(int(overrides["payload_min_bytes"]), int(overrides["payload_max_bytes"]))

        if role == "reorder_window":
            block_count = min(6, events_per_device)
            for device_seq in range(1, block_count + 1):
                send_time = device_base_ms + (device_seq - 1) * int(overrides["send_interval_ms"])
                events.append(_make_event(
                    device_index=device_index,
                    device_id=device_id,
                    device_seq=device_seq,
                    segment_id=segment_id,
                    send_time_ms=send_time,
                    payload_bytes=payload_size(),
                    scenario_tag="reorder_block",
                ))
            for device_seq in range(block_count + 1, events_per_device + 1):
                offset = device_seq - block_count - 1
                send_time = (
                    device_base_ms
                    + int(overrides["filler_start_ms"])
                    + offset * int(overrides["filler_interval_ms"])
                )
                events.append(_make_event(
                    device_index=device_index,
                    device_id=device_id,
                    device_seq=device_seq,
                    segment_id=segment_id,
                    send_time_ms=send_time,
                    payload_bytes=payload_size(),
                    scenario_tag="filler",
                ))
        elif role == "baseline":
            for device_seq in range(1, events_per_device + 1):
                send_time = device_base_ms + 100 + (device_seq - 1) * int(overrides["filler_interval_ms"])
                events.append(_make_event(
                    device_index=device_index,
                    device_id=device_id,
                    device_seq=device_seq,
                    segment_id=segment_id,
                    send_time_ms=send_time,
                    payload_bytes=payload_size(),
                    scenario_tag="baseline",
                ))
        else:
            events.append(_make_event(
                device_index=device_index,
                device_id=device_id,
                device_seq=1,
                segment_id=segment_id,
                send_time_ms=device_base_ms,
                payload_bytes=payload_size(),
                scenario_tag=role,
            ))
            filler_tag = "persistent_loss" if role == "loss_abandoned" else "filler"
            for device_seq in range(2, events_per_device + 1):
                offset = device_seq - 2
                send_time = (
                    device_base_ms
                    + int(overrides["filler_start_ms"])
                    + offset * int(overrides["filler_interval_ms"])
                )
                events.append(_make_event(
                    device_index=device_index,
                    device_id=device_id,
                    device_seq=device_seq,
                    segment_id=segment_id,
                    send_time_ms=send_time,
                    payload_bytes=payload_size(),
                    scenario_tag=filler_tag,
                ))

    events.sort(key=lambda event: (event["send_time_ms"], event["device_id"], event["device_seq"]))
    for send_seq, event in enumerate(events, start=1):
        event["send_seq"] = send_seq
        event["event_id"] = f"EVT-{send_seq:04d}"

    segments = [
        {
            "segment_id": segment_id,
            "name": SEGMENT_NAMES.get(segment_id, segment_id),
            "device_ids": device_ids,
        }
        for segment_id, device_ids in segment_devices.items()
    ]

    coverage = [
        {
            "branch": record["branch"],
            "device_id": record["device_id"],
            "role": record["role"],
            "expected_event_key": f"{record['device_id']}:1" if record["role"] != "reorder_window" else f"{record['device_id']}:1..6",
            "description": record["description"],
        }
        for record in device_records
        if record["role"] != "baseline"
    ]

    config: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "case_id": f"motion-marker-loopback-seed-{seed}",
        "generator": "motion_adjudicator.generator",
        "time_unit": "ms",
        **overrides,
        "segments": segments,
        "device_roles": device_records,
        "scenario_coverage": coverage,
    }
    truth_rows = build_truth_rows(events, config)
    return events, config, truth_rows


def write_case(output_dir: Path | str, params: dict[str, Any]) -> dict[str, Any]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    events, config, truth_rows = build_case(params)

    events_path = output / "events.jsonl"
    config_path = output / "injection_config.json"
    truth_path = output / "link_truth.jsonl"
    manifest_path = output / "generation_manifest.json"

    event_count = write_jsonl(events_path, events)
    truth_count = write_jsonl(truth_path, truth_rows)
    write_json(config_path, config)

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "case_id": config["case_id"],
        "seed": config["seed"],
        "parameters": {
            key: config[key]
            for key in (
                "seed", "device_count", "events_per_device", "send_interval_ms",
                "filler_start_ms", "filler_interval_ms", "payload_min_bytes",
                "payload_max_bytes", "base_latency_ms", "latency_jitter_ms",
                "loss_rate", "reorder_depth", "ack_loss_rate", "reorder_window",
                "rto_initial_ms", "rto_min_ms", "rto_max_ms", "backoff_factor",
                "fast_retransmit_threshold", "max_retransmissions",
            )
        },
        "record_counts": {"events": event_count, "truth_records": truth_count},
        "files": {
            "events.jsonl": sha256_file(events_path),
            "injection_config.json": sha256_file(config_path),
            "link_truth.jsonl": sha256_file(truth_path),
        },
        "reproducibility": "相同 seed 与相同生成参数重复运行时，上述文件内容逐字节一致。",
    }
    write_json(manifest_path, manifest)

    return {
        "output_dir": output,
        "events": events,
        "config": config,
        "truth_rows": truth_rows,
        "manifest": manifest,
        "paths": {
            "events": events_path,
            "config": config_path,
            "truth": truth_path,
            "manifest": manifest_path,
        },
    }
