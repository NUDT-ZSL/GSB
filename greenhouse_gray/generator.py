"""Deterministic greenhouse telemetry and gray-config sample generator."""

from __future__ import annotations

import hashlib
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .io_utils import write_json, write_jsonl
from .timeutils import EPOCH, current_utc_iso, format_logical_time

DEFAULT_SEED = 20261206
MESSAGES_PER_TERMINAL = 10
DEFAULT_BATCH_CAPACITY = 12
BASE_TIME = datetime(2026, 12, 6, 8, 0, 0, tzinfo=timezone(timedelta(hours=8)))

TARGET_INSTANCES = [
    {
        "service_id": "coord-legacy-east",
        "service_name": "旧采集协调服务-东区",
        "kind": "primary",
        "endpoint": "local://coord-legacy-east",
        "status": "active",
    },
    {
        "service_id": "coord-legacy-west",
        "service_name": "旧采集协调服务-西区",
        "kind": "primary",
        "endpoint": "local://coord-legacy-west",
        "status": "active",
    },
    {
        "service_id": "coord-canary-01",
        "service_name": "新版本采集协调服务-灰度实例",
        "kind": "new_version",
        "endpoint": "local://coord-canary-01",
        "status": "active",
    },
    {
        "service_id": "shadow-mirror-01",
        "service_name": "温室旁路影子服务",
        "kind": "shadow",
        "endpoint": "local://shadow-mirror-01",
        "status": "active",
    },
]

GROUP_SPECS = [
    {
        "firmware_version": "v2.4.7",
        "config_digest": "cfg-climate-control-9a17f0d3",
        "terminal_count": 3,
        "zone": "A01",
        "base_temperature": 24.2,
        "base_humidity": 63.0,
        "base_soil": 41.5,
        "base_light": 32000,
        "routing_rule_id": "RR-001-STABLE-CLIMATE",
        "routing_rule_name": "v2.4.7 气候配置：全部进入旧东区主路",
        "routing_targets": [("coord-legacy-east", "primary", 100)],
        "mirror_rule_id": "MR-001-V24-CLIMATE",
        "mirror_percentage": 20,
        "mirror_salt": "mirror-salt-v2.4.7-climate",
    },
    {
        "firmware_version": "v2.4.7",
        "config_digest": "cfg-irrigation-loop-4c82b6e1",
        "terminal_count": 3,
        "zone": "B02",
        "base_temperature": 23.6,
        "base_humidity": 68.5,
        "base_soil": 52.0,
        "base_light": 28000,
        "routing_rule_id": "RR-002-STABLE-IRRIGATION",
        "routing_rule_name": "v2.4.7 灌溉配置：全部进入旧西区主路",
        "routing_targets": [("coord-legacy-west", "primary", 100)],
        "mirror_rule_id": "MR-002-V24-IRRIGATION",
        "mirror_percentage": 22,
        "mirror_salt": "mirror-salt-v2.4.7-irrigation",
    },
    {
        "firmware_version": "v2.5.0",
        "config_digest": "cfg-ventilation-7d20a9f4",
        "terminal_count": 3,
        "zone": "C03",
        "base_temperature": 25.4,
        "base_humidity": 58.0,
        "base_soil": 38.2,
        "base_light": 35000,
        "routing_rule_id": "RR-003-V25-VENTILATION",
        "routing_rule_name": "v2.5.0 通风配置：80% 旧东区 / 20% 新版本",
        "routing_targets": [
            ("coord-legacy-east", "primary", 80),
            ("coord-canary-01", "new_version", 20),
        ],
        "mirror_rule_id": "MR-003-V25-VENTILATION",
        "mirror_percentage": 30,
        "mirror_salt": "mirror-salt-v2.5.0-ventilation",
    },
    {
        "firmware_version": "v2.5.0",
        "config_digest": "cfg-light-cycle-1e63c2b8",
        "terminal_count": 3,
        "zone": "D04",
        "base_temperature": 24.8,
        "base_humidity": 61.2,
        "base_soil": 44.8,
        "base_light": 42000,
        "routing_rule_id": "RR-004-V25-LIGHT",
        "routing_rule_name": "v2.5.0 光周期配置：70% 旧西区 / 30% 新版本",
        "routing_targets": [
            ("coord-legacy-west", "primary", 70),
            ("coord-canary-01", "new_version", 30),
        ],
        "mirror_rule_id": "MR-004-V25-LIGHT",
        "mirror_percentage": 32,
        "mirror_salt": "mirror-salt-v2.5.0-light",
    },
    {
        "firmware_version": "v3.1.2",
        "config_digest": "cfg-yield-model-8f31d7a2",
        "terminal_count": 3,
        "zone": "E05",
        "base_temperature": 26.1,
        "base_humidity": 55.6,
        "base_soil": 36.4,
        "base_light": 39000,
        "routing_rule_id": "RR-005-V31-YIELD",
        "routing_rule_name": "v3.1.2 产量模型配置：60% 旧东区 / 40% 新版本",
        "routing_targets": [
            ("coord-legacy-east", "primary", 60),
            ("coord-canary-01", "new_version", 40),
        ],
        "mirror_rule_id": "MR-005-V31-YIELD",
        "mirror_percentage": 45,
        "mirror_salt": "mirror-salt-v3.1.2-yield",
    },
    {
        "firmware_version": "v3.1.2",
        "config_digest": "cfg-sensor-fusion-5b9d04c6",
        "terminal_count": 3,
        "zone": "F06",
        "base_temperature": 25.7,
        "base_humidity": 59.4,
        "base_soil": 40.1,
        "base_light": 37000,
        "routing_rule_id": "RR-006-V31-FUSION",
        "routing_rule_name": "v3.1.2 传感融合配置：50% 旧西区 / 50% 新版本",
        "routing_targets": [
            ("coord-legacy-west", "primary", 50),
            ("coord-canary-01", "new_version", 50),
        ],
        "mirror_rule_id": "MR-006-V31-FUSION",
        "mirror_percentage": 48,
        "mirror_salt": "mirror-salt-v3.1.2-fusion",
    },
]


