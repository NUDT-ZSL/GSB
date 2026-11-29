"""Step-by-step observation sequence simulator."""

import json
import math

from .astronomy import (
    format_minute,
    horizontal_from_equatorial,
    local_sidereal_time_degrees,
    normalize_degrees,
    shortest_angle_difference,
    visibility_threshold_deg,
)


ATTRIBUTION_PRIORITY = ("time_conflict", "invisible", "field_miss")
ATTRIBUTION_LABELS = {
    "time_conflict": "时序冲突",
    "invisible": "天体不可见",
    "field_miss": "视场偏离",
    "execution_error": "操作错误",
    "sequence_incomplete": "序列缺失",
}


def _deep_copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


def _as_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _index_by(items, key):
    result = {}
    for item in items or []:
        if isinstance(item, dict) and item.get(key) is not None:
            result[str(item[key])] = item
    return result


def _timetable_map(config):
    timetable = config.get("timetable", {})
    if isinstance(timetable, list):
        return {
            str(entry.get("station_id")): entry
            for entry in timetable
            if isinstance(entry, dict) and entry.get("station_id") is not None
        }
    if isinstance(timetable, dict):
        return {
            str(station_id): entry
            for station_id, entry in timetable.items()
            if isinstance(entry, dict)
        }
    return {}


def _walk_lookup(config):
    walks = config.get("walk_times", [])
    result = {}
    if isinstance(walks, list):
        for entry in walks:
            if not isinstance(entry, dict):
                continue
            source = entry.get("from")
            destination = entry.get("to")
            duration = _as_int(entry.get("minutes"), None)
            if source is not None and destination is not None and duration is not None:
                result[(str(source), str(destination))] = {
                    "minutes": max(0, duration),
                    "raw": entry,
                }
    elif isinstance(walks, dict):
        for key, value in walks.items():
            if "->" in key:
                source, destination = key.split("->", 1)
            elif ":" in key:
                source, destination = key.split(":", 1)
            else:
                continue
            if isinstance(value, dict):
                duration = _as_int(value.get("minutes"), None)
            else:
                duration = _as_int(value, None)
            if duration is not None:
                result[(source.strip(), destination.strip())] = {
                    "minutes": max(0, duration),
                    "raw": value,
                }
    return result


def _canonical_operation(value):
    operation = str(value or "").strip().lower()
    if operation in ("walk", "move", "travel"):
        return "walk"
    if operation in ("turn", "aim", "rotate"):
        return "turn"
    if operation in ("observe", "view", "look"):
        return "observe"
    return operation


def _state_snapshot(state):
    return {
        "station_id": state["station_id"],
        "time_minute": state["time_minute"],
        "time_text": format_minute(state["time_minute"]),
        "pointing_azimuth_deg": state["pointing_azimuth_deg"],
        "pointing_altitude_deg": state["pointing_altitude_deg"],
        "azimuth_offset_deg": state["azimuth_offset_deg"],
        "altitude_offset_deg": state["altitude_offset_deg"],
    }


def _station_schedule(timetable, station_id, station):
    entry = timetable.get(station_id, {})
    latitude = _as_float(
        entry.get("latitude_deg"),
        _as_float(station.get("latitude_deg"), 0.0),
    )
    longitude = _as_float(
        entry.get("longitude_deg"),
        _as_float(station.get("longitude_deg"), 0.0),
    )
    open_minute = _as_int(entry.get("open_minute"), 0)
    close_minute = _as_int(entry.get("close_minute"), 24 * 60)
    if close_minute < open_minute:
        close_minute += 24 * 60
    return {
        "entry": entry,
        "latitude_deg": latitude,
        "longitude_deg": longitude,
        "open_minute": open_minute,
        "close_minute": close_minute,
        "window_minutes": close_minute - open_minute,
    }


