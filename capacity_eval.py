#!/usr/bin/env python3
"""Deterministic capacity evaluation kernel for a prosthetic training platform.

The script is intentionally self-contained: generation, ingestion/alignment,
bucketing, saturation fitting, back-pressure estimation, capacity planning,
gap sensitivity, holdout validation, and report writing are all exposed through
this single command-line entry point.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np


SCHEMA_VERSION = "1.0"
EPSILON = 1e-12


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    return value


def write_csv(path: Path, rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    if not fieldnames:
        fieldnames = ["status"]
        rows = [{"status": "empty"}]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(row.get(key)) for key in fieldnames})


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _number(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _rounded(value: float | None, digits: int = 8) -> float | None:
    if value is None or not math.isfinite(float(value)):
        return None
    return round(float(value), digits)


def _resource_order(config: dict[str, Any]) -> dict[str, int]:
    return {resource["id"]: index for index, resource in enumerate(config["resources"])}


def _terminal_order(config: dict[str, Any]) -> dict[str, int]:
    return {
        terminal["id"]: index
        for index, terminal in enumerate(config["generator"]["terminals"])
    }


def _resolve_config_path(config_path: Path, configured_path: str) -> Path:
    candidate = Path(configured_path)
    if candidate.is_absolute():
        return candidate
    return (config_path.parent / candidate).resolve()


def _seed_for(*parts: Any) -> int:
    text = "|".join(str(part) for part in parts)
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=False)


# ---------------------------------------------------------------------------
# Deterministic generator
# ---------------------------------------------------------------------------


def _load_at(fraction: float, profile: dict[str, Any]) -> float:
    """Piecewise plateau/peak load profile with smooth ramps."""

    base = float(profile["base_load"])
    plateau = float(profile["plateau_load"])
    peak = float(profile["peak_load"])

    def smooth(a: float, b: float, x: float) -> float:
        if b <= a:
            return 1.0
        z = min(1.0, max(0.0, (x - a) / (b - a)))
        z = z * z * (3.0 - 2.0 * z)
        return z

    if fraction < 0.10:
        return base + (plateau - base) * smooth(0.0, 0.10, fraction)
    if fraction < 0.34:
        return plateau
    if fraction < 0.52:
        return plateau + (peak - plateau) * smooth(0.34, 0.52, fraction)
    if fraction < 0.78:
        return peak
    if fraction < 0.92:
        return peak + (plateau - peak) * smooth(0.78, 0.92, fraction)
    return plateau + (base - plateau) * smooth(0.92, 1.0, fraction)


def _true_throughput(utilization: float, truth: dict[str, Any]) -> float:
    knee = float(truth["knee_utilization"])
    slope = float(truth["throughput_linear_slope_rps"])
    asymptote = float(truth["throughput_asymptote_rps"])
    rate = float(truth["exponential_rate"])
    if utilization <= knee:
        return max(0.0, slope * utilization)
    knee_value = slope * knee
    return asymptote - (asymptote - knee_value) * math.exp(
        -rate * (utilization - knee)
    )


def _true_latency(utilization: float, truth: dict[str, Any]) -> float:
    base = float(truth["latency_base_ms"])
    slope = float(truth["latency_slow_slope_ms"])
    breakpoint = float(truth["latency_break_utilization"])
    extra_slope = float(truth["latency_extra_slope_ms"])
    return base + slope * utilization + extra_slope * max(
        0.0, utilization - breakpoint
    )


def _offline_at(time_seconds: float, windows: Iterable[Sequence[float]]) -> bool:
    return any(float(start) <= time_seconds < float(end) for start, end in windows)


def _disturbance_for(
    resource_id: str,
    terminal_id: str,
    time_seconds: float,
    config: dict[str, Any],
) -> tuple[bool, float]:
    disturbances = config["generator"].get("resource_disturbances", {})
    for item in disturbances.get(resource_id, []):
        if item.get("terminal_id") not in (None, terminal_id):
            continue
        start, end = item["window_seconds"]
        if float(start) <= time_seconds < float(end):
            return True, float(item.get("drop_probability", 0.5))
    return False, 0.0


def _measurement_row(
    *,
    seed: int,
    terminal_id: str,
    resource: dict[str, Any],
    sample_time: float,
    load: float,
    online_users: int,
    rng: np.random.Generator,
    noise: dict[str, Any],
) -> dict[str, Any]:
    truth = resource["truth"]
    idle = float(truth["idle_utilization"])
    peak = float(truth["peak_utilization"])
    utilization = idle + load * (peak - idle)
    utilization += float(rng.normal(0.0, noise.get("utilization_sigma", 0.004)))
    utilization = float(np.clip(utilization, 0.001, 1.0))

    throughput = _true_throughput(utilization, truth)
    throughput_cv = float(noise.get("throughput_cv", 0.02))
    throughput *= max(0.05, 1.0 + float(rng.normal(0.0, throughput_cv)))

    latency = _true_latency(utilization, truth)
    latency_cv = float(noise.get("latency_cv", 0.025))
    latency *= max(0.10, 1.0 + float(rng.normal(0.0, latency_cv)))
    latency = max(0.5, latency)

    knee = float(truth["knee_utilization"])
    queue_pressure = max(0.0, utilization - knee) / max(1e-6, 1.0 - knee)
    queue_depth = max(
        0.0,
        float(rng.normal(0.0, 0.7))
        + 0.5
        + 2.0 * max(0.0, utilization - 0.5)
        + 30.0 * queue_pressure**2,
    )

    cpu = utilization * 100.0 + float(rng.normal(0.0, 2.0))
    vram = (
        (utilization * (0.82 if resource["id"] == "gpu_inference" else 0.45)) * 100.0
        + float(rng.normal(0.0, 1.5))
    )
    terminal_noise = 1.0 + float(rng.normal(0.0, 0.01))

    return {
        "terminal_id": terminal_id,
        "resource_id": resource["id"],
        "sample_time_seconds": round(float(sample_time), 6),
        "online_users": online_users,
        "request_rate_rps": round(float(throughput), 6),
        "throughput_rps": round(float(throughput), 6),
        "utilization": round(float(utilization), 8),
        "cpu_pct": round(float(min(100.0, max(0.0, cpu))), 4),
        "vram_pct": round(float(min(100.0, max(0.0, vram))), 4),
        "queue_depth": round(float(queue_depth), 4),
        "p95_latency_ms": round(float(latency), 5),
        "terminal_load_factor": round(terminal_noise, 8),
    }


def _generate_terminal_events(
    *,
    config: dict[str, Any],
    terminal: dict[str, Any],
) -> list[dict[str, Any]]:
    seed = int(config["seed"])
    sampling = config["sampling"]
    start = float(sampling["timeline_start_seconds"])
    end = float(sampling["timeline_end_seconds"])
    grid_step = float(sampling["grid_step_seconds"])
    duration = end - start
    terminal_id = terminal["id"]
    sample_seconds = float(terminal.get("sample_seconds", grid_step))
    jitter_seconds = float(terminal.get("jitter_seconds", 0.0))
    offline_windows = terminal.get("offline_windows", [])
    generator = config["generator"]
    load_profile = generator["profile"]
    noise = generator.get("noise", {})
    resources = sorted(config["resources"], key=lambda item: item["id"])

    timing_rng = np.random.default_rng(_seed_for(seed, terminal_id, "timing"))
    timing_noise_rng = np.random.default_rng(_seed_for(seed, terminal_id, "jitter"))
    phase = float(timing_rng.uniform(0.0, min(sample_seconds, grid_step) * 0.15))

    events: list[dict[str, Any]] = []
    scheduled = np.arange(start + phase, end, sample_seconds)
    for index, base_time in enumerate(scheduled):
        event_time = float(base_time)
        if jitter_seconds > 0:
            event_time += float(timing_noise_rng.uniform(-jitter_seconds, jitter_seconds))
        event_time = float(np.clip(event_time, start, end - 1e-6))
        fraction = (event_time - start) / max(duration, EPSILON)
        load = _load_at(fraction, load_profile)
        online_users = int(
            round(
                float(generator.get("base_online_users", 60))
                + load
                * (
                    float(generator.get("peak_online_users", 260))
                    - float(generator.get("base_online_users", 60))
                )
            )
        )
        in_offline = _offline_at(event_time, offline_windows)
        offline_end = None
        if in_offline:
            for window_start, window_end in offline_windows:
                if float(window_start) <= event_time < float(window_end):
                    offline_end = float(window_end)
                    break

        for resource in resources:
            resource_id = resource["id"]
            metric_rng = np.random.default_rng(
                _seed_for(seed, terminal_id, resource_id, f"{base_time:.6f}")
            )
            drop_rng = np.random.default_rng(
                _seed_for(seed, terminal_id, resource_id, f"drop:{base_time:.6f}")
            )
            duplicate_rng = np.random.default_rng(
                _seed_for(seed, terminal_id, resource_id, f"dup:{base_time:.6f}")
            )
            disturb, disturb_drop = _disturbance_for(
                resource_id, terminal_id, event_time, config
            )
            if in_offline:
                drop_probability = float(
                    generator.get("offline_drop_probability", 0.35)
                )
                if drop_rng.random() < drop_probability:
                    continue
            if disturb and drop_rng.random() < disturb_drop:
                continue

            if in_offline and offline_end is not None:
                delivery_time = offline_end + 2.0 + index * 0.08
            elif disturb:
                disturbance_end = None
                for item in generator.get("resource_disturbances", {}).get(
                    resource_id, []
                ):
                    if item.get("terminal_id") not in (None, terminal_id):
                        continue
                    w_start, w_end = item["window_seconds"]
                    if float(w_start) <= event_time < float(w_end):
                        disturbance_end = float(w_end)
                        break
                delivery_time = (disturbance_end or event_time) + 3.0
            else:
                delivery_time = event_time + float(
                    timing_noise_rng.uniform(0.5, grid_step * 0.45)
                )

            measurement = _measurement_row(
                seed=seed,
                terminal_id=terminal_id,
                resource=resource,
                sample_time=event_time,
                load=load,
                online_users=online_users,
                rng=metric_rng,
                noise=noise,
            )
            measurement.update(
                {
                    "delivery_time_seconds": round(float(delivery_time), 6),
                    "delivery_reason": (
                        "outage_backfill"
                        if in_offline
                        else "resource_backfill"
                        if disturb
                        else "normal"
                    ),
                    "duplicate_of_sample_time": None,
                }
            )
            events.append(measurement)

            if duplicate_rng.random() < float(
                generator.get("duplicate_probability", 0.04)
            ):
                duplicate = dict(measurement)
                duplicate["delivery_time_seconds"] = round(
                    delivery_time
                    + float(duplicate_rng.uniform(8.0, max(9.0, grid_step * 1.8))),
                    6,
                )
                duplicate["delivery_reason"] = "duplicate_arrival"
                duplicate["duplicate_of_sample_time"] = measurement[
                    "sample_time_seconds"
                ]
                events.append(duplicate)

    events.sort(
        key=lambda row: (
            float(row["delivery_time_seconds"]),
            float(row["sample_time_seconds"]),
            row["resource_id"],
            row.get("duplicate_of_sample_time") is not None,
        )
    )
    for arrival_sequence, event in enumerate(events, start=1):
        event["arrival_seq"] = arrival_sequence
    return events


def generate_dataset(config: dict[str, Any]) -> dict[str, Any]:
    sampling = config["sampling"]
    all_events: list[dict[str, Any]] = []
    terminals = sorted(
        config["generator"]["terminals"], key=lambda item: item["id"]
    )
    for terminal in terminals:
        all_events.extend(_generate_terminal_events(config=config, terminal=terminal))

    all_events.sort(
        key=lambda row: (
            _terminal_order(config).get(row["terminal_id"], 10**9),
            int(row["arrival_seq"]),
        )
    )
    truth = {
        "generator_seed": int(config["seed"]),
        "grid_step_seconds": float(sampling["grid_step_seconds"]),
        "timeline_start_seconds": float(sampling["timeline_start_seconds"]),
        "timeline_end_seconds": float(sampling["timeline_end_seconds"]),
        "resources": {
            resource["id"]: {
                "name": resource["name"],
                "throughput_shape": {
                    "model": (
                        "linear_before_knee_then_exponential_approach_with_"
                        "continuity"
                    ),
                    "knee_utilization": resource["truth"]["knee_utilization"],
                    "throughput_linear_slope_rps": resource["truth"][
                        "throughput_linear_slope_rps"
                    ],
                    "throughput_asymptote_rps": resource["truth"][
                        "throughput_asymptote_rps"
                    ],
                    "exponential_rate": resource["truth"]["exponential_rate"],
                },
                "latency_shape": {
                    "model": "continuous_hinge_linear",
                    "base_ms": resource["truth"]["latency_base_ms"],
                    "slow_slope_ms": resource["truth"]["latency_slow_slope_ms"],
                    "break_utilization": resource["truth"][
                        "latency_break_utilization"
                    ],
                    "extra_slope_ms": resource["truth"][
                        "latency_extra_slope_ms"
                    ],
                },
                "peak_utilization": resource["truth"]["peak_utilization"],
            }
            for resource in config["resources"]
        },
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "generator_seed": int(config["seed"]),
        "grid_step_seconds": float(sampling["grid_step_seconds"]),
        "timeline_start_seconds": float(sampling["timeline_start_seconds"]),
        "timeline_end_seconds": float(sampling["timeline_end_seconds"]),
        "terminals": [terminal["id"] for terminal in terminals],
        "resources": [resource["id"] for resource in config["resources"]],
        "truth": truth,
        "measurements": all_events,
    }


# ---------------------------------------------------------------------------
# Alignment, deduplication, gaps, and late-arrival audit
# ---------------------------------------------------------------------------


def _nearest_grid_index(
    sample_time: float,
    start: float,
    step: float,
    slot_count: int,
) -> int | None:
    index = int(math.floor((sample_time - start) / step + 0.5))
    if index < 0 or index >= slot_count:
        return None
    return index


def _first_present(row: dict[str, Any], names: Sequence[str]) -> Any:
    for name in names:
        if name in row and row[name] is not None:
            return row[name]
    return None


def _normalize_measurement_row(
    config: dict[str, Any], row: dict[str, Any], source_index: int
) -> dict[str, Any]:
    """Accept the documented schema plus common field-name aliases."""

    normalized = dict(row)
    terminal_id = _first_present(
        normalized, ["terminal_id", "terminal", "device_id", "node_id"]
    )
    resource_value = _first_present(
        normalized, ["resource_id", "resource", "resource_name", "workload"]
    )
    sample_time = _first_present(
        normalized,
        ["sample_time_seconds", "timestamp_seconds", "time_seconds", "timestamp"],
    )
    if terminal_id is None:
        raise ValueError(f"第 {source_index + 1} 条上报缺少 terminal_id")
    if resource_value is None:
        raise ValueError(f"第 {source_index + 1} 条上报缺少 resource_id")
    if sample_time is None:
        raise ValueError(f"第 {source_index + 1} 条上报缺少 sample_time_seconds")
    resource_by_name = {
        resource["name"]: resource["id"] for resource in config["resources"]
    }
    resource_id = resource_by_name.get(str(resource_value), str(resource_value))
    valid_resources = {resource["id"] for resource in config["resources"]}
    if resource_id not in valid_resources:
        raise ValueError(
            f"第 {source_index + 1} 条上报的资源 {resource_value!r} 未在配置中声明"
        )
    normalized["terminal_id"] = str(terminal_id)
    normalized["resource_id"] = resource_id
    normalized["sample_time_seconds"] = float(sample_time)
    normalized["arrival_seq"] = int(
        _first_present(
            normalized, ["arrival_seq", "arrival_sequence", "sequence"]
        )
        or source_index + 1
    )
    aliases = {
        "online_users": ["online_users", "online_trainers", "online_user_count"],
        "throughput_rps": [
            "throughput_rps",
            "request_rate_rps",
            "requests_per_second",
            "rps",
        ],
        "utilization": [
            "utilization",
            "utilization_ratio",
            "resource_utilization",
        ],
        "p95_latency_ms": [
            "p95_latency_ms",
            "latency_p95_ms",
            "response_latency_p95_ms",
            "p95_response_latency_ms",
        ],
        "cpu_pct": ["cpu_pct", "cpu_percent", "cpu"],
        "vram_pct": ["vram_pct", "gpu_memory_pct", "vram_percent"],
        "queue_depth": ["queue_depth", "queue_length", "pending_requests"],
    }
    for canonical, names in aliases.items():
        value = _first_present(normalized, names)
        if value is not None:
            normalized[canonical] = float(value)
    normalized.setdefault("delivery_time_seconds", normalized["sample_time_seconds"])
    normalized.setdefault("delivery_reason", "unspecified")
    normalized.setdefault("duplicate_of_sample_time", None)
    return normalized


def align_measurements(
    config: dict[str, Any], dataset: dict[str, Any]
) -> dict[str, Any]:
    sampling = config["sampling"]
    start = float(sampling["timeline_start_seconds"])
    end = float(sampling["timeline_end_seconds"])
    step = float(sampling["grid_step_seconds"])
    slot_count = int(round((end - start) / step))
    if slot_count <= 0:
        raise ValueError("时间线必须至少包含一个网格槽")

    source_rows = dataset.get("measurements")
    if not isinstance(source_rows, list):
        raise ValueError("测量文件必须包含 measurements 数组")
    raw_rows = [
        _normalize_measurement_row(config, row, index)
        for index, row in enumerate(source_rows)
    ]
    indexed_rows: list[dict[str, Any]] = []
    out_of_grid = 0
    for row in raw_rows:
        index = _nearest_grid_index(
            float(row["sample_time_seconds"]), start, step, slot_count
        )
        if index is None:
            out_of_grid += 1
            continue
        enriched = dict(row)
        enriched["grid_index"] = index
        enriched["aligned_time_seconds"] = round(start + index * step, 6)
        indexed_rows.append(enriched)

    grouped: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    for row in indexed_rows:
        key = (row["terminal_id"], row["resource_id"], int(row["grid_index"]))
        grouped.setdefault(key, []).append(row)

    selected: dict[tuple[str, str, int], dict[str, Any]] = {}
    overwritten_rows = 0
    overwritten_by_entity: dict[tuple[str, str], int] = {}
    for key, rows in grouped.items():
        rows.sort(key=lambda item: int(item["arrival_seq"]))
        winner = rows[-1]
        enriched_winner = dict(winner)
        enriched_winner["overwrite_count"] = len(rows) - 1
        enriched_winner["arrival_count"] = len(rows)
        selected[key] = enriched_winner
        overwritten_rows += len(rows) - 1
        entity = (key[0], key[1])
        overwritten_by_entity[entity] = overwritten_by_entity.get(entity, 0) + (
            len(rows) - 1
        )

    late_rows: list[dict[str, Any]] = []
    last_seen: dict[tuple[str, str], float] = {}
    seen_sequences: dict[tuple[str, str, int], list[int]] = {}
    out_of_order_count = 0
    duplicate_arrival_count = 0
    for row in sorted(
        indexed_rows,
        key=lambda item: (
            _terminal_order(config).get(item["terminal_id"], 10**9),
            item["resource_id"],
            int(item["arrival_seq"]),
        ),
    ):
        entity = (row["terminal_id"], row["resource_id"])
        key = (row["terminal_id"], row["resource_id"], int(row["grid_index"]))
        previous_max = last_seen.get(entity, -math.inf)
        aligned_time = float(row["aligned_time_seconds"])
        prior_sequences = seen_sequences.setdefault(key, [])
        winner = selected[key]
        contestable = bool(prior_sequences)
        is_out_of_order = aligned_time < previous_max - EPSILON
        is_overwritten = int(row["arrival_seq"]) < int(winner["arrival_seq"])
        is_duplicate = bool(row.get("duplicate_of_sample_time") is not None)
        if contestable:
            duplicate_arrival_count += 1
        if is_out_of_order:
            out_of_order_count += 1
        if is_out_of_order or contestable or is_overwritten:
            reasons: list[str] = []
            if is_out_of_order:
                reasons.append("out_of_order_backfill")
            if contestable:
                reasons.append("same_slot_later_arrival")
            if is_overwritten:
                reasons.append("overwritten_by_later_arrival")
            if is_duplicate:
                reasons.append("duplicate_payload")
            late_rows.append(
                {
                    "terminal_id": row["terminal_id"],
                    "resource_id": row["resource_id"],
                    "sample_time_seconds": row["sample_time_seconds"],
                    "aligned_time_seconds": row["aligned_time_seconds"],
                    "arrival_seq": int(row["arrival_seq"]),
                    "delivery_time_seconds": row["delivery_time_seconds"],
                    "delivery_reason": row.get("delivery_reason"),
                    "previous_max_aligned_time_seconds": (
                        None if not math.isfinite(previous_max) else previous_max
                    ),
                    "selected_arrival_seq": int(winner["arrival_seq"]),
                    "out_of_order": is_out_of_order,
                    "same_slot_contest": contestable,
                    "overwritten": is_overwritten,
                    "duplicate_payload": is_duplicate,
                    "reason": ";".join(reasons),
                }
            )
        prior_sequences.append(int(row["arrival_seq"]))
        last_seen[entity] = max(previous_max, aligned_time)

    aligned_samples: list[dict[str, Any]] = []
    for key in sorted(
        selected,
        key=lambda item: (
            _terminal_order(config).get(item[0], 10**9),
            item[1],
            item[2],
        ),
    ):
        row = dict(selected[key])
        row["timestamp_seconds"] = row["aligned_time_seconds"]
        row["resource_name"] = next(
            resource["name"]
            for resource in config["resources"]
            if resource["id"] == row["resource_id"]
        )
        aligned_samples.append(row)

    terminals = sorted(
        {row["terminal_id"] for row in aligned_samples}
        | {terminal["id"] for terminal in config["generator"]["terminals"]}
    )
    resource_ids = [resource["id"] for resource in config["resources"]]
    expected_keys = {
        (terminal_id, resource_id, index)
        for terminal_id in terminals
        for resource_id in resource_ids
        for index in range(slot_count)
    }
    present_keys = {
        (row["terminal_id"], row["resource_id"], int(row["grid_index"]))
        for row in aligned_samples
    }
    missing_by_entity: dict[tuple[str, str], list[int]] = {}
    for terminal_id, resource_id, index in sorted(expected_keys - present_keys):
        missing_by_entity.setdefault((terminal_id, resource_id), []).append(index)

    gaps: list[dict[str, Any]] = []
    for (terminal_id, resource_id), indexes in sorted(
        missing_by_entity.items(),
        key=lambda item: (
            _terminal_order(config).get(item[0][0], 10**9),
            item[0][1],
            item[1][0],
        ),
    ):
        runs: list[list[int]] = []
        for index in indexes:
            if not runs or index != runs[-1][-1] + 1:
                runs.append([index])
            else:
                runs[-1].append(index)
        for run in runs:
            start_index = run[0]
            end_index = run[-1]
            gaps.append(
                {
                    "terminal_id": terminal_id,
                    "resource_id": resource_id,
                    "start_time_seconds": round(start + start_index * step, 6),
                    "end_time_seconds": round(start + end_index * step, 6),
                    "end_exclusive_time_seconds": round(
                        start + (end_index + 1) * step, 6
                    ),
                    "missing_samples": len(run),
                    "duration_seconds": len(run) * step,
                }
            )

    resource_gaps: dict[str, dict[str, Any]] = {}
    for resource_id in resource_ids:
        slot_missing: dict[int, int] = {}
        for (terminal_id, rid, index) in expected_keys - present_keys:
            if rid == resource_id:
                slot_missing[index] = slot_missing.get(index, 0) + 1
        missing_total = sum(slot_missing.values())
        expected_total = len(terminals) * slot_count
        missing_indexes = sorted(slot_missing)
        runs: list[list[int]] = []
        for index in missing_indexes:
            if not runs or index != runs[-1][-1] + 1:
                runs.append([index])
            else:
                runs[-1].append(index)
        intervals = []
        for run in runs:
            intervals.append(
                {
                    "start_time_seconds": round(start + run[0] * step, 6),
                    "end_time_seconds": round(start + run[-1] * step, 6),
                    "end_exclusive_time_seconds": round(
                        start + (run[-1] + 1) * step, 6
                    ),
                    "missing_samples": sum(slot_missing[index] for index in run),
                }
            )
        resource_gaps[resource_id] = {
            "expected_slots": expected_total,
            "missing_slots": missing_total,
            "gap_fraction": (
                missing_total / expected_total if expected_total else 0.0
            ),
            "intervals": intervals,
        }

    return {
        "grid": {
            "start_time_seconds": start,
            "end_time_seconds": end,
            "step_seconds": step,
            "slot_count": slot_count,
            "alignment": sampling.get("alignment", "nearest"),
        },
        "aligned_samples": aligned_samples,
        "gaps": gaps,
        "late_arrivals": late_rows,
        "resource_gaps": resource_gaps,
        "audit": {
            "raw_rows": len(raw_rows),
            "aligned_rows": len(aligned_samples),
            "out_of_grid_rows": out_of_grid,
            "overwritten_rows": overwritten_rows,
            "out_of_order_arrivals": out_of_order_count,
            "same_slot_competing_arrivals": duplicate_arrival_count,
            "late_arrival_rows": len(late_rows),
            "gap_count": len(gaps),
            "terminals": terminals,
            "resources": resource_ids,
        },
    }


# ---------------------------------------------------------------------------
# Bucketing and statistical helpers
# ---------------------------------------------------------------------------


def _bucket_boundaries(spec: dict[str, Any]) -> list[float]:
    start = float(spec["min_utilization"])
    end = float(spec["max_utilization"])
    width = float(spec["width"])
    if width <= 0 or end <= start:
        raise ValueError("分桶宽度必须为正且 max_utilization 大于 min_utilization")
    boundaries = [start]
    current = start
    while current + width < end - EPSILON:
        current += width
        boundaries.append(round(current, 10))
    if abs(boundaries[-1] - end) > EPSILON:
        boundaries.append(round(end, 10))
    return boundaries


def _weighted_quantile(
    values: np.ndarray, weights: np.ndarray, quantile: float
) -> float:
    order = np.argsort(values)
    sorted_values = values[order]
    sorted_weights = weights[order]
    total = float(np.sum(sorted_weights))
    if total <= EPSILON:
        return float(np.median(values))
    target = quantile * total
    cumulative = np.cumsum(sorted_weights)
    index = int(np.searchsorted(cumulative, target, side="left"))
    index = min(max(index, 0), len(sorted_values) - 1)
    return float(sorted_values[index])


def _bucket_index(utilization: float, boundaries: Sequence[float]) -> int | None:
    if utilization < boundaries[0] or utilization > boundaries[-1]:
        return None
    for index in range(len(boundaries) - 1):
        low = boundaries[index]
        high = boundaries[index + 1]
        if index == len(boundaries) - 2:
            if low <= utilization <= high:
                return index
        elif low <= utilization < high:
            return index
    return None


def bucket_samples(
    rows: Sequence[dict[str, Any]],
    resource: dict[str, Any],
    *,
    period: str,
    sample_weights: Sequence[float] | None = None,
    min_samples_override: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    spec = resource["bucket"]
    boundaries = _bucket_boundaries(spec)
    min_samples = int(
        spec["min_samples"] if min_samples_override is None else min_samples_override
    )
    weights = (
        np.asarray(sample_weights, dtype=float)
        if sample_weights is not None
        else np.ones(len(rows), dtype=float)
    )
    if len(weights) != len(rows):
        raise ValueError("sample_weights 长度必须与样本行数一致")

    values: list[list[tuple[dict[str, Any], float]]] = [
        [] for _ in range(len(boundaries) - 1)
    ]
    out_of_range = 0
    invalid = 0
    for row, weight in zip(rows, weights):
        if not (
            _finite(row.get("utilization"))
            and _finite(row.get("throughput_rps"))
            and _finite(row.get("p95_latency_ms"))
        ):
            invalid += 1
            continue
        index = _bucket_index(float(row["utilization"]), boundaries)
        if index is None:
            out_of_range += 1
            continue
        values[index].append((row, max(0.0, float(weight))))

    points: list[dict[str, Any]] = []
    for index in range(len(boundaries) - 1):
        low = boundaries[index]
        high = boundaries[index + 1]
        members = values[index]
        raw_count = len(members)
        weights_array = np.asarray([item[1] for item in members], dtype=float)
        effective_count = float(np.sum(weights_array)) if raw_count else 0.0
        rejected = effective_count + EPSILON < min_samples
        if raw_count:
            utilization = np.asarray(
                [float(item[0]["utilization"]) for item in members], dtype=float
            )
            throughput = np.asarray(
                [float(item[0]["throughput_rps"]) for item in members], dtype=float
            )
            latency = np.asarray(
                [float(item[0]["p95_latency_ms"]) for item in members], dtype=float
            )
            online = np.asarray(
                [float(item[0]["online_users"]) for item in members], dtype=float
            )
            throughput_median = _weighted_quantile(throughput, weights_array, 0.5)
            latency_p95 = _weighted_quantile(latency, weights_array, 0.95)
            utilization_median = _weighted_quantile(utilization, weights_array, 0.5)
            online_median = _weighted_quantile(online, weights_array, 0.5)
        else:
            throughput_median = None
            latency_p95 = None
            utilization_median = None
            online_median = None
        reason = ""
        if raw_count == 0:
            reason = "有效样本数为 0，低于最小样本数"
        elif rejected:
            reason = (
                f"有效样本数 {effective_count:.3f} 低于最小样本数 {min_samples}"
            )
        point = {
            "resource_id": resource["id"],
            "resource_name": resource["name"],
            "period": period,
            "bucket_index": index,
            "utilization_min": round(low, 8),
            "utilization_max": round(high, 8),
            "utilization_center": round((low + high) / 2.0, 8),
            "raw_sample_count": raw_count,
            "effective_sample_count": round(effective_count, 6),
            "median_utilization": _rounded(utilization_median),
            "throughput_median_rps": _rounded(throughput_median),
            "p95_latency_ms": _rounded(latency_p95),
            "median_online_users": _rounded(online_median),
            "rejected": rejected,
            "rejection_reason": reason,
            "fit_included": (not rejected) and raw_count > 0,
            "fit_weight": (
                round(effective_count, 6) if not rejected and raw_count else 0.0
            ),
        }
        points.append(point)

    meta = [
        {
            "resource_id": resource["id"],
            "period": period,
            "min_samples": min_samples,
            "bucket_boundaries": boundaries,
            "valid_bucket_count": sum(
                1 for point in points if point["fit_included"]
            ),
            "rejected_bucket_count": sum(
                1 for point in points if point["rejected"]
            ),
            "invalid_rows": invalid,
            "out_of_range_rows": out_of_range,
        }
    ]
    return points, meta


# ---------------------------------------------------------------------------
# Saturation and back-pressure fitting
# ---------------------------------------------------------------------------


def _weighted_linear_fit(
    x: np.ndarray, y: np.ndarray, weights: np.ndarray
) -> tuple[float, float, float]:
    total = float(np.sum(weights))
    if len(x) < 2 or total <= EPSILON:
        return 0.0, float(np.mean(y)) if len(y) else 0.0, float("inf")
    x_mean = float(np.sum(weights * x) / total)
    y_mean = float(np.sum(weights * y) / total)
    denominator = float(np.sum(weights * (x - x_mean) ** 2))
    if denominator <= EPSILON:
        slope = 0.0
    else:
        slope = float(
            np.sum(weights * (x - x_mean) * (y - y_mean)) / denominator
        )
    intercept = y_mean - slope * x_mean
    predictions = slope * x + intercept
    sse = float(np.sum(weights * (y - predictions) ** 2))
    return slope, intercept, sse


def _fit_residual_stats(
    observed: np.ndarray,
    predicted: np.ndarray,
    weights: np.ndarray | None = None,
) -> dict[str, Any]:
    if len(observed) == 0:
        return {
            "count": 0,
            "weighted_rmse": None,
            "rmse": None,
            "mae": None,
            "mape_percent": None,
            "r2": None,
            "max_abs_error": None,
        }
    residuals = observed - predicted
    absolute = np.abs(residuals)
    denominator = np.maximum(np.abs(observed), 1e-9)
    w = np.ones(len(observed)) if weights is None else weights
    total_weight = float(np.sum(w))
    sse = float(np.sum(w * residuals**2))
    weighted_rmse = math.sqrt(sse / total_weight) if total_weight > 0 else None
    mean_obs = float(np.sum(w * observed) / total_weight) if total_weight > 0 else 0.0
    sst = float(np.sum(w * (observed - mean_obs) ** 2))
    r2 = None
    if sst > EPSILON:
        r2 = 1.0 - sse / sst
    elif sse <= EPSILON:
        r2 = 1.0
    else:
        r2 = 0.0
    return {
        "count": int(len(observed)),
        "weighted_rmse": _rounded(weighted_rmse),
        "rmse": _rounded(float(np.sqrt(np.mean(residuals**2)))),
        "mae": _rounded(float(np.mean(absolute))),
        "mape_percent": _rounded(float(np.mean(absolute / denominator) * 100.0)),
        "r2": _rounded(r2),
        "max_abs_error": _rounded(float(np.max(absolute))),
    }


def _saturation_prediction(
    utilization: np.ndarray | float,
    *,
    knee: float,
    linear_slope: float,
    linear_intercept: float,
    asymptote: float,
    exponential_rate: float,
) -> np.ndarray:
    u = np.asarray(utilization, dtype=float)
    knee_value = linear_slope * knee + linear_intercept
    left = linear_slope * u + linear_intercept
    right = asymptote - (asymptote - knee_value) * np.exp(
        -exponential_rate * (u - knee)
    )
    return np.where(u <= knee, left, right)


def fit_saturation_curve(
    points: Sequence[dict[str, Any]],
    fit_spec: dict[str, Any],
) -> dict[str, Any]:
    usable = [
        point
        for point in points
        if point.get("fit_included")
        and _finite(point.get("utilization_center"))
        and _finite(point.get("throughput_median_rps"))
    ]
    usable.sort(key=lambda point: float(point["utilization_center"]))
    if len(usable) < 4:
        return {
            "status": "insufficient_points",
            "reason": f"可用于拟合的桶数 {len(usable)} 少于 4",
            "knee_utilization": None,
            "asymptote_throughput_rps": None,
            "residuals": _fit_residual_stats(np.array([]), np.array([])),
            "points_used": len(usable),
        }

    u = np.asarray([float(point["utilization_center"]) for point in usable])
    y = np.asarray([float(point["throughput_median_rps"]) for point in usable])
    w = np.asarray(
        [max(1.0, float(point.get("fit_weight", 1.0))) for point in usable]
    )
    step = float(fit_spec.get("knee_grid_step", 0.005))
    precision_values = fit_spec.get("min_points_per_segment", [3, 2])
    if isinstance(precision_values, int):
        required_options = [precision_values]
    else:
        required_options = [int(value) for value in precision_values]

    lambda_grid = np.geomspace(
        float(fit_spec.get("exponential_rate_min", 0.05)),
        float(fit_spec.get("exponential_rate_max", 40.0)),
        int(fit_spec.get("exponential_rate_steps", 360)),
    )
    best: dict[str, Any] | None = None
    offsets = np.arange(
        step,
        max(step + EPSILON, 1.0 - step),
        step,
    )
    for required in required_options:
        for knee in offsets:
            left_mask = u <= knee
            right_mask = u > knee
            if int(np.sum(left_mask)) < required or int(np.sum(right_mask)) < required:
                continue
            slope, intercept, left_sse = _weighted_linear_fit(
                u[left_mask], y[left_mask], w[left_mask]
            )
            if not math.isfinite(slope) or slope <= 0:
                continue
            knee_value = slope * knee + intercept
            if knee_value <= 0:
                continue
            right_u = u[right_mask]
            right_y = y[right_mask]
            right_w = w[right_mask]
            for rate in lambda_grid:
                z = np.exp(-float(rate) * (right_u - knee))
                denominator = float(np.sum(right_w * (1.0 - z) ** 2))
                if denominator <= EPSILON:
                    continue
                asymptote = float(
                    np.sum(right_w * (1.0 - z) * (right_y - knee_value * z))
                    / denominator
                )
                if not math.isfinite(asymptote):
                    continue
                if asymptote <= max(float(np.max(right_y)), knee_value) + 1e-7:
                    continue
                if asymptote > max(float(np.max(y)) * 6.0, knee_value * 6.0):
                    continue
                right_predictions = asymptote - (asymptote - knee_value) * z
                right_sse = float(
                    np.sum(right_w * (right_y - right_predictions) ** 2)
                )
                total_weight = float(np.sum(w))
                objective = (left_sse + right_sse) / max(total_weight, EPSILON)
                if best is None or objective < best["objective"]:
                    best = {
                        "objective": objective,
                        "knee": float(knee),
                        "slope": float(slope),
                        "intercept": float(intercept),
                        "asymptote": float(asymptote),
                        "rate": float(rate),
                        "required": required,
                    }
        if best is not None:
            break

    if best is None:
        return {
            "status": "fit_failed",
            "reason": "没有满足左右分段最小桶数及单调约束的候选曲线",
            "knee_utilization": None,
            "asymptote_throughput_rps": None,
            "residuals": _fit_residual_stats(np.array([]), np.array([])),
            "points_used": len(usable),
        }

    predictions = _saturation_prediction(
        u,
        knee=best["knee"],
        linear_slope=best["slope"],
        linear_intercept=best["intercept"],
        asymptote=best["asymptote"],
        exponential_rate=best["rate"],
    )
    residuals = _fit_residual_stats(y, predictions, w)
    knee_value = best["slope"] * best["knee"] + best["intercept"]
    left_limit = knee_value
    right_limit = best["asymptote"] - (
        best["asymptote"] - knee_value
    ) * math.exp(0.0)
    fit_points = []
    for point, observed, predicted, weight in zip(usable, y, predictions, w):
        fit_points.append(
            {
                "resource_id": point["resource_id"],
                "bucket_index": point["bucket_index"],
                "utilization_center": point["utilization_center"],
                "observed_throughput_rps": _rounded(observed),
                "predicted_throughput_rps": _rounded(predicted),
                "residual_rps": _rounded(observed - predicted),
                "relative_error_percent": _rounded(
                    abs(observed - predicted) / max(abs(observed), 1e-9) * 100.0
                ),
                "fit_weight": _rounded(weight),
                "segment": "linear" if point["utilization_center"] <= best["knee"] else "exponential",
            }
        )
    return {
        "status": "ok",
        "model": "piecewise_linear_exponential_continuous",
        "knee_utilization": _rounded(best["knee"]),
        "asymptote_throughput_rps": _rounded(best["asymptote"]),
        "linear_slope_rps_per_utilization": _rounded(best["slope"]),
        "linear_intercept_rps": _rounded(best["intercept"]),
        "exponential_rate": _rounded(best["rate"]),
        "continuity": {
            "left_limit_rps": _rounded(left_limit),
            "right_limit_rps": _rounded(right_limit),
            "error_rps": _rounded(abs(left_limit - right_limit)),
            "continuous": abs(left_limit - right_limit) <= 1e-7,
        },
        "residuals": residuals,
        "points_used": len(usable),
        "knee_grid_step": step,
        "constraint": {
            "min_points_per_segment": best["required"],
            "positive_linear_slope": True,
            "asymptote_strictly_above_observed": True,
        },
        "fit_points": fit_points,
    }


def _hinge_latency_fit(
    u: np.ndarray, y: np.ndarray, weights: np.ndarray, knee: float
) -> tuple[float, float, float, float]:
    hinge = np.maximum(0.0, u - knee)
    design = np.column_stack([np.ones_like(u), u, hinge])
    root_weights = np.sqrt(np.maximum(weights, 0.0))
    weighted_design = design * root_weights[:, None]
    weighted_y = y * root_weights
    coefficients, _, _, _ = np.linalg.lstsq(
        weighted_design, weighted_y, rcond=None
    )
    intercept, slow_slope, extra_slope = (float(value) for value in coefficients)
    predictions = design @ coefficients
    sse = float(np.sum(weights * (y - predictions) ** 2))
    return intercept, slow_slope, extra_slope, sse


def fit_latency_curve(
    points: Sequence[dict[str, Any]],
    fit_spec: dict[str, Any],
) -> dict[str, Any]:
    usable = [
        point
        for point in points
        if point.get("fit_included")
        and _finite(point.get("utilization_center"))
        and _finite(point.get("p95_latency_ms"))
    ]
    usable.sort(key=lambda point: float(point["utilization_center"]))
    if len(usable) < 4:
        return {
            "status": "insufficient_points",
            "backpressure_utilization": None,
            "detected": False,
            "residuals": _fit_residual_stats(np.array([]), np.array([])),
            "points_used": len(usable),
        }

    u = np.asarray([float(point["utilization_center"]) for point in usable])
    y = np.asarray([float(point["p95_latency_ms"]) for point in usable])
    w = np.asarray(
        [max(1.0, float(point.get("fit_weight", 1.0))) for point in usable]
    )
    step = float(fit_spec.get("knee_grid_step", 0.005))
    min_points = int(fit_spec.get("latency_min_points_per_side", 3))
    candidates = np.arange(u[0] + step, u[-1] - step + EPSILON, step)
    best: dict[str, Any] | None = None
    for knee in candidates:
        left_count = int(np.sum(u <= knee))
        right_count = int(np.sum(u > knee))
        if left_count < min_points or right_count < min_points:
            continue
        intercept, slow_slope, extra_slope, sse = _hinge_latency_fit(
            u, y, w, float(knee)
        )
        if not math.isfinite(sse) or not math.isfinite(extra_slope):
            continue
        slope_after = slow_slope + extra_slope
        minimum_increase = float(
            fit_spec.get("latency_min_slope_increase", 1e-5)
        )
        if extra_slope <= minimum_increase or slope_after <= slow_slope:
            continue
        objective = sse / max(float(np.sum(w)), EPSILON)
        if best is None or objective < best["objective"]:
            best = {
                "knee": float(knee),
                "intercept": intercept,
                "slow_slope": slow_slope,
                "extra_slope": extra_slope,
                "slope_after": slope_after,
                "objective": objective,
            }

    if best is None:
        linear_slope, linear_intercept, _ = _weighted_linear_fit(u, y, w)
        predictions = linear_slope * u + linear_intercept
        return {
            "status": "no_slope_change_detected",
            "model": "weighted_linear_fallback",
            "backpressure_utilization": None,
            "detected": False,
            "intercept_ms": _rounded(linear_intercept),
            "slope_before": _rounded(linear_slope),
            "slope_after": None,
            "residuals": _fit_residual_stats(y, predictions, w),
            "points_used": len(usable),
        }

    hinge = np.maximum(0.0, u - best["knee"])
    predictions = (
        best["intercept"] + best["slow_slope"] * u + best["extra_slope"] * hinge
    )
    residual_stats = _fit_residual_stats(y, predictions, w)
    details = []
    for point, observed, predicted in zip(usable, y, predictions):
        details.append(
            {
                "resource_id": point["resource_id"],
                "bucket_index": point["bucket_index"],
                "utilization_center": point["utilization_center"],
                "observed_p95_latency_ms": _rounded(observed),
                "predicted_p95_latency_ms": _rounded(predicted),
                "residual_ms": _rounded(observed - predicted),
                "relative_error_percent": _rounded(
                    abs(observed - predicted) / max(abs(observed), 1e-9) * 100.0
                ),
            }
        )
    return {
        "status": "ok",
        "model": "continuous_hinge_linear",
        "backpressure_utilization": _rounded(best["knee"]),
        "detected": True,
        "intercept_ms": _rounded(best["intercept"]),
        "slope_before_ms_per_utilization": _rounded(best["slow_slope"]),
        "slope_after_ms_per_utilization": _rounded(best["slope_after"]),
        "slope_increase_ms_per_utilization": _rounded(best["extra_slope"]),
        "residuals": residual_stats,
        "points_used": len(usable),
        "fit_points": details,
    }


def predict_latency(
    utilization: np.ndarray | float, fit: dict[str, Any]
) -> np.ndarray:
    u = np.asarray(utilization, dtype=float)
    if fit.get("status") == "ok":
        knee = float(fit["backpressure_utilization"])
        return (
            float(fit["intercept_ms"])
            + float(fit["slope_before_ms_per_utilization"]) * u
            + float(fit["slope_increase_ms_per_utilization"])
            * np.maximum(0.0, u - knee)
        )
    if _finite(fit.get("slope_before")):
        slope = float(fit["slope_before"])
        intercept = float(fit.get("intercept_ms", 0.0))
        return intercept + slope * u
    return np.full_like(u, np.nan, dtype=float)


# ---------------------------------------------------------------------------
# Capacity, gaps, and validation
# ---------------------------------------------------------------------------


def estimate_safe_watermark(
    throughput_fit: dict[str, Any],
    latency_fit: dict[str, Any],
    safety: dict[str, Any],
) -> dict[str, Any]:
    throughput_knee = throughput_fit.get("knee_utilization")
    backpressure = latency_fit.get("backpressure_utilization")
    rule = safety.get("rule", "min")
    estimates = [
        ("throughput_knee", throughput_knee),
        ("latency_backpressure", backpressure),
    ]
    available = [(name, float(value)) for name, value in estimates if value is not None]
    if not available:
        return {
            "safe_watermark_utilization": None,
            "throughput_knee_utilization": throughput_knee,
            "backpressure_utilization": backpressure,
            "rule": rule,
            "decision_basis": "两类估计均不可用，无法确定安全水位",
        }
    if len(available) == 1:
        name, value = available[0]
        selected = value
        basis = f"仅 {name} 可用，直接采用 {selected:.4f}"
    else:
        selected = (
            min(value for _, value in available)
            if rule == "min"
            else max(value for _, value in available)
        )
        chosen_name = next(name for name, value in available if value == selected)
        basis = (
            f"吞吐拐点 {throughput_knee:.4f}、背压阈值 {backpressure:.4f}；"
            f"按保守规则 {rule} 取 {chosen_name}={selected:.4f}"
        )
    return {
        "safe_watermark_utilization": _rounded(selected),
        "throughput_knee_utilization": _rounded(
            None if throughput_knee is None else float(throughput_knee)
        ),
        "backpressure_utilization": _rounded(
            None if backpressure is None else float(backpressure)
        ),
        "difference_backpressure_minus_knee": _rounded(
            None
            if throughput_knee is None or backpressure is None
            else float(backpressure) - float(throughput_knee)
        ),
        "estimates_agree": (
            None
            if throughput_knee is None or backpressure is None
            else abs(float(throughput_knee) - float(backpressure)) <= 0.03
        ),
        "rule": rule,
        "decision_basis": basis,
    }


def _tier_factor(tier: dict[str, Any], resource: dict[str, Any]) -> float:
    for key in ("capacity_factor", "multiplier", "factor"):
        if _finite(tier.get(key)):
            return float(tier[key])
    capacities = tier.get("resource_capacity") or tier.get("capacities")
    if isinstance(capacities, dict):
        resource_capacity = capacities.get(resource["id"])
        quota_capacity = resource.get("quota", {}).get("capacity_rps")
        if _finite(resource_capacity) and _finite(quota_capacity) and float(
            quota_capacity
        ) > 0:
            return float(resource_capacity) / float(quota_capacity)
    return 1.0


def _format_gap_intervals(
    intervals: Sequence[dict[str, Any]], limit: int = 3
) -> str:
    if not intervals:
        return "无连续缺口区间"
    parts = []
    ranked = sorted(
        intervals,
        key=lambda item: (
            -int(item.get("missing_samples", 0)),
            float(item.get("start_time_seconds", 0.0)),
        ),
    )
    for interval in ranked[:limit]:
        start = float(interval["start_time_seconds"])
        end = float(
            interval.get(
                "end_exclusive_time_seconds", interval["end_time_seconds"]
            )
        )
        parts.append(
            f"[{start:.0f}, {end:.0f})s 缺 {int(interval['missing_samples'])} 条"
        )
    if len(intervals) > limit:
        parts.append(f"另有 {len(intervals) - limit} 段")
    return "；".join(parts)


def evaluate_bucket_stability(
    resource: dict[str, Any],
    fit_rows: Sequence[dict[str, Any]],
    fit_spec: dict[str, Any],
    baseline_fit: dict[str, Any],
) -> dict[str, Any]:
    """Refit at nearby bucket widths to expose bucket-count sensitivity."""

    factors = [
        float(value)
        for value in fit_spec.get(
            "stability_bucket_width_factors", [0.8, 1.25]
        )
    ]
    base_width = float(resource["bucket"]["width"])
    variants = []
    for factor in factors:
        width = round(max(0.01, base_width * factor), 10)
        variant_resource = dict(resource)
        variant_resource["bucket"] = dict(resource["bucket"])
        variant_resource["bucket"]["width"] = width
        points, meta = bucket_samples(
            fit_rows, variant_resource, period=f"fit_width_{width:g}"
        )
        fit = fit_saturation_curve(points, fit_spec)
        variants.append(
            {
                "bucket_width": width,
                "bucket_count": len(_bucket_boundaries(variant_resource["bucket"])) - 1,
                "fit_status": fit.get("status"),
                "knee_utilization": fit.get("knee_utilization"),
                "asymptote_throughput_rps": fit.get(
                    "asymptote_throughput_rps"
                ),
                "rejected_bucket_count": meta[0]["rejected_bucket_count"],
            }
        )
    knees = [
        float(item["knee_utilization"])
        for item in variants
        if item["knee_utilization"] is not None
    ]
    if baseline_fit.get("knee_utilization") is not None:
        knees.append(float(baseline_fit["knee_utilization"]))
    asymptotes = [
        float(item["asymptote_throughput_rps"])
        for item in variants
        if item["asymptote_throughput_rps"] is not None
    ]
    if baseline_fit.get("asymptote_throughput_rps") is not None:
        asymptotes.append(float(baseline_fit["asymptote_throughput_rps"]))
    knee_span = max(knees) - min(knees) if knees else None
    asym_span = (
        (max(asymptotes) - min(asymptotes))
        / max(
            abs(float(baseline_fit.get("asymptote_throughput_rps") or 1.0)),
            EPSILON,
        )
        if asymptotes
        else None
    )
    knee_tolerance = float(fit_spec.get("knee_stability_tolerance", 0.035))
    asym_tolerance = float(
        fit_spec.get("asymptote_stability_relative_tolerance", 0.15)
    )
    stable = (
        knee_span is not None
        and asym_span is not None
        and knee_span <= knee_tolerance
        and asym_span <= asym_tolerance
    )
    return {
        "method": "refit_at_nearby_bucket_widths",
        "baseline_bucket_width": base_width,
        "variants": variants,
        "knee_range": {
            "min": _rounded(min(knees) if knees else None),
            "max": _rounded(max(knees) if knees else None),
            "span": _rounded(knee_span),
        },
        "asymptote_relative_span": _rounded(asym_span),
        "tolerances": {
            "knee_span": knee_tolerance,
            "asymptote_relative_span": asym_tolerance,
        },
        "stable": stable,
    }


def build_capacity_recommendation(
    *,
    resource: dict[str, Any],
    config: dict[str, Any],
    all_resource_rows: Sequence[dict[str, Any]],
    safe_watermark: dict[str, Any],
    low_confidence: bool,
    gap_details: dict[str, Any],
) -> dict[str, Any]:
    safety = config["safety"]
    safe = safe_watermark.get("safe_watermark_utilization")
    if all_resource_rows:
        peak_row = max(all_resource_rows, key=lambda row: float(row["utilization"]))
        peak_utilization = float(peak_row["utilization"])
        peak_online_users = int(
            max(int(row["online_users"]) for row in all_resource_rows)
        )
    else:
        peak_utilization = None
        peak_online_users = 0

    if safe is None or peak_utilization is None:
        return {
            "status": "insufficient_data",
            "peak_utilization": _rounded(peak_utilization),
            "peak_online_users": peak_online_users,
            "safe_watermark_utilization": None,
            "remaining_online_trainers": None,
            "recommended_tier": None,
            "recommended_tier_id": None,
            "recommended_tier_name": None,
            "recommended_capacity_factor": None,
            "rationale": "缺少有效安全水位或峰值负载，无法计算余量",
        }

    safe = float(safe)
    headroom_utilization = safe - peak_utilization
    headroom_ratio = (
        headroom_utilization / safe if safe > EPSILON else 0.0
    )
    if peak_utilization > EPSILON:
        remaining = max(
            0,
            int(
                math.floor(
                    peak_online_users
                    * (safe / peak_utilization - 1.0)
                )
            ),
        )
        projected_capacity = peak_online_users + remaining
    else:
        remaining = None
        projected_capacity = None

    tiers = sorted(
        config["capacity_tiers"], key=lambda tier: _tier_factor(tier, resource)
    )
    current_factor = min(
        (_tier_factor(tier, resource) for tier in tiers),
        default=1.0,
    )
    no_expansion_ratio = float(
        safety.get("no_expansion_headroom_ratio", 0.5)
    )
    low_confidence_gap_limit = float(
        resource.get("gap", {}).get("max_fraction", 1.0)
    )

    base = {
        "peak_utilization": _rounded(peak_utilization),
        "peak_online_users": peak_online_users,
        "safe_watermark_utilization": _rounded(safe),
        "headroom_utilization": _rounded(headroom_utilization),
        "headroom_ratio": _rounded(max(0.0, headroom_ratio)),
        "headroom_to_quota_ratio": _rounded(max(0.0, 1.0 - peak_utilization)),
        "remaining_online_trainers": remaining,
        "projected_capacity_online_trainers": projected_capacity,
        "current_capacity_factor": _rounded(current_factor),
        "tier_selection_rule": "最小扩容档位满足 peak_utilization / factor < safe_watermark",
        "remaining_online_users_method": (
            "floor(peak_online_users × (safe_watermark / peak_utilization - 1))"
        ),
    }
    if low_confidence:
        gap_hint = _format_gap_intervals(gap_details.get("intervals", []))
        return {
            **base,
            "status": "withheld_low_confidence",
            "recommended_tier": None,
            "recommended_tier_id": None,
            "recommended_tier_name": None,
            "recommended_capacity_factor": None,
            "guarantee_met": None,
            "rationale": (
                f"数据缺口比例 {gap_details.get('gap_fraction', 0):.2%} "
                f"超过上限 {low_confidence_gap_limit:.2%}；结论标为低置信，"
                "不直接给出扩容档位，请先补齐缺口时段的测量。"
                f"主要缺口时段：{gap_hint}。"
            ),
            "gap_intervals": gap_details.get("intervals", []),
        }

    if headroom_ratio > no_expansion_ratio:
        return {
            **base,
            "status": "no_expansion",
            "recommended_tier": tiers[0] if tiers else None,
            "recommended_tier_id": tiers[0]["id"] if tiers else None,
            "recommended_capacity_factor": _rounded(current_factor),
            "projected_peak_utilization": _rounded(peak_utilization),
            "guarantee_met": peak_utilization < safe,
            "rationale": (
                f"安全水位余量比例 {headroom_ratio:.2%} 已超过 "
                f"{no_expansion_ratio:.2%}，现有配额足以覆盖峰值，不扩容。"
            ),
        }

    selected: tuple[dict[str, Any], float, float] | None = None
    for tier in tiers:
        factor = _tier_factor(tier, resource)
        projected = peak_utilization / max(factor, EPSILON)
        if projected < safe - 1e-12:
            selected = (tier, factor, projected)
            break

    if selected is None:
        return {
            **base,
            "status": "insufficient_tiers",
            "recommended_tier": None,
            "recommended_tier_id": None,
            "recommended_tier_name": None,
            "recommended_capacity_factor": None,
            "projected_peak_utilization": None,
            "guarantee_met": False,
            "rationale": (
                "声明档位表中没有档位能把峰值利用率压到安全水位以下，"
                "需要新增更高容量档位。"
            ),
        }

    tier, factor, projected = selected
    if factor <= current_factor + EPSILON and peak_utilization < safe:
        status = "maintain_current"
        rationale = (
            f"当前档位投影峰值 {projected:.4f} 已低于安全水位 {safe:.4f}，"
            "但余量未过半，维持当前档位并持续监控。"
        )
    else:
        status = "expand"
        rationale = (
            f"峰值利用率 {peak_utilization:.4f} 高于安全水位 {safe:.4f}；"
            f"选择最小满足条件档位 {tier['id']}（×{factor:.3g}），"
            f"投影峰值 {projected:.4f} < 安全水位 {safe:.4f}。"
        )
    return {
        **base,
        "status": status,
        "recommended_tier": tier,
        "recommended_tier_id": tier.get("id"),
        "recommended_tier_name": tier.get("name"),
        "recommended_capacity_factor": _rounded(factor),
        "projected_peak_utilization": _rounded(projected),
        "guarantee_met": projected < safe,
        "rationale": rationale,
    }


def _slot_gap_rates(
    config: dict[str, Any], aligned: dict[str, Any]
) -> dict[str, dict[int, float]]:
    sampling = config["sampling"]
    start = float(sampling["timeline_start_seconds"])
    step = float(sampling["grid_step_seconds"])
    slot_count = int(aligned["grid"]["slot_count"])
    terminals = aligned["audit"]["terminals"]
    present: dict[tuple[str, int], set[str]] = {}
    for row in aligned["aligned_samples"]:
        key = (row["resource_id"], int(row["grid_index"]))
        present.setdefault(key, set()).add(row["terminal_id"])
    rates: dict[str, dict[int, float]] = {}
    for resource in config["resources"]:
        resource_id = resource["id"]
        rates[resource_id] = {}
        for index, time_seconds in enumerate(
            round(start + i * step, 6) for i in range(slot_count)
        ):
            observed = len(present.get((resource_id, index), set()))
            rates[resource_id][index] = (
                max(0.0, (len(terminals) - observed) / len(terminals))
                if terminals
                else 0.0
            )
            rates[resource_id][time_seconds] = rates[resource_id][index]  # type: ignore[index]
    return rates


def evaluate_gap_sensitivity(
    *,
    resource: dict[str, Any],
    fit_rows: Sequence[dict[str, Any]],
    aligned: dict[str, Any],
    fit_spec: dict[str, Any],
    slot_gap_rates: dict[int, float],
    resource_gap_ratio: float,
) -> dict[str, Any]:
    gap_spec = resource.get("gap", {})
    strengths = [
        float(value)
        for value in gap_spec.get(
            "sensitivity_strengths", [0.0, 0.25, 0.5, 1.0]
        )
    ]
    if 0.0 not in strengths:
        strengths.insert(0, 0.0)
    results: list[dict[str, Any]] = []
    for strength in strengths:
        weights = []
        for row in fit_rows:
            local_gap = float(slot_gap_rates.get(int(row["grid_index"]), 0.0))
            # Missingness in the sample's logical slot is the perturbation
            # signal. The declared strength controls how aggressively those
            # samples are downweighted.
            weight = max(
                0.02,
                1.0
                - strength
                * (local_gap + 0.25 * resource_gap_ratio)
                / max(1e-9, 1.0 + resource_gap_ratio),
            )
            weights.append(weight)
        points, _ = bucket_samples(
            fit_rows, resource, period="fit_gap_perturbed", sample_weights=weights
        )
        fit = fit_saturation_curve(points, fit_spec)
        results.append(
            {
                "resource_id": resource["id"],
                "perturbation_strength": strength,
                "effective_weight_total": _rounded(float(np.sum(weights))),
                "knee_utilization": fit.get("knee_utilization"),
                "asymptote_throughput_rps": fit.get("asymptote_throughput_rps"),
                "fit_status": fit.get("status"),
            }
        )

    knees = [
        float(item["knee_utilization"])
        for item in results
        if item["knee_utilization"] is not None
    ]
    asymptotes = [
        float(item["asymptote_throughput_rps"])
        for item in results
        if item["asymptote_throughput_rps"] is not None
    ]
    knee_range = (min(knees), max(knees)) if knees else (None, None)
    asymptote_range = (
        (min(asymptotes), max(asymptotes)) if asymptotes else (None, None)
    )
    knee_span = (
        float(max(knees) - min(knees)) if knees else None
    )
    baseline = next(
        (
            item
            for item in results
            if abs(float(item["perturbation_strength"])) <= EPSILON
        ),
        results[0],
    )
    baseline_asymptote = baseline.get("asymptote_throughput_rps")
    asymptote_relative_span = None
    if asymptote_range[0] is not None and _finite(baseline_asymptote):
        asymptote_relative_span = (
            asymptote_range[1] - asymptote_range[0]
        ) / max(abs(float(baseline_asymptote)), EPSILON)

    levels = gap_spec.get("sensitivity_levels", {})
    low_knee = float(levels.get("low_knee_span", 0.02))
    low_asym = float(levels.get("low_asymptote_relative_span", 0.05))
    high_knee = float(levels.get("high_knee_span", 0.06))
    high_asym = float(levels.get("high_asymptote_relative_span", 0.12))
    if knee_span is None or asymptote_relative_span is None:
        level = "unknown"
    elif knee_span <= low_knee and asymptote_relative_span <= low_asym:
        level = "low"
    elif knee_span <= high_knee and asymptote_relative_span <= high_asym:
        level = "medium"
    else:
        level = "high"
    return {
        "method": "gap_local_slot_downweighting_with_weighted_bucket_statistics",
        "resource_gap_fraction": _rounded(resource_gap_ratio),
        "perturbations": results,
        "knee_range": {
            "min": _rounded(knee_range[0]),
            "max": _rounded(knee_range[1]),
            "span": _rounded(knee_span),
            "baseline": baseline.get("knee_utilization"),
        },
        "asymptote_range": {
            "min": _rounded(asymptote_range[0]),
            "max": _rounded(asymptote_range[1]),
            "relative_span": _rounded(asymptote_relative_span),
            "baseline": baseline_asymptote,
        },
        "sensitivity_level": level,
    }


def validate_holdout(
    *,
    resource: dict[str, Any],
    holdout_rows: Sequence[dict[str, Any]],
    throughput_fit: dict[str, Any],
    latency_fit: dict[str, Any],
    validation_spec: dict[str, Any],
) -> dict[str, Any]:
    min_samples = int(validation_spec.get("min_samples_per_bucket", 2))
    points, meta = bucket_samples(
        holdout_rows,
        resource,
        period="holdout",
        min_samples_override=min_samples,
    )
    throughput_tolerance = float(
        validation_spec.get("throughput_relative_tolerance", 0.08)
    )
    latency_tolerance = float(
        validation_spec.get("latency_relative_tolerance", 0.18)
    )
    mismatch_mode = str(validation_spec.get("mismatch_mode", "mape"))
    residual_rows: list[dict[str, Any]] = []
    throughput_errors: list[float] = []
    latency_errors: list[float] = []
    for point in points:
        observed_throughput = point.get("throughput_median_rps")
        observed_latency = point.get("p95_latency_ms")
        count = int(point.get("raw_sample_count", 0))
        if count <= 0 or observed_throughput is None:
            point.update(
                {
                    "predicted_throughput_rps": None,
                    "predicted_p95_latency_ms": None,
                    "throughput_abs_error_rps": None,
                    "throughput_relative_error": None,
                    "latency_abs_error_ms": None,
                    "latency_relative_error": None,
                    "evaluated": False,
                    "residual_note": "留出时段该桶无样本",
                }
            )
            continue
        if throughput_fit.get("status") != "ok":
            predicted_throughput = None
        else:
            predicted_throughput = float(
                _saturation_prediction(
                    float(point["utilization_center"]),
                    knee=float(throughput_fit["knee_utilization"]),
                    linear_slope=float(
                        throughput_fit["linear_slope_rps_per_utilization"]
                    ),
                    linear_intercept=float(
                        throughput_fit["linear_intercept_rps"]
                    ),
                    asymptote=float(
                        throughput_fit["asymptote_throughput_rps"]
                    ),
                    exponential_rate=float(
                        throughput_fit["exponential_rate"]
                    ),
                )
            )
        predicted_latency_value = predict_latency(
            float(point["utilization_center"]), latency_fit
        )
        predicted_latency = (
            float(predicted_latency_value)
            if np.ndim(predicted_latency_value) == 0
            else float(np.asarray(predicted_latency_value).reshape(-1)[0])
        )
        if not math.isfinite(predicted_latency):
            predicted_latency = None
        evaluated = (
            count >= min_samples
            and predicted_throughput is not None
            and predicted_latency is not None
        )
        throughput_abs = (
            abs(float(observed_throughput) - predicted_throughput)
            if predicted_throughput is not None
            else None
        )
        throughput_rel = (
            throughput_abs / max(abs(float(observed_throughput)), 1e-9)
            if throughput_abs is not None
            else None
        )
        latency_abs = (
            abs(float(observed_latency) - predicted_latency)
            if predicted_latency is not None and observed_latency is not None
            else None
        )
        latency_rel = (
            latency_abs / max(abs(float(observed_latency)), 1e-9)
            if latency_abs is not None
            else None
        )
        point.update(
            {
                "predicted_throughput_rps": _rounded(predicted_throughput),
                "predicted_p95_latency_ms": _rounded(predicted_latency),
                "throughput_abs_error_rps": _rounded(throughput_abs),
                "throughput_relative_error": _rounded(throughput_rel),
                "latency_abs_error_ms": _rounded(latency_abs),
                "latency_relative_error": _rounded(latency_rel),
                "evaluated": evaluated,
            }
        )
        if evaluated:
            throughput_errors.append(float(throughput_rel))
            latency_errors.append(float(latency_rel))
            residual_rows.append(
                {
                    "resource_id": resource["id"],
                    "bucket_index": point["bucket_index"],
                    "utilization_center": point["utilization_center"],
                    "sample_count": count,
                    "observed_throughput_rps": observed_throughput,
                    "predicted_throughput_rps": _rounded(predicted_throughput),
                    "throughput_abs_error_rps": _rounded(throughput_abs),
                    "throughput_relative_error": _rounded(throughput_rel),
                    "observed_p95_latency_ms": observed_latency,
                    "predicted_p95_latency_ms": _rounded(predicted_latency),
                    "latency_abs_error_ms": _rounded(latency_abs),
                    "latency_relative_error": _rounded(latency_rel),
                }
            )

    throughput_mape = (
        float(np.mean(throughput_errors)) if throughput_errors else None
    )
    latency_mape = float(np.mean(latency_errors)) if latency_errors else None
    throughput_max_error = (
        max(throughput_errors) if throughput_errors else None
    )
    latency_max_error = max(latency_errors) if latency_errors else None
    mismatch = False
    mismatched_metrics: list[str] = []
    if len(throughput_errors) < 2 or len(latency_errors) < 2:
        mismatch = True
        mismatched_metrics.append("insufficient_holdout_buckets")
        reason = "留出时段可评估桶数不足 2，无法完成整段核验"
    else:
        throughput_metric = (
            throughput_max_error
            if mismatch_mode == "any_bucket"
            else throughput_mape
        )
        latency_metric = (
            latency_max_error if mismatch_mode == "any_bucket" else latency_mape
        )
        if throughput_metric is not None and throughput_metric > throughput_tolerance:
            mismatched_metrics.append("throughput")
        if latency_metric is not None and latency_metric > latency_tolerance:
            mismatched_metrics.append("latency")
        mismatch = bool(mismatched_metrics)
        reason = (
            "预测误差超过声明容差：" + ", ".join(mismatched_metrics)
            if mismatch
            else "吞吐与 P95 时延预测均在声明容差内"
        )
    return {
        "status": "mismatch" if mismatch else "pass",
        "model_mismatch": mismatch,
        "mismatched_metrics": mismatched_metrics,
        "reason": reason,
        "tolerances": {
            "throughput_relative": throughput_tolerance,
            "latency_relative": latency_tolerance,
            "min_samples_per_bucket": min_samples,
            "mismatch_mode": mismatch_mode,
        },
        "summary": {
            "evaluated_bucket_count": len(residual_rows),
            "throughput_mape_percent": _rounded(
                None if throughput_mape is None else throughput_mape * 100.0
            ),
            "latency_mape_percent": _rounded(
                None if latency_mape is None else latency_mape * 100.0
            ),
            "throughput_max_relative_error": _rounded(
                throughput_max_error
            ),
            "latency_max_relative_error": _rounded(
                latency_max_error
            ),
        },
        "buckets": points,
        "bucket_meta": meta,
        "residuals": residual_rows,
    }


def compare_truth(
    resource: dict[str, Any],
    throughput_fit: dict[str, Any],
    latency_fit: dict[str, Any],
    validation_spec: dict[str, Any],
) -> dict[str, Any]:
    truth = resource.get("truth")
    if not truth:
        return {"status": "unavailable", "reason": "配置未声明真值参数"}
    truth_knee = float(truth["knee_utilization"])
    truth_asymptote = float(truth["throughput_asymptote_rps"])
    truth_backpressure = float(truth["latency_break_utilization"])
    estimated_knee = throughput_fit.get("knee_utilization")
    estimated_asymptote = throughput_fit.get("asymptote_throughput_rps")
    estimated_backpressure = latency_fit.get("backpressure_utilization")
    tolerance = validation_spec.get("truth_tolerance", {})
    knee_tol = float(tolerance.get("knee_absolute", 0.08))
    asym_tol = float(tolerance.get("asymptote_relative", 0.15))
    bp_tol = float(tolerance.get("backpressure_absolute", 0.10))
    knee_error = (
        abs(float(estimated_knee) - truth_knee)
        if estimated_knee is not None
        else None
    )
    asym_error = (
        abs(float(estimated_asymptote) - truth_asymptote) / truth_asymptote
        if estimated_asymptote is not None
        else None
    )
    bp_error = (
        abs(float(estimated_backpressure) - truth_backpressure)
        if estimated_backpressure is not None
        else None
    )
    within = (
        knee_error is not None
        and asym_error is not None
        and bp_error is not None
        and knee_error <= knee_tol
        and asym_error <= asym_tol
        and bp_error <= bp_tol
    )
    return {
        "status": "pass" if within else "fail",
        "within_tolerance": within,
        "truth": {
            "knee_utilization": truth_knee,
            "asymptote_throughput_rps": truth_asymptote,
            "backpressure_utilization": truth_backpressure,
        },
        "estimated": {
            "knee_utilization": estimated_knee,
            "asymptote_throughput_rps": estimated_asymptote,
            "backpressure_utilization": estimated_backpressure,
        },
        "errors": {
            "knee_absolute": _rounded(knee_error),
            "asymptote_relative": _rounded(asym_error),
            "backpressure_absolute": _rounded(bp_error),
        },
        "tolerances": {
            "knee_absolute": knee_tol,
            "asymptote_relative": asym_tol,
            "backpressure_absolute": bp_tol,
        },
    }


# ---------------------------------------------------------------------------
# Whole-pipeline analysis
# ---------------------------------------------------------------------------


def analyze_dataset(
    config: dict[str, Any],
    dataset: dict[str, Any],
    output_dir: Path,
    config_path: Path,
) -> dict[str, Any]:
    aligned = align_measurements(config, dataset)
    sampling = config["sampling"]
    holdout_start = float(sampling["holdout_start_seconds"])
    fit_spec = config.get("fitting", {})
    slot_gap_rates = _slot_gap_rates(config, aligned)
    output_dir.mkdir(parents=True, exist_ok=True)

    all_bucket_points: list[dict[str, Any]] = []
    all_fit_points: list[dict[str, Any]] = []
    all_latency_points: list[dict[str, Any]] = []
    all_holdout_residuals: list[dict[str, Any]] = []
    all_sensitivity_rows: list[dict[str, Any]] = []
    watermark_rows: list[dict[str, Any]] = []
    capacity_rows: list[dict[str, Any]] = []
    truth_rows: list[dict[str, Any]] = []
    resource_reports: dict[str, dict[str, Any]] = {}

    for resource in config["resources"]:
        resource_id = resource["id"]
        resource_rows = [
            row
            for row in aligned["aligned_samples"]
            if row["resource_id"] == resource_id
        ]
        fit_rows = [
            row
            for row in resource_rows
            if float(row["aligned_time_seconds"]) < holdout_start
        ]
        holdout_rows = [
            row
            for row in resource_rows
            if float(row["aligned_time_seconds"]) >= holdout_start
        ]
        fit_points, fit_meta = bucket_samples(
            fit_rows, resource, period="fit"
        )
        all_bucket_points.extend(fit_points)
        throughput_fit = fit_saturation_curve(fit_points, fit_spec)
        throughput_fit["bucket_count_stability"] = evaluate_bucket_stability(
            resource, fit_rows, fit_spec, throughput_fit
        )
        latency_fit = fit_latency_curve(fit_points, fit_spec)
        all_fit_points.extend(throughput_fit.get("fit_points", []))
        all_latency_points.extend(latency_fit.get("fit_points", []))
        safe_watermark = estimate_safe_watermark(
            throughput_fit, latency_fit, config["safety"]
        )
        gap_details = aligned["resource_gaps"][resource_id]
        gap_limit = float(resource.get("gap", {}).get("max_fraction", 1.0))
        low_confidence = float(gap_details["gap_fraction"]) > gap_limit
        capacity = build_capacity_recommendation(
            resource=resource,
            config=config,
            all_resource_rows=resource_rows,
            safe_watermark=safe_watermark,
            low_confidence=low_confidence,
            gap_details=gap_details,
        )
        sensitivity = evaluate_gap_sensitivity(
            resource=resource,
            fit_rows=fit_rows,
            aligned=aligned,
            fit_spec=fit_spec,
            slot_gap_rates=slot_gap_rates[resource_id],
            resource_gap_ratio=float(gap_details["gap_fraction"]),
        )
        validation = validate_holdout(
            resource=resource,
            holdout_rows=holdout_rows,
            throughput_fit=throughput_fit,
            latency_fit=latency_fit,
            validation_spec=resource.get("validation", {}),
        )
        truth_comparison = compare_truth(
            resource, throughput_fit, latency_fit, resource.get("validation", {})
        )
        all_holdout_residuals.extend(validation["residuals"])
        all_sensitivity_rows.extend(sensitivity["perturbations"])
        watermark_rows.append(
            {
                "resource_id": resource_id,
                "resource_name": resource["name"],
                **safe_watermark,
            }
        )
        capacity_rows.append(
            {
                "resource_id": resource_id,
                "resource_name": resource["name"],
                "low_confidence": low_confidence,
                "model_mismatch": validation["model_mismatch"],
                **capacity,
            }
        )
        truth_rows.append(
            {
                "resource_id": resource_id,
                "resource_name": resource["name"],
                "low_confidence": low_confidence,
                "model_mismatch": validation["model_mismatch"],
                **truth_comparison,
            }
        )
        rejected = [point for point in fit_points if point["rejected"]]
        conclusion_parts = [
            f"安全水位 {safe_watermark.get('safe_watermark_utilization')}",
            f"峰值利用率 {capacity.get('peak_utilization')}",
            f"剩余可接纳 {capacity.get('remaining_online_trainers')} 人",
        ]
        if low_confidence:
            conclusion_parts.append(
                f"低置信：缺口 {gap_details['gap_fraction']:.2%} 超过上限 "
                f"{gap_limit:.2%}，缺口时段 "
                f"{_format_gap_intervals(gap_details['intervals'])}，不给出档位"
            )
        else:
            conclusion_parts.append(
                f"档位建议 {capacity.get('recommended_tier_id') or '无'}"
            )
        if validation["model_mismatch"]:
            conclusion_parts.append(
                "模型失配：" + ",".join(validation["mismatched_metrics"])
            )
        resource_reports[resource_id] = {
            "resource_id": resource_id,
            "resource_name": resource["name"],
            "quota": resource.get("quota", {}),
            "fit_period": {
                "start_time_seconds": sampling["timeline_start_seconds"],
                "end_time_seconds": holdout_start,
                "row_count": len(fit_rows),
            },
            "holdout_period": {
                "start_time_seconds": holdout_start,
                "end_time_seconds": sampling["timeline_end_seconds"],
                "row_count": len(holdout_rows),
            },
            "bucket_sampling": {
                "boundaries": _bucket_boundaries(resource["bucket"]),
                "min_samples": int(resource["bucket"]["min_samples"]),
                "rejected_bucket_count": len(rejected),
                "meta": fit_meta[0],
            },
            "sampling_points": fit_points,
            "throughput_fit": throughput_fit,
            "latency_fit": latency_fit,
            "safe_watermark": safe_watermark,
            "capacity": capacity,
            "gap_analysis": {
                "gap_fraction": gap_details["gap_fraction"],
                "max_fraction": gap_limit,
                "low_confidence": low_confidence,
                "intervals": gap_details["intervals"],
                "sensitivity": sensitivity,
            },
            "holdout_validation": validation,
            "truth_comparison": truth_comparison,
            "conclusion": {
                "summary": "；".join(conclusion_parts),
                "low_confidence": low_confidence,
                "model_mismatch": validation["model_mismatch"],
            },
        }

    ranking = sorted(
        resource_reports.values(),
        key=lambda item: (
            -(
                float(item["capacity"].get("peak_utilization") or 0.0)
                / max(
                    float(
                        item["safe_watermark"].get(
                            "safe_watermark_utilization"
                        )
                        or 1.0
                    ),
                    EPSILON,
                )
            )
        ),
    )
    first = ranking[0] if ranking else None
    high_confidence = [
        item
        for item in resource_reports.values()
        if not item["gap_analysis"]["low_confidence"]
    ]
    remaining_candidates = [
        int(item["capacity"]["remaining_online_trainers"])
        for item in high_confidence
        if item["capacity"].get("remaining_online_trainers") is not None
    ]
    expansion_tiers: list[tuple[float, dict[str, Any]]] = []
    for item in high_confidence:
        capacity = item["capacity"]
        if capacity.get("recommended_capacity_factor") is not None:
            resource = next(
                res for res in config["resources"] if res["id"] == item["resource_id"]
            )
            expansion_tiers.append(
                (
                    float(capacity["recommended_capacity_factor"]),
                    capacity.get("recommended_tier"),
                )
            )
    overall_tier = None
    overall_factor = None
    if expansion_tiers:
        overall_factor, overall_tier = max(
            expansion_tiers, key=lambda item: item[0]
        )
    low_confidence_ids = [
        item["resource_id"]
        for item in resource_reports.values()
        if item["gap_analysis"]["low_confidence"]
    ]
    mismatch_ids = [
        item["resource_id"]
        for item in resource_reports.values()
        if item["holdout_validation"]["model_mismatch"]
    ]
    summary = {
        "first_saturated_resource": (
            first["resource_id"] if first is not None else None
        ),
        "first_saturated_resource_name": (
            first["resource_name"] if first is not None else None
        ),
        "first_saturation_basis": (
            "peak_utilization / safe_watermark 降序；比值越大越先饱和"
        ),
        "pressure_ranking": [
            {
                "resource_id": item["resource_id"],
                "resource_name": item["resource_name"],
                "pressure_ratio": _rounded(
                    float(item["capacity"].get("peak_utilization") or 0.0)
                    / max(
                        float(
                            item["safe_watermark"].get(
                                "safe_watermark_utilization"
                            )
                            or 1.0
                        ),
                        EPSILON,
                    )
                ),
                "remaining_online_trainers": item["capacity"].get(
                    "remaining_online_trainers"
                ),
                "low_confidence": item["gap_analysis"]["low_confidence"],
                "model_mismatch": item["holdout_validation"]["model_mismatch"],
                "recommended_tier_id": item["capacity"].get(
                    "recommended_tier_id"
                ),
            }
            for item in ranking
        ],
        "remaining_online_trainers_high_confidence": (
            min(remaining_candidates) if remaining_candidates else None
        ),
        "overall_recommended_tier": overall_tier,
        "overall_recommended_tier_scope": "high_confidence_resources_only",
        "overall_capacity_factor": _rounded(overall_factor),
        "low_confidence_resources": low_confidence_ids,
        "model_mismatch_resources": mismatch_ids,
        "status": (
            "low_confidence"
            if low_confidence_ids
            else "model_mismatch"
            if mismatch_ids
            else "ok"
        ),
    }
    summary["conclusion"] = _summary_conclusion(summary, resource_reports)

    report = {
        "schema_version": SCHEMA_VERSION,
        "config_file": str(config_path),
        "inputs": {
            "generator_seed": int(config["seed"]),
            "grid_step_seconds": float(sampling["grid_step_seconds"]),
            "holdout_start_seconds": holdout_start,
            "terminal_count": len(aligned["audit"]["terminals"]),
            "resource_count": len(config["resources"]),
        },
        "generator_truth": dataset.get("truth"),
        "alignment": {
            "grid": aligned["grid"],
            "audit": aligned["audit"],
            "gaps": aligned["gaps"],
            "late_arrivals": aligned["late_arrivals"],
            "resource_gaps": aligned["resource_gaps"],
        },
        "resources": resource_reports,
        "summary": summary,
        "artifacts": {
            "aligned_samples_csv": "aligned_samples.csv",
            "gaps_csv": "gaps.csv",
            "late_arrivals_csv": "late_arrivals.csv",
            "bucket_points_csv": "bucket_points.csv",
            "fit_points_csv": "fit_points.csv",
            "latency_fit_points_csv": "latency_fit_points.csv",
            "watermarks_csv": "watermarks.csv",
            "capacity_recommendations_csv": "capacity_recommendations.csv",
            "gap_sensitivity_csv": "gap_sensitivity.csv",
            "holdout_buckets_csv": "holdout_buckets.csv",
            "holdout_residuals_csv": "holdout_residuals.csv",
            "truth_comparison_csv": "truth_comparison.csv",
            "summary_markdown": "summary.md",
            "report_json": "report.json",
        },
    }

    write_json(output_dir / "report.json", report)
    write_summary_markdown(report, output_dir / "summary.md")
    write_csv(output_dir / "aligned_samples.csv", aligned["aligned_samples"])
    write_csv(output_dir / "gaps.csv", aligned["gaps"])
    write_csv(output_dir / "late_arrivals.csv", aligned["late_arrivals"])
    write_csv(output_dir / "bucket_points.csv", all_bucket_points)
    write_csv(output_dir / "fit_points.csv", all_fit_points)
    write_csv(output_dir / "latency_fit_points.csv", all_latency_points)
    write_csv(output_dir / "watermarks.csv", watermark_rows)
    write_csv(output_dir / "capacity_recommendations.csv", capacity_rows)
    write_csv(output_dir / "gap_sensitivity.csv", all_sensitivity_rows)
    holdout_buckets: list[dict[str, Any]] = []
    for item in resource_reports.values():
        holdout_buckets.extend(item["holdout_validation"]["buckets"])
    write_csv(output_dir / "holdout_buckets.csv", holdout_buckets)
    write_csv(output_dir / "holdout_residuals.csv", all_holdout_residuals)
    write_csv(output_dir / "truth_comparison.csv", truth_rows)
    return report


def _summary_conclusion(
    summary: dict[str, Any], resources: dict[str, dict[str, Any]]
) -> str:
    first_id = summary.get("first_saturated_resource")
    if first_id is None:
        return "没有可用于容量结论的有效资源。"
    first = resources[first_id]
    capacity = first["capacity"]
    remaining = summary.get("remaining_online_trainers_high_confidence")
    overall_tier = summary.get("overall_recommended_tier")
    tier_id = overall_tier.get("id") if isinstance(overall_tier, dict) else None
    low = summary.get("low_confidence_resources", [])
    mismatch = summary.get("model_mismatch_resources", [])
    parts = [
        f"最先饱和的是 {first['resource_name']}（{first_id}）",
        f"其安全水位 {capacity.get('safe_watermark_utilization')}，"
        f"峰值利用率 {capacity.get('peak_utilization')}",
    ]
    if low:
        parts.append("低置信资源：" + ", ".join(low) + "（不直接给档位）")
    if remaining is not None:
        parts.append(f"高置信资源中最小剩余可接纳约 {remaining} 名在线训练者")
    if tier_id:
        parts.append(f"高置信资源对应的最高扩容档位为 {tier_id}")
    if mismatch:
        parts.append("模型失配资源：" + ", ".join(mismatch))
    return "；".join(parts) + "。"


def write_summary_markdown(report: dict[str, Any], path: Path) -> None:
    summary = report["summary"]
    lines = [
        "# 容量评估摘要",
        "",
        f"- 生成器种子：`{report['inputs']['generator_seed']}`",
        f"- 网格步长：`{report['inputs']['grid_step_seconds']}` 秒",
        f"- 留出时段起点：`{report['inputs']['holdout_start_seconds']}` 秒",
        f"- 最先饱和资源：`{summary.get('first_saturated_resource')}`"
        f"（{summary.get('first_saturated_resource_name')}）",
        f"- 高置信资源最小剩余可接纳在线训练者："
        f"`{summary.get('remaining_online_trainers_high_confidence')}`",
        f"- 结论：{summary.get('conclusion')}",
        "",
        "| 资源 | 峰值利用率 | 安全水位 | 剩余训练者 | 缺口比例 | 档位 | "
        "留出校验 | 真值对照 |",
        "| --- | ---: | ---: | ---: | ---: | --- | --- | --- |",
    ]
    for resource_id, item in report["resources"].items():
        capacity = item["capacity"]
        gap = item["gap_analysis"]
        validation = item["holdout_validation"]
        truth = item["truth_comparison"]
        tier = capacity.get("recommended_tier_id")
        if capacity.get("status") == "withheld_low_confidence":
            tier = "不给出（低置信）"
        lines.append(
            "| "
            + " | ".join(
                [
                    f"{item['resource_name']} (`{resource_id}`)",
                    f"{capacity.get('peak_utilization')}",
                    f"{capacity.get('safe_watermark_utilization')}",
                    f"{capacity.get('remaining_online_trainers')}",
                    f"{float(gap.get('gap_fraction', 0.0)):.2%}",
                    str(tier),
                    validation.get("status"),
                    truth.get("status"),
                ]
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "## 资源结论",
            "",
        ]
    )
    for resource_id, item in report["resources"].items():
        lines.append(f"### {item['resource_name']} (`{resource_id}`)")
        lines.append("")
        lines.append(item["conclusion"]["summary"] + "。")
        fit = item["throughput_fit"]
        latency = item["latency_fit"]
        lines.append(
            f"- 吞吐拟合：拐点 `{fit.get('knee_utilization')}`，"
            f"渐近上限 `{fit.get('asymptote_throughput_rps')}` rps，"
            f"连续性误差 `{fit.get('continuity', {}).get('error_rps')}`。"
        )
        lines.append(
            f"- 时延背压：`{latency.get('backpressure_utilization')}`；"
            f"安全水位判定：{item['safe_watermark'].get('decision_basis')}。"
        )
        if item["gap_analysis"]["low_confidence"]:
            lines.append(
                "- 缺口时段："
                + _format_gap_intervals(
                    item["gap_analysis"]["intervals"], limit=6
                )
                + "。"
            )
        validation = item["holdout_validation"]
        lines.append(
            f"- 留出校验：{validation.get('status')}，"
            f"吞吐 MAPE `{validation['summary'].get('throughput_mape_percent')}%`，"
            f"P95 时延 MAPE `{validation['summary'].get('latency_mape_percent')}%`。"
        )
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _resolve_output_paths(
    config: dict[str, Any], config_path: Path
) -> dict[str, Path]:
    paths = config.get("paths", {})
    return {
        "measurements": _resolve_config_path(
            config_path, paths.get("measurements", "data/measurements.json")
        ),
        "raw_csv": _resolve_config_path(
            config_path, paths.get("raw_csv", "data/raw_measurements.csv")
        ),
        "truth": _resolve_config_path(
            config_path, paths.get("truth", "data/truth.json")
        ),
        "output_dir": _resolve_config_path(
            config_path, paths.get("output_dir", "reports")
        ),
    }


def command_generate(config_path: Path, override_output: Path | None = None) -> Path:
    config = load_json(config_path)
    dataset = generate_dataset(config)
    paths = _resolve_output_paths(config, config_path)
    measurement_path = override_output or paths["measurements"]
    raw_csv_path = (
        paths["raw_csv"]
        if override_output is None
        else measurement_path.with_suffix(".csv")
    )
    truth_path = (
        paths["truth"]
        if override_output is None
        else measurement_path.with_name("truth.json")
    )
    measurement_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(measurement_path, dataset)
    write_csv(raw_csv_path, dataset["measurements"])
    write_json(truth_path, dataset["truth"])
    print(
        f"generated: {measurement_path} "
        f"({len(dataset['measurements'])} raw reports, seed={config['seed']})"
    )
    return measurement_path


def command_analyze(
    config_path: Path,
    input_path: Path | None = None,
    output_dir_override: Path | None = None,
) -> dict[str, Any]:
    config = load_json(config_path)
    paths = _resolve_output_paths(config, config_path)
    measurement_path = input_path or paths["measurements"]
    if not measurement_path.exists():
        raise FileNotFoundError(
            f"找不到测量文件 {measurement_path}，请先运行 generate 或 run"
        )
    dataset = load_json(measurement_path)
    output_dir = output_dir_override or paths["output_dir"]
    report = analyze_dataset(config, dataset, output_dir, config_path)
    summary = report["summary"]
    print(f"analyzed: {measurement_path} -> {output_dir / 'report.json'}")
    print(f"first saturation: {summary['first_saturated_resource']}")
    print(
        "remaining high-confidence online trainers: "
        f"{summary['remaining_online_trainers_high_confidence']}"
    )
    if summary.get("low_confidence_resources"):
        print(
            "low-confidence resources: "
            + ", ".join(summary["low_confidence_resources"])
        )
    if summary.get("model_mismatch_resources"):
        print(
            "model-mismatch resources: "
            + ", ".join(summary["model_mismatch_resources"])
        )
    print(summary["conclusion"])
    return report


def command_run(
    config_path: Path,
    output_dir_override: Path | None = None,
) -> dict[str, Any]:
    config = load_json(config_path)
    paths = _resolve_output_paths(config, config_path)
    command_generate(config_path)
    return command_analyze(
        config_path,
        input_path=paths["measurements"],
        output_dir_override=output_dir_override,
    )


def command_selfcheck(config_path: Path) -> int:
    """Run an isolated end-to-end check on a temporary copy of the config."""

    config = load_json(config_path)
    with tempfile.TemporaryDirectory(prefix="capacity-selfcheck-") as temp:
        temp_path = Path(temp)
        temp_config = dict(config)
        temp_config["paths"] = {
            "measurements": str(temp_path / "measurements.json"),
            "raw_csv": str(temp_path / "raw_measurements.csv"),
            "truth": str(temp_path / "truth.json"),
            "output_dir": str(temp_path / "reports"),
        }
        local_config = temp_path / "config.json"
        write_json(local_config, temp_config)
        report = command_run(local_config, output_dir_override=temp_path / "reports")
        checks: dict[str, Any] = {}
        audit = report["alignment"]["audit"]
        checks["dedup_exercised"] = audit["overwritten_rows"] > 0
        checks["late_arrivals_exercised"] = audit["late_arrival_rows"] > 0
        checks["gaps_exercised"] = audit["gap_count"] > 0
        checks["all_resources_fitted"] = all(
            item["throughput_fit"].get("status") == "ok"
            for item in report["resources"].values()
        )
        checks["truth_parameters_compared"] = all(
            item["truth_comparison"].get("status") in {"pass", "fail"}
            for item in report["resources"].values()
        )
        checks["truth_within_tolerance"] = all(
            item["truth_comparison"].get("within_tolerance") is True
            for item in report["resources"].values()
        )
        checks["rejected_buckets_present"] = all(
            any(point["rejected"] for point in item["sampling_points"])
            for item in report["resources"].values()
        )
        checks["holdout_residuals_present"] = all(
            bool(item["holdout_validation"]["residuals"])
            or item["holdout_validation"]["model_mismatch"]
            for item in report["resources"].values()
        )
        checks["low_confidence_logic"] = all(
            (
                item["gap_analysis"]["gap_fraction"]
                > item["gap_analysis"]["max_fraction"]
            )
            == item["gap_analysis"]["low_confidence"]
            for item in report["resources"].values()
        )
        passed = all(checks.values())
        print(
            json.dumps(
                {"selfcheck": "pass" if passed else "fail", "checks": checks},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if passed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="假肢训练平台资源容量评估内核"
    )
    parser.add_argument(
        "--config",
        default="config.json",
        help="本地 JSON 配置文件（默认 config.json）",
    )
    subparsers = parser.add_subparsers(dest="command")

    generate_parser = subparsers.add_parser("generate", help="生成确定性上报序列")
    generate_parser.add_argument(
        "--config", dest="config_sub", default=None, help=argparse.SUPPRESS
    )
    generate_parser.add_argument(
        "--output", type=Path, default=None, help="测量 JSON 输出路径"
    )

    analyze_parser = subparsers.add_parser("analyze", help="分析已有上报序列")
    analyze_parser.add_argument(
        "--config", dest="config_sub", default=None, help=argparse.SUPPRESS
    )
    analyze_parser.add_argument(
        "--input", type=Path, default=None, help="测量 JSON 输入路径"
    )
    analyze_parser.add_argument(
        "--output-dir", type=Path, default=None, help="报告输出目录"
    )

    run_parser = subparsers.add_parser("run", help="生成并分析（默认命令）")
    run_parser.add_argument(
        "--config", dest="config_sub", default=None, help=argparse.SUPPRESS
    )
    run_parser.add_argument(
        "--output-dir", type=Path, default=None, help="报告输出目录"
    )

    selfcheck_parser = subparsers.add_parser(
        "selfcheck", help="在临时目录执行端到端自检"
    )
    selfcheck_parser.add_argument(
        "--config", dest="config_sub", default=None, help=argparse.SUPPRESS
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config_value = getattr(args, "config_sub", None) or args.config
    config_path = Path(config_value).expanduser().resolve()
    if not config_path.exists():
        parser.error(f"配置文件不存在: {config_path}")
    command = args.command or "run"
    try:
        if command == "generate":
            command_generate(config_path, args.output)
        elif command == "analyze":
            command_analyze(config_path, args.input, args.output_dir)
        elif command == "run":
            command_run(config_path, args.output_dir)
        elif command == "selfcheck":
            return command_selfcheck(config_path)
        else:
            parser.error(f"未知命令: {command}")
    except (ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