def reference_routing_bucket(terminal_id: str, config_digest: str) -> int:
    """Independent oracle: literal concatenation, full SHA-256 integer mod 100."""
    digest_hex = hashlib.sha256(
        f"{terminal_id}{config_digest}".encode("utf-8")
    ).hexdigest()
    return int(digest_hex, 16) % 100


def reference_mirror_sample(rule_id: str, salt: str, logical_epoch_ms: int) -> int:
    material = f"{rule_id}\u001f{salt}\u001f{logical_epoch_ms}"
    digest_hex = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return int(digest_hex, 16) % 100


def _epoch_ms(moment: datetime) -> int:
    return int((moment.astimezone(timezone.utc) - EPOCH) / timedelta(milliseconds=1))


def build_terminal_profiles() -> list[dict[str, Any]]:
    profiles: list[dict[str, Any]] = []
    terminal_number = 1
    for group_index, group in enumerate(GROUP_SPECS):
        for offset in range(group["terminal_count"]):
            terminal_id = f"GH-T-{terminal_number:03d}"
            profiles.append(
                {
                    **group,
                    "group_index": group_index,
                    "terminal_id": terminal_id,
                    "zone_code": f"{group['zone']}-{offset + 1:02d}",
                    "temperature_baseline": group["base_temperature"] + offset * 0.12,
                    "humidity_baseline": group["base_humidity"] + offset * 0.35,
                    "soil_baseline": group["base_soil"] + offset * 0.8,
                    "light_baseline": group["base_light"] + offset * 450,
                }
            )
            terminal_number += 1
    return profiles


def _routing_rules_document(seed: int) -> dict[str, Any]:
    rules: list[dict[str, Any]] = []
    for index, group in enumerate(GROUP_SPECS):
        rules.append(
            {
                "rule_id": group["routing_rule_id"],
                "name": group["routing_rule_name"],
                "priority": 10 + index * 10,
                "match": {
                    "firmware_version": group["firmware_version"],
                    "config_digest": group["config_digest"],
                },
                "targets": [
                    {"service_id": service_id, "route_kind": route_kind, "percentage": percentage}
                    for service_id, route_kind, percentage in group["routing_targets"]
                ],
            }
        )
    rules.append(
        {
            "rule_id": "RR-999-CATCH-ALL",
            "name": "兜底规则：未显式分组的消息全部进入旧东区主路",
            "priority": 999,
            "match": {"firmware_version": "*", "config_digest": "*"},
            "targets": [{"service_id": "coord-legacy-east", "route_kind": "primary", "percentage": 100}],
        }
    )
    return {
        "schema_version": "1.0",
        "generated_by": "greenhouse_gray.generator",
        "seed": seed,
        "percentage_rule": "each rule target percentages must sum to 100",
        "rules": rules,
    }