def _make_state(initial_state, stations, timetable):
    station_id = str(initial_state.get("station_id", ""))
    if station_id not in stations:
        raise ValueError("initial_state station is undefined: {!r}".format(station_id))
    station = stations[station_id]
    schedule = _station_schedule(
        timetable,
        station_id,
        station,
    )
    time_minute = _as_float(initial_state.get("time_minute"), None)
    if time_minute is None:
        time_minute = float(schedule["open_minute"])
    azimuth_offset = _as_float(initial_state.get("azimuth_offset_deg"), 0.0)
    altitude_offset = _as_float(initial_state.get("altitude_offset_deg"), 0.0)
    state = {
        "station_id": station_id,
        "time_minute": time_minute,
        "azimuth_offset_deg": azimuth_offset,
        "altitude_offset_deg": altitude_offset,
    }
    _reset_pointing(state, station)
    return state


def _reset_pointing(state, station):
    base_azimuth = _as_float(station.get("base_azimuth_deg"), 0.0)
    base_altitude = _as_float(station.get("base_altitude_deg"), 0.0)
    state["pointing_azimuth_deg"] = normalize_degrees(
        base_azimuth + state["azimuth_offset_deg"]
    )
    state["pointing_altitude_deg"] = max(
        -90.0,
        min(90.0, base_altitude + state["altitude_offset_deg"]),
    )


def _target_ra(target):
    ra = _as_float(target.get("ra_deg"), None)
    if ra is None and target.get("ra_hours") is not None:
        ra = _as_float(target.get("ra_hours"), 0.0) * 15.0
    return ra


def _time_candidate(evidence):
    return {
        "category": "time_conflict",
        "evidences": [evidence],
    }


def _merge_candidates(candidates):
    merged = {}
    for candidate in candidates:
        if not candidate:
            continue
        category = candidate["category"]
        if category not in merged:
            merged[category] = {
                "category": category,
                "label": ATTRIBUTION_LABELS[category],
                "evidences": [],
            }
        merged[category]["evidences"].extend(candidate.get("evidences", []))
    ordered = []
    for category in ATTRIBUTION_PRIORITY:
        if category in merged:
            ordered.append(merged[category])
    return ordered


def _attribution(candidates):
    merged = _merge_candidates(candidates)
    if not merged:
        return None
    primary = merged[0]
    reasons = []
    for evidence in primary["evidences"]:
        text = evidence.get("explanation")
        if text and text not in reasons:
            reasons.append(text)
    return {
        "category": primary["category"],
        "label": primary["label"],
        "reason": "；".join(reasons),
        "candidates": merged,
        "candidate_categories": [item["category"] for item in merged],
        "composite": len(merged) > 1,
    }


def _fatal_step(
    step_id,
    operation,
    action,
    state_before,
    code,
    message,
    step_station_id,
    target_id=None,
):
    state_after = _state_snapshot(state_before)
    return {
        "step_id": step_id,
        "operation": operation,
        "status": "error",
        "advanced": False,
        "station_id": step_station_id,
        "target_id": target_id,
        "action": _deep_copy(action),
        "error": {
            "code": code,
            "message": message,
        },
        "state_before": _state_snapshot(state_before),
        "state_after": state_after,
        "schedule": None,
        "target": None,
        "pointing": None,
        "checks": None,
        "attribution": None,
    }


