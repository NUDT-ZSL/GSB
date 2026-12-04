"""Clock bias estimation from reference RTT anchor exchanges."""

from __future__ import annotations

import math
import statistics
from typing import Any


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    position = (len(ordered) - 1) * percentile / 100.0
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(ordered[lower])
    fraction = position - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction


def _round_half_up(value: float) -> int:
    return int(math.floor(value + 0.5))


def estimate_device_bias(
    device_id: str,
    anchors: list[dict[str, Any]],
    confidence_rules: dict[str, Any],
) -> dict[str, Any]:
    device_anchors = [anchor for anchor in anchors if anchor["device_id"] == device_id]
    offset_samples: list[float] = []
    rtt_samples: list[int] = []
    reference_times: list[int] = []

    for anchor in device_anchors:
        offset_sample = (
            (anchor["device_send_ms"] - anchor["reference_receive_ms"])
            + (anchor["device_receive_ms"] - anchor["reference_send_ms"])
        ) / 2.0
        offset_samples.append(offset_sample)
        rtt_samples.append(int(anchor["rtt_ms"]))
        reference_times.append(int(anchor["reference_time_ms"]))

    if not offset_samples:
        return {
            "device_id": device_id,
            "anchor_count": 0,
            "offset_samples_ms": [],
            "rtt_samples_ms": [],
            "median_offset_ms": None,
            "point_bias_ms": 0,
            "uncertainty_half_width_ms": 100000,
            "interval_low_ms": -100000,
            "interval_high_ms": 100000,
            "confidence": "low",
            "confidence_reasons": ["no_reference_anchor"],
            "estimator": "unavailable_fallback_original_timestamp",
            "bias_estimate_id": f"BIAS-{device_id}",
            "source": "missing_anchor_fallback",
        }

    median_offset = float(statistics.median(offset_samples))
    best_index = min(range(len(device_anchors)), key=lambda index: (rtt_samples[index], index))
    best_rtt_offset = float(offset_samples[best_index])
    best_anchor = device_anchors[best_index]
    point_bias = _round_half_up(best_rtt_offset)
    median_rtt = float(statistics.median(rtt_samples))
    p90_rtt = _percentile([float(value) for value in rtt_samples], 90)
    max_rtt = max(rtt_samples)
    q1 = _percentile(offset_samples, 25)
    q3 = _percentile(offset_samples, 75)
    offset_iqr = q3 - q1
    mad = float(statistics.median([abs(value - median_offset) for value in offset_samples]))
    max_offset_deviation = max(abs(value - median_offset) for value in offset_samples)
    anchor_span_ms = max(reference_times) - min(reference_times)

    rtt_bound_ms = math.ceil(max_rtt / 2.0)
    sparse_penalty_ms = max(0, int(confidence_rules["min_anchors_high"]) - len(device_anchors)) * 25
    drift_margin_ms = max(5, math.ceil(anchor_span_ms / 1_000_000.0 * 8.0))
    uncertainty_half_width = math.ceil(
        max_offset_deviation
        + rtt_bound_ms
        + sparse_penalty_ms
        + drift_margin_ms
        + 1
    )

    reasons: list[str] = []
    if len(device_anchors) < int(confidence_rules["min_anchors_high"]):
        reasons.append(
            f"anchor_count {len(device_anchors)} below "
            f"{confidence_rules['min_anchors_high']}"
        )
    if median_rtt > float(confidence_rules["max_median_rtt_ms"]):
        reasons.append(f"median_rtt_ms {median_rtt:.1f} exceeds threshold")
    if offset_iqr > float(confidence_rules["max_offset_iqr_ms"]):
        reasons.append(f"offset_iqr_ms {offset_iqr:.1f} exceeds threshold")
    if mad > float(confidence_rules["max_mad_ms"]):
        reasons.append(f"offset_mad_ms {mad:.1f} exceeds threshold")
    if uncertainty_half_width > int(confidence_rules["max_uncertainty_half_width_ms"]):
        reasons.append(
            f"uncertainty_half_width_ms {uncertainty_half_width} exceeds threshold"
        )

    confidence = "low" if reasons else "high"
    return {
        "device_id": device_id,
        "bias_estimate_id": f"BIAS-{device_id}",
        "anchor_count": len(device_anchors),
        "offset_samples_ms": [round(value, 3) for value in offset_samples],
        "rtt_samples_ms": rtt_samples,
        "median_offset_ms": round(median_offset, 3),
        "selected_anchor_id": best_anchor.get("anchor_id"),
        "selected_min_rtt_offset_ms": round(best_rtt_offset, 3),
        "point_bias_ms": point_bias,
        "median_rtt_ms": round(median_rtt, 2),
        "p90_rtt_ms": round(p90_rtt, 2),
        "max_rtt_ms": max_rtt,
        "offset_iqr_ms": round(offset_iqr, 3),
        "offset_mad_ms": round(mad, 3),
        "max_offset_deviation_ms": round(max_offset_deviation, 3),
        "anchor_time_span_ms": anchor_span_ms,
        "rtt_asymmetry_bound_ms": rtt_bound_ms,
        "sparse_anchor_penalty_ms": sparse_penalty_ms,
        "drift_margin_ms": drift_margin_ms,
        "uncertainty_half_width_ms": uncertainty_half_width,
        "interval_low_ms": point_bias - uncertainty_half_width,
        "interval_high_ms": point_bias + uncertainty_half_width,
        "confidence": confidence,
        "confidence_reasons": reasons,
        "estimator": "minimum_RTT_clock_filter_with_conservative_RTT_spread_interval",
        "source": "clock_anchor_estimation",
    }


def estimate_all_devices(
    devices: list[dict[str, Any]],
    anchors: list[dict[str, Any]],
    params: dict[str, Any],
) -> list[dict[str, Any]]:
    rules = params.get("confidence_rules", {})
    return [
        estimate_device_bias(device["device_id"], anchors, rules)
        for device in devices
    ]


def make_revised_estimate(
    baseline: dict[str, Any], revised_bias_ms: int, label: str
) -> dict[str, Any]:
    revised = dict(baseline)
    uncertainty = int(baseline["uncertainty_half_width_ms"])
    revised.update(
        {
            "point_bias_ms": int(revised_bias_ms),
            "interval_low_ms": int(revised_bias_ms) - uncertainty,
            "interval_high_ms": int(revised_bias_ms) + uncertainty,
            "confidence": "high",
            "confidence_reasons": [f"manual revision: {label}"],
            "estimator": "manual_bias_revision_override",
            "source": "manual_revision",
            "revision_label": label,
            "baseline_point_bias_ms": baseline["point_bias_ms"],
        }
    )
    return revised
