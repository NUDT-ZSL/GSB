"""Generate local deterministic JSONL event streams."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from .canonical import atomic_write_bytes, atomic_write_json, sha256_file
from .rng import SplitMix64
from .scenarios import get_scenario, scenario_names


def _slug(topic: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", topic).strip("-")


def _rate_for_tick(
    arrival_model: dict[str, Any], tick: int, carry: float
) -> tuple[float, float, str | None]:
    rate = float(arrival_model["baseline_rate_per_tick"])
    active_label: str | None = None
    for burst in arrival_model.get("bursts", []):
        if int(burst["start_tick"]) <= tick <= int(burst["end_tick"]):
            rate = float(burst["rate_per_tick"])
            active_label = str(burst.get("label", "burst"))
    carry += rate
    count = int(math.floor(carry + 1e-12))
    carry -= count
    return count, carry, active_label


def generate_scenario(
    name: str,
    output_root: str | Path,
    *,
    force: bool = False,
) -> dict[str, Any]:
    scenario = get_scenario(name)
    output_root = Path(output_root)
    scenario_dir = output_root / name
    scenario_dir.mkdir(parents=True, exist_ok=True)
    config_path = scenario_dir / "config.json"
    events_path = scenario_dir / "events.jsonl"
    manifest_path = scenario_dir / "manifest.json"
    if not force and config_path.exists() and events_path.exists():
        return {
            "scenario": name,
            "directory": str(scenario_dir),
            "reused": True,
            "config_path": str(config_path),
            "events_path": str(events_path),
        }

    rng = SplitMix64(int(scenario["seed"]))
    levels = scenario["event_levels"]
    lines: list[str] = []
    topic_stats: dict[str, dict[str, Any]] = {}
    for topic_raw in scenario["topics"]:
        topic = topic_raw["topic"]
        topic_stats[topic] = {
            "event_count": 0,
            "payload_bytes_total": 0,
            "peak_arrivals_per_tick": 0,
            "active_burst_ticks": 0,
        }

    global_sequence = 0
    for tick in range(int(scenario["horizon_ticks"])):
        for topic_raw in scenario["topics"]:
            topic = topic_raw["topic"]
            carry_key = f"_carry_{topic}"
            # Carry values live in the stats scratch area so all topics retain
            # their own deterministic error-diffusion state.
            carry = topic_stats[topic].get("_carry", 0.0)
            count, carry, active_label = _rate_for_tick(
                topic_raw["arrival_model"], tick, carry
            )
            topic_stats[topic]["_carry"] = carry
            if active_label:
                topic_stats[topic]["active_burst_ticks"] += 1
            topic_stats[topic]["peak_arrivals_per_tick"] = max(
                topic_stats[topic]["peak_arrivals_per_tick"], count
            )

            level_entries = [
                (level, float(weight))
                for level, weight in topic_raw["level_weights"].items()
            ]
            payload_min = int(topic_raw["payload_bytes"]["min"])
            payload_max = int(topic_raw["payload_bytes"]["max"])
            for _ in range(count):
                level = rng.weighted_choice(level_entries)
                payload = rng.randint(payload_min, payload_max)
                event_id = f"{_slug(topic)}-{global_sequence:07d}"
                event = {
                    "event_id": event_id,
                    "topic": topic,
                    "level": level,
                    "arrival_tick": tick,
                    "payload_bytes": payload,
                }
                lines.append(
                    json.dumps(
                        event,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                )
                global_sequence += 1
                topic_stats[topic]["event_count"] += 1
                topic_stats[topic]["payload_bytes_total"] += payload

    # Two deliberately malformed records exercise the E_EVENT path.  They are
    # kept separate from the valid stream by topic aggregation and include
    # enough detail for a replay to locate the raw source line.
    invalid_records = [
        {
            "event_id": "invalid-missing-payload",
            "topic": "plant-a/inspection/image-events",
            "level": "warning",
            "arrival_tick": 71,
        },
        {
            "event_id": "invalid-undeclared-level",
            "topic": "plant-a/inspection/image-events",
            "level": "notice",
            "arrival_tick": 72,
            "payload_bytes": 1200,
        },
    ]
    for record in invalid_records:
        lines.append(
            json.dumps(
                record,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )

    event_bytes = ("\n".join(lines) + "\n").encode("utf-8")
    config_bytes = json.dumps(
        scenario,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
    ).encode("utf-8") + b"\n"
    atomic_write_bytes(config_path, config_bytes)
    atomic_write_bytes(events_path, event_bytes)

    for stats in topic_stats.values():
        stats.pop("_carry", None)
    manifest = {
        "schema_version": "1.0",
        "scenario": name,
        "seed": scenario["seed"],
        "horizon_ticks": scenario["horizon_ticks"],
        "event_levels": levels,
        "highest_level": scenario["highest_level"],
        "valid_event_lines": global_sequence,
        "invalid_event_lines": len(invalid_records),
        "total_source_lines": len(lines),
        "topics": topic_stats,
        "config_sha256": sha256_file(config_path),
        "events_sha256": sha256_file(events_path),
    }
    atomic_write_json(manifest_path, manifest)
    return {
        "scenario": name,
        "directory": str(scenario_dir),
        "reused": False,
        "config_path": str(config_path),
        "events_path": str(events_path),
        "manifest_path": str(manifest_path),
        "valid_event_lines": global_sequence,
        "invalid_event_lines": len(invalid_records),
    }


def generate_all(
    output_root: str | Path,
    *,
    force: bool = False,
    names: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    selected = names or scenario_names()
    return [generate_scenario(name, output_root, force=force) for name in selected]