def _walk_step(
    step_id,
    action,
    state,
    stations,
    timetable,
    walks,
    state_before,
):
    source_id = str(action.get("from", state["station_id"]))
    destination_id = action.get("to")
    destination_id = None if destination_id is None else str(destination_id)

    if source_id not in stations:
        return _fatal_step(
            step_id,
            "walk",
            action,
            state_before,
            "undefined_station",
            "步行起点站点 {} 未定义".format(source_id),
            source_id,
        ), None
    if destination_id is None or destination_id not in stations:
        return _fatal_step(
            step_id,
            "walk",
            action,
            state_before,
            "undefined_station",
            "步行终点站点 {} 未定义".format(destination_id),
            source_id if destination_id is None else destination_id,
        ), None
    if source_id != state["station_id"]:
        return _fatal_step(
            step_id,
            "walk",
            action,
            state_before,
            "not_at_station",
            "步行起点 {} 与当前站点 {} 不一致".format(source_id, state["station_id"]),
            source_id,
        ), None

    route = walks.get((source_id, destination_id))
    if route is None:
        return _fatal_step(
            step_id,
            "walk",
            action,
            state_before,
            "undefined_walk",
            "缺少 {} 到 {} 的步行耗时".format(source_id, destination_id),
            destination_id,
        ), None

    departure = state["time_minute"]
    duration = route["minutes"]
    arrival = departure + duration
    schedule = _station_schedule(timetable, destination_id, stations[destination_id])
    open_minute = schedule["open_minute"]
    close_minute = schedule["close_minute"]
    window = schedule["window_minutes"]
    late_by = max(0.0, arrival - close_minute)
    wait = max(0.0, open_minute - arrival) if late_by == 0.0 else 0.0
    wait_excess = max(0.0, wait - window)
    ready_time = open_minute if wait > 0.0 else arrival

    candidates = []
    if late_by > 0.0:
        candidates.append(
            _time_candidate(
                {
                    "kind": "late_arrival",
                    "minutes": late_by,
                    "explanation": "步行到达晚于站点关闭 {} 分钟".format(
                        _format_number(late_by)
                    ),
                }
            )
        )
    if wait_excess > 0.0:
        candidates.append(
            _time_candidate(
                {
                    "kind": "wait_exceeds_window",
                    "minutes": wait_excess,
                    "explanation": "等待 {} 分钟超过开放窗口 {} 分钟".format(
                        _format_number(wait),
                        _format_number(window),
                    ),
                }
            )
        )
    attribution = _attribution(candidates)
    within_window = open_minute <= ready_time <= close_minute and not wait_excess

    state["station_id"] = destination_id
    state["time_minute"] = ready_time
    state["azimuth_offset_deg"] = 0.0
    state["altitude_offset_deg"] = 0.0
    _reset_pointing(state, stations[destination_id])

    step = {
        "step_id": step_id,
        "operation": "walk",
        "status": "ok" if attribution is None else "time_conflict",
        "advanced": True,
        "station_id": destination_id,
        "target_id": None,
        "action": _deep_copy(action),
        "error": None,
        "walk": {
            "from": source_id,
            "to": destination_id,
            "departure_minute": departure,
            "departure_time": format_minute(departure),
            "duration_minutes": duration,
            "arrival_minute": arrival,
            "arrival_time": format_minute(arrival),
            "ready_minute": ready_time,
            "ready_time": format_minute(ready_time),
            "wait_minutes": wait,
            "wait_excess_minutes": wait_excess,
            "late_by_minutes": late_by,
        },
        "state_before": _state_snapshot(state_before),
        "state_after": _state_snapshot(state),
        "schedule": {
            "open_minute": open_minute,
            "close_minute": close_minute,
            "open_time": format_minute(open_minute),
            "close_time": format_minute(close_minute),
            "window_minutes": window,
            "within_window": within_window,
        },
        "target": None,
        "pointing": None,
        "checks": {
            "arrival_within_window": late_by == 0.0,
            "wait_within_open_window": wait_excess == 0.0,
        },
        "attribution": attribution,
    }
    return step, None


