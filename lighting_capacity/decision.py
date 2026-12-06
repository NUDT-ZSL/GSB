"""Headroom calculation, scaling trigger and change-window adjudication."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Sequence

from .constants import DIMENSION_META, DIMENSIONS
from .utils import format_datetime, parse_datetime, rounded


def _threshold_for(config: dict[str, Any], dimension: str) -> float:
    threshold = config["thresholds"]["headroom_trigger_pct"]
    if isinstance(threshold, dict):
        return float(threshold.get(dimension, threshold.get("default", 25.0)))
    return float(threshold)


def _current_snapshot(
    series: Sequence[dict[str, Any]], current_time: datetime
) -> dict[str, Any]:
    candidates = [
        row
        for row in series
        if not row["is_gap"] and parse_datetime(row["minute_start"]) <= current_time
    ]
    if not candidates:
        return {
            "available": False,
            "minute_start": None,
            "staleness_minutes": None,
        }
    latest = max(candidates, key=lambda row: parse_datetime(row["minute_start"]))
    latest_time = parse_datetime(latest["minute_start"])
    return {
        "available": True,
        "minute_start": latest["minute_start"],
        "staleness_minutes": int((current_time - latest_time).total_seconds() // 60),
        **{key: latest.get(key) for key in (
            "connection_count",
            "report_count",
            "command_count",
            "processing_latency_ms",
            "error_rate",
        )},
    }


def _window_for_dimension(
    config: dict[str, Any], dimension: str, current_time: datetime
) -> dict[str, Any]:
    windows = config.get("change_windows", [])
    if not windows:
        return {
            "allowed": True,
            "window_name": "unrestricted",
            "remaining_minutes": None,
            "reason": "no change window restriction configured",
        }
    considered: list[dict[str, Any]] = []
    for window in windows:
        dimensions = window.get("dimensions")
        if dimensions and dimension not in dimensions:
            continue
        start = parse_datetime(window["start"])
        end = parse_datetime(window["end"])
        minimum_lead = int(window.get("min_lead_minutes", 0))
        remaining = int((end - current_time).total_seconds() // 60)
        inside = start <= current_time <= end
        lead_ok = remaining >= minimum_lead
        considered.append(
            {
                "window_name": window.get("name", "unnamed-window"),
                "start": window["start"],
                "end": window["end"],
                "minimum_lead_minutes": minimum_lead,
                "remaining_minutes": remaining,
                "inside": inside,
                "lead_ok": lead_ok,
                "allowed": bool(inside and lead_ok),
            }
        )
    allowed_windows = [item for item in considered if item["allowed"]]
    if allowed_windows:
        selected = max(allowed_windows, key=lambda item: item["remaining_minutes"])
        return {
            "allowed": True,
            "window_name": selected["window_name"],
            "remaining_minutes": selected["remaining_minutes"],
            "reason": "current time is inside an allowed window with sufficient lead time",
            "evaluated_windows": considered,
        }
    reasons = []
    for item in considered:
        if not item["inside"]:
            reasons.append(f"{item['window_name']}: current time outside window")
        elif not item["lead_ok"]:
            reasons.append(
                f"{item['window_name']}: remaining {item['remaining_minutes']} min "
                f"< required lead {item['minimum_lead_minutes']} min"
            )
    return {
        "allowed": False,
        "window_name": None,
        "remaining_minutes": max(
            [item["remaining_minutes"] for item in considered], default=None
        ),
        "reason": "; ".join(reasons) if reasons else "no applicable change window",
        "evaluated_windows": considered,
    }


def _candidate_replicas(
    *,
    load: float,
    current_replicas: int,
    capacity_per_replica: float,
    target_headroom_pct: float,
    max_replicas: int,
) -> dict[str, Any]:
    if capacity_per_replica <= 0:
        raise ValueError("capacity_per_replica must be positive")
    target_fraction = max(0.0, min(0.99, target_headroom_pct / 100.0))
    required_capacity = max(0.0, load) / (1.0 - target_fraction)
    raw_candidate = max(current_replicas, int(math.ceil(required_capacity / capacity_per_replica)))
    capped = min(raw_candidate, max_replicas)
    return {
        "required_capacity": rounded(required_capacity),
        "capacity_per_replica": rounded(capacity_per_replica),
        "raw_candidate_replicas": raw_candidate,
        "candidate_replicas": capped,
        "max_replicas": max_replicas,
        "capped_by_max_replicas": raw_candidate > max_replicas,
    }


def decide_capacity(
    *,
    config: dict[str, Any],
    capacity_result: dict[str, Any],
    series: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    current_time = parse_datetime(config["window"]["current_time"])
    snapshot = _current_snapshot(series, current_time)
    max_staleness = int(
        config.get("thresholds", {}).get("max_snapshot_staleness_minutes", 10)
    )
    snapshot_fresh = (
        snapshot.get("staleness_minutes") is not None
        and snapshot["staleness_minutes"] <= max_staleness
    )
    instance = config["instance_spec"]
    current_replicas = int(instance["current_replicas"])
    max_replicas = int(instance.get("max_replicas", current_replicas))
    target_headroom = float(config["thresholds"]["target_headroom_pct"])

    decisions: list[dict[str, Any]] = []
    threshold_vetoes: list[dict[str, Any]] = []
    window_vetoes: list[dict[str, Any]] = []
    low_confidence_withholds: list[dict[str, Any]] = []

    for dimension_result in capacity_result["dimensions"]:
        dimension = dimension_result["dimension"]
        label = DIMENSION_META[dimension]["label_zh"]
        load_key = DIMENSION_META[dimension]["load_key"]
        confidence = dimension_result["confidence"]["label"]
        saturation_value = dimension_result["saturation_point"]["estimate"]
        saturation = float(saturation_value) if saturation_value is not None else None
        threshold = _threshold_for(config, dimension)
        load = float(snapshot.get(load_key)) if snapshot.get(load_key) is not None else None
        headroom = (
            (saturation - load) / saturation * 100.0
            if load is not None and saturation is not None and saturation > 0
            else None
        )
        triggered = headroom is not None and headroom <= threshold
        window = _window_for_dimension(config, dimension, current_time)
        candidate = (
            _candidate_replicas(
                load=load if load is not None else 0.0,
                current_replicas=current_replicas,
                capacity_per_replica=float(instance["capacity_per_replica"][dimension]),
                target_headroom_pct=target_headroom,
                max_replicas=max_replicas,
            )
            if load is not None and saturation is not None
            else None
        )

        decision_id = f"decision-{dimension.replace('_', '-')}"
        primary_curve = f"curve-{dimension.replace('_', '-')}-latency-ms"
        basis = {
            "saturation_point_source": "fitted_saturation_point",
            "primary_curve_id": primary_curve,
            "secondary_curve_id": f"curve-{dimension.replace('_', '-')}-error-rate",
            "current_minute": snapshot.get("minute_start"),
            "snapshot_staleness_minutes": snapshot.get("staleness_minutes"),
            "snapshot_fresh": snapshot_fresh,
            "current_load": rounded(load) if load is not None else None,
            "load_unit": DIMENSION_META[dimension]["unit"],
            "saturation_point": rounded(saturation) if saturation is not None else None,
            "headroom_pct": rounded(headroom) if headroom is not None else None,
            "headroom_trigger_pct": rounded(threshold),
            "trigger_formula": "scale when headroom_pct <= headroom_trigger_pct",
            "current_replicas": current_replicas,
            "target_headroom_pct": rounded(target_headroom),
            "instance_capacity_per_replica": rounded(
                float(instance["capacity_per_replica"][dimension])
            ),
        }

        decision: dict[str, Any] = {
            "decision_id": decision_id,
            "dimension": dimension,
            "dimension_label_zh": label,
            "triggered": bool(triggered),
            "confidence": confidence,
            "status": "pending",
            "status_label_zh": "待处理",
            "suggested_replicas": None,
            "basis": basis,
            "change_window": window,
            "candidate_plan": candidate,
            "trigger_unknown": saturation is None,
            "reason": "",
        }

        if not snapshot["available"] or load is None:
            decision["status"] = "hold_no_current_load"
            decision["status_label_zh"] = "缺少当前负载，暂缓"
            decision["reason"] = "no valid current-minute load snapshot is available"
        elif not snapshot_fresh:
            decision["status"] = "hold_stale_snapshot"
            decision["status_label_zh"] = "当前快照过期，暂缓"
            decision["reason"] = (
                f"latest snapshot is {snapshot['staleness_minutes']} min old; "
                f"maximum allowed staleness is {max_staleness} min"
            )
        elif saturation is None or headroom is None:
            decision["status"] = "hold_insufficient_curve"
            decision["status_label_zh"] = "曲线不可拟合，暂缓"
            decision["reason"] = "saturation point could not be estimated from available data"
        elif confidence == "low" and triggered:
            decision["status"] = "hold_low_confidence"
            decision["status_label_zh"] = "低置信，暂不下发副本数"
            decision["reason"] = (
                "dimension is low confidence because a candidate knee gap was detected; "
                "suggested replicas are intentionally withheld"
            )
            decision["candidate_plan"] = None
            low_confidence_withholds.append(
                {
                    "decision_id": decision_id,
                    "dimension": dimension,
                    "reason": "low confidence",
                    "gap_minutes_near_knee": dimension_result["confidence"][
                        "gap_minutes_near_knee"
                    ],
                }
            )
        elif not triggered:
            decision["status"] = "no_expansion"
            decision["status_label_zh"] = "余量充足，不扩容"
            decision["reason"] = (
                f"headroom {headroom:.2f}% is above trigger threshold {threshold:.2f}%"
            )
            decision["candidate_plan"] = candidate
            threshold_vetoes.append(
                {
                    "decision_id": decision_id,
                    "dimension": dimension,
                    "veto_reason": "headroom_threshold_not_crossed",
                    "headroom_pct": rounded(headroom),
                    "threshold_pct": rounded(threshold),
                    "candidate_replicas": (
                        candidate["candidate_replicas"] if candidate is not None else None
                    ),
                }
            )
        elif not window["allowed"]:
            decision["status"] = "vetoed_change_window"
            decision["status_label_zh"] = "变更窗口不允许，扩容方案被否决"
            decision["reason"] = window["reason"]
            decision["candidate_plan"] = candidate
            window_vetoes.append(
                {
                    "decision_id": decision_id,
                    "dimension": dimension,
                    "veto_reason": "change_window_not_allowed",
                    "candidate_replicas": candidate["candidate_replicas"],
                    "window_reason": window["reason"],
                    "remaining_minutes": window.get("remaining_minutes"),
                }
            )
        elif candidate is not None:
            decision["status"] = "approved_scale_out"
            decision["status_label_zh"] = "批准扩容"
            decision["suggested_replicas"] = candidate["candidate_replicas"]
            decision["reason"] = (
                f"headroom {headroom:.2f}% <= threshold {threshold:.2f}% and "
                f"change window '{window['window_name']}' is open"
            )
        decisions.append(decision)

    return {
        "schema_version": "1.0",
        "current_time": config["window"]["current_time"],
        "current_snapshot": snapshot,
        "decisions": decisions,
        "threshold_vetoes": threshold_vetoes,
        "window_vetoes": window_vetoes,
        "low_confidence_withholds": low_confidence_withholds,
        "summary": {
            "approved_expansions": [
                decision["decision_id"]
                for decision in decisions
                if decision["status"] == "approved_scale_out"
            ],
            "recommended_replica_max": max(
                [
                    decision["suggested_replicas"]
                    for decision in decisions
                    if decision["suggested_replicas"] is not None
                ],
                default=current_replicas,
            ),
            "withheld_dimensions": [
                decision["dimension"]
                for decision in decisions
                if decision["status"] == "hold_low_confidence"
            ],
        },
    }

