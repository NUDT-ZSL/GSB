"""Dependency closure, targeted recomputation, and audit comparison."""

import json

from .astronomy import normalize_degrees


def _deep_copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


def _station_entry(document, station_id):
    for station in document.get("stations", []):
        if str(station.get("station_id")) == str(station_id):
            return station
    return None


def _timetable_entry(document, station_id):
    timetable = document.get("timetable", {})
    if isinstance(timetable, dict):
        return timetable.get(str(station_id))
    if isinstance(timetable, list):
        for entry in timetable:
            if str(entry.get("station_id")) == str(station_id):
                return entry
    return None


def apply_modification(config, modification=None):
    """Apply one curator change and return a new configuration document."""
    modified = _deep_copy(config)
    change = modification or config.get("modification")
    if not change:
        return modified

    station_id = str(change.get("station_id"))
    field = change.get("field")
    station = _station_entry(modified, station_id)
    schedule = _timetable_entry(modified, station_id)
    if station is None and schedule is None:
        raise ValueError("modification station is undefined: {}".format(station_id))

    if field in ("base_azimuth_deg", "base_altitude_deg", "fov_half_angle_deg"):
        if station is None:
            raise ValueError("station definition missing for {}".format(station_id))
        current = _number(station.get(field), 0.0)
        if "delta_deg" in change or "delta" in change:
            delta = _number(change.get("delta_deg", change.get("delta")), 0.0)
            value = current + delta
        else:
            value = _number(change.get("new_value"), current)
        if field == "base_azimuth_deg":
            value = normalize_degrees(value)
        elif field == "base_altitude_deg":
            value = max(-90.0, min(90.0, value))
        elif field == "fov_half_angle_deg":
            value = max(0.0, value)
        station[field] = value
    elif field in ("open_minute", "close_minute"):
        if schedule is None:
            raise ValueError("timetable entry missing for {}".format(station_id))
        current = _number(schedule.get(field), 0)
        if "delta_minutes" in change or "delta" in change:
            delta = _number(
                change.get("delta_minutes", change.get("delta")),
                0,
            )
            value = current + delta
        else:
            value = _number(change.get("new_value"), current)
        schedule[field] = int(round(value))
    else:
        raise ValueError("unsupported modification field: {!r}".format(field))
    return modified


def dependency_closure(config, changed_station, modification=None):
    """Return the stations affected by one modification.

    Orientation changes are local because walking resets the telescope
    pointing.  Schedule changes propagate through the timetable dependency
    graph because arrival, waiting, and observation times can shift downstream.
    """
    station_order = [
        str(station.get("station_id"))
        for station in config.get("stations", [])
        if station.get("station_id") is not None
    ]
    depends_on = {}
    timetable = config.get("timetable", {})
    if isinstance(timetable, dict):
        for station_id, entry in timetable.items():
            depends_on[str(station_id)] = [
                str(item) for item in entry.get("depends_on", [])
            ]
    elif isinstance(timetable, list):
        for entry in timetable:
            if entry.get("station_id") is not None:
                depends_on[str(entry["station_id"])] = [
                    str(item) for item in entry.get("depends_on", [])
                ]

    changed = str(changed_station)
    change = modification or config.get("modification") or {}
    field = change.get("field")
    kind = change.get("kind")
    orientation_fields = (
        "base_azimuth_deg",
        "base_altitude_deg",
        "fov_half_angle_deg",
    )
    schedule_fields = ("open_minute", "close_minute")
    if field in orientation_fields:
        local_orientation_change = True
    elif field in schedule_fields:
        local_orientation_change = False
    else:
        local_orientation_change = kind == "orientation"
    if local_orientation_change:
        affected_ordered = [changed] if changed in station_order else []
        return {
            "changed_station": changed,
            "strategy": "orientation_local_only",
            "affected_stations": affected_ordered,
            "unaffected_stations": [
                station_id
                for station_id in station_order
                if station_id not in affected_ordered
            ],
            "dependency_edges_used": [],
        }

    affected = {changed}
    edges_used = []
    changed_this_round = True
    while changed_this_round:
        changed_this_round = False
        for station_id in station_order:
            if station_id in affected:
                continue
            dependencies = depends_on.get(station_id, [])
            for dependency in dependencies:
                if dependency in affected:
                    affected.add(station_id)
                    edges_used.append(
                        {
                            "dependency": dependency,
                            "dependent": station_id,
                        }
                    )
                    changed_this_round = True
                    break

    affected_ordered = [station_id for station_id in station_order if station_id in affected]
    unaffected_ordered = [
        station_id for station_id in station_order if station_id not in affected
    ]
    return {
        "changed_station": changed,
        "strategy": "time_dependency_closure",
        "affected_stations": affected_ordered,
        "unaffected_stations": unaffected_ordered,
        "dependency_edges_used": edges_used,
    }