def _turn_step(
    step_id,
    action,
    state,
    stations,
    state_before,
):
    station_id = str(action.get("station_id", state["station_id"]))
    if station_id not in stations:
        return _fatal_step(
            step_id,
            "turn",
            action,
            state_before,
            "undefined_station",
            "转向操作引用未定义站点 {}".format(station_id),
            station_id,
        ), None
    if station_id != state["station_id"]:
        return _fatal_step(
            step_id,
            "turn",
            action,
            state_before,
            "not_at_station",
            "转向操作指向站点 {}，当前站点为 {}".format(
                station_id,
                state["station_id"],
            ),
            station_id,
        ), None

    azimuth_delta = _as_float(action.get("azimuth_delta_deg"), 0.0)
    altitude_delta = _as_float(action.get("altitude_delta_deg"), 0.0)
    duration = _as_float(action.get("duration_minutes"), 0.0)
    if duration > 0.0:
        state["time_minute"] += duration
    state["azimuth_offset_deg"] += azimuth_delta
    state["altitude_offset_deg"] += altitude_delta
    _reset_pointing(state, stations[station_id])

    step = {
        "step_id": step_id,
        "operation": "turn",
        "status": "ok",
        "advanced": True,
        "station_id": station_id,
        "target_id": None,
        "action": _deep_copy(action),
        "error": None,
        "turn": {
            "azimuth_delta_deg": azimuth_delta,
            "altitude_delta_deg": altitude_delta,
            "duration_minutes": duration,
            "cumulative_azimuth_offset_deg": state["azimuth_offset_deg"],
            "cumulative_altitude_offset_deg": state["altitude_offset_deg"],
        },
        "state_before": _state_snapshot(state_before),
        "state_after": _state_snapshot(state),
        "schedule": None,
        "target": None,
        "pointing": {
            "azimuth_deg": state["pointing_azimuth_deg"],
            "altitude_deg": state["pointing_altitude_deg"],
            "fov_half_angle_deg": _as_float(
                stations[station_id].get("fov_half_angle_deg"),
                0.0,
            ),
        },
        "checks": {"at_current_station": True},
        "attribution": None,
    }
    return step, None


