from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def load_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"未知时区: {name}") from exc


def parse_datetime(value: str, timezone_name: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("时间必须是 ISO-8601 字符串")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"无法解析时间: {value}") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(_timezone(timezone_name))
    return parsed.replace(tzinfo=None)


def parse_date(value: str) -> date:
    if not isinstance(value, str):
        raise ValueError("日期必须是 YYYY-MM-DD 字符串")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"无法解析日期: {value}") from exc


def format_datetime(value: datetime) -> str:
    return value.isoformat(timespec="minutes")


@dataclass(frozen=True)
class Config:
    min_rest_minutes: int
    max_consecutive_nights: int
    timezone: str = "Asia/Shanghai"

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Config":
        if not isinstance(data, dict):
            raise ValueError("配置必须是 JSON 对象")
        if "min_rest_minutes" in data:
            min_rest_minutes = int(data["min_rest_minutes"])
        elif "min_rest_hours" in data:
            min_rest_minutes = int(float(data["min_rest_hours"]) * 60)
        else:
            min_rest_minutes = 660
        max_nights = int(
            data.get("max_consecutive_nights", data.get("max_night_streak", 3))
        )
        timezone_name = str(data.get("timezone", "Asia/Shanghai"))
        _timezone(timezone_name)
        if min_rest_minutes < 0:
            raise ValueError("min_rest_minutes 不能为负数")
        if max_nights < 0:
            raise ValueError("max_consecutive_nights 不能为负数")
        return Config(min_rest_minutes, max_nights, timezone_name)


@dataclass(frozen=True)
class Staff:
    id: str
    name: str
    skills: frozenset[str]
    level: Optional[str] = None
    max_consecutive_nights: Optional[int] = None


@dataclass(frozen=True)
class Shift:
    id: str
    day: date
    shift_type: str
    label: str
    start: datetime
    end: datetime
    required_people: int
    required_skills: dict[str, int]
    required_levels: dict[str, int] = field(default_factory=dict)
    is_night: bool = False

    @property
    def target_headcount(self) -> int:
        skill_floor = max(self.required_skills.values(), default=0)
        level_floor = sum(self.required_levels.values())
        return max(1, self.required_people, skill_floor, level_floor)


@dataclass(frozen=True)
class TimeWindow:
    start: datetime
    end: datetime

    def contains_start(self, instant: datetime) -> bool:
        return self.start <= instant < self.end

    def overlaps(self, start: datetime, end: datetime) -> bool:
        return self.start < end and start < self.end


@dataclass
class Problem:
    staff: dict[str, Staff]
    shifts: list[Shift]
    availability: dict[str, list[TimeWindow]]
    config: Config
    leaves: dict[str, list[TimeWindow]] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def shift_map(self) -> dict[str, Shift]:
        return {shift.id: shift for shift in self.shifts}

    def get_shift(self, shift_id: str) -> Shift:
        for shift in self.shifts:
            if shift.id == shift_id:
                return shift
        raise KeyError(f"未知班次: {shift_id}")

    def staff_is_available(self, staff_id: str, instant: datetime) -> bool:
        for leave in self.leaves.get(staff_id, []):
            if leave.start <= instant < leave.end:
                return False
        return any(
            window.contains_start(instant)
            for window in self.availability.get(staff_id, [])
        )

    def max_nights_for(self, staff_id: str) -> int:
        staff = self.staff[staff_id]
        if staff.max_consecutive_nights is None:
            return self.config.max_consecutive_nights
        return staff.max_consecutive_nights

    def clone_shallow(self) -> "Problem":
        return Problem(
            staff=dict(self.staff),
            shifts=list(self.shifts),
            availability={key: list(value) for key, value in self.availability.items()},
            config=self.config,
            leaves={key: list(value) for key, value in self.leaves.items()},
            metadata=dict(self.metadata),
        )


def _unwrap(data: Any, *keys: str) -> Any:
    if isinstance(data, dict):
        for key in keys:
            if key in data:
                return data[key]
    return data