def station_field_snapshot(config, result, station_id):
    """Extract the per-station fields used by the incremental audit."""
    station = _station_entry(config, station_id) or {}
    schedule = _timetable_entry(config, station_id) or {}
    summary = result.get("station_results", {}).get(station_id, {})
    all_station_steps = [
        step
        for step in result.get("steps", [])
        if str(step.get("station_id")) == station_id
    ]
    observation_steps = [
        step
        for step in all_station_steps
        if step.get("operation") == "observe"
    ]
    return {
        "base_azimuth_deg": station.get("base_azimuth_deg"),
        "base_altitude_deg": station.get("base_altitude_deg"),
        "fov_half_angle_deg": station.get("fov_half_angle_deg"),
        "required_targets": station.get("required_targets", []),
        "open_minute": schedule.get("open_minute"),
        "close_minute": schedule.get("close_minute"),
        "latitude_deg": schedule.get("latitude_deg"),
        "longitude_deg": schedule.get("longitude_deg"),
        "dependencies": schedule.get("depends_on", []),
        "trajectory_steps": all_station_steps,
        "observation_steps": observation_steps,
        "hit_count": summary.get("hit_count"),
        "miss_count": summary.get("miss_count"),
        "complete": summary.get("complete"),
        "blocked": summary.get("blocked"),
        "block_types": summary.get("block_types"),
        "block_kind": summary.get("block_kind"),
        "composite_cause": summary.get("composite_cause"),
        "composite_failure_steps": summary.get("composite_failure_steps"),
        "blocking_steps": summary.get("blocking_steps"),
    }


def compare_station_results(config, full_result, incremental_result):
    """Compare full and incremental results station by station and field."""
    station_order = [
        str(station.get("station_id"))
        for station in config.get("stations", [])
        if station.get("station_id") is not None
    ]
    station_checks = []
    field_count = 0
    mismatch_count = 0
    first_inconsistency = None

    for station_id in station_order:
        full_fields = station_field_snapshot(config, full_result, station_id)
        incremental_fields = station_field_snapshot(
            config,
            incremental_result,
            station_id,
        )
        field_checks = []
        for field, full_value in full_fields.items():
            incremental_value = incremental_fields.get(field)
            matches = incremental_value == full_value
            field_count += 1
            if not matches:
                mismatch_count += 1
                if first_inconsistency is None:
                    first_inconsistency = {
                        "station_id": station_id,
                        "field": field,
                        "full_value": full_value,
                        "incremental_value": incremental_value,
                    }
            field_checks.append(
                {
                    "field": field,
                    "match": matches,
                }
            )
        station_checks.append(
            {
                "station_id": station_id,
                "match": all(item["match"] for item in field_checks),
                "fields": field_checks,
            }
        )

    return {
        "consistent": mismatch_count == 0,
        "compared_station_count": len(station_order),
        "compared_field_count": field_count,
        "mismatch_field_count": mismatch_count,
        "first_inconsistent_station": (
            None if first_inconsistency is None else first_inconsistency["station_id"]
        ),
        "first_inconsistency": first_inconsistency,
        "station_checks": station_checks,
    }


def build_incremental_report(
    modified_config,
    baseline_result,
    full_result,
    incremental_result,
    closure,
):
    comparison = compare_station_results(
        modified_config,
        full_result,
        incremental_result,
    )
    return {
        "modification": modified_config.get("modification"),
        "dependency_closure": closure,
        "incremental_execution": {
            "reused_steps": incremental_result.get("execution", {}).get(
                "reused_steps",
                [],
            ),
            "recomputed_steps": incremental_result.get("execution", {}).get(
                "recomputed_steps",
                [],
            ),
            "only_affected_stations_recomputed": _only_affected_stations_recomputed(
                modified_config,
                incremental_result,
                set(closure["affected_stations"]),
            ),
        },
        "baseline": {
            "complete": baseline_result.get("overall", {}).get("complete"),
            "blocked_stations": baseline_result.get("overall", {}).get(
                "blocked_stations",
                [],
            ),
            "failure_count": baseline_result.get("overall", {}).get(
                "failure_count",
                0,
            ),
        },
        "full_recompute": {
            "complete": full_result.get("overall", {}).get("complete"),
            "blocked_stations": full_result.get("overall", {}).get(
                "blocked_stations",
                [],
            ),
            "failure_count": full_result.get("overall", {}).get(
                "failure_count",
                0,
            ),
        },
        "incremental_recompute": {
            "complete": incremental_result.get("overall", {}).get("complete"),
            "blocked_stations": incremental_result.get("overall", {}).get(
                "blocked_stations",
                [],
            ),
            "failure_count": incremental_result.get("overall", {}).get(
                "failure_count",
                0,
            ),
        },
        "comparison": comparison,
        "incremental_matches_full": comparison["consistent"],
    }


def _only_affected_stations_recomputed(config, result, affected):
    for step in result.get("steps", []):
        if step.get("step_id") not in result.get("execution", {}).get(
            "recomputed_steps",
            [],
        ):
            continue
        station_id = str(step.get("station_id"))
        if station_id not in affected:
            return False
    return True


def _number(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