def _mirror_rules_document(seed: int) -> dict[str, Any]:
    rules = []
    for index, group in enumerate(GROUP_SPECS):
        rules.append(
            {
                "rule_id": group["mirror_rule_id"],
                "name": f"{group['firmware_version']} / {group['config_digest']} 镜像采样",
                "priority": 10 + index * 10,
                "match": {
                    "firmware_version": group["firmware_version"],
                    "config_digest": group["config_digest"],
                },
                "mirror_percentage": group["mirror_percentage"],
                "sample_salt": f"{group['mirror_salt']}-seed-{seed}",
                "shadow_service_id": "shadow-mirror-01",
            }
        )
    return {
        "schema_version": "1.0",
        "generated_by": "greenhouse_gray.generator",
        "seed": seed,
        "mirror_sampling": "stable SHA-256 sample from mirror_rule_id, salt and UTC logical epoch",
        "mirror_rules": rules,
    }


def build_sample_dataset(seed: int = DEFAULT_SEED, profile: str = "clean") -> dict[str, Any]:
    if profile not in {"clean", "fault"}:
        raise ValueError("profile must be 'clean' or 'fault'")
    rng = random.Random(seed)
    profiles = build_terminal_profiles()
    total_messages = len(profiles) * MESSAGES_PER_TERMINAL

    telemetry: list[dict[str, Any]] = []
    expected_messages: list[dict[str, Any]] = []

    for sequence in range(total_messages):
        profile_item = profiles[sequence % len(profiles)]
        visit = sequence // len(profiles)
        logical_moment = BASE_TIME + timedelta(seconds=sequence * 7)
        epoch_ms = _epoch_ms(logical_moment)
        logical_time = format_logical_time(epoch_ms)

        temperature = round(
            profile_item["temperature_baseline"] + rng.uniform(-0.75, 0.75) + visit * 0.04,
            2,
        )
        humidity = round(profile_item["humidity_baseline"] + rng.uniform(-1.8, 1.8), 2)
        soil_moisture = round(profile_item["soil_baseline"] + rng.uniform(-1.2, 1.2), 2)
        light_lux = int(profile_item["light_baseline"] + rng.uniform(-450, 450) + visit * 25)
        co2_ppm = int(520 + rng.uniform(-35, 55) + visit * 2)

        message_id = f"MSG-{sequence + 1:06d}"
        telemetry.append(
            {
                "message_id": message_id,
                "terminal_id": profile_item["terminal_id"],
                "firmware_version": profile_item["firmware_version"],
                "config_digest": profile_item["config_digest"],
                "logical_time": logical_moment.isoformat(timespec="seconds"),
                "sequence_no": visit + 1,
                "zone": profile_item["zone_code"],
                "measurement": {
                    "temperature_c": temperature,
                    "relative_humidity_pct": humidity,
                    "soil_moisture_pct": soil_moisture,
                    "light_lux": light_lux,
                    "co2_ppm": co2_ppm,
                },
            }
        )

        bucket = reference_routing_bucket(profile_item["terminal_id"], profile_item["config_digest"])
        cursor = 0
        chosen_target = profile_item["routing_targets"][-1]
        interval_start = 0
        interval_end = 100
        for service_id, route_kind, percentage in profile_item["routing_targets"]:
            start = cursor
            end = cursor + percentage
            if start <= bucket < end:
                chosen_target = (service_id, route_kind, percentage)
                interval_start, interval_end = start, end
                break
            cursor = end

        mirror_salt = f"{profile_item['mirror_salt']}-seed-{seed}"
        mirror_sample = reference_mirror_sample(
            profile_item["mirror_rule_id"], mirror_salt, epoch_ms
        )
        mirror_selected = mirror_sample < profile_item["mirror_percentage"]
        expected_messages.append(
            {
                "source_index": sequence,
                "message_id": message_id,
                "terminal_id": profile_item["terminal_id"],
                "firmware_version": profile_item["firmware_version"],
                "config_digest": profile_item["config_digest"],
                "logical_time": logical_time,
                "logical_epoch_ms": epoch_ms,
                "routing_bucket": bucket,
                "routing_interval": {"start": interval_start, "end": interval_end},
                "rule_id": profile_item["routing_rule_id"],
                "target_service_id": chosen_target[0],
                "route_kind": chosen_target[1],
                "route_decision": "ROUTE_NEW_VERSION" if chosen_target[1] == "new_version" else "ROUTE_PRIMARY",
                "mirror_selected": mirror_selected,
                "mirror_rule_id": profile_item["mirror_rule_id"],
                "mirror_percentage": profile_item["mirror_percentage"],
                "mirror_sample": mirror_sample,
                "batch_no": None,
            }
        )

    selected_expected = [item for item in expected_messages if item["mirror_selected"]]
    ordered_selected = sorted(
        selected_expected,
        key=lambda item: (item["logical_epoch_ms"], item["message_id"]),
    )
    expected_batches: list[dict[str, Any]] = []
    for start in range(0, len(ordered_selected), DEFAULT_BATCH_CAPACITY):
        chunk = ordered_selected[start : start + DEFAULT_BATCH_CAPACITY]
        batch_no = len(expected_batches) + 1
        for item in chunk:
            item["batch_no"] = batch_no
        expected_batches.append(
            {
                "batch_no": batch_no,
                "batch_code": f"MB-{batch_no:04d}",
                "capacity": DEFAULT_BATCH_CAPACITY,
                "message_ids": [item["message_id"] for item in chunk],
                "message_count": len(chunk),
                "first_logical_time": chunk[0]["logical_time"],
                "last_logical_time": chunk[-1]["logical_time"],
                "first_logical_epoch_ms": chunk[0]["logical_epoch_ms"],
                "last_logical_epoch_ms": chunk[-1]["logical_epoch_ms"],
            }
        )

    receipts: list[dict[str, Any]] = []
    receipt_sequence = 0
    expected_by_id = {item["message_id"]: item for item in expected_messages}
    for source_index, message in enumerate(telemetry):
        expected = expected_by_id[message["message_id"]]
        if not expected["mirror_selected"]:
            continue
        receipt_sequence += 1
        receipt_epoch = expected["logical_epoch_ms"] + 120 + (source_index % 9) * 17
        receipts.append(
            {
                "receipt_id": f"RCV-{receipt_sequence:06d}",
                "message_id": message["message_id"],
                "terminal_id": message["terminal_id"],
                "shadow_service_id": "shadow-mirror-01",
                "batch_no": expected["batch_no"],
                "logical_time": expected["logical_time"],
                "received_at": format_logical_time(receipt_epoch),
                "receipt_sequence": receipt_sequence,
            }
        )

    fault_injection: dict[str, Any] | None = None
    if profile == "fault" and expected_batches:
        missing_batch = expected_batches[0]
        missing_id = missing_batch["message_ids"][min(2, len(missing_batch["message_ids"]) - 1)]
        duplicate_batch = expected_batches[1] if len(expected_batches) > 1 else expected_batches[0]
        duplicate_id = duplicate_batch["message_ids"][0]
        missing_expected = expected_by_id[missing_id]
        duplicate_source = next(receipt for receipt in receipts if receipt["message_id"] == duplicate_id)

        receipts = [receipt for receipt in receipts if receipt["message_id"] != missing_id]
        duplicate_receipt = dict(duplicate_source)
        duplicate_receipt["receipt_id"] = "RCV-DUP-0001"
        duplicate_receipt["receipt_sequence"] = len(receipts) + 1
        duplicate_receipt["duplicate_of_message_id"] = duplicate_id
        duplicate_receipt["received_at"] = format_logical_time(
            expected_by_id[duplicate_id]["logical_epoch_ms"] + 90000
        )
        receipts.append(duplicate_receipt)
        fault_injection = {
            "profile": "fault",
            "seed": seed,
            "policy": "deterministic fixed-position shadow loss and duplication",
            "injected_faults": [
                {
                    "type": "missing_receipt",
                    "message_id": missing_id,
                    "batch_no": missing_batch["batch_no"],
                    "terminal_id": missing_expected["terminal_id"],
                    "firmware_version": missing_expected["firmware_version"],
                },
                {
                    "type": "duplicate_receipt",
                    "message_id": duplicate_id,
                    "batch_no": duplicate_batch["batch_no"],
                    "terminal_id": expected_by_id[duplicate_id]["terminal_id"],
                    "firmware_version": expected_by_id[duplicate_id]["firmware_version"],
                    "extra_receipt_id": "RCV-DUP-0001",
                },
            ],
        }

    expected_document = {
        "schema_version": "1.0",
        "generated_by": "greenhouse_gray.generator",
        "seed": seed,
        "profile": profile,
        "algorithm": {
            "routing_hash": "sha256",
            "routing_material": "terminal_id + config_digest as literal UTF-8 concatenation",
            "routing_modulus": 100,
            "routing_interval": "targets in document order with cumulative integer percentages",
            "mirror_hash": "sha256",
            "mirror_material": "mirror_rule_id\\u001fsample_salt\\u001flogical_epoch_ms",
            "mirror_modulus": 100,
            "mirror_threshold": "sample < mirror_percentage",
            "batch_order": "logical_epoch_ms ascending, then message_id ascending",
            "batch_capacity": DEFAULT_BATCH_CAPACITY,
        },
        "message_count": len(expected_messages),
        "mirror_selected_count": len(selected_expected),
        "batch_count": len(expected_batches),
        "messages": expected_messages,
        "batches": expected_batches,
    }
    manifest = {
        "schema_version": "1.0",
        "seed": seed,
        "profile": profile,
        "generator": "greenhouse_gray.generator",
        "generated_at": current_utc_iso(),
        "message_count": len(telemetry),
        "terminal_count": len(profiles),
        "files": [
            "telemetry.jsonl",
            "routing_rules.json",
            "mirror_rules.json",
            "targets.json",
            "batch_config.json",
            "shadow_receipts.jsonl",
            "expected.json",
        ],
    }

    return {
        "manifest": manifest,
        "telemetry": telemetry,
        "routing_rules": _routing_rules_document(seed),
        "mirror_rules": _mirror_rules_document(seed),
        "targets": {"schema_version": "1.0", "seed": seed, "targets": TARGET_INSTANCES},
        "batch_config": {"schema_version": "1.0", "batch_capacity": DEFAULT_BATCH_CAPACITY},
        "shadow_receipts": receipts,
        "expected": expected_document,
        "fault_injection": fault_injection,
    }


