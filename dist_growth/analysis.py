"""Growth attribution, anomaly detection, event association, and actions."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .constants import DEFAULT_CONFIG, METRICS
from .loader import load_bundle, load_payloads
from .models import EventRecord, LoadIssue, LoadResult, Series, TelemetryPoint
from .util import is_int, is_number, median, quantile, read_json, round_float


def _deep_merge(base: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    merged = json.loads(json.dumps(base))
    for key, value in updates.items():
        if (
            key in merged
            and isinstance(merged[key], dict)
            and isinstance(value, dict)
        ):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


@dataclass
class AnalysisOptions:
    quantile: float = 0.75
    window_size: int = 5
    growth_threshold_ratio: float = 0.01
    event_pre_window_seconds: int = 900
    mad_scale: float = 1.4826
    zero_mad_variance_floor: float = 0.0
    priority_weights: dict[str, float] = field(
        default_factory=lambda: {
            "exhaustion": 0.5,
            "affected_metrics": 0.25,
            "event_strength": 0.25,
        }
    )
    priority_horizon_seconds: int = 3600
    event_type_weights: dict[str, float] = field(
        default_factory=lambda: {
            "chapter_release": 1.0,
            "reading_status": 0.5,
        }
    )
    event_strength_scale: float = 2.0
    metric_count_scale: float = 2.0
    action_policy: dict[str, Any] = field(
        default_factory=lambda: {
            "event_linked_action": "cleanup",
            "unlinked_action": "expand",
            "expansion_ratio": 0.1,
        }
    )

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any] | None = None) -> "AnalysisOptions":
        merged = _deep_merge(DEFAULT_CONFIG, mapping or {})
        priority = merged.get("priority", {})
        options = cls(
            quantile=float(merged["quantile"]),
            window_size=int(merged["window_size"]),
            growth_threshold_ratio=float(merged["growth_threshold_ratio"]),
            event_pre_window_seconds=int(merged["event_pre_window_seconds"]),
            mad_scale=float(merged["mad_scale"]),
            zero_mad_variance_floor=float(merged["zero_mad_variance_floor"]),
            priority_weights={
                str(key): float(value)
                for key, value in priority.get("weights", {}).items()
            },
            priority_horizon_seconds=int(priority["horizon_seconds"]),
            event_type_weights={
                str(key): float(value)
                for key, value in priority.get("event_type_weights", {}).items()
            },
            event_strength_scale=float(priority["event_strength_scale"]),
            metric_count_scale=float(priority["metric_count_scale"]),
            action_policy=dict(priority.get("action_policy", {})),
        )
        options.validate()
        return options

    def validate(self) -> None:
        if not 0.0 <= self.quantile <= 1.0:
            raise ValueError("quantile must be between 0 and 1")
        if isinstance(self.window_size, bool) or not isinstance(self.window_size, int):
            raise ValueError("window_size must be an integer")
        if self.window_size < 1:
            raise ValueError("window_size must be at least 1")
        if self.growth_threshold_ratio < 0:
            raise ValueError("growth_threshold_ratio must be non-negative")
        if self.event_pre_window_seconds < 0:
            raise ValueError("event_pre_window_seconds must be non-negative")
        if self.mad_scale <= 0:
            raise ValueError("mad_scale must be positive")
        if self.zero_mad_variance_floor < 0:
            raise ValueError("zero_mad_variance_floor must be non-negative")
        if self.priority_horizon_seconds <= 0:
            raise ValueError("priority horizon_seconds must be positive")
        if self.event_strength_scale <= 0:
            raise ValueError("event_strength_scale must be positive")
        if self.metric_count_scale <= 0:
            raise ValueError("metric_count_scale must be positive")
        expected_weights = {"exhaustion", "affected_metrics", "event_strength"}
        if set(self.priority_weights) != expected_weights:
            raise ValueError(
                "priority weights must contain exactly "
                f"{sorted(expected_weights)}"
            )
        if any(
            not math.isfinite(value) or value < 0
            for value in self.priority_weights.values()
        ):
            raise ValueError("priority weights must be finite and non-negative")
        if sum(self.priority_weights.values()) <= 0:
            raise ValueError("priority weights must have a positive sum")
        if any(
            not math.isfinite(value) or value < 0
            for value in self.event_type_weights.values()
        ):
            raise ValueError("event type weights must be finite and non-negative")
        if self.action_policy.get("event_linked_action") not in {"cleanup", "expand"}:
            raise ValueError(
                "action_policy.event_linked_action must be cleanup or expand"
            )
        if self.action_policy.get("unlinked_action") not in {"cleanup", "expand"}:
            raise ValueError(
                "action_policy.unlinked_action must be cleanup or expand"
            )
        expansion_ratio = self.action_policy.get("expansion_ratio", 0.1)
        if not is_number(expansion_ratio) or float(expansion_ratio) < 0:
            raise ValueError(
                "action_policy.expansion_ratio must be finite and non-negative"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "quantile": self.quantile,
            "window_size": self.window_size,
            "growth_threshold_ratio": self.growth_threshold_ratio,
            "event_pre_window_seconds": self.event_pre_window_seconds,
            "mad_scale": self.mad_scale,
            "zero_mad_variance_floor": self.zero_mad_variance_floor,
            "priority": {
                "weights": dict(self.priority_weights),
                "horizon_seconds": self.priority_horizon_seconds,
                "event_type_weights": dict(self.event_type_weights),
                "event_strength_scale": self.event_strength_scale,
                "metric_count_scale": self.metric_count_scale,
                "action_policy": dict(self.action_policy),
            },
            "rules": {
                "quantile_method": "linear interpolation over trailing window",
                "slope_formula": (
                    "median(first differences of quantile curve) / "
                    "median(adjacent sample interval)"
                ),
                "growth_evidence": (
                    "contiguous positive raw increments; cumulative increase "
                    "must be strictly greater than quota * growth_threshold_ratio"
                ),
                "anomaly_comparison": (
                    "deviation_z strictly greater than role deviation_threshold; "
                    "equality is not anomalous"
                ),
                "event_window": (
                    "[evidence_start - event_pre_window_seconds, evidence_end], "
                    "both endpoints inclusive"
                ),
                "stable_action_sort": "priority descending, then instance_id ascending",
            },
        }


def _quantile_curve(
    points: list[TelemetryPoint],
    probability: float,
    window_size: int,
) -> list[dict[str, Any]]:
    curve: list[dict[str, Any]] = []
    for index, point in enumerate(points):
        start = max(0, index - window_size + 1)
        window_values = [item.value for item in points[start : index + 1]]
        curve.append(
            {
                "timestamp": point.timestamp,
                "value": round_float(quantile(window_values, probability), 12),
                "window_start_timestamp": points[start].timestamp,
                "window_point_count": len(window_values),
            }
        )
    return curve


def _growth_evidence(
    points: list[TelemetryPoint],
    quota: int | None,
    options: AnalysisOptions,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if quota is None:
        return [], {
            "available": False,
            "reason": "missing role quota",
            "threshold": None,
            "boundary_rule": "strictly greater than quota * growth_threshold_ratio",
        }
    threshold = float(quota) * options.growth_threshold_ratio
    intervals: list[dict[str, Any]] = []

    index = 1
    while index < len(points):
        if points[index].value <= points[index - 1].value:
            index += 1
            continue
        start_index = index - 1
        cumulative: int | None = None
        threshold_crossed_at: int | None = None
        while index < len(points) and points[index].value > points[index - 1].value:
            if cumulative is None:
                cumulative = 0
            cumulative += points[index].value - points[index - 1].value
            if threshold_crossed_at is None and cumulative > threshold:
                threshold_crossed_at = points[index].timestamp
            index += 1
        end_index = index - 1
        if cumulative is not None and cumulative > threshold:
            intervals.append(
                {
                    "start_timestamp": points[start_index].timestamp,
                    "end_timestamp": points[end_index].timestamp,
                    "start_value": points[start_index].value,
                    "end_value": points[end_index].value,
                    "cumulative_increase": cumulative,
                    "threshold": round_float(threshold, 9),
                    "threshold_crossed_at": threshold_crossed_at,
                    "boundary_rule": (
                        "cumulative_increase strictly greater than threshold"
                    ),
                }
            )
    return intervals, {
        "available": True,
        "reason": (
            "one or more contiguous positive-increment runs exceeded the quota "
            "threshold"
            if intervals
            else "no contiguous positive-increment run exceeded the quota threshold"
        ),
        "threshold": round_float(threshold, 9),
        "boundary_rule": "strictly greater than quota * growth_threshold_ratio",
    }


def _estimate_slope(
    series: Series,
    options: AnalysisOptions,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    points = series.sorted_points
    curve = _quantile_curve(points, options.quantile, options.window_size)
    deltas: list[float] = []
    intervals: list[int] = []
    raw_deltas: list[float] = []
    raw_intervals: list[int] = []
    for index in range(1, len(points)):
        delta_time = points[index].timestamp - points[index - 1].timestamp
        if delta_time <= 0:
            continue
        deltas.append(float(curve[index]["value"]) - float(curve[index - 1]["value"]))
        intervals.append(delta_time)
        raw_deltas.append(
            float(points[index].value) - float(points[index - 1].value)
        )
        raw_intervals.append(delta_time)

    if not deltas:
        robust_slope = 0.0
        median_quantile_delta = 0.0
        median_interval = 1.0
        raw_median_slope = 0.0
        point_state = "insufficient_points"
    else:
        median_quantile_delta = median(deltas)
        median_interval = median(intervals)
        robust_slope = median_quantile_delta / median_interval
        raw_median_delta = median(raw_deltas)
        raw_median_interval = median(raw_intervals)
        raw_median_slope = raw_median_delta / raw_median_interval
        point_state = "ok"

    evidence, evidence_metadata = _growth_evidence(
        points, series.quota, options
    )
    current = points[-1] if points else None
    record = {
        "instance_id": series.instance_id,
        "role": series.role,
        "metric": series.metric,
        "quota": series.quota,
        "deviation_threshold": series.deviation_threshold,
        "point_count": len(points),
        "first_timestamp": points[0].timestamp if points else None,
        "last_timestamp": current.timestamp if current else None,
        "current_value": current.value if current else None,
        "quantile": options.quantile,
        "window_size": options.window_size,
        "robust_slope": round_float(robust_slope, 12),
        "slope": round_float(robust_slope, 12),
        "slope_per_second": round_float(robust_slope, 12),
        "median_quantile_delta": round_float(median_quantile_delta, 12),
        "median_sample_interval_seconds": round_float(median_interval, 9),
        "raw_median_slope": round_float(raw_median_slope, 12),
        "calculation": {
            "state": point_state,
            "formula": (
                "median(quantile_curve[i]-quantile_curve[i-1]) / "
                "median(timestamp[i]-timestamp[i-1])"
            ),
            "depends_on": [
                "trailing-window quantile curve",
                "first differences of that curve",
                "median sample interval",
            ],
        },
        "quantile_curve": curve,
        "evidence_intervals": evidence,
        "evidence_metadata": evidence_metadata,
    }
    return record, evidence


def _analyze_baselines(
    slope_records: list[dict[str, Any]],
    options: AnalysisOptions,
) -> tuple[list[dict[str, Any]], list[dict[str, Any],], list[dict[str, Any]]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for record in slope_records:
        grouped.setdefault((record["role"], record["metric"]), []).append(record)

    baselines: list[dict[str, Any]] = []
    insufficient: list[dict[str, Any]] = []
    metric_anomalies: list[dict[str, Any]] = []

    for (role, metric), records in sorted(grouped.items()):
        values = [float(record["robust_slope"]) for record in records]
        count = len(records)
        threshold = records[0]["deviation_threshold"]
        baseline: dict[str, Any] = {
            "role": role,
            "metric": metric,
            "instance_count": count,
            "deviation_threshold": threshold,
            "threshold_comparison": (
                "anomalous iff deviation_z > threshold; equality is not anomalous"
            ),
            "mad_scale": options.mad_scale,
            "zero_mad_variance_floor": options.zero_mad_variance_floor,
        }
        if count < 3:
            baseline.update(
                {
                    "sample_sufficient": False,
                    "decision": "insufficient_samples",
                    "median_slope": None,
                    "mad": None,
                    "scaled_mad": None,
                    "anomaly_count": 0,
                }
            )
            baselines.append(baseline)
            insufficient.append(
                {
                    "role": role,
                    "metric": metric,
                    "instance_count": count,
                    "sample_insufficient": True,
                    "rule": "same-role metric baseline requires at least 3 instances",
                    "anomaly_decision_performed": False,
                }
            )
            continue

        baseline_slope = median(values)
        absolute_deviations = [abs(value - baseline_slope) for value in values]
        mad = median(absolute_deviations)
        scaled_mad = options.mad_scale * mad
        effective_scale = max(scaled_mad, options.zero_mad_variance_floor)
        baseline.update(
            {
                "sample_sufficient": True,
                "decision": "performed",
                "median_slope": round_float(baseline_slope, 12),
                "mad": round_float(mad, 12),
                "scaled_mad": round_float(scaled_mad, 12),
                "effective_scale": round_float(effective_scale, 12),
                "anomaly_count": 0,
            }
        )

        anomaly_records: list[dict[str, Any]] = []
        for record in records:
            slope = float(record["robust_slope"])
            delta = slope - baseline_slope
            deviation_multiple = (
                slope / baseline_slope if baseline_slope > 0 else None
            )
            if effective_scale > 0:
                deviation_z = delta / effective_scale
                zero_mad_rule = None
                is_anomaly = slope > baseline_slope and deviation_z > threshold
            elif delta > 0:
                deviation_z = None
                zero_mad_rule = (
                    "MAD=0 and effective scale=0; a strictly positive "
                    "deviation has infinite robust score and exceeds any finite "
                    "non-negative threshold"
                )
                is_anomaly = True
            else:
                deviation_z = 0.0
                zero_mad_rule = (
                    "MAD=0 and slope is at or below the role-metric median"
                )
                is_anomaly = False
            if not is_anomaly:
                continue
            anomaly_record = {
                "instance_id": record["instance_id"],
                "role": role,
                "metric": metric,
                "slope": round_float(slope, 12),
                "baseline_median_slope": round_float(baseline_slope, 12),
                "mad": round_float(mad, 12),
                "scaled_mad": round_float(scaled_mad, 12),
                "effective_scale": round_float(effective_scale, 12),
                "deviation": round_float(delta, 12),
                "deviation_z": round_float(deviation_z, 12),
                "deviation_multiple": round_float(deviation_multiple, 12),
                "threshold": threshold,
                "threshold_comparison": (
                    "strictly greater than; equality is not anomalous"
                ),
                "zero_mad_rule": zero_mad_rule,
                "quota": record["quota"],
                "evidence_intervals": record["evidence_intervals"],
                "current_value": record["current_value"],
                "current_timestamp": record["last_timestamp"],
                "quantile": record["quantile"],
                "window_size": record["window_size"],
            }
            anomaly_records.append(anomaly_record)
        baseline["anomaly_count"] = len(anomaly_records)
        baselines.append(baseline)
        metric_anomalies.extend(anomaly_records)

    return baselines, insufficient, metric_anomalies


def _build_instance_anomalies(
    metric_anomalies: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for record in metric_anomalies:
        grouped.setdefault((record["instance_id"], record["role"]), []).append(record)
    instances: list[dict[str, Any]] = []
    for (instance_id, role), records in sorted(grouped.items()):
        metrics = sorted(records, key=lambda item: item["metric"])
        max_deviation = max(
            (
                float(item["deviation_z"])
                for item in records
                if item["deviation_z"] is not None
            ),
            default=None,
        )
        instances.append(
            {
                "instance_id": instance_id,
                "role": role,
                "affected_metrics": metrics,
                "affected_metric_count": len(metrics),
                "affected_metric_names": [item["metric"] for item in metrics],
                "max_deviation_z": round_float(max_deviation, 12),
            }
        )
    return instances


def _event_matches(
    event: EventRecord,
    instance_id: str,
    interval: dict[str, Any],
    pre_window: int,
) -> bool:
    if instance_id not in event.instances:
        return False
    start = int(interval["start_timestamp"])
    end = int(interval["end_timestamp"])
    return start - pre_window <= event.logical_time <= end


def _associate_events(
    anomalies: list[dict[str, Any]],
    events: list[EventRecord],
    options: AnalysisOptions,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    associations: list[dict[str, Any]] = []
    isolated: list[dict[str, Any]] = []
    for anomaly in anomalies:
        metric_evidence = []
        matched_by_id: dict[str, dict[str, Any]] = {}
        for metric_record in anomaly["affected_metrics"]:
            intervals = list(metric_record["evidence_intervals"])
            metric_evidence.append(
                {
                    "metric": metric_record["metric"],
                    "evidence_intervals": intervals,
                }
            )
            for interval in intervals:
                for event in events:
                    if not _event_matches(
                        event,
                        anomaly["instance_id"],
                        interval,
                        options.event_pre_window_seconds,
                    ):
                        continue
                    relation = (
                        "inside_evidence"
                        if int(interval["start_timestamp"])
                        <= event.logical_time
                        <= int(interval["end_timestamp"])
                        else "pre_window"
                    )
                    event_entry = matched_by_id.setdefault(
                        event.event_id,
                        {
                            "event_id": event.event_id,
                            "event_type": event.event_type,
                            "original_event_type": event.original_event_type,
                            "event_time": event.logical_time,
                            "evidence_links": [],
                        },
                    )
                    event_entry["evidence_links"].append(
                        {
                            "metric": metric_record["metric"],
                            "evidence_start_timestamp": interval[
                                "start_timestamp"
                            ],
                            "evidence_end_timestamp": interval["end_timestamp"],
                            "relation": relation,
                            "seconds_relative_to_evidence_start": (
                                event.logical_time
                                - int(interval["start_timestamp"])
                            ),
                        }
                    )

        linked_events = sorted(
            matched_by_id.values(),
            key=lambda item: (item["event_time"], item["event_id"]),
        )
        if linked_events:
            associations.append(
                {
                    "instance_id": anomaly["instance_id"],
                    "role": anomaly["role"],
                    "affected_metrics": anomaly["affected_metric_names"],
                    "evidence_by_metric": metric_evidence,
                    "event_window_rule": (
                        "[start - "
                        f"{options.event_pre_window_seconds}, end], endpoints inclusive"
                    ),
                    "associated_event_count": len(linked_events),
                    "associated_events": linked_events,
                    "isolated_growth": False,
                }
            )
        else:
            isolated.append(
                {
                    "instance_id": anomaly["instance_id"],
                    "role": anomaly["role"],
                    "affected_metrics": anomaly["affected_metric_names"],
                    "evidence_by_metric": metric_evidence,
                    "reason": "no chapter_release or reading_status event matched the evidence window",
                    "isolated_growth": True,
                }
            )
    return associations, isolated


def _forecast(
    anomalies: list[dict[str, Any]],
    associations: list[dict[str, Any]],
    options: AnalysisOptions,
    slope_records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    linked_by_instance = {
        item["instance_id"]: item for item in associations
    }
    series_by_instance: dict[str, list[dict[str, Any]]] = {}
    for record in slope_records:
        series_by_instance.setdefault(record["instance_id"], []).append(record)
    forecasts: list[dict[str, Any]] = []
    for anomaly in anomalies:
        metric_forecasts: list[dict[str, Any]] = []
        affected_names = set(anomaly["affected_metric_names"])
        instance_series = sorted(
            series_by_instance.get(anomaly["instance_id"], []),
            key=lambda item: (
                item["metric"] not in affected_names,
                METRICS.index(item["metric"]) if item["metric"] in METRICS else 99,
            ),
        )
        for metric_record in instance_series:
            slope = float(
                metric_record.get("slope", metric_record.get("robust_slope", 0.0))
            )
            current_value = metric_record["current_value"]
            current_time = metric_record["last_timestamp"]
            quota = metric_record["quota"]
            scope = (
                "affected_metric"
                if metric_record["metric"] in affected_names
                else "instance_context"
            )
            if quota is None or current_value is None or current_time is None:
                metric_forecasts.append(
                    {
                        "metric": metric_record["metric"],
                        "scope": scope,
                        "growth_anomaly": scope == "affected_metric",
                        "status": "unavailable",
                        "reason": "missing current value, timestamp, or quota",
                        "slope_per_second": round_float(slope, 12),
                        "current_value": current_value,
                        "current_timestamp": current_time,
                        "quota": quota,
                    }
                )
                continue

            remaining = int(quota) - int(current_value)
            base = {
                "metric": metric_record["metric"],
                "scope": scope,
                "growth_anomaly": scope == "affected_metric",
                "slope_per_second": round_float(slope, 12),
                "current_value": int(current_value),
                "current_timestamp": int(current_time),
                "quota": int(quota),
                "remaining_capacity": remaining,
            }
            if slope <= 0:
                base.update(
                    {
                        "status": "never_exhausted",
                        "never_exhausted": True,
                        "predicted_exhaustion_time": None,
                        "seconds_until_exhaustion": None,
                        "basis": (
                            "robust slope is zero or negative; remaining capacity "
                            "does not decrease under the estimated trend"
                        ),
                    }
                )
            elif remaining <= 0:
                base.update(
                    {
                        "status": "at_or_over_quota",
                        "never_exhausted": False,
                        "predicted_exhaustion_time": int(current_time),
                        "seconds_until_exhaustion": 0,
                        "exact_seconds_until_exhaustion": 0.0,
                        "basis": (
                            "current value is at or above the quota; exhaustion "
                            "is assigned to the current sample timestamp"
                        ),
                    }
                )
            else:
                exact_seconds = remaining / slope
                seconds_until = int(math.ceil(exact_seconds))
                predicted = int(current_time) + seconds_until
                base.update(
                    {
                        "status": "projected",
                        "never_exhausted": False,
                        "predicted_exhaustion_time": predicted,
                        "seconds_until_exhaustion": seconds_until,
                        "exact_seconds_until_exhaustion": round_float(
                            exact_seconds, 12
                        ),
                        "basis": (
                            "predicted_time = current_timestamp + "
                            "ceil((quota - current_value) / robust_slope); "
                            "ceil maps the crossing to the next integer logical second"
                        ),
                    }
                )
            metric_forecasts.append(base)

        affected_forecasts = [
            item for item in metric_forecasts if item["scope"] == "affected_metric"
        ]
        continuing = [
            item
            for item in affected_forecasts
            if item["status"] in {"projected", "at_or_over_quota"}
        ]
        if continuing:
            earliest = min(
                continuing,
                key=lambda item: (
                    item["predicted_exhaustion_time"],
                    item["metric"],
                ),
            )
            earliest_time = earliest["predicted_exhaustion_time"]
            earliest_seconds = earliest["seconds_until_exhaustion"]
        else:
            earliest = None
            earliest_time = None
            earliest_seconds = None
        affected_never = [
            item
            for item in affected_forecasts
            if item["status"] == "never_exhausted"
        ]
        context_never = [
            item
            for item in metric_forecasts
            if item["scope"] == "instance_context"
            and item["status"] == "never_exhausted"
        ]
        forecasts.append(
            {
                "instance_id": anomaly["instance_id"],
                "role": anomaly["role"],
                "metrics": metric_forecasts,
                "affected_metric_forecasts": affected_forecasts,
                "earliest_predicted_exhaustion_time": earliest_time,
                "earliest_seconds_until_exhaustion": earliest_seconds,
                "earliest_metric": (
                    None if earliest is None else earliest["metric"]
                ),
                "any_never_exhausted": bool(affected_never),
                "any_affected_never_exhausted": bool(affected_never),
                "context_never_exhausted_metrics": [
                    item["metric"] for item in context_never
                ],
                "has_projected_exhaustion": earliest is not None,
                "linked_event_count": (
                    linked_by_instance.get(anomaly["instance_id"], {})
                    .get("associated_event_count", 0)
                ),
                "linked_events": (
                    linked_by_instance.get(anomaly["instance_id"], {})
                    .get("associated_events", [])
                ),
            }
        )
    return forecasts


def _instance_action(
    anomaly: dict[str, Any],
    forecast: dict[str, Any],
    association: dict[str, Any] | None,
    options: AnalysisOptions,
) -> dict[str, Any]:
    linked_count = 0 if association is None else int(
        association["associated_event_count"]
    )
    linked_events = [] if association is None else association["associated_events"]
    weighted_event_count = sum(
        float(options.event_type_weights.get(item["event_type"], 1.0))
        for item in linked_events
    )
    event_strength = weighted_event_count / (
        options.event_strength_scale + weighted_event_count
    )
    metric_score = min(
        1.0,
        float(anomaly["affected_metric_count"])
        / options.metric_count_scale,
    )
    if forecast["has_projected_exhaustion"]:
        seconds = max(
            0.0, float(forecast["earliest_seconds_until_exhaustion"])
        )
        exhaustion_urgency = options.priority_horizon_seconds / (
            options.priority_horizon_seconds + seconds
        )
    else:
        exhaustion_urgency = 0.0
    score = (
        options.priority_weights["exhaustion"] * exhaustion_urgency
        + options.priority_weights["affected_metrics"] * metric_score
        + options.priority_weights["event_strength"] * event_strength
    )

    action = (
        options.action_policy["event_linked_action"]
        if linked_events
        else options.action_policy["unlinked_action"]
    )
    quotas = [
        int(item["quota"])
        for item in anomaly["affected_metrics"]
        if item["quota"] is not None
    ]
    adjustment = 0
    target_quota = max(quotas) if quotas else None
    action_basis: list[str] = []
    if action == "expand" and quotas:
        expansion_ratio = float(
            options.action_policy.get("expansion_ratio", 0.1)
        )
        required_targets: list[int] = []
        for metric_record in anomaly["affected_metrics"]:
            quota = metric_record["quota"]
            current = metric_record["current_value"]
            slope = float(metric_record["slope"])
            if quota is None or current is None or slope <= 0:
                continue
            projected_horizon_value = float(current) + slope * (
                options.priority_horizon_seconds
            )
            reserve = float(quota) * expansion_ratio
            required_targets.append(
                int(math.ceil(projected_horizon_value + reserve))
            )
        if required_targets:
            target_quota = max(max(quotas), max(required_targets))
            adjustment = max(1, target_quota - max(quotas))
            action_basis.append(
                "target covers current + robust slope * priority horizon plus "
                f"{expansion_ratio:.1%} quota reserve"
            )
        else:
            adjustment = max(1, int(math.ceil(max(quotas) * expansion_ratio)))
            target_quota = max(quotas) + adjustment
            action_basis.append(
                "no positive-slope quota record; apply configured expansion reserve"
            )
    elif action == "cleanup":
        action_basis.append(
            "event-linked growth is treated as potentially reclaimable cache/session "
            "pressure; retain quota while cleaning first"
        )
    else:
        action_basis.append("configured action policy selected cleanup")

    return {
        "instance_id": anomaly["instance_id"],
        "role": anomaly["role"],
        "priority_score": round_float(score, 12),
        "priority_components": {
            "exhaustion_urgency": round_float(exhaustion_urgency, 12),
            "earliest_seconds_until_exhaustion": forecast[
                "earliest_seconds_until_exhaustion"
            ],
            "affected_metric_count": anomaly["affected_metric_count"],
            "affected_metrics_normalized": round_float(metric_score, 12),
            "associated_event_count": linked_count,
            "weighted_event_count": round_float(weighted_event_count, 12),
            "event_strength_normalized": round_float(event_strength, 12),
        },
        "weights": dict(options.priority_weights),
        "affected_metrics": anomaly["affected_metric_names"],
        "earliest_predicted_exhaustion_time": forecast[
            "earliest_predicted_exhaustion_time"
        ],
        "suggested_action": action,
        "current_quota": max(quotas) if quotas else None,
        "target_quota_adjustment": adjustment,
        "target_quota": target_quota,
        "action_basis": action_basis,
        "stable_sort_key": [
            -round_float(score, 12),
            anomaly["instance_id"],
        ],
    }


def _truth_error(message: str, path: str, **context: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "path": path,
        "code": "truth_validation_error",
        "message": message,
    }
    item.update(context)
    return item


def _validate_truth(
    truth: dict[str, Any],
    slope_records: list[dict[str, Any]],
    anomalies: list[dict[str, Any]],
    associations: list[dict[str, Any]],
    forecasts: list[dict[str, Any]],
    interval_seconds: int | None,
) -> dict[str, Any]:
    slope_index = {
        (item["instance_id"], item["metric"]): item for item in slope_records
    }
    anomaly_index = {
        (item["instance_id"], metric["metric"]): metric
        for item in anomalies
        for metric in item["affected_metrics"]
    }
    linked_index = {
        item["instance_id"]: item for item in associations
    }
    forecast_index = {
        item["instance_id"]: item for item in forecasts
    }

    known_growth = truth.get("known_growth", [])
    expected_anomalies = {
        (item.get("instance_id"), metric)
        for item in truth.get("expected_anomalies", [])
        for metric in item.get("metrics", [])
    }
    checks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    slope_absolute_tolerance = 1e-7
    slope_relative_tolerance = 1e-6
    exhaustion_tolerance = 1 if interval_seconds is None else max(1, interval_seconds)

    for entry in known_growth:
        instance_id = entry.get("instance_id")
        metric = entry.get("metric")
        path = f"truth.known_growth[{instance_id}.{metric}]"
        truth_slope = float(entry["true_slope_per_second"])
        truth_exhaustion = entry.get("true_exhaustion_time")
        record = slope_index.get((instance_id, metric))
        anomaly_record = anomaly_index.get((instance_id, metric))
        instance_anomaly = next(
            (
                item
                for item in anomalies
                if item["instance_id"] == instance_id
            ),
            None,
        )
        instance_forecast = forecast_index.get(instance_id)
        check: dict[str, Any] = {
            "instance_id": instance_id,
            "role": entry.get("role"),
            "metric": metric,
            "truth_slope_per_second": truth_slope,
            "estimated_slope_per_second": (
                None if record is None else record["robust_slope"]
            ),
            "truth_exhaustion_time": truth_exhaustion,
            "truth_event_linked": bool(entry.get("event_linked", False)),
            "expected_action": entry.get("expected_action"),
        }
        if record is None:
            errors.append(
                _truth_error(
                    "未找到对应的斜率记录",
                    path,
                    instance_id=instance_id,
                    metric=metric,
                )
            )
            check["slope_ok"] = False
        else:
            slope_error = abs(float(record["robust_slope"]) - truth_slope)
            relative_error = slope_error / max(abs(truth_slope), 1e-12)
            slope_ok = (
                slope_error <= slope_absolute_tolerance
                or relative_error <= slope_relative_tolerance
            )
            check.update(
                {
                    "slope_absolute_error": round_float(slope_error, 12),
                    "slope_relative_error": round_float(relative_error, 12),
                    "slope_ok": slope_ok,
                }
            )
            if not slope_ok:
                errors.append(
                    _truth_error(
                        "稳健斜率超出真值容差",
                        path,
                        instance_id=instance_id,
                        metric=metric,
                    )
                )

        anomaly_ok = anomaly_record is not None
        check["anomaly_ok"] = anomaly_ok
        if not anomaly_ok:
            errors.append(
                _truth_error(
                    "已知增长序列未被识别为异常",
                    path,
                    instance_id=instance_id,
                    metric=metric,
                )
            )

        linked = instance_id in linked_index
        expected_linked = bool(entry.get("event_linked", False))
        event_ok = linked == expected_linked
        check["observed_event_linked"] = linked
        check["event_link_ok"] = event_ok
        if not event_ok:
            errors.append(
                _truth_error(
                    "事件关联结果与真值不一致",
                    path,
                    instance_id=instance_id,
                    metric=metric,
                )
            )

        predicted_time = None
        if instance_forecast is not None:
            for metric_forecast in instance_forecast["metrics"]:
                if (
                    metric_forecast["metric"] == metric
                    and metric_forecast["status"]
                    in {"projected", "at_or_over_quota"}
                ):
                    predicted_time = metric_forecast[
                        "predicted_exhaustion_time"
                    ]
                    break
        check["predicted_exhaustion_time"] = predicted_time
        if truth_exhaustion is None:
            forecast_ok = predicted_time is None
        else:
            forecast_ok = (
                predicted_time is not None
                and abs(int(predicted_time) - int(truth_exhaustion))
                <= exhaustion_tolerance
            )
        check["forecast_ok"] = forecast_ok
        check["exhaustion_tolerance_seconds"] = exhaustion_tolerance
        if not forecast_ok:
            errors.append(
                _truth_error(
                    "容量耗尽预测时刻超出真值容差",
                    path,
                    instance_id=instance_id,
                    metric=metric,
                )
            )
        check["overall_ok"] = all(
            check.get(key, False)
            for key in (
                "slope_ok",
                "anomaly_ok",
                "event_link_ok",
                "forecast_ok",
            )
        )
        checks.append(check)

    normal_warmup_checks = []
    for entry in truth.get("normal_warmup", []):
        instance_id = entry.get("instance_id")
        metric = entry.get("metric")
        is_anomaly = (instance_id, metric) in anomaly_index
        ok = not is_anomaly
        warmup_check = {
            "instance_id": instance_id,
            "role": entry.get("role"),
            "metric": metric,
            "expected_anomaly": False,
            "observed_anomaly": is_anomaly,
            "check_ok": ok,
        }
        normal_warmup_checks.append(warmup_check)
        if not ok:
            errors.append(
                _truth_error(
                    "正常预热序列被误判为异常",
                    f"truth.normal_warmup[{instance_id}.{metric}]",
                    instance_id=instance_id,
                    metric=metric,
                )
            )

    observed_anomalies = {
        (item["instance_id"], metric["metric"])
        for item in anomalies
        for metric in item["affected_metrics"]
    }
    unexpected = sorted(
        f"{instance_id}.{metric}"
        for instance_id, metric in observed_anomalies
        if (instance_id, metric) not in expected_anomalies
    )
    if unexpected:
        errors.append(
            {
                "path": "analysis.anomalies",
                "code": "unexpected_anomaly",
                "message": "检测到真值未声明的异常序列",
                "sequences": unexpected,
            }
        )

    return {
        "seed": truth.get("seed"),
        "checks": checks,
        "normal_warmup_checks": normal_warmup_checks,
        "unexpected_anomalies": unexpected,
        "errors": errors,
        "all_passed": not errors,
        "tolerances": {
            "slope_absolute": slope_absolute_tolerance,
            "slope_relative": slope_relative_tolerance,
            "exhaustion_seconds": exhaustion_tolerance,
            "note": (
                "generator uses exact linear known-growth series, so tolerances "
                "are intentionally tight"
            ),
        },
    }


def _analyze_load(
    load: LoadResult,
    options: AnalysisOptions,
    truth: dict[str, Any] | None = None,
) -> dict[str, Any]:
    slope_records: list[dict[str, Any]] = []
    for series in load.series:
        slope_record, _ = _estimate_slope(series, options)
        slope_records.append(slope_record)

    baselines, insufficient, metric_anomalies = _analyze_baselines(
        slope_records, options
    )
    anomalies = _build_instance_anomalies(metric_anomalies)
    associations, isolated = _associate_events(
        anomalies, load.events, options
    )
    forecasts = _forecast(anomalies, associations, options, slope_records)
    association_index = {
        item["instance_id"]: item for item in associations
    }
    forecast_index = {
        item["instance_id"]: item for item in forecasts
    }
    actions = [
        _instance_action(
            anomaly,
            forecast_index[anomaly["instance_id"]],
            association_index.get(anomaly["instance_id"]),
            options,
        )
        for anomaly in anomalies
    ]
    actions.sort(
        key=lambda item: (
            -float(item["priority_score"]),
            item["instance_id"],
        )
    )
    for rank, action in enumerate(actions, 1):
        action["rank"] = rank

    truth_validation = None
    if truth is not None:
        truth_validation = _validate_truth(
            truth,
            slope_records,
            anomalies,
            associations,
            forecasts,
            truth.get("interval_seconds"),
        )

    report = {
        "schema_version": 1,
        "config": options.to_dict(),
        "load": load.load_report(),
        "slopes": slope_records,
        "baselines": baselines,
        "sample_insufficient": insufficient,
        "anomalies": anomalies,
        "event_associations": associations,
        "isolated_growth": isolated,
        "forecasts": forecasts,
        "actions": actions,
        "truth_validation": truth_validation,
        "summary": {
            "valid_load": not load.errors,
            "load_error_count": len(load.errors),
            "series_count": len(slope_records),
            "anomaly_instance_count": len(anomalies),
            "metric_anomaly_count": len(metric_anomalies),
            "isolated_instance_count": len(isolated),
            "event_linked_instance_count": len(associations),
            "action_count": len(actions),
            "truth_all_passed": (
                None
                if truth_validation is None
                else truth_validation["all_passed"]
            ),
        },
    }
    return report


def analyze_payloads(
    telemetry_payload: Any,
    events_payload: Any,
    roles_payload: Any,
    *,
    options: AnalysisOptions | None = None,
    config: dict[str, Any] | None = None,
    truth_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Analyze in-memory payloads; useful for tests and embedded runners."""
    analysis_options = options or AnalysisOptions.from_mapping(config)
    load = load_payloads(telemetry_payload, events_payload, roles_payload)
    return _analyze_load(load, analysis_options, truth_payload)