def _parse_skills(value: Any) -> frozenset[str]:
    if value is None:
        return frozenset()
    if isinstance(value, dict):
        return frozenset(str(key) for key in value)
    if isinstance(value, (list, tuple, set)):
        return frozenset(str(item) for item in value)
    if isinstance(value, str):
        return frozenset(part.strip() for part in value.split(",") if part.strip())
    raise ValueError(f"skills 格式无效: {value!r}")


def _parse_requirement_counts(value: Any) -> dict[str, int]:
    if value is None:
        return {}
    if isinstance(value, list):
        return {str(item): 1 for item in value}
    if not isinstance(value, dict):
        raise ValueError("技能需求必须是对象或列表")
    result: dict[str, int] = {}
    for skill, count in value.items():
        number = int(count)
        if number < 0:
            raise ValueError(f"技能 {skill} 的需求人数不能为负数")
        if number:
            result[str(skill)] = number
    return result


def load_staff(path: str | Path) -> dict[str, Staff]:
    raw = _unwrap(load_json(path), "staff", "people", "employees")
    if isinstance(raw, dict):
        records = []
        for staff_id, value in raw.items():
            record = dict(value) if isinstance(value, dict) else {"skills": value}
            record.setdefault("id", staff_id)
            records.append(record)
    elif isinstance(raw, list):
        records = raw
    else:
        raise ValueError("人员清单必须是列表或以人员 ID 为键的对象")

    result: dict[str, Staff] = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("每条人员记录必须是对象")
        staff_id = str(record.get("id", "")).strip()
        if not staff_id:
            raise ValueError("人员记录缺少 id")
        if staff_id in result:
            raise ValueError(f"人员 ID 重复: {staff_id}")
        max_nights = record.get(
            "max_consecutive_nights", record.get("max_night_streak")
        )
        result[staff_id] = Staff(
            id=staff_id,
            name=str(record.get("name", staff_id)),
            skills=_parse_skills(record.get("skills", record.get("skill_tags"))),
            level=(
                str(record.get("level"))
                if record.get("level") is not None
                else None
            ),
            max_consecutive_nights=(
                int(max_nights) if max_nights is not None else None
            ),
        )
    if not result:
        raise ValueError("人员清单为空")
    return result


def load_config(path: str | Path) -> Config:
    data = load_json(path)
    if isinstance(data, dict) and isinstance(data.get("config"), dict):
        data = data["config"]
    return Config.from_dict(data)


def _shift_days(data: dict[str, Any]) -> list[date]:
    days_value = data.get("days")
    if days_value is not None:
        result = []
        for item in days_value:
            if isinstance(item, dict):
                item = item.get("date")
            result.append(parse_date(str(item)))
        return result

    week_start = data.get("week_start")
    if week_start is None:
        raise ValueError("班次模板需要 days、week_start 或显式 shifts")
    start_day = parse_date(str(week_start))
    if data.get("day_count") is not None:
        count = int(data["day_count"])
        return [start_day + timedelta(days=index) for index in range(count)]
    if data.get("week_end") is not None:
        end_day = parse_date(str(data["week_end"]))
        return [
            start_day + timedelta(days=index)
            for index in range((end_day - start_day).days + 1)
        ]
    return [start_day + timedelta(days=index) for index in range(7)]


