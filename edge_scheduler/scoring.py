"""Explainable node scoring and execution-rate estimation."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

WEIGHTS = np.asarray([0.35, 0.28, 0.17, 0.20], dtype=float)
COMPONENT_NAMES = (
    "load",
    "history",
    "network",
    "cpu_capacity",
)
MISSING_LOAD_DEFAULT = 0.80
HISTORY_DEFAULTS = {
    "route_lookup": 4.20,
    "tile_scan": 4.80,
}
MAX_SCORING_LATENCY_MS = 160.0
SCORING_FORMULA = (
    "score = 0.35*(1-load) + 0.28*history_speed + "
    "0.17*(1-latency/160) + 0.20*(free_slots/total_slots) - penalties"
)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return float(min(high, max(low, value)))


def node_is_available(node_state: dict[str, Any], now: float) -> bool:
    spec = node_state["spec"]
    return bool(
        node_state.get("joined", False)
        and node_state.get("online", False)
        and now >= float(spec.get("joined_at", 0))
    )


def remaining_slots(node_state: dict[str, Any]) -> int:
    spec = node_state["spec"]
    return max(0, int(spec["cpu_slots"]) - int(node_state.get("reserved_slots", 0)))


def remaining_memory(node_state: dict[str, Any]) -> float:
    spec = node_state["spec"]
    return max(
        0.0,
        float(spec["memory_mb"]) - float(node_state.get("reserved_memory_mb", 0.0)),
    )


def effective_load(node_state: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    spec = node_state["spec"]
    samples = list(node_state.get("load_window", []))[-5:]
    missing = bool(spec.get("sensor_missing")) or not samples
    if missing:
        load = MISSING_LOAD_DEFAULT
        return load, {
            "load_missing": True,
            "load_window": samples,
            "load_mean": None,
            "load_std": None,
            "load_peak": None,
            "load_default": MISSING_LOAD_DEFAULT,
        }
    values = np.asarray(samples, dtype=float)
    mean = float(np.mean(values))
    std = float(np.std(values))
    peak = float(np.max(values))
    burst = max(0.0, peak - mean)
    load = _clamp(mean + 0.35 * std + 0.10 * burst)
    return load, {
        "load_missing": False,
        "load_window": [round(float(item), 6) for item in samples],
        "load_mean": round(mean, 6),
        "load_std": round(std, 6),
        "load_peak": round(peak, 6),
        "load_default": None,
    }


def history_metrics(
    node_state: dict[str, Any],
    kind: str,
) -> tuple[float, bool, dict[str, Any]]:
    spec = node_state["spec"]
    history = spec.get("history", {}).get(kind, {})
    samples = int(history.get("samples", 0) or 0)
    avg_ticks = float(history.get("avg_ticks", 0.0) or 0.0)
    degraded = samples <= 0 or not math.isfinite(avg_ticks) or avg_ticks <= 0.0
    fallback = HISTORY_DEFAULTS.get(kind, 4.80)
    used = fallback if degraded else avg_ticks
    return (
        used,
        degraded,
        {
            "history_avg_ticks": avg_ticks,
            "history_p95_ticks": float(history.get("p95_ticks", 0.0) or 0.0),
            "history_samples": samples,
            "history_degraded": degraded,
            "history_default_ticks": fallback if degraded else None,
            "history_used_ticks": used,
        },
    )


def candidate_score(
    node_state: dict[str, Any],
    job: dict[str, Any],
    now: float,
) -> dict[str, Any]:
    """Return a deterministic, fully decomposed candidate score."""

    spec = node_state["spec"]
    load, load_detail = effective_load(node_state)
    history_ticks, history_degraded, history_detail = history_metrics(
        node_state, str(job.get("kind", "tile_scan"))
    )
    latency = float(node_state.get("current_latency_ms", spec["center_latency_ms"]))
    free = remaining_slots(node_state)
    total = max(1, int(spec["cpu_slots"]))

    raw = np.asarray(
        [
            1.0 - load,
            _clamp((6.5 - history_ticks) / 4.5),
            _clamp(1.0 - latency / MAX_SCORING_LATENCY_MS),
            _clamp(free / total),
        ],
        dtype=float,
    )
    contributions = raw * WEIGHTS
    load_penalty = 0.08 if load_detail["load_missing"] else 0.0
    history_penalty = 0.09 if history_degraded else 0.0
    penalties = np.asarray([load_penalty, history_penalty, 0.0, 0.0], dtype=float)
    penalty_total = float(np.sum(penalties))
    score = _clamp(float(np.sum(contributions)) - penalty_total)

    breakdown = {
        "formula": SCORING_FORMULA,
        "weights": {
            name: float(weight) for name, weight in zip(COMPONENT_NAMES, WEIGHTS)
        },
        "raw": {
            name: round(float(value), 6) for name, value in zip(COMPONENT_NAMES, raw)
        },
        "contributions": {
            name: round(float(value), 6)
            for name, value in zip(COMPONENT_NAMES, contributions)
        },
        "penalties": {
            "missing_load": load_penalty,
            "missing_or_zero_history": history_penalty,
            "total": round(penalty_total, 6),
        },
        "load": {**load_detail, "effective_load": round(load, 6)},
        "history": history_detail,
        "network": {
            "latency_ms": round(latency, 6),
            "max_scoring_latency_ms": MAX_SCORING_LATENCY_MS,
        },
        "capacity": {
            "remaining_cpu_slots": free,
            "total_cpu_slots": total,
            "free_ratio": round(free / total, 6),
        },
        "score_before_clamp": round(float(np.sum(contributions) - penalty_total), 6),
        "degraded": bool(load_detail["load_missing"] or history_degraded),
    }
    return {
        "node_id": spec["id"],
        "region": spec["region"],
        "score": round(score, 6),
        "available": node_is_available(node_state, now) and free > 0,
        "breakdown": breakdown,
    }


def score_ranking(
    nodes: dict[str, dict[str, Any]],
    job: dict[str, Any],
    now: float,
    *,
    require_slot: bool = False,
    require_memory_mb: float = 0.0,
    exclude_node_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Rank all region candidates, including degraded candidates."""

    excluded = exclude_node_ids or set()
    candidates: list[dict[str, Any]] = []
    for node_id in sorted(nodes):
        node = nodes[node_id]
        if node["spec"].get("region") != job.get("region"):
            continue
        if node_id in excluded or not node_is_available(node, now):
            continue
        if (
            "kind_permissions" in node["spec"]
            and job.get("kind") not in node["spec"]["kind_permissions"]
        ):
            continue
        if require_slot and remaining_slots(node) < 1:
            continue
        if require_memory_mb > remaining_memory(node) + 1e-9:
            continue
        candidates.append(candidate_score(node, job, now))
    candidates.sort(key=lambda item: (-item["score"], item["node_id"]))
    for rank, candidate in enumerate(candidates, start=1):
        candidate["rank"] = rank
    return candidates


def execution_rate_rows_per_tick(
    node_state: dict[str, Any],
    kind: str,
    reference_rows: int = 10_000,
) -> float:
    history_ticks, _, _ = history_metrics(node_state, kind)
    load, _ = effective_load(node_state)
    load_factor = max(0.10, 1.0 - 0.90 * load)
    return max(1.0, float(reference_rows) / history_ticks * load_factor)


def projected_shard_finish(
    shard: dict[str, Any],
    node_state: dict[str, Any],
    kind: str,
    now: float,
    reference_rows: int = 10_000,
) -> float | None:
    """Project a shard's finish using a five-tick progress window."""

    if not node_state.get("online", False):
        return None
    remaining = max(0.0, float(shard["rows_total"]) - float(shard["rows_done"]))
    if remaining <= 0.0:
        return now
    window = [float(value) for value in shard.get("progress_window", [])[-5:]]
    positive = [value for value in window if value > 0.0]
    if positive:
        rate = float(np.mean(positive))
    else:
        rate = execution_rate_rows_per_tick(node_state, kind, reference_rows)
    if rate <= 0.0 or not math.isfinite(rate):
        return None
    return now + remaining / rate