def _observe_step(
    step_id,
    action,
    state,
    stations,
    targets,
    timetable,
    config,
    state_before,
):
    station_id = str(action.get("station_id", state["station_id"]))
    target_id = action.get("target_id")
    target_id = None if target_id is None else str(target_id)

    if station_id not in stations:
        return _fatal_step(
            step_id,
            "observe",
            action,
            state_before,
            "undefined_station",
            "观测操作引用未定义站点 {}".format(station_id),
            station_id,
            target_id,
        ), None
    if target_id is None or target_id not in targets:
        return _fatal_step(
            step_id,
            "observe",
            action,
            state_before,
            "undefined_target",
            "观测操作引用未定义天体 {}".format(target_id),
            station_id,
            target_id,
        ), None
    if station_id != state["station_id"]:
        return _fatal_step(
            step_id,
            "observe",
            action,
            state_before,
            "not_at_station",
            "观测操作指向站点 {}，当前站点为 {}".format(
                station_id,
                state["station_id"],
            ),
            station_id,
            target_id,
        ), None

    target = targets[target_id]
    station = stations[station_id]
    ra = _target_ra(target)
    dec = _as_float(target.get("dec_deg"), None)
    if ra is None or dec is None:
        return _fatal_step(
            step_id,
            "observe",
            action,
            state_before,
            "invalid_target_coordinates",
            "天体 {} 缺少有效的赤经或赤纬".format(target_id),
            station_id,
            target_id,
        ), None
    schedule = _station_schedule(timetable, station_id, station)
    open_minute = schedule["open_minute"]
    close_minute = schedule["close_minute"]
    window = schedule["window_minutes"]
    observation_time = state["time_minute"]
    wait = 0.0
    wait_excess = 0.0
    if observation_time < open_minute:
        wait = open_minute - observation_time
        wait_excess = max(0.0, wait - window)
        observation_time = open_minute
        state["time_minute"] = open_minute
    late_by = max(0.0, observation_time - close_minute)

    date_text = (
        config.get("metadata", {}).get("night_date")
        or config.get("night_date")
        or "2026-11-30"
    )
    utc_offset = _as_float(
        config.get("metadata", {}).get("utc_offset_hours"),
        _as_float(config.get("utc_offset_hours"), 8.0),
    )
    lst = local_sidereal_time_degrees(
        date_text,
        observation_time,
        schedule["longitude_deg"],
        utc_offset,
    )
    altitude, azimuth = horizontal_from_equatorial(
        ra,
        dec,
        schedule["latitude_deg"],
        lst,
    )
    magnitude = _as_float(target.get("magnitude"), 0.0)
    threshold = visibility_threshold_deg(magnitude)
    visible = altitude >= threshold

    fov = _as_float(station.get("fov_half_angle_deg"), 0.0)
    pointing_azimuth = state["pointing_azimuth_deg"]
    pointing_altitude = state["pointing_altitude_deg"]
    azimuth_delta = shortest_angle_difference(azimuth, pointing_azimuth)
    altitude_delta = altitude - pointing_altitude
    azimuth_within = abs(azimuth_delta) <= fov
    altitude_within = abs(altitude_delta) <= fov
    in_fov = azimuth_within and altitude_within
    overshoot = []
    if not azimuth_within:
        overshoot.append("azimuth")
    if not altitude_within:
        overshoot.append("altitude")

    candidates = []
    if late_by > 0.0:
        candidates.append(
            _time_candidate(
                {
                    "kind": "late_observation",
                    "minutes": late_by,
                    "explanation": "观测时刻晚于站点关闭 {} 分钟".format(
                        _format_number(late_by)
                    ),
                }
            )
        )
    if wait_excess > 0.0:
        candidates.append(
            _time_candidate(
                {
                    "kind": "wait_exceeds_window",
                    "minutes": wait_excess,
                    "explanation": "等待 {} 分钟超过开放窗口 {} 分钟".format(
                        _format_number(wait),
                        _format_number(window),
                    ),
                }
            )
        )
    if not visible:
        candidates.append(
            {
                "category": "invisible",
                "evidences": [
                    {
                        "kind": "altitude_below_threshold",
                        "altitude_deg": altitude,
                        "threshold_deg": threshold,
                        "deficit_deg": threshold - altitude,
                        "explanation": (
                            "地平高度 {:.2f}° 低于视星等 {:.2f} 对应阈值 {:.2f}°"
                        ).format(altitude, magnitude, threshold),
                    }
                ],
            }
        )
    if not in_fov:
        candidates.append(
            {
                "category": "field_miss",
                "evidences": [
                    {
                        "kind": "angular_overshoot",
                        "components": overshoot,
                        "azimuth_error_deg": azimuth_delta,
                        "altitude_error_deg": altitude_delta,
                        "fov_half_angle_deg": fov,
                        "explanation": (
                            "指向偏差为方位 {:.2f}°、高度 {:.2f}°，视场半角 {:.2f}°"
                        ).format(azimuth_delta, altitude_delta, fov),
                    }
                ],
            }
        )

    attribution = _attribution(candidates)
    schedule_ok = attribution is None or attribution["category"] != "time_conflict"
    hit = schedule_ok and visible and in_fov
    if hit:
        status = "hit"
    elif attribution is not None:
        status = attribution["category"]
    else:
        status = "miss"

    altitude_basis = None
    if not visible:
        altitude_basis = {
            "observed_altitude_deg": altitude,
            "visibility_threshold_deg": threshold,
            "deficit_deg": threshold - altitude,
            "magnitude": magnitude,
            "statement": (
                "地平高度 {:.2f}° < 可见阈值 {:.2f}°（视星等 {:.2f}）"
            ).format(altitude, threshold, magnitude),
        }

    step = {
        "step_id": step_id,
        "operation": "observe",
        "status": status,
        "advanced": True,
        "station_id": station_id,
        "target_id": target_id,
        "action": _deep_copy(action),
        "error": None,
        "state_before": _state_snapshot(state_before),
        "state_after": _state_snapshot(state),
        "schedule": {
            "open_minute": open_minute,
            "close_minute": close_minute,
            "open_time": format_minute(open_minute),
            "close_time": format_minute(close_minute),
            "window_minutes": window,
            "observed_minute": observation_time,
            "observed_time": format_minute(observation_time),
            "wait_minutes": wait,
            "wait_excess_minutes": wait_excess,
            "late_by_minutes": late_by,
            "within_window": open_minute <= observation_time <= close_minute,
        },
        "target": {
            "target_id": target_id,
            "name": target.get("name"),
            "constellation": target.get("constellation"),
            "magnitude": magnitude,
            "ra_deg": ra,
            "ra_hours": ra / 15.0,
            "dec_deg": dec,
            "altitude_deg": altitude,
            "azimuth_deg": azimuth,
            "local_sidereal_time_deg": lst,
            "latitude_deg": schedule["latitude_deg"],
            "longitude_deg": schedule["longitude_deg"],
            "visibility_threshold_deg": threshold,
            "visible": visible,
            "altitude_basis": altitude_basis,
        },
        "pointing": {
            "azimuth_deg": pointing_azimuth,
            "altitude_deg": pointing_altitude,
            "azimuth_delta_deg": azimuth_delta,
            "altitude_delta_deg": altitude_delta,
            "fov_half_angle_deg": fov,
            "azimuth_within_fov": azimuth_within,
            "altitude_within_fov": altitude_within,
            "overshoot_components": overshoot,
            "base_azimuth_deg": _as_float(station.get("base_azimuth_deg"), 0.0),
            "base_altitude_deg": _as_float(station.get("base_altitude_deg"), 0.0),
        },
        "checks": {
            "schedule_ok": schedule_ok,
            "within_window": open_minute <= observation_time <= close_minute,
            "visible": visible,
            "in_fov": in_fov,
            "hit": hit,
        },
        "attribution": attribution,
    }
    return step, None