def _coerce_shift(
    record: dict[str, Any],
    config: Config,
    fallback_day: Optional[date] = None,
    fallback_id: Optional[str] = None,
) -> Shift:
    day_value = record.get("date", fallback_day)
    if "start" in record:
        start = parse_datetime(str(record["start"]), config.timezone)
    elif "start_time" in record:
        start_time = time.fromisoformat(str(record["start_time"]))
        if day_value is None:
            raise ValueError("使用 start_time 的班次缺少 date")
        start_day = (
            day_value
            if isinstance(day_value, date)
            else parse_date(str(day_value))
        )
        start = datetime.combine(start_day, start_time)
    else:
        raise ValueError(f"班次 {fallback_id or record.get('id')} 缺少开始时间")

    if day_value is None:
        day_value = start.date()
    shift_day = day_value if isinstance(day_value, date) else parse_date(str(day_value))

    if "end" in record:
        end = parse_datetime(str(record["end"]), config.timezone)
    elif "end_time" in record:
        end_time = time.fromisoformat(str(record["end_time"]))
        end = datetime.combine(shift_day, end_time)
        if end <= start:
            end += timedelta(days=1)
    else:
        raise ValueError(f"班次 {fallback_id or record.get('id')} 缺少结束时间")
    if end <= start:
        raise ValueError(f"班次 {fallback_id or record.get('id')} 的结束时间必须晚于开始时间")

    shift_type = str(record.get("type", record.get("shift_type", "未分类")))
    if fallback_id is None and record.get("id") is not None:
        shift_id = str(record["id"])
    else:
        shift_id = str(fallback_id or record.get("id"))
    if not shift_id:
        raise ValueError("班次缺少 id")

    required_people = record.get("required_people", record.get("headcount"))
    if required_people is None:
        required_people = 1
    required_people = int(required_people)
    if required_people < 1:
        raise ValueError(f"班次 {shift_id} 的 required_people 必须至少为 1")

    required_skills = _parse_requirement_counts(
        record.get("required_skills", record.get("skills"))
    )
    required_levels = _parse_requirement_counts(record.get("required_levels"))
    night_value = record.get("is_night")
    is_night = (
        bool(night_value)
        if night_value is not None
        else shift_type.strip().lower() in {"night", "夜班", "n", "night_shift"}
    )
    label = str(record.get("label", shift_type))
    return Shift(
        id=shift_id,
        day=shift_day,
        shift_type=shift_type,
        label=label,
        start=start,
        end=end,
        required_people=required_people,
        required_skills=required_skills,
        required_levels=required_levels,
        is_night=is_night,
    )


def load_shifts(path: str | Path, config: Config) -> tuple[list[Shift], dict[str, Any]]:
    data = load_json(path)
    if isinstance(data, list):
        data = {"shifts": data}
    if not isinstance(data, dict):
        raise ValueError("班次需求文件必须是 JSON 对象")
    explicit = data.get("shifts")
    if explicit is not None and not isinstance(explicit, list):
        raise ValueError("shifts 必须是列表")

    shifts: list[Shift] = []
    seen_ids: set[str] = set()

    for record in explicit or []:
        if not isinstance(record, dict):
            raise ValueError("显式班次必须是对象")
        shift = _coerce_shift(record, config)
        if shift.id in seen_ids:
            raise ValueError(f"班次 ID 重复: {shift.id}")
        seen_ids.add(shift.id)
        shifts.append(shift)

    templates = data.get("templates", data.get("shift_templates"))
    if templates is not None:
        if not isinstance(templates, list):
            raise ValueError("templates 必须是列表")
        days = _shift_days(data)
        days_value = data.get("days")
        selected_by_day: dict[date, set[str]] = {}
        if isinstance(days_value, list):
            for item in days_value:
                if isinstance(item, dict) and item.get("date") is not None:
                    types = item.get("shift_types", item.get("templates"))
                    if types is not None:
                        selected_by_day[parse_date(str(item["date"]))] = set(
                            str(value) for value in types
                        )

        for template in templates:
            if not isinstance(template, dict):
                raise ValueError("班次模板必须是对象")
            template_type = str(template.get("type", template.get("shift_type", "")))
            if not template_type:
                raise ValueError("班次模板缺少 type")
            for day in days:
                selected = selected_by_day.get(day)
                if selected is not None and template_type not in selected:
                    continue
                prefix = str(template.get("id_prefix", template_type))
                shift_id = f"{day.isoformat()}-{prefix}"
                suffix = 2
                while shift_id in seen_ids:
                    shift_id = f"{day.isoformat()}-{prefix}-{suffix}"
                    suffix += 1
                record = dict(template)
                record.pop("id_prefix", None)
                shift = _coerce_shift(
                    record,
                    config,
                    fallback_day=day,
                    fallback_id=shift_id,
                )
                seen_ids.add(shift.id)
                shifts.append(shift)

    if not shifts:
        raise ValueError("班次需求为空")
    shifts.sort(key=lambda item: (item.start, item.id))
    metadata = {
        key: value
        for key, value in data.items()
        if key not in {"shifts", "templates", "shift_templates"}
    }
    return shifts, metadata