def write_sample_dataset(dataset: dict[str, Any], output_dir: str | Path) -> Path:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    write_json(output_path / "manifest.json", dataset["manifest"])
    write_jsonl(output_path / "telemetry.jsonl", dataset["telemetry"])
    write_json(output_path / "routing_rules.json", dataset["routing_rules"])
    write_json(output_path / "mirror_rules.json", dataset["mirror_rules"])
    write_json(output_path / "targets.json", dataset["targets"])
    write_json(output_path / "batch_config.json", dataset["batch_config"])
    write_jsonl(output_path / "shadow_receipts.jsonl", dataset["shadow_receipts"])
    write_json(output_path / "expected.json", dataset["expected"])
    if dataset.get("fault_injection") is not None:
        write_json(output_path / "fault_injection.json", dataset["fault_injection"])
    return output_path


def generate_sample(
    seed: int = DEFAULT_SEED,
    output_dir: str | Path = "samples/default",
    profile: str = "clean",
) -> Path:
    dataset = build_sample_dataset(seed=seed, profile=profile)
    return write_sample_dataset(dataset, output_dir)


def generate_both_samples(seed: int = DEFAULT_SEED, samples_dir: str | Path = "samples") -> dict[str, Path]:
    root = Path(samples_dir)
    clean_path = generate_sample(seed, root / "default", "clean")
    fault_path = generate_sample(seed, root / "fault_demo", "fault")
    return {"clean": clean_path, "fault_demo": fault_path}
