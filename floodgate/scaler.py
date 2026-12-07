"""Replica adjudication with cooling, step limits, and control retention."""

from __future__ import annotations

import math
from typing import Any

from .estimator import effective_value
from .util import clamp, confidence_label, normalize_metric


class ScalingError(ValueError):
    """Raised for an invalid or unsafe scaling declaration."""


def _float_or(value: Any, default: float | None = None) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return number


def _int_or(value: Any, default: int) -> int:
    number = _float_or(value, float(default))
    if number is None:
        return default
    return int(round(number))


def _thresholds(indicator: dict[str, Any], service_id: str) -> list[dict[str, float]]:
    raw = indicator.get("thresholds")
    if not isinstance(raw, list) or not raw:
        raise ScalingError(
            f"service {service_id}: indicator needs a non-empty thresholds list"
        )
    result: list[dict[str, float]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ScalingError(f"service {service_id}: threshold must be an object")
        at_least = _float_or(
            item.get("at_least", item.get("min_value", item.get("value")))
        )
        replicas = _float_or(item.get("replicas", item.get("target_replicas")))
        if at_least is None or replicas is None:
            raise ScalingError(
                f"service {service_id}: threshold needs at_least and replicas"
            )
        result.append({"at_least": at_least, "replicas": replicas})
    result.sort(key=lambda item: item["at_least"])
    return result


def normalize_services(scaling: dict[str, Any]) -> list[dict[str, Any]]:
    services = scaling.get("services")
    if not isinstance(services, list) or not services:
        raise ScalingError("scaling declaration needs a non-empty services list")
    normalized: list[dict[str, Any]] = []
    for raw in services:
        if not isinstance(raw, dict):
            raise ScalingError("service declaration must be an object")
        service_id = str(raw.get("service_id", "")).strip()
        if not service_id:
            raise ScalingError("service needs service_id")
        role = str(raw.get("role", "generic")).strip().lower()
        indicator_docs = raw.get("indicators")
        if not isinstance(indicator_docs, list) or not indicator_docs:
            raise ScalingError(f"service {service_id}: needs indicators")
        indicators = []
        for indicator in indicator_docs:
            station = str(indicator.get("station_id", "")).strip()
            metric = normalize_metric(indicator.get("metric"))
            if not station or not metric:
                raise ScalingError(
                    f"service {service_id}: indicator needs station_id and metric"
                )
            indicators.append(
                {
                    "station_id": station,
                    "metric": metric,
                    "required": bool(indicator.get("required", True)),
                    "thresholds": _thresholds(indicator, service_id),
                }
            )
        min_replicas = _int_or(raw.get("min_replicas"), 1)
        max_replicas = _int_or(raw.get("max_replicas"), max(min_replicas, 1))
        if max_replicas < min_replicas:
            raise ScalingError(
                f"service {service_id}: max_replicas < min_replicas"
            )
        is_control = bool(
            role in {"remote_control_confirm", "control_confirm", "remote_control"}
            or "control" in role
            or "control" in service_id.lower()
        )
        min_retained = _int_or(
            raw.get("min_retained_replicas", raw.get("retained_floor")),
            min_replicas,
        )
        if is_control:
            min_retained = max(min_retained, min_replicas)
        floor = max(min_replicas, min_retained if is_control else min_replicas)
        if floor > max_replicas:
            raise ScalingError(
                f"service {service_id}: retention floor {floor} exceeds max_replicas {max_replicas}"
            )
        initial = _int_or(raw.get("initial_replicas"), floor)
        if initial < floor:
            # The state is normalized before the first tick so no emitted
            # scaling decision or survival list can violate the floor.
            initial = floor
        initial = min(initial, max_replicas)
        max_step = _int_or(raw.get("max_step"), max(1, max_replicas - min_replicas))
        max_step = max(1, max_step)
        cooldown = max(0, _int_or(raw.get("cooldown_ticks", raw.get("cool_down_ticks")), 0))
        aggregation = str(raw.get("aggregation", "max")).lower()
        if aggregation not in {"max", "sum"}:
            aggregation = "max"
        normalized.append(
            {
                "service_id": service_id,
                "role": role,
                "is_control_confirmation": is_control,
                "description": raw.get("description", ""),
                "initial_replicas": initial,
                "min_replicas": min_replicas,
                "max_replicas": max_replicas,
                "min_retained_replicas": floor if is_control else None,
                "retention_floor": floor,
                "max_step": max_step,
                "cooldown_ticks": cooldown,
                "aggregation": aggregation,
                "min_confidence_for_scaling": _float_or(
                    raw.get("min_confidence_for_scaling"),
                    _float_or(
                        (scaling.get("policy", {}) or {}).get(
                            "min_confidence_for_scaling"
                        ),
                        0.45,
                    ),
                ),
                "indicators": indicators,
            }
        )
    return normalized


def _expected_replicas(value: float, thresholds: list[dict[str, float]]) -> tuple[int, float | None]:
    eligible = [threshold for threshold in thresholds if threshold["at_least"] <= value]
    if not eligible:
        selected = thresholds[0]
    else:
        selected = max(eligible, key=lambda item: item["at_least"])
    return int(round(selected["replicas"])) if selected["replicas"] >= 0 else 0, selected[
        "at_least"
    ]


def adjudicate(
    aligned: dict[str, Any],
    estimation: dict[str, Any],
    scaling: dict[str, Any],
) -> dict[str, Any]:
    services = normalize_services(scaling)
    timeline = aligned["timeline"]
    times = dict(zip(timeline["ticks"], timeline["times"]))
    states: dict[str, dict[str, Any]] = {
        service["service_id"]: {
            "current": service["initial_replicas"],
            "last_adjust_tick": None,
            "cooldown_until": None,
        }
        for service in services
    }
    decisions: list[dict[str, Any]] = []
    protection: list[dict[str, Any]] = []
    adjustments: list[dict[str, Any]] = []

    for tick in timeline["ticks"]:
        for service in services:
            service_id = service["service_id"]
            state = states[service_id]
            before = state["current"]
            indicator_rows: list[dict[str, Any]] = []
            unavailable_required: list[str] = []
            low_confidence: list[str] = []
            estimated_used = False
            indicator_targets: list[int] = []

            for indicator in service["indicators"]:
                station = indicator["station_id"]
                metric = indicator["metric"]
                record = effective_value(
                    aligned, estimation, station, metric, tick
                )
                source = record["source"]
                value = record.get("value")
                confidence = float(record.get("confidence") or 0.0)
                expected: int | None = None
                threshold_matched: float | None = None
                if value is not None and source != "unestimated":
                    expected, threshold_matched = _expected_replicas(
                        float(value), indicator["thresholds"]
                    )
                    indicator_targets.append(expected)
                if source in {"same_station_relation", "neighbor_propagation"}:
                    estimated_used = True
                row = {
                    "station_id": station,
                    "metric": metric,
                    "endpoint": record.get("endpoint"),
                    "value": value,
                    "observed": bool(record.get("observed")),
                    "source": source,
                    "source_label": record.get("source_label"),
                    "confidence": round(confidence, 4),
                    "confidence_label": confidence_label(confidence),
                    "value_is_estimate": source
                    in {"same_station_relation", "neighbor_propagation"},
                    "missing_interval_id": record.get("missing_interval_id"),
                    "relation_id": record.get("relation_id"),
                    "basis_station_ids": record.get("basis_station_ids", []),
                    "basis_metrics": record.get("basis_metrics", []),
                    "basis_event_ids": record.get("basis_event_ids", []),
                    "basis_event_id": record.get("basis_event_id"),
                    "event_id": record.get("event_id"),
                    "overridden_event_ids": record.get("overridden_event_ids", []),
                    "direction_conflict": record.get("direction_conflict", False),
                    "threshold_matched": threshold_matched,
                    "indicator_expected_replicas": expected,
                    "explanation": record.get("explanation"),
                    "required": indicator["required"],
                }
                indicator_rows.append(row)
                label = f"{station}/{metric}"
                if expected is None or source == "unestimated":
                    if indicator["required"]:
                        unavailable_required.append(label)
                elif source in {
                    "same_station_relation",
                    "neighbor_propagation",
                } and confidence < float(service["min_confidence_for_scaling"]):
                    if indicator["required"]:
                        low_confidence.append(
                            f"{label}({confidence:.2f}<{service['min_confidence_for_scaling']:.2f})"
                        )

            target_replicas: int | None = None
            if indicator_targets:
                if service["aggregation"] == "sum":
                    target_replicas = sum(indicator_targets)
                else:
                    target_replicas = max(indicator_targets)
                target_replicas = int(
                    clamp(target_replicas, service["min_replicas"], service["max_replicas"])
                )

            blind_spot_hold = bool(unavailable_required)
            low_confidence_hold = bool(low_confidence) and not blind_spot_hold
            held = blind_spot_hold or low_confidence_hold
            floor = service["retention_floor"]
            floor_applied = False
            desired_after_floor: int | None = target_replicas
            if target_replicas is not None:
                desired_after_floor = max(target_replicas, floor)
                floor_applied = desired_after_floor > target_replicas

            cool_down_until = state["cooldown_until"]
            cool_down_active = (
                cool_down_until is not None and tick < cool_down_until
            )
            cool_down_blocked = False
            step_limited = False
            step_limited_reason = None
            cooldown_reason = None
            final = before
            direction_requested = "hold"
            suppression_codes: list[str] = []

            if held:
                final = before
                direction_requested = "hold"
                if blind_spot_hold:
                    suppression_codes.append("telemetry_blind_spot_hold")
                if low_confidence_hold:
                    suppression_codes.append("low_confidence_hold")
            elif desired_after_floor is None:
                final = before
                direction_requested = "hold"
                suppression_codes.append("telemetry_blind_spot_hold")
            else:
                delta = desired_after_floor - before
                direction_requested = (
                    "up" if delta > 0 else "down" if delta < 0 else "hold"
                )
                if delta == 0:
                    final = before
                    if floor_applied:
                        suppression_codes.append("retention_floor")
                else:
                    step = service["max_step"]
                    if abs(delta) > step:
                        step_limited = True
                        step_limited_reason = (
                            f"目标 {desired_after_floor}，距当前 {before} 相差 {abs(delta)}，"
                            f"超过最大步长 {step}，本时刻最多调整为 {step}"
                        )
                    candidate = before + (1 if delta > 0 else -1) * min(abs(delta), step)
                    if service["is_control_confirmation"]:
                        candidate = max(candidate, floor)
                    if cool_down_active:
                        cool_down_blocked = True
                        cooldown_reason = (
                            f"冷却窗口尚未结束，至逻辑时刻 < {cool_down_until}；"
                            "保持当前副本数"
                        )
                        final = before
                        suppression_codes.append("cool_down_blocked")
                    else:
                        final = candidate

            if final < floor and service["is_control_confirmation"]:
                final = floor
                floor_applied = True
                suppression_codes.append("retention_floor")
            final = int(clamp(final, 0, service["max_replicas"]))
            if final == before and floor_applied and not held:
                if not suppression_codes:
                    suppression_codes.append("retention_floor")

            actual_direction = (
                "up" if final > before else "down" if final < before else "hold"
            )
            if actual_direction != "hold":
                state["current"] = final
                state["last_adjust_tick"] = tick
                state["cooldown_until"] = tick + service["cooldown_ticks"]
                state["last_direction"] = actual_direction

            requirement_basis = (
                "indicator_desired_plus_retention_floor"
                if desired_after_floor is not None
                else "retention_floor_only_due_to_blind_spot"
            )
            required_capacity = (
                max(desired_after_floor or 0, floor)
                if desired_after_floor is not None
                else floor
            )
            shortfall = max(0, required_capacity - final)
            capacity_satisfied = shortfall == 0
            blind_spot_reinforced = bool(
                service["is_control_confirmation"]
                and held
                and before >= floor
            )

            reason_parts: list[str] = []
            if blind_spot_hold:
                reason_parts.append(
                    "遥测未观测且不可估计，无法形成安全伸缩目标，保持当前副本数"
                )
            elif low_confidence_hold:
                reason_parts.append(
                    "仅有的估计指标置信度低于伸缩可信门槛，保持当前副本数"
                )
            elif desired_after_floor is not None:
                if actual_direction == "up":
                    reason_parts.append(
                        f"指标目标 {target_replicas}，保护下限 {floor}，扩至 {final}"
                    )
                elif actual_direction == "down":
                    reason_parts.append(
                        f"指标目标 {target_replicas}，保护下限 {floor}，缩至 {final}"
                    )
                else:
                    if floor_applied:
                        reason_parts.append(
                            f"指标目标 {target_replicas} 低于控制保留下限 {floor}，维持 {final}"
                        )
                    else:
                        reason_parts.append(
                            f"当前 {final} 已匹配指标阈值目标 {target_replicas}"
                        )
                if cool_down_blocked:
                    reason_parts.append(cooldown_reason or "冷却窗口抑制调整")
                if step_limited:
                    reason_parts.append(step_limited_reason or "最大伸缩步长抑制调整")
                if capacity_satisfied is False:
                    reason_parts.append(
                        f"容量需求 {required_capacity}，尚缺 {shortfall} 个副本"
                    )
            if blind_spot_reinforced:
                reason_parts.append("控制确认服务因遥测盲区加固保留当前副本")
            if not reason_parts:
                reason_parts.append("保持当前副本数")

            reason_code = (
                "telemetry_blind_spot_hold"
                if blind_spot_hold
                else "low_confidence_hold"
                if low_confidence_hold
                else "cool_down_blocked"
                if cool_down_blocked
                else "step_limited_scale_up"
                if step_limited and actual_direction == "up"
                else "step_limited_scale_down"
                if step_limited and actual_direction == "down"
                else "scale_up"
                if actual_direction == "up"
                else "scale_down"
                if actual_direction == "down"
                else "retention_floor"
                if floor_applied
                else "target_already_met"
            )
            trigger_classification = (
                "telemetry_blind_spot_hold"
                if blind_spot_hold
                else "low_confidence_estimated_hold"
                if low_confidence_hold
                else "telemetry_estimated_scaling"
                if actual_direction != "hold" and estimated_used
                else "measured_threshold_scaling"
                if actual_direction != "hold"
                else "cooling_or_step_or_floor_hold"
                if cool_down_blocked or step_limited or floor_applied
                else "target_met_hold"
            )
            decision = {
                "logical_tick": tick,
                "logical_time": times.get(tick),
                "service_id": service_id,
                "role": service["role"],
                "is_control_confirmation": service["is_control_confirmation"],
                "indicators": indicator_rows,
                "estimated_metric_used": estimated_used,
                "aggregation": service["aggregation"],
                "indicator_targets": indicator_targets,
                "desired_replicas": target_replicas,
                "desired_after_retention_floor": desired_after_floor,
                "retention_floor": floor if service["is_control_confirmation"] else None,
                "retention_floor_applied": floor_applied,
                "replicas_before": before,
                "replicas_after": final,
                "direction_requested": direction_requested,
                "direction": actual_direction,
                "adjustment": actual_direction != "hold",
                "max_step": service["max_step"],
                "cool_down": {
                    "active": cool_down_active,
                    "blocked": cool_down_blocked,
                    "until_tick": cool_down_until,
                    "reason": cooldown_reason,
                },
                "step_control": {
                    "limited": step_limited,
                    "max_step": service["max_step"],
                    "reason": step_limited_reason,
                },
                "suppressed": bool(suppression_codes),
                "suppression_codes": suppression_codes,
                "suppression_reason": "；".join(
                    part
                    for part in [cooldown_reason, step_limited_reason]
                    if part
                )
                or None,
                "blind_spot_hold": blind_spot_hold,
                "low_confidence_hold": low_confidence_hold,
                "unavailable_indicators": unavailable_required,
                "low_confidence_indicators": low_confidence,
                "reason_code": reason_code,
                "decision_reason": "；".join(reason_parts),
                "trigger_classification": trigger_classification,
                "blind_spot_reinforced": blind_spot_reinforced,
                "capacity": {
                    "required_replicas": required_capacity,
                    "available_replicas": final,
                    "satisfied": capacity_satisfied,
                    "shortfall_replicas": shortfall,
                    "requirement_basis": requirement_basis,
                },
                "minimum_retention_obeyed": (
                    not service["is_control_confirmation"] or final >= floor
                ),
            }
            decisions.append(decision)
            if actual_direction != "hold":
                adjustments.append(
                    {
                        "logical_tick": tick,
                        "service_id": service_id,
                        "direction": actual_direction,
                        "replicas_before": before,
                        "replicas_after": final,
                        "estimated_metric_used": estimated_used,
                        "cool_down_blocked": cool_down_blocked,
                        "step_limited": step_limited,
                        "suppression_reason": decision["suppression_reason"],
                        "reason_code": reason_code,
                    }
                )
            if service["is_control_confirmation"]:
                protection.append(
                    {
                        "logical_tick": tick,
                        "logical_time": times.get(tick),
                        "service_id": service_id,
                        "replicas": final,
                        "minimum_retained_replicas": floor,
                        "protected": final >= floor,
                        "blind_spot_reinforced": blind_spot_reinforced,
                        "blind_spot_hold": blind_spot_hold,
                        "low_confidence_hold": low_confidence_hold,
                        "capacity_satisfied": capacity_satisfied,
                        "shortfall_replicas": shortfall,
                        "required_replicas": required_capacity,
                        "decision_reason": decision["decision_reason"],
                    }
                )

    return {
        "services": services,
        "decisions": decisions,
        "control_protection": protection,
        "adjustments": adjustments,
        "states": {
            service_id: {
                "replicas": state["current"],
                "last_adjust_tick": state["last_adjust_tick"],
                "cooldown_until": state["cooldown_until"],
            }
            for service_id, state in states.items()
        },
        "control_services": [
            service["service_id"]
            for service in services
            if service["is_control_confirmation"]
        ],
    }