def _availability_dates(
    record: dict[str, Any], shift_days: Iterable[date]
) -> list[date]:
    explicit_date = record.get("date")
    if explicit_date is not None:
        return [parse_date(str(explicit_date))]
    days = record.get("days")
    if days is None:
        return sorted(set(shift_days))
    if isinstance(days, str):
        if days.strip().lower() in {"all", "daily", "*", "每天"}:
            return sorted(set(shift_days))
        return [parse_date(days)]
    if isinstance(days, list):
        return [parse_date(str(item)) for item in days]
    raise ValueError("可用时段的 days 格式无效")


def load_availability(
    path: str | Path, config: Config, shifts: list[Shift]
) -> dict[str, list[TimeWindow]]:
    data = load_json(path)
    raw = _unwrap(data, "availability", "staff", "windows")
    records: list[dict[str, Any]] = []
    if isinstance(raw, dict):
        for staff_id, windows in raw.items():
            if isinstance(windows, dict):
                windows = windows.get("windows", windows.get("availability"))
            if not isinstance(windows, list):
                raise ValueError(f"人员 {staff_id} 的可用时段必须是列表")
            for window in windows:
                if not isinstance(window, dict):
                    raise ValueError("可用时段必须是对象")
                item = dict(window)
                item.setdefault("staff_id", staff_id)
                records.append(item)
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                raise ValueError("可用时段记录必须是对象")
            if "staff_id" not in item and "id" in item:
                item = dict(item)
                item["staff_id"] = item["id"]
            nested = item.get("windows", item.get("availability"))
            if isinstance(nested, list):
                for window in nested:
                    if not isinstance(window, dict):
                        raise ValueError("可用时段必须是对象")
                    expanded = dict(window)
                    expanded.setdefault("staff_id", item.get("staff_id"))
                    records.append(expanded)
            else:
                records.append(item)
    else:
        raise ValueError("可用时段文件格式无效")

    shift_days = [shift.day for shift in shifts]
    result: dict[str, list[TimeWindow]] = {}
    for record in records:
        staff_id = str(record.get("staff_id", "")).strip()
        if not staff_id:
            raise ValueError("可用时段记录缺少 staff_id")
        if "start" in record and "end" in record:
            start = parse_datetime(str(record["start"]), config.timezone)
            end = parse_datetime(str(record["end"]), config.timezone)
            windows = [TimeWindow(start, end)]
        else:
            if "start_time" not in record or "end_time" not in record:
                raise ValueError(f"人员 {staff_id} 的可用时段缺少起止时间")
            start_time = time.fromisoformat(str(record["start_time"]))
            end_time = time.fromisoformat(str(record["end_time"]))
            windows = []
            for day in _availability_dates(record, shift_days):
                start = datetime.combine(day, start_time)
                end = datetime.combine(day, end_time)
                if end <= start:
                    end += timedelta(days=1)
                windows.append(TimeWindow(start, end))
        for window in windows:
            if window.end <= window.start:
                raise ValueError(f"人员 {staff_id} 的可用时段结束时间必须晚于开始时间")
            result.setdefault(staff_id, []).append(window)
    for staff_id in result:
        result[staff_id].sort(key=lambda window: (window.start, window.end))
    return result


def load_problem(
    staff_path: str | Path,
    shifts_path: str | Path,
    availability_path: str | Path,
    config_path: str | Path,
) -> Problem:
    config = load_config(config_path)
    shifts, shift_metadata = load_shifts(shifts_path, config)
    staff = load_staff(staff_path)
    availability = load_availability(availability_path, config, shifts)
    return Problem(
        staff=staff,
        shifts=shifts,
        availability=availability,
        config=config,
        metadata={"shift_file": shift_metadata},
    )
