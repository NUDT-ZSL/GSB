"""Deterministic local generator for requests, model metadata, and config events."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .scenario import MEMORY_UNIT, write_json

DEFAULT_SEED = 20261207


MODEL_DECLARATIONS: dict[str, Any] = {
    "schema_version": "1.0",
    "memory_unit": MEMORY_UNIT,
    "service_memory_mib": 1024,
    "models": [
        {
            "model_version": "haptic-tile-lite",
            "display_name": "轻量触觉瓦片模型",
            "base_memory_mib": 48,
            "tile_scale_mib_per_tile": 2,
            "memory_unit": MEMORY_UNIT,
            "duration_base_s": 1,
            "duration_tile_divisor": 16,
            "degrade_to": None,
            "description": "低显存降级版本，适合小瓦片和预算紧张终端。",
        },
        {
            "model_version": "haptic-tile-standard",
            "display_name": "标准触觉瓦片模型",
            "base_memory_mib": 96,
            "tile_scale_mib_per_tile": 4,
            "memory_unit": MEMORY_UNIT,
            "duration_base_s": 1,
            "duration_tile_divisor": 16,
            "degrade_to": "haptic-tile-lite",
            "description": "标准精度版本，显存随瓦片数量线性增长。",
        },
        {
            "model_version": "haptic-tile-high",
            "display_name": "高精度触觉瓦片模型",
            "base_memory_mib": 192,
            "tile_scale_mib_per_tile": 8,
            "memory_unit": MEMORY_UNIT,
            "duration_base_s": 2,
            "duration_tile_divisor": 8,
            "degrade_to": "haptic-tile-standard",
            "description": "高细节版本，用于突发高峰和高优先级终端。",
        },
    ],
}


SIMULATION_CONFIG_TEMPLATE: dict[str, Any] = {
    "schema_version": "1.0",
    "time_unit": "s",
    "memory_unit": MEMORY_UNIT,
    "queue_timeout_s": 6,
    "queue_order_policy": "priority_then_age",
    "queue_order_rule": "priority DESC; waited_s DESC; enqueue_sequence ASC",
    "timeout_comparison": ">=",
    "simulation_end_s": 48,
    "same_time_order_rule": "稳定保持请求流中的行顺序，并分配 same_time_order",
    "completion_duration_rule": "inference_duration_s 优先；否则 duration_base_s + ceil(tile_count / duration_tile_divisor)",
    "config_change_scope_rule": "device_id 与 affected_model_versions 同时匹配；device_id 为 null 时不按设备过滤",
}


CONFIG_EVENTS: list[dict[str, Any]] = [
    {
        "event_id": "CFG-001",
        "time_s": 18,
        "event_type": "device_config_change",
        "device_id": "DEV-CFG-01",
        "affected_model_versions": ["haptic-tile-high"],
        "change_type": "device_memory_profile_reclaim",
        "reason": "DEV-CFG-01 切换设备配置档，服务端回收该设备高精度模型的在途预留和等待名额。",
    },
    {
        "event_id": "CFG-002",
        "time_s": 45,
        "event_type": "device_config_change",
        "device_id": "DEV-FINAL",
        "affected_model_versions": ["haptic-tile-standard"],
        "change_type": "device_config_reclaim",
        "reason": "DEV-FINAL 配置变更触发标准模型预留回收，用于核对第二次账本冲减。",
    },
]


def _model_spec(model_version: str) -> dict[str, Any]:
    for model in MODEL_DECLARATIONS["models"]:
        if model["model_version"] == model_version:
            return model
    raise KeyError(model_version)


def estimate_memory_mib(model_version: str, tile_count: int) -> int:
    model = _model_spec(model_version)
    return int(model["base_memory_mib"] + model["tile_scale_mib_per_tile"] * tile_count)


def build_request_lines(seed: int) -> tuple[list[str], int, list[str]]:
    """Build JSONL text lines. Invalid records are intentionally retained."""
    rng = random.Random(seed)
    lines: list[str] = []
    valid_count = 0
    invalid_ids: list[str] = []

    ambient_windows = [
        (13, rng.choice(["haptic-tile-lite", "haptic-tile-standard"]), rng.randint(4, 12), rng.randint(1, 9), rng.randint(1, 2)),
        (34, rng.choice(["haptic-tile-lite", "haptic-tile-standard"]), rng.randint(4, 12), rng.randint(1, 9), rng.randint(1, 2)),
        (46, rng.choice(["haptic-tile-lite", "haptic-tile-standard"]), rng.randint(4, 12), rng.randint(1, 9), rng.randint(1, 2)),
    ]
    ambient_by_time = {item[0]: item for item in ambient_windows}

    def emit(record: dict[str, Any]) -> None:
        lines.append(json.dumps(record, ensure_ascii=False, sort_keys=False))

    def add_valid(
        arrival_time_s: int,
        device_id: str,
        model_version: str,
        tile_count: int,
        priority: int,
        inference_duration_s: int | None = None,
    ) -> str:
        nonlocal valid_count
        valid_count += 1
        request_id = f"REQ-{valid_count:04d}"
        record: dict[str, Any] = {
            "request_id": request_id,
            "arrival_time_s": arrival_time_s,
            "device_id": device_id,
            "model_version": model_version,
            "tile_count": tile_count,
            "priority": priority,
            "memory_demand_mib": estimate_memory_mib(model_version, tile_count),
            "memory_unit": MEMORY_UNIT,
        }
        if inference_duration_s is not None:
            record["inference_duration_s"] = inference_duration_s
        emit(record)
        return request_id

    def add_invalid(record: dict[str, Any]) -> None:
        invalid_ids.append(str(record.get("request_id", "UNKNOWN")))
        emit(record)

    def add_ambient(at_time: int) -> None:
        if at_time not in ambient_by_time:
            return
        _, model_version, tile_count, priority, duration = ambient_by_time[at_time]
        add_valid(at_time, f"DEV-AMBIENT-{seed % 1000:03d}", model_version, tile_count, priority, duration)

    # t=0: two same-moment arrivals establish same-time ordering.
    add_valid(0, "DEV-EDGE-A", "haptic-tile-standard", 24, 5, 4)
    add_valid(0, "DEV-EDGE-B", "haptic-tile-lite", 16, 7, 3)

    # t=1: malformed business fields.
    add_invalid(
        {
            "request_id": "BAD-TILE-ZERO",
            "arrival_time_s": 1,
            "device_id": "DEV-BAD-01",
            "model_version": "haptic-tile-standard",
            "tile_count": 0,
            "priority": 5,
            "memory_demand_mib": 96,
            "memory_unit": MEMORY_UNIT,
        }
    )
    add_invalid(
        {
            "request_id": "BAD-TILE-TYPE",
            "arrival_time_s": 1,
            "device_id": "DEV-BAD-02",
            "model_version": "haptic-tile-standard",
            "tile_count": "12",
            "priority": 5,
            "memory_demand_mib": 144,
            "memory_unit": MEMORY_UNIT,
        }
    )

    add_valid(2, "DEV-CORE-A", "haptic-tile-high", 16, 9, 4)

    add_invalid(
        {
            "request_id": "BAD-DEVICE-EMPTY",
            "arrival_time_s": 3,
            "device_id": "",
            "model_version": "haptic-tile-standard",
            "tile_count": 8,
            "priority": 5,
            "memory_demand_mib": 128,
            "memory_unit": MEMORY_UNIT,
        }
    )

    add_invalid(
        {
            "request_id": "BAD-DEVICE-MISSING",
            "arrival_time_s": 4,
            "model_version": "haptic-tile-standard",
            "tile_count": 8,
            "priority": 5,
            "memory_demand_mib": 128,
            "memory_unit": MEMORY_UNIT,
        }
    )

    add_valid(5, "DEV-EDGE-C", "haptic-tile-standard", 32, 3, 3)

    add_invalid(
        {
            "request_id": "BAD-MODEL-UNKNOWN",
            "arrival_time_s": 6,
            "device_id": "DEV-BAD-03",
            "model_version": "haptic-tile-unknown",
            "tile_count": 8,
            "priority": 5,
            "memory_demand_mib": 100,
            "memory_unit": MEMORY_UNIT,
        }
    )
    add_invalid(
        {
            "request_id": "BAD-MODEL-NULL",
            "arrival_time_s": 7,
            "device_id": "DEV-BAD-04",
            "model_version": None,
            "tile_count": 8,
            "priority": 5,
            "memory_demand_mib": 128,
            "memory_unit": MEMORY_UNIT,
        }
    )

    add_valid(7, "DEV-CORE-B", "haptic-tile-high", 24, 6, 5)

    # t=8: intentional burst. The first request admits; the next large high request queues.
    add_valid(8, "DEV-BURST-01", "haptic-tile-standard", 40, 8, 4)
    add_valid(8, "DEV-BURST-02", "haptic-tile-high", 32, 10)
    add_valid(8, "DEV-BURST-03", "haptic-tile-standard", 32, 2, 3)
    add_valid(8, "DEV-BURST-04", "haptic-tile-lite", 40, 4, 4)
    add_valid(8, "DEV-BURST-05", "haptic-tile-standard", 24, 7, 2)
    add_valid(8, "DEV-BURST-06", "haptic-tile-high", 8, 5, 3)

    add_invalid(
        {
            "request_id": "BAD-UNIT-GIB",
            "arrival_time_s": 9,
            "device_id": "DEV-BAD-05",
            "model_version": "haptic-tile-standard",
            "tile_count": 16,
            "priority": 5,
            "memory_demand": 256,
            "memory_unit": "GiB",
        }
    )

    add_valid(10, "DEV-BURST-07", "haptic-tile-lite", 8, 9, 2)

    add_invalid(
        {
            "request_id": "BAD-MEMORY-VALUE",
            "arrival_time_s": 11,
            "device_id": "DEV-BAD-06",
            "model_version": "haptic-tile-standard",
            "tile_count": 8,
            "priority": 5,
            "memory_demand_mib": "not-a-number",
            "memory_unit": MEMORY_UNIT,
        }
    )
    lines.append('{"request_id":"BAD-JSON-LINE","arrival_time_s":11,"device_id":"DEV-BAD-07","model_version":"haptic-tile-standard","tile_count":8,')
    invalid_ids.append("BAD-JSON-LINE")

    add_ambient(13)

    # Configuration-change anchor: active high reservation and queued high slot share DEV-CFG-01.
    add_valid(14, "DEV-CFG-01", "haptic-tile-high", 28, 8, 8)
    add_valid(14, "DEV-EDGE-D", "haptic-tile-standard", 20, 6, 2)

    add_valid(17, "DEV-OTHER-01", "haptic-tile-high", 32, 9, 16)
    add_valid(17, "DEV-CFG-01", "haptic-tile-high", 20, 10)

    # At t=18 CFG-001 is processed before this ordinary arrival.
    add_valid(18, "DEV-EDGE-E", "haptic-tile-standard", 16, 4, 4)
    add_valid(19, "DEV-CORE-C", "haptic-tile-high", 16, 7, 16)

    # Capacity-timeout anchor: memory remains full until after the six-tick deadline.
    add_valid(21, "DEV-EDGE-F", "haptic-tile-standard", 32, 6, 10)
    add_valid(24, "DEV-EDGE-G", "haptic-tile-standard", 16, 3)

    # Valid schema but impossible size: exercises direct REJECT before queueing.
    add_valid(26, "DEV-OVERSIZE", "haptic-tile-high", 200, 9)

    add_ambient(34)

    # Threshold-too-strict anchor: a release happens exactly at the deadline, but timeout runs first.
    add_valid(36, "DEV-THRESH-01", "haptic-tile-high", 40, 5, 7)
    add_valid(37, "DEV-THRESH-02", "haptic-tile-high", 32, 8, 8)
    add_valid(37, "DEV-THRESH-03", "haptic-tile-high", 46, 6)

    # Final burst and CFG-002.
    add_valid(44, "DEV-FINAL", "haptic-tile-standard", 20, 8, 3)
    add_valid(44, "DEV-FINAL", "haptic-tile-lite", 24, 6, 2)
    add_valid(44, "DEV-CORE-D", "haptic-tile-high", 12, 9, 4)

    add_ambient(46)

    return lines, valid_count, invalid_ids


def generate_scenario(seed: int = DEFAULT_SEED, output_dir: str | Path | None = None) -> dict[str, Any]:
    if output_dir is None:
        output_dir = Path("scenarios") / f"seed-{seed}"
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)

    lines, valid_count, invalid_ids = build_request_lines(seed)
    config = dict(SIMULATION_CONFIG_TEMPLATE)
    config["seed"] = seed

    write_json(root / "model_declarations.json", MODEL_DECLARATIONS)
    write_json(root / "simulation_config.json", config)
    (root / "requests.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "config_events.jsonl").write_text(
        "\n".join(json.dumps(event, ensure_ascii=False) for event in CONFIG_EVENTS) + "\n",
        encoding="utf-8",
    )
    manifest = {
        "schema_version": "1.0",
        "seed": seed,
        "generated_by": "haptic_map.generator",
        "files": {
            "model_declarations": "model_declarations.json",
            "simulation_config": "simulation_config.json",
            "requests": "requests.jsonl",
            "config_events": "config_events.jsonl",
        },
        "request_line_count": len(lines),
        "valid_request_count_built": valid_count,
        "constructed_invalid_ids": invalid_ids,
        "config_event_count": len(CONFIG_EVENTS),
        "determinism": "Same seed and generator version produce byte-identical input files.",
    }
    write_json(root / "scenario_manifest.json", manifest)
    return {"seed": seed, "output_dir": str(root), **manifest}


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="生成确定性触觉地图裁决场景")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    result = generate_scenario(args.seed, args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