def _read_optional_truth(
    path: str | Path | None,
    issues: list[LoadIssue],
) -> dict[str, Any] | None:
    if path is None:
        return None
    try:
        payload = read_json(path)
    except FileNotFoundError:
        issues.append(
            LoadIssue(
                path=str(path),
                code="truth_file_not_found",
                message="真值文件不存在",
            )
        )
        return None
    except (OSError, UnicodeError, ValueError) as exc:
        issues.append(
            LoadIssue(
                path=str(path),
                code="truth_file_error",
                message=f"真值文件读取或解析失败: {exc}",
            )
        )
        return None
    if not isinstance(payload, dict):
        issues.append(
            LoadIssue(
                path=str(path),
                code="truth_root_shape",
                message="真值文件根节点必须是对象",
            )
        )
        return None
    return payload


def analyze_files(
    telemetry_path: str | Path,
    events_path: str | Path,
    roles_path: str | Path,
    *,
    truth_path: str | Path | None = None,
    options: AnalysisOptions | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read, validate, and analyze a bundle of canonical JSON files."""
    analysis_options = options or AnalysisOptions.from_mapping(config)
    load = load_bundle(telemetry_path, events_path, roles_path)
    truth_issues: list[LoadIssue] = []
    truth = _read_optional_truth(truth_path, truth_issues)
    load.issues.extend(truth_issues)
    return _analyze_load(load, analysis_options, truth)

