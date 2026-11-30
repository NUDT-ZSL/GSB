from __future__ import annotations

from datetime import datetime
from typing import Any

from .config import AppConfig
from .io import load_records
from .models import Request, Shift, ValidationResult
from .timeutil import isoformat_in_zone, minutes_between, parse_iso_datetime


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be numeric")
    parsed = float(value)
    if not parsed > 0:
        raise ValueError(f"{field} must be positive")
    return parsed


def _integer(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a positive integer")
    parsed_float = float(value)
    parsed = int(parsed_float)
    if parsed != parsed_float or parsed <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return parsed


def _raw_id(raw: dict[str, Any], fallback: str) -> str:
    for key in ("request_id", "shift_id", "id"):
        value = _text(raw.get(key))
        if value:
            return value
    return fallback


def _record_rejection(
    source: str,
    record_id: str,
    reason_code: str,
    reason: str,
    raw: dict[str, Any],
    source_index: int,
) -> dict[str, Any]:
    return {
        "source": source,
        "record_id": record_id,
        "source_index": source_index,
        "reason_code": reason_code,
        "reason": reason,
        "record": raw,
    }


def _parse_request_time(
    raw: dict[str, Any], config: AppConfig
) -> float:
    if "arrival_time" in raw:
        arrival = parse_iso_datetime(_text(raw["arrival_time"]), config.timezone)
    elif "arrival" in raw:
        arrival = parse_iso_datetime(_text(raw["arrival"]), config.timezone)
    elif "arrival_minutes" in raw:
        arrival = config.simulation_start
        arrival_minutes = float(raw["arrival_minutes"])
        return arrival_minutes
    else:
        raise ValueError("arrival_time is required (or numeric arrival_minutes)")

    relative = minutes_between(config.simulation_start, arrival)
    if relative < 0 or relative >= config.simulation_end_minutes:
        raise ValueError(
            f"arrival_time {isoformat_in_zone(arrival, config.timezone)} is outside "
            "simulation_window"
        )
    return relative


def _parse_shift_time(
    raw: dict[str, Any], key: str, minutes_key: str, config: AppConfig
) -> float:
    if minutes_key in raw:
        return float(raw[minutes_key])
    if key not in raw:
        raise ValueError(f"{key} is required (or numeric {minutes_key})")
    value = parse_iso_datetime(_text(raw[key]), config.timezone)
    return minutes_between(config.simulation_start, value)


def _skills(raw: dict[str, Any]) -> tuple[str, ...]:
    value = raw.get("skills")
    if value is None:
        return ()
    if isinstance(value, str):
        normalized = value.replace(";", "|").replace(",", "|")
        return tuple(sorted(part.strip() for part in normalized.split("|") if part.strip()))
    if isinstance(value, (list, tuple)):
        return tuple(sorted({_text(part) for part in value if _text(part)}))
    raise ValueError("skills must be a list or a pipe/comma separated string")


def _request_time_iso(relative: float, config: AppConfig) -> datetime:
    from datetime import timedelta

    return config.simulation_start + timedelta(minutes=relative)


def validate_inputs(
    requests_path: str,
    shifts_path: str,
    config: AppConfig,
) -> ValidationResult:
    raw_requests = load_records(requests_path)
    raw_shifts = load_records(shifts_path)
    rejections: list[dict[str, Any]] = []

    shifts: list[Shift] = []
    seen_shift_ids: set[str] = set()
    for index, raw in enumerate(raw_shifts, start=1):
        shift_id = _raw_id(raw, f"SHIFT-{index:04d}")
        source_index = int(raw.get("_source_line", index))
        try:
            if shift_id in seen_shift_ids:
                raise ValueError(f"duplicate shift_id {shift_id!r}")
            seen_shift_ids.add(shift_id)
            start = _parse_shift_time(raw, "start", "start_minutes", config)
            end = _parse_shift_time(raw, "end", "end_minutes", config)
            if start >= end:
                raise ValueError("shift start must be before end")
            headcount = _integer(raw.get("headcount", raw.get("count")), "headcount")
            skills = _skills(raw)
            if not skills:
                raise ValueError("at least one skill is required")
            unknown = sorted(set(skills) - set(config.known_skills))
            if unknown:
                raise ValueError(f"unknown skills: {unknown}")
            shift = Shift(
                shift_id=shift_id,
                start_minutes=start,
                end_minutes=end,
                headcount=headcount,
                skills=skills,
                source_index=source_index,
            )
        except (TypeError, ValueError) as exc:
            rejections.append(
                _record_rejection(
                    "shift",
                    shift_id,
                    "invalid_shift",
                    str(exc),
                    raw,
                    source_index,
                )
            )
            continue
        shifts.append(shift)

    requests: list[Request] = []
    seen_request_ids: set[str] = set()
    last_arrival: float | None = None
    for index, raw in enumerate(raw_requests, start=1):
        request_id = _raw_id(raw, f"REQUEST-{index:06d}")
        source_index = int(raw.get("_source_line", index))
        try:
            if request_id in seen_request_ids:
                raise ValueError(f"duplicate request_id {request_id!r}")
            seen_request_ids.add(request_id)
            category_name = _text(
                raw.get("category", raw.get("request_type", raw.get("service_class")))
            )
            if not category_name:
                raise ValueError("category is required")
            if category_name not in config.categories:
                raise ValueError(f"unknown category {category_name!r}")
            category = config.categories[category_name]
            skill = _text(raw.get("required_skill", raw.get("skill")))
            if not skill:
                raise ValueError("required_skill is required")
            if skill not in config.known_skills:
                raise ValueError(f"unknown required_skill {skill!r}")
            if skill != category.required_skill:
                raise ValueError(
                    f"required_skill {skill!r} does not match category "
                    f"{category_name!r} ({category.required_skill!r})"
                )
            service_value = raw.get(
                "service_minutes",
                raw.get("service_time_minutes", raw.get("service_duration_minutes")),
            )
            service = _number(service_value, "service_minutes")
            arrival = _parse_request_time(raw, config)
            if last_arrival is not None and arrival < last_arrival:
                raise ValueError(
                    f"arrival time decreases from {last_arrival:.3f} to {arrival:.3f} "
                    "minutes relative to simulation start"
                )
            cover = [
                shift
                for shift in shifts
                if shift.start_minutes <= arrival < shift.end_minutes
                and skill in shift.skills
            ]
            if not cover:
                raise ValueError(
                    f"no active shift covers skill {skill!r} at "
                    f"{isoformat_in_zone(_request_time_iso(arrival, config), config.timezone)}"
                )
            request = Request(
                request_id=request_id,
                category=category_name,
                arrival_minutes=arrival,
                service_minutes=service,
                required_skill=skill,
                priority=category.priority,
                source_index=source_index,
            )
        except (TypeError, ValueError) as exc:
            rejections.append(
                _record_rejection(
                    "request",
                    request_id,
                    "invalid_request",
                    str(exc),
                    raw,
                    source_index,
                )
            )
            continue
        requests.append(request)
        last_arrival = arrival

    coverage_gaps: list[dict[str, Any]] = []
    start_min = 0.0
    end_min = config.simulation_end_minutes
    for skill in sorted(config.known_skills):
        intervals = sorted(
            (max(shift.start_minutes, start_min), min(shift.end_minutes, end_min))
            for shift in shifts
            if skill in shift.skills
            and shift.end_minutes > start_min
            and shift.start_minutes < end_min
        )
        merged: list[tuple[float, float]] = []
        for left, right in intervals:
            if left >= right:
                continue
            if not merged or left > merged[-1][1]:
                merged.append((left, right))
            else:
                merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        cursor = start_min
        for left, right in merged:
            if left > cursor:
                coverage_gaps.append(
                    {
                        "skill": skill,
                        "start": isoformat_in_zone(
                            _request_time_iso(cursor, config), config.timezone
                        ),
                        "end": isoformat_in_zone(
                            _request_time_iso(left, config), config.timezone
                        ),
                        "start_minutes": cursor,
                        "end_minutes": left,
                    }
                )
            cursor = max(cursor, right)
        if cursor < end_min:
            coverage_gaps.append(
                {
                    "skill": skill,
                    "start": isoformat_in_zone(
                        _request_time_iso(cursor, config), config.timezone
                    ),
                    "end": isoformat_in_zone(
                        _request_time_iso(end_min, config), config.timezone
                    ),
                    "start_minutes": cursor,
                    "end_minutes": end_min,
                }
            )

    return ValidationResult(
        requests=requests,
        shifts=shifts,
        rejections=rejections,
        coverage_gaps=coverage_gaps,
        request_count=len(raw_requests),
        shift_count=len(raw_shifts),
        valid_shift_count=len(shifts),
    )