def _format_number(value):
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return "{:.2f}".format(value).rstrip("0").rstrip(".")


def _station_for_action(action, operation, state):
    if operation == "walk":
        if action.get("to") is not None:
            return str(action.get("to"))
        return str(action.get("from", state["station_id"]))
    return str(action.get("station_id", state["station_id"]))


def _step_can_be_reused(
    action,
    operation,
    state,
    baseline_steps,
    index,
    recompute_stations,
):
    if not baseline_steps or index >= len(baseline_steps):
        return False
    station_id = _station_for_action(action, operation, state)
    if recompute_stations is not None and station_id in recompute_stations:
        return False
    baseline = baseline_steps[index]
    if baseline.get("operation") != operation:
        return False
    if baseline.get("station_id") != station_id:
        return False
    if operation == "walk":
        relevant_state = {
            "station_id": state["station_id"],
            "time_minute": state["time_minute"],
        }
        relevant_baseline = {
            "station_id": baseline["state_before"].get("station_id"),
            "time_minute": baseline["state_before"].get("time_minute"),
        }
        return relevant_baseline == relevant_state
    return baseline.get("state_before") == _state_snapshot(state)


def _summarize(config, steps):
    stations = _index_by(config.get("stations", []), "station_id")
    timetable = _timetable_map(config)
    errors = []
    failures = []

    for step in steps:
        error = step.get("error")
        if error:
            errors.append(
                {
                    "step_id": step["step_id"],
                    "operation": step["operation"],
                    "station_id": step.get("station_id"),
                    "target_id": step.get("target_id"),
                    "code": error.get("code"),
                    "message": error.get("message"),
                    "advanced": step.get("advanced", False),
                }
            )
        attribution = step.get("attribution")
        if attribution:
            failures.append(
                {
                    "step_id": step["step_id"],
                    "operation": step["operation"],
                    "station_id": step.get("station_id"),
                    "target_id": step.get("target_id"),
                    "category": attribution["category"],
                    "label": attribution["label"],
                    "reason": attribution["reason"],
                    "candidate_categories": attribution["candidate_categories"],
                    "candidates": attribution["candidates"],
                    "composite": attribution["composite"],
                    "time_minute": (
                        step.get("schedule", {}).get("observed_minute")
                        if step.get("operation") == "observe"
                        else step.get("schedule", {}).get("open_minute")
                    ),
                }
            )

    station_results = {}
    station_order = [
        str(station.get("station_id"))
        for station in config.get("stations", [])
        if station.get("station_id") is not None
    ]
    for station_id in station_order:
        station = stations[station_id]
        required_targets = [
            str(target_id) for target_id in station.get("required_targets", [])
        ]
        observation_steps = [
            step
            for step in steps
            if step.get("operation") == "observe"
            and step.get("station_id") == station_id
            and step.get("error") is None
        ]
        hit_targets = {
            str(step.get("target_id"))
            for step in observation_steps
            if step.get("checks", {}).get("hit")
        }
        missing_targets = [
            target_id
            for target_id in required_targets
            if target_id not in hit_targets
        ]
        observed_target_ids = {
            str(step.get("target_id"))
            for step in observation_steps
            if step.get("target_id") is not None
        }
        unattempted_targets = [
            target_id
            for target_id in required_targets
            if target_id not in observed_target_ids
        ]
        station_failures = [
            failure
            for failure in failures
            if failure.get("station_id") == station_id
        ]
        station_errors = [
            error for error in errors if error.get("station_id") == station_id
        ]
        block_types = []
        for failure in station_failures:
            if failure["category"] not in block_types:
                block_types.append(failure["category"])
        if station_errors:
            block_types.append("execution_error")
        if unattempted_targets and not station_errors:
            block_types.append("sequence_incomplete")
        block_types = _ordered_block_types(block_types)
        composite_failure = any(
            failure.get("composite") for failure in station_failures
        )
        composite_failure_steps = [
            failure["step_id"]
            for failure in station_failures
            if failure.get("composite")
        ]
        blocked = bool(missing_targets or station_failures or station_errors)
        block_kind = None
        composite_cause = None
        if blocked:
            block_kind = (
                "composite"
                if composite_failure or len(block_types) > 1
                else "single"
            )
            if composite_failure:
                composite_cause = "same_step_attribution_conflict"
            elif len(block_types) > 1:
                composite_cause = "multiple_failure_categories"
        blocking_steps = sorted(
            {
                failure["step_id"] for failure in station_failures
            }
            | {error["step_id"] for error in station_errors}
        )
        station_results[station_id] = {
            "station_id": station_id,
            "name": station.get("name"),
            "kind": station.get("kind"),
            "required_targets": required_targets,
            "observed_targets": sorted(observed_target_ids),
            "hit_targets": sorted(hit_targets),
            "missing_targets": missing_targets,
            "observation_steps": [step["step_id"] for step in observation_steps],
            "hit_count": sum(
                1
                for step in observation_steps
                if step.get("checks", {}).get("hit")
            ),
            "miss_count": sum(
                1
                for step in observation_steps
                if not step.get("checks", {}).get("hit")
            ),
            "complete": not blocked,
            "blocked": blocked,
            "block_types": block_types,
            "block_kind": block_kind,
            "composite_cause": composite_cause,
            "composite_failure_steps": composite_failure_steps,
            "blocking_steps": blocking_steps,
        }

    blocked_stations = [
        station_id
        for station_id in station_order
        if station_results[station_id]["blocked"]
    ]
    composite_blockers = [
        station_id
        for station_id in blocked_stations
        if station_results[station_id]["block_kind"] == "composite"
    ]
    single_blockers = [
        station_id
        for station_id in blocked_stations
        if station_results[station_id]["block_kind"] == "single"
    ]
    overall = {
        "complete": not blocked_stations and not errors,
        "status": "complete" if not blocked_stations and not errors else "blocked",
        "blocked_station_count": len(blocked_stations),
        "blocked_stations": blocked_stations,
        "composite_blocking_stations": composite_blockers,
        "single_blocking_stations": single_blockers,
        "blocked_station_details": [
            {
                "station_id": station_id,
                "block_types": station_results[station_id]["block_types"],
                "block_kind": station_results[station_id]["block_kind"],
                "composite_cause": station_results[station_id]["composite_cause"],
                "composite_failure_steps": station_results[station_id][
                    "composite_failure_steps"
                ],
                "blocking_steps": station_results[station_id]["blocking_steps"],
            }
            for station_id in blocked_stations
        ],
        "failure_count": len(failures),
        "error_count": len(errors),
    }
    return errors, failures, station_results, overall


