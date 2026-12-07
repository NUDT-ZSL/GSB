"""Missing-value estimation from same-station relations and station propagation."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

from .util import (
    clamp,
    confidence_label,
    median,
    normalize_metric,
    round_value,
)


SOURCE_LABELS = {
    "measured": "实测",
    "same_station_relation": "同站关系估计",
    "neighbor_propagation": "邻站传播估计",
    "unestimated": "不可估计",
}


def source_label(source: str) -> str:
    return SOURCE_LABELS.get(source, source)


def _to_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _in_ranges(metric_values: dict[str, float], ranges: dict[str, Any]) -> bool:
    for metric, raw_range in ranges.items():
        if metric not in metric_values or not isinstance(raw_range, (list, tuple)):
            continue
        if len(raw_range) < 2:
            continue
        lower = _to_float(raw_range[0])
        upper = _to_float(raw_range[1])
        if lower is not None and metric_values[metric] < lower:
            return False
        if upper is not None and metric_values[metric] > upper:
            return False
    return True


def _linear_relation(
    relation: dict[str, Any],
    values: dict[str, Any],
) -> tuple[float, list[str], list[str]] | None:
    components: list[float] = []
    input_metrics: list[str] = []
    event_ids: list[str] = []
    numeric_inputs: dict[str, float] = {}
    for input_doc in relation.get("inputs", []) or []:
        metric = normalize_metric(input_doc.get("metric"))
        record = values.get(metric)
        if not metric or not record or record.get("value") is None:
            return None
        coefficient = _to_float(input_doc.get("coefficient"))
        if coefficient is None:
            return None
        value = float(record["value"])
        numeric_inputs[metric] = value
        components.append(coefficient * value)
        input_metrics.append(metric)
        if record.get("event_id"):
            event_ids.append(str(record["event_id"]))
    intercept = _to_float(relation.get("intercept")) or 0.0
    if not _in_ranges(numeric_inputs, relation.get("valid_ranges", {}) or {}):
        return None
    return intercept + sum(components), input_metrics, event_ids


def _table_relation(
    relation: dict[str, Any],
    values: dict[str, Any],
) -> tuple[float, list[str], list[str]] | None:
    driver_metric = normalize_metric(relation.get("driver_metric"))
    record = values.get(driver_metric)
    table = relation.get("table", []) or []
    if not driver_metric or not record or record.get("value") is None or not table:
        return None
    driver_value = float(record["value"])
    numeric_inputs = {driver_metric: driver_value}
    if not _in_ranges(numeric_inputs, relation.get("valid_ranges", {}) or {}):
        return None

    points: list[tuple[float, float]] = []
    for row in table:
        x = _to_float(
            row.get("input_at_least", row.get("input", row.get("min_value")))
        )
        y = _to_float(row.get("target_value", row.get("value", row.get("output"))))
        if x is None or y is None:
            continue
        points.append((x, y))
    if not points:
        return None
    points.sort(key=lambda item: item[0])
    if not bool(relation.get("interpolate", True)):
        eligible = [item for item in points if item[0] <= driver_value]
        target = (eligible or points)[-1][1]
    elif driver_value <= points[0][0]:
        target = points[0][1]
    elif driver_value >= points[-1][0]:
        target = points[-1][1]
    else:
        target = points[-1][1]
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            if x0 <= driver_value <= x1:
                ratio = (driver_value - x0) / (x1 - x0)
                target = y0 + ratio * (y1 - y0)
                break
    event_ids = [str(record["event_id"])] if record.get("event_id") else []
    return target, [driver_metric], event_ids


def _relation_sort_key(relation: dict[str, Any]) -> tuple[float, str]:
    priority = _to_float(relation.get("priority")) or 0.0
    return (-priority, str(relation.get("relation_id", "")))


def same_station_estimate(
    aligned: dict[str, Any],
    scaling: dict[str, Any],
    station: str,
    metric: str,
    tick: int,
) -> dict[str, Any] | None:
    relations = [
        relation
        for relation in scaling.get("relations", []) or []
        if str(relation.get("station_id")) == station
        and normalize_metric(relation.get("target_metric")) == metric
    ]
    if not relations:
        return None
    relations.sort(key=_relation_sort_key)

    input_values: dict[str, Any] = {}
    input_metrics: set[str] = set()
    for relation in relations:
        input_metrics.add(normalize_metric(relation.get("driver_metric")))
        for input_doc in relation.get("inputs", []) or []:
            input_metrics.add(normalize_metric(input_doc.get("metric")))
    for input_metric in input_metrics:
        if not input_metric:
            continue
        record = aligned["series"].get((station, input_metric), {}).get("observed", {}).get(
            tick
        )
        if record:
            input_values[input_metric] = record

    for relation in relations:
        kind = str(relation.get("kind", "linear")).lower()
        if kind in {"linear", "threshold_linear", "threshold"}:
            evaluated = _linear_relation(relation, input_values)
        elif kind in {"piecewise_linear", "table", "threshold_table"}:
            evaluated = _table_relation(relation, input_values)
        else:
            evaluated = None
        if evaluated is None:
            continue
        value, used_metrics, event_ids = evaluated
        base_confidence = _to_float(relation.get("base_confidence")) or 0.75
        confidence = clamp(base_confidence, 0.0, 1.0)
        if confidence <= 0:
            continue
        series = aligned["series"].get((station, metric), {})
        return {
            "station_id": station,
            "metric": metric,
            "endpoint": series.get("endpoint"),
            "logical_tick": tick,
            "value": round_value(value),
            "observed": False,
            "source": "same_station_relation",
            "source_label": source_label("same_station_relation"),
            "confidence": round(confidence, 4),
            "confidence_label": confidence_label(confidence),
            "relation_id": relation.get("relation_id"),
            "relation_kind": kind,
            "basis_station_ids": [station],
            "basis_metrics": used_metrics,
            "basis_event_ids": event_ids,
            "basis_event_id": event_ids[0] if event_ids else None,
            "explanation": relation.get(
                "description",
                f"{station} 同站 {metric} 门限关系反推",
            ),
        }
    return None


def _common_ratio(
    aligned: dict[str, Any], target: tuple[str, str], neighbor: tuple[str, str]
) -> tuple[float, int]:
    target_series = aligned["series"].get(target)
    neighbor_series = aligned["series"].get(neighbor)
    if not target_series or not neighbor_series:
        return 1.0, 0
    target_observed = target_series["observed"]
    neighbor_observed = neighbor_series["observed"]
    common_ticks = sorted(set(target_observed) & set(neighbor_observed))
    ratios = []
    for tick in common_ticks:
        denominator = float(neighbor_observed[tick]["value"])
        if abs(denominator) < 1e-9:
            continue
        ratios.append(float(target_observed[tick]["value"]) / denominator)
    ratio = median(ratios)
    if ratio is None:
        target_values = [float(record["value"]) for record in target_observed.values()]
        neighbor_values = [
            float(record["value"]) for record in neighbor_observed.values()
        ]
        target_median = median(target_values)
        neighbor_median = median(neighbor_values)
        if target_median is not None and neighbor_median not in (None, 0):
            ratio = target_median / neighbor_median
        else:
            ratio = 1.0
    return float(ratio), len(ratios)


def _declared_propagation(
    scaling: dict[str, Any],
    target_station: str,
    neighbor_station: str,
    metric: str,
) -> dict[str, Any] | None:
    for relation in scaling.get("propagation_relations", []) or []:
        if (
            str(relation.get("target_station", relation.get("to_station"))) == target_station
            and str(relation.get("source_station", relation.get("from_station")))
            == neighbor_station
            and normalize_metric(relation.get("metric")) == metric
        ):
            return relation
    return None


def _neighbor_candidates(
    aligned: dict[str, Any],
    scaling: dict[str, Any],
    station: str,
    metric: str,
    tick: int,
) -> dict[str, Any] | None:
    chain = aligned["station_chain"]
    if station not in chain:
        return None
    index = chain.index(station)
    max_distance = int(
        (scaling.get("propagation", {}) or {}).get("max_station_distance", 2)
    )
    candidates: list[dict[str, Any]] = []
    for direction, step in (("upstream", -1), ("downstream", 1)):
        for distance in range(1, max_distance + 1):
            neighbor_index = index + step * distance
            if neighbor_index < 0 or neighbor_index >= len(chain):
                continue
            neighbor_station = chain[neighbor_index]
            record = (
                aligned["series"].get((neighbor_station, metric), {})
                .get("observed", {})
                .get(tick)
            )
            if record is None:
                continue
            ratio, sample_count = _common_ratio(
                aligned, (station, metric), (neighbor_station, metric)
            )
            declared = _declared_propagation(scaling, station, neighbor_station, metric)
            if declared:
                ratio = _to_float(declared.get("ratio")) or ratio
                declared_confidence = _to_float(declared.get("base_confidence"))
            else:
                declared_confidence = None
            candidates.append(
                {
                    "station_id": neighbor_station,
                    "direction": direction,
                    "distance": distance,
                    "value": float(record["value"]),
                    "event_id": record["event_id"],
                    "event_ids": [record["event_id"]],
                    "ratio": ratio,
                    "sample_count": sample_count,
                    "prediction": float(record["value"]) * ratio,
                    "declared_confidence": declared_confidence,
                }
            )
            break

    if not candidates:
        return None

    propagation = scaling.get("propagation", {}) or {}
    base_confidence = _to_float(propagation.get("base_confidence")) or 0.62
    distance_penalty = _to_float(propagation.get("distance_confidence_penalty")) or 0.08
    relative_threshold = (
        _to_float(propagation.get("relative_disagreement_threshold")) or 0.45
    )
    conflict_penalty = _to_float(propagation.get("direction_conflict_penalty")) or 0.55

    target_historical_sign = _target_sign(aligned, station, metric)
    raw_signs = [
        1 if candidate["value"] > 1e-9 else -1 if candidate["value"] < -1e-9 else 0
        for candidate in candidates
    ]
    sign_conflict = len({sign for sign in raw_signs if sign}) > 1
    target_reverse = any(
        sign != 0 and target_historical_sign != 0 and sign != target_historical_sign
        for sign in raw_signs
    )

    for candidate_index, candidate in enumerate(candidates):
        quality = 0.62 + 0.38 * min(1.0, candidate["sample_count"] / 5.0)
        confidence = (
            candidate["declared_confidence"]
            if candidate["declared_confidence"] is not None
            else base_confidence
        )
        candidate["confidence"] = clamp(
            confidence * quality - distance_penalty * (candidate["distance"] - 1),
            0.0,
            1.0,
        )
        candidate["direction_reversed"] = (
            target_historical_sign != 0
            and raw_signs[candidate_index] != target_historical_sign
        )

    total_weight = sum(
        candidate["confidence"] / candidate["distance"] for candidate in candidates
    )
    if total_weight <= 0:
        return None
    estimate_value = sum(
        candidate["prediction"] * candidate["confidence"] / candidate["distance"]
        for candidate in candidates
    ) / total_weight

    predictions = [candidate["prediction"] for candidate in candidates]
    spread = 0.0
    if len(predictions) > 1:
        reference = max(abs(item) for item in predictions)
        if reference > 1e-9:
            spread = (max(predictions) - min(predictions)) / reference
    predicted_sign_conflict = (
        len({1 if item > 1e-9 else -1 if item < -1e-9 else 0 for item in predictions if abs(item) > 1e-9})
        > 1
    )
    conflict = sign_conflict or target_reverse or predicted_sign_conflict or spread > relative_threshold
    if conflict:
        estimate_value = sum(
            candidate["prediction"] * candidate["confidence"] / candidate["distance"]
            for candidate in candidates
        ) / total_weight
        weighted_confidence = total_weight / sum(
            1.0 / candidate["distance"] for candidate in candidates
        )
        weighted_confidence *= conflict_penalty
    else:
        weighted_confidence = total_weight / sum(
            1.0 / candidate["distance"] for candidate in candidates
        )

    return {
        "value": estimate_value,
        "confidence": clamp(weighted_confidence, 0.0, 1.0),
        "candidates": candidates,
        "conflict": conflict,
        "sign_conflict": sign_conflict,
        "target_sign_reversed": target_reverse,
        "relative_disagreement": spread,
    }


def _target_sign(aligned: dict[str, Any], station: str, metric: str) -> int:
    series = aligned["series"].get((station, metric), {})
    values = [float(record["value"]) for record in series.get("observed", {}).values()]
    value_median = median(values)
    if value_median is None or abs(value_median) < 1e-9:
        return 0
    return 1 if value_median > 0 else -1


def neighbor_estimate(
    aligned: dict[str, Any],
    scaling: dict[str, Any],
    station: str,
    metric: str,
    tick: int,
) -> dict[str, Any] | None:
    propagation = _neighbor_candidates(aligned, scaling, station, metric, tick)
    if propagation is None:
        return None
    candidates = propagation["candidates"]
    series = aligned["series"].get((station, metric), {})
    basis_metrics = [metric for _ in candidates]
    event_ids = [
        event_id
        for candidate in candidates
        for event_id in candidate.get("event_ids", [])
    ]
    basis_stations = [candidate["station_id"] for candidate in candidates]
    explanation_parts = [
        f"{candidate['station_id']}({candidate['direction']}) "
        f"{candidate['value']:.4f}×{candidate['ratio']:.4f}"
        for candidate in candidates
    ]
    if propagation["conflict"]:
        explanation_parts.append("相邻站方向或数值相互冲突，置信度降级")
    return {
        "station_id": station,
        "metric": metric,
        "endpoint": series.get("endpoint"),
        "logical_tick": tick,
        "value": round_value(propagation["value"]),
        "observed": False,
        "source": "neighbor_propagation",
        "source_label": source_label("neighbor_propagation"),
        "confidence": round(propagation["confidence"], 4),
        "confidence_label": confidence_label(propagation["confidence"]),
        "relation_id": None,
        "relation_kind": "station_propagation",
        "basis_station_ids": basis_stations,
        "basis_metrics": basis_metrics,
        "basis_event_ids": event_ids,
        "basis_event_id": event_ids[0] if event_ids else None,
        "direction_conflict": propagation["conflict"],
        "sign_conflict": propagation["sign_conflict"],
        "target_sign_reversed": propagation["target_sign_reversed"],
        "relative_disagreement": round(propagation["relative_disagreement"], 6),
        "candidates": [
            {
                "station_id": candidate["station_id"],
                "direction": candidate["direction"],
                "distance": candidate["distance"],
                "observed_value": round_value(candidate["value"]),
                "propagation_ratio": round_value(candidate["ratio"]),
                "ratio_sample_count": candidate["sample_count"],
                "predicted_value": round_value(candidate["prediction"]),
                "confidence": round(candidate["confidence"], 4),
                "direction_reversed": candidate.get("direction_reversed", False),
                "event_id": candidate["event_id"],
            }
            for candidate in candidates
        ],
        "explanation": "；".join(explanation_parts),
    }


def estimate_all(
    aligned: dict[str, Any], scaling: dict[str, Any]
) -> dict[str, Any]:
    timeline = aligned["timeline"]
    times = dict(zip(timeline["ticks"], timeline["times"]))
    estimates: list[dict[str, Any]] = []
    estimate_index: dict[tuple[str, str, int], dict[str, Any]] = {}
    intervals = aligned["missing_intervals"]
    intervals_by_key: dict[tuple[str, str, int], dict[str, Any]] = {}
    for interval in intervals:
        for tick in range(interval["start_tick"], interval["end_tick"] + 1):
            intervals_by_key[(interval["station_id"], interval["metric"], tick)] = interval

    for interval in intervals:
        for tick in range(interval["start_tick"], interval["end_tick"] + 1):
            station = interval["station_id"]
            metric = interval["metric"]
            estimate = same_station_estimate(
                aligned, scaling, station, metric, tick
            )
            if estimate is None:
                estimate = neighbor_estimate(
                    aligned, scaling, station, metric, tick
                )
            if estimate is None:
                estimate = {
                    "station_id": station,
                    "metric": metric,
                    "endpoint": interval["endpoint"],
                    "logical_tick": tick,
                    "value": None,
                    "observed": False,
                    "source": "unestimated",
                    "source_label": source_label("unestimated"),
                    "confidence": 0.0,
                    "confidence_label": "none",
                    "relation_id": None,
                    "relation_kind": "none",
                    "basis_station_ids": [],
                    "basis_metrics": [],
                    "basis_event_ids": [],
                    "basis_event_id": None,
                    "explanation": (
                        "同站关系输入不可用，且上下游相邻站同一时刻均无可传播观测"
                    ),
                }
            estimate["missing_interval_id"] = interval["missing_interval_id"]
            estimate["logical_time"] = times.get(tick)
            estimate["value_is_estimate"] = estimate["source"] != "unestimated"
            estimates.append(estimate)
            estimate_index[(station, metric, tick)] = estimate

    for interval in intervals:
        interval_estimates = [
            estimate
            for estimate in estimates
            if estimate["missing_interval_id"] == interval["missing_interval_id"]
        ]
        source_counts = Counter(estimate["source"] for estimate in interval_estimates)
        estimated = [
            estimate for estimate in interval_estimates if estimate["value"] is not None
        ]
        confidences = [float(estimate["confidence"]) for estimate in estimated]
        interval["estimation_summary"] = {
            "status": (
                "estimated"
                if len(estimated) == len(interval_estimates)
                else "partially_estimated"
                if estimated
                else "unestimated"
            ),
            "estimated_ticks": len(estimated),
            "unestimated_ticks": len(interval_estimates) - len(estimated),
            "source_counts": dict(sorted(source_counts.items())),
            "mean_confidence": (
                round(sum(confidences) / len(confidences), 4) if confidences else 0.0
            ),
            "min_confidence": round(min(confidences), 4) if confidences else 0.0,
            "max_confidence": round(max(confidences), 4) if confidences else 0.0,
            "basis_station_ids": sorted(
                {
                    station
                    for estimate in estimated
                    for station in estimate.get("basis_station_ids", [])
                }
            ),
            "relation_ids": sorted(
                {
                    str(estimate["relation_id"])
                    for estimate in estimated
                    if estimate.get("relation_id")
                }
            ),
        }

    source_count = Counter(estimate["source"] for estimate in estimates)
    return {
        "estimates": estimates,
        "estimate_index": estimate_index,
        "source_counts": dict(sorted(source_count.items())),
        "missing_interval_count": len(intervals),
        "estimated_tick_count": sum(
            estimate["value"] is not None for estimate in estimates
        ),
        "unestimated_tick_count": sum(
            estimate["value"] is None for estimate in estimates
        ),
        "low_confidence_threshold": float(
            (scaling.get("policy", {}) or {}).get("low_confidence_threshold", 0.5)
        ),
    }


def effective_value(
    aligned: dict[str, Any],
    estimation: dict[str, Any],
    station: str,
    metric: str,
    tick: int,
) -> dict[str, Any]:
    record = aligned["series"].get((station, metric), {}).get("observed", {}).get(tick)
    if record:
        return {
            "station_id": station,
            "metric": metric,
            "endpoint": record["endpoint"],
            "logical_tick": tick,
            "value": record["value"],
            "observed": True,
            "source": "measured",
            "source_label": source_label("measured"),
            "confidence": 1.0,
            "confidence_label": "high",
            "relation_id": None,
            "basis_station_ids": [],
            "basis_metrics": [],
            "basis_event_ids": [record["event_id"]],
            "basis_event_id": record["event_id"],
            "event_id": record["event_id"],
            "overridden_event_ids": record["overridden_event_ids"],
            "missing_interval_id": None,
            "value_is_estimate": False,
            "explanation": "使用采集端时钟较晚的实测记录",
        }
    estimate = estimation["estimate_index"].get((station, metric, tick))
    if estimate:
        return dict(estimate)
    series = aligned["series"].get((station, metric), {})
    return {
        "station_id": station,
        "metric": metric,
        "endpoint": series.get("endpoint"),
        "logical_tick": tick,
        "value": None,
        "observed": False,
        "source": "unestimated",
        "source_label": source_label("unestimated"),
        "confidence": 0.0,
        "confidence_label": "none",
        "relation_id": None,
        "basis_station_ids": [],
        "basis_metrics": [],
        "basis_event_ids": [],
        "basis_event_id": None,
        "missing_interval_id": None,
        "value_is_estimate": False,
        "explanation": "该指标未声明或没有可用遥测序列",
    }