def _ordered_block_types(block_types):
    result = []
    for category in ATTRIBUTION_PRIORITY:
        if category in block_types:
            result.append(category)
    for category in ("execution_error", "sequence_incomplete"):
        if category in block_types:
            result.append(category)
    return result


def simulate(config, reuse_steps=None, recompute_stations=None):
    """Run the operation sequence.

    ``reuse_steps`` and ``recompute_stations`` are used by the incremental
    engine.  A step is reused only when its station is outside the affected
    closure and its pre-state exactly matches the baseline pre-state.
    """
    stations = _index_by(config.get("stations", []), "station_id")
    targets = _index_by(config.get("catalog", []), "target_id")
    timetable = _timetable_map(config)
    walks = _walk_lookup(config)
    initial = config.get("initial_state", {})
    state = _make_state(initial, stations, timetable)
    actions = config.get("actions") or config.get("operation_sequence") or []
    actions = [action for action in actions if isinstance(action, dict)]
    recompute = (
        None
        if recompute_stations is None
        else {str(station_id) for station_id in recompute_stations}
    )

    steps = []
    reused_steps = []
    recomputed_steps = []
    for index, action in enumerate(actions):
        step_id = action.get("step_id", index + 1)
        operation = _canonical_operation(
            action.get("type") or action.get("operation") or action.get("op")
        )
        state_before = _deep_copy(state)
        if _step_can_be_reused(
            action,
            operation,
            state,
            reuse_steps,
            index,
            recompute,
        ):
            step = _deep_copy(reuse_steps[index])
            if operation == "walk":
                step["state_before"] = _state_snapshot(state)
            steps.append(step)
            state = _deep_copy(step["state_after"])
            reused_steps.append(step_id)
            continue
        recomputed_steps.append(step_id)

        if operation == "walk":
            step, _ = _walk_step(
                step_id,
                action,
                state,
                stations,
                timetable,
                walks,
                state_before,
            )
        elif operation == "turn":
            step, _ = _turn_step(
                step_id,
                action,
                state,
                stations,
                state_before,
            )
        elif operation == "observe":
            step, _ = _observe_step(
                step_id,
                action,
                state,
                stations,
                targets,
                timetable,
                config,
                state_before,
            )
        else:
            step = _fatal_step(
                step_id,
                operation or "unknown",
                action,
                state_before,
                "unknown_operation",
                "未定义操作类型 {!r}".format(
                    action.get("type") or action.get("operation") or action.get("op")
                ),
                _station_for_action(action, operation, state),
                action.get("target_id"),
            )
        steps.append(step)

    errors, failures, station_results, overall = _summarize(config, steps)
    metadata = config.get("metadata", {})
    return {
        "seed": config.get("seed"),
        "night_date": metadata.get("night_date") or config.get("night_date"),
        "utc_offset_hours": metadata.get("utc_offset_hours", config.get("utc_offset_hours")),
        "initial_state": _state_snapshot(
            _make_state(initial, stations, timetable)
        ),
        "final_state": _state_snapshot(state),
        "steps": steps,
        "errors": errors,
        "failures": failures,
        "station_results": station_results,
        "overall": overall,
        "execution": {
            "mode": "full" if reuse_steps is None else "incremental",
            "reused_steps": reused_steps,
            "recomputed_steps": recomputed_steps,
        },
    }
