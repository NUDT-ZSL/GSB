from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import Diagnostic, GateWheelError, config_error, event_error
from .models import PreparedEvent, WheelConfig


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def load_json(path: str | Path, code: str = "E_EVENT") -> dict[str, Any]:
    path = Path(path)
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError:
        if code == "E_CONFIG":
            raise config_error(f"配置文件不存在: {path}", field="path", value=str(path))
        raise event_error(f"事件文件不存在: {path}", field="path", value=str(path))
    except json.JSONDecodeError as exc:
        diagnostic = Diagnostic(
            code=code,
            message=f"JSON 解析失败: {exc.msg}",
            field=f"line:{exc.lineno}",
        )
        raise GateWheelError(diagnostic)
    if not isinstance(value, dict):
        diagnostic = Diagnostic(
            code=code,
            message="JSON 根节点必须是对象",
            field="$",
        )
        raise GateWheelError(diagnostic)
    return value


def parse_config(raw: dict[str, Any]) -> WheelConfig:
    diagnostics: list[Diagnostic] = []
    values: dict[str, int] = {}
    pointer_supplied = "initial_pointer" in raw
    for field, default in (
        ("slots", None),
        ("tick_minutes", None),
        ("start_minute", 0),
        ("initial_pointer", 0),
    ):
        value = raw.get(field, default)
        if not _is_int(value):
            diagnostics.append(
                Diagnostic(
                    code="E_CONFIG",
                    message=f"{field} 必须是整数",
                    field=field,
                    value=value,
                )
            )
        else:
            values[field] = value

    slots = values.get("slots")
    tick = values.get("tick_minutes")
    start = values.get("start_minute")
    pointer = values.get("initial_pointer")

    if (
        not pointer_supplied
        and slots is not None
        and slots > 0
        and tick is not None
        and tick > 0
        and start is not None
        and start >= 0
        and start % tick == 0
    ):
        pointer = (start // tick) % slots
        values["initial_pointer"] = pointer

    if slots is not None and slots <= 0:
        diagnostics.append(
            Diagnostic(
                code="E_CONFIG",
                message="slots 必须是正整数",
                field="slots",
                value=slots,
            )
        )
    if tick is not None and tick <= 0:
        diagnostics.append(
            Diagnostic(
                code="E_CONFIG",
                message="tick_minutes 必须是正整数",
                field="tick_minutes",
                value=tick,
            )
        )
    if start is not None and start < 0:
        diagnostics.append(
            Diagnostic(
                code="E_CONFIG",
                message="start_minute 必须大于等于 0",
                field="start_minute",
                value=start,
            )
        )
    if start is not None and tick is not None and tick > 0 and start % tick != 0:
        diagnostics.append(
            Diagnostic(
                code="E_CONFIG",
                message="start_minute 必须是 tick_minutes 的整数倍",
                field="start_minute",
                value=start,
            )
        )
    if slots is not None and slots > 0 and pointer is not None:
        if pointer < 0 or pointer >= slots:
            diagnostics.append(
                Diagnostic(
                    code="E_CONFIG",
                    message="initial_pointer 必须位于 [0, slots) 区间",
                    field="initial_pointer",
                    value=pointer,
                )
            )
        elif start is not None and tick is not None and tick > 0:
            expected = (start // tick) % slots
            if pointer != expected:
                diagnostics.append(
                    Diagnostic(
                        code="E_CONFIG",
                        message=(
                            "initial_pointer 与 start_minute 不一致: "
                            f"expected {expected}, got {pointer}"
                        ),
                        field="initial_pointer",
                        value=pointer,
                    )
                )
    if diagnostics:
        raise GateWheelError(diagnostics)
    return WheelConfig(
        slots=slots,
        tick_minutes=tick,
        start_minute=start,
        initial_pointer=pointer,
    )


def _normalise_type(value: Any) -> str | None:
    if value in ("OVERLIMIT", "ALARM"):
        return "OVERLIMIT"
    if value in ("CANCEL", "RECOVERY"):
        return "CANCEL"
    return None


def parse_events(raw: dict[str, Any], config: WheelConfig) -> list[PreparedEvent]:
    items = raw.get("events")
    if not isinstance(items, list):
        raise event_error("事件文件的 events 字段必须是数组", field="events")

    diagnostics: list[Diagnostic] = []
    prepared: list[PreparedEvent] = []
    seen_event_ids: set[str] = set()
    seen_alarm_ids: set[str] = set()
    alarm_by_id: dict[str, PreparedEvent] = {}
    previous_time: int | None = None
    seen_cancel_targets: set[str] = set()

    for index, item in enumerate(items):
        event_order = index + 1
        if not isinstance(item, dict):
            diagnostics.append(
                Diagnostic(
                    code="E_EVENT",
                    message="事件必须是对象",
                    field=f"events[{index}]",
                )
            )
            continue

        event_id_value = item.get("event_id")
        event_id = event_id_value if isinstance(event_id_value, str) else None
        if not event_id:
            diagnostics.append(
                Diagnostic(
                    code="E_EVENT",
                    message="event_id 必须是非空字符串",
                    field="event_id",
                    event_id=event_id,
                )
            )
            event_id = f"events[{index}]"
        elif event_id in seen_event_ids:
            diagnostics.append(
                Diagnostic(
                    code="E_EVENT",
                    message="event_id 重复",
                    field="event_id",
                    event_id=event_id,
                    value=event_id,
                )
            )
        seen_event_ids.add(event_id)

        raw_type = item.get("event_type")
        event_type = _normalise_type(raw_type)
        if event_type is None:
            diagnostics.append(
                Diagnostic(
                    code="E_EVENT",
                    message="event_type 必须是 OVERLIMIT/ALARM 或 CANCEL/RECOVERY",
                    field="event_type",
                    event_id=event_id,
                    value=raw_type,
                )
            )

        logical_minute = item.get("logical_minute")
        if not _is_int(logical_minute):
            diagnostics.append(
                Diagnostic(
                    code="E_EVENT",
                    message="logical_minute 必须是整数",
                    field="logical_minute",
                    event_id=event_id,
                    value=logical_minute,
                )
            )
            logical_minute = config.start_minute
        else:
            if logical_minute < config.start_minute:
                diagnostics.append(
                    Diagnostic(
                        code="E_EVENT",
                        message="logical_minute 不得早于 start_minute",
                        field="logical_minute",
                        event_id=event_id,
                        value=logical_minute,
                    )
                )
            if logical_minute % config.tick_minutes != 0:
                diagnostics.append(
                    Diagnostic(
                        code="E_EVENT",
                        message="logical_minute 必须是 tick_minutes 的整数倍",
                        field="logical_minute",
                        event_id=event_id,
                        value=logical_minute,
                    )
                )
            if previous_time is not None and logical_minute < previous_time:
                diagnostics.append(
                    Diagnostic(
                        code="E_EVENT",
                        message="事件逻辑时刻必须单调不减",
                        field="logical_minute",
                        event_id=event_id,
                        value=logical_minute,
                    )
                )
            previous_time = logical_minute

        station_id = item.get("station_id")
        if not isinstance(station_id, str) or not station_id:
            diagnostics.append(
                Diagnostic(
                    code="E_EVENT",
                    message="station_id 必须是非空字符串",
                    field="station_id",
                    event_id=event_id,
                )
            )
            station_id = ""
        sensor_id = item.get("sensor_id")
        if not isinstance(sensor_id, str) or not sensor_id:
            diagnostics.append(
                Diagnostic(
                    code="E_EVENT",
                    message="sensor_id 必须是非空字符串",
                    field="sensor_id",
                    event_id=event_id,
                )
            )
            sensor_id = ""

        alarm_id: str | None = None
        target_alarm_id: str | None = None
        delay_minutes: int | None = None
        threshold_m: float | None = None
        reading_m: float | None = None
        reason: str | None = None

        if event_type == "OVERLIMIT":
            alarm_id_value = item.get("alarm_id")
            if not isinstance(alarm_id_value, str) or not alarm_id_value:
                diagnostics.append(
                    Diagnostic(
                        code="E_EVENT",
                        message="告警事件必须提供非空 alarm_id",
                        field="alarm_id",
                        event_id=event_id,
                    )
                )
            else:
                alarm_id = alarm_id_value
                if alarm_id in seen_alarm_ids:
                    diagnostics.append(
                        Diagnostic(
                            code="E_EVENT",
                            message="alarm_id 重复",
                            field="alarm_id",
                            event_id=event_id,
                            value=alarm_id,
                        )
                    )
                seen_alarm_ids.add(alarm_id)

            delay_value = item.get("delay_minutes")
            if not _is_int(delay_value):
                diagnostics.append(
                    Diagnostic(
                        code="E_EVENT",
                        message="delay_minutes 必须是整数",
                        field="delay_minutes",
                        event_id=event_id,
                        value=delay_value,
                    )
                )
            else:
                delay_minutes = delay_value
                if delay_minutes <= 0:
                    diagnostics.append(
                        Diagnostic(
                            code="E_EVENT",
                            message="delay_minutes 必须是正整数",
                            field="delay_minutes",
                            event_id=event_id,
                            value=delay_minutes,
                        )
                    )
                elif delay_minutes % config.tick_minutes != 0:
                    diagnostics.append(
                        Diagnostic(
                            code="E_EVENT",
                            message="delay_minutes 必须是 tick_minutes 的整数倍",
                            field="delay_minutes",
                            event_id=event_id,
                            value=delay_minutes,
                        )
                    )

            threshold_value = item.get("threshold_m")
            if not _is_number(threshold_value):
                diagnostics.append(
                    Diagnostic(
                        code="E_EVENT",
                        message="threshold_m 必须是数值",
                        field="threshold_m",
                        event_id=event_id,
                        value=threshold_value,
                    )
                )
            else:
                threshold_m = float(threshold_value)
            reading_value = item.get("reading_m")
            if not _is_number(reading_value):
                diagnostics.append(
                    Diagnostic(
                        code="E_EVENT",
                        message="reading_m 必须是数值",
                        field="reading_m",
                        event_id=event_id,
                        value=reading_value,
                    )
                )
            else:
                reading_m = float(reading_value)
            if (
                threshold_m is not None
                and reading_m is not None
                and reading_m <= threshold_m
            ):
                diagnostics.append(
                    Diagnostic(
                        code="E_EVENT",
                        message="超限事件的 reading_m 必须大于 threshold_m",
                        field="reading_m",
                        event_id=event_id,
                        value=reading_m,
                    )
                )

        elif event_type == "CANCEL":
            target_value = item.get("target_alarm_id")
            if not isinstance(target_value, str) or not target_value:
                diagnostics.append(
                    Diagnostic(
                        code="E_EVENT",
                        message="取消事件必须提供非空 target_alarm_id",
                        field="target_alarm_id",
                        event_id=event_id,
                    )
                )
            else:
                target_alarm_id = target_value
            reading_value = item.get("reading_m")
            if reading_value is not None:
                if not _is_number(reading_value):
                    diagnostics.append(
                        Diagnostic(
                            code="E_EVENT",
                            message="reading_m 必须是数值",
                            field="reading_m",
                            event_id=event_id,
                            value=reading_value,
                        )
                    )
                else:
                    reading_m = float(reading_value)
            reason_value = item.get("reason")
            reason = reason_value if isinstance(reason_value, str) else None

        event = PreparedEvent(
            event_id=event_id,
            event_type=event_type or "UNKNOWN",
            logical_minute=logical_minute,
            station_id=station_id,
            sensor_id=sensor_id,
            event_order=event_order,
            alarm_id=alarm_id,
            target_alarm_id=target_alarm_id,
            delay_minutes=delay_minutes,
            threshold_m=threshold_m,
            reading_m=reading_m,
            reason=reason,
            raw=item,
        )
        prepared.append(event)
        if event_type == "OVERLIMIT" and alarm_id:
            alarm_by_id[alarm_id] = event

    for event in prepared:
        if not event.is_cancel or not event.target_alarm_id:
            continue
        target = alarm_by_id.get(event.target_alarm_id)
        if target is None or target.event_order >= event.event_order:
            diagnostics.append(
                Diagnostic(
                    code="E_EVENT",
                    message="取消事件引用的告警不存在或未先行声明",
                    field="target_alarm_id",
                    event_id=event.event_id,
                    value=event.target_alarm_id,
                )
            )
            continue
        if target.station_id != event.station_id or target.sensor_id != event.sensor_id:
            diagnostics.append(
                Diagnostic(
                    code="E_EVENT",
                    message="取消事件与目标告警不属于同一闸站同测点",
                    field="station_id/sensor_id",
                    event_id=event.event_id,
                    value={
                        "cancel": [event.station_id, event.sensor_id],
                        "target": [target.station_id, target.sensor_id],
                    },
                )
            )
        if target.delay_minutes is None or target.logical_minute is None:
            continue
        due = target.logical_minute + target.delay_minutes
        if event.logical_minute >= due:
            diagnostics.append(
                Diagnostic(
                    code="E_EVENT",
                    message="取消事件必须在目标告警到期逻辑时刻之前",
                    field="logical_minute",
                    event_id=event.event_id,
                    value={"cancel_at": event.logical_minute, "due": due},
                )
            )
        if event.target_alarm_id in seen_cancel_targets:
            diagnostics.append(
                Diagnostic(
                    code="E_EVENT",
                    message="同一告警只能被一个未到期取消事件引用",
                    field="target_alarm_id",
                    event_id=event.event_id,
                    value=event.target_alarm_id,
                )
            )
        seen_cancel_targets.add(event.target_alarm_id)

    if diagnostics:
        raise GateWheelError(diagnostics)
    return prepared


def load_bundle(
    spec_path: str | Path,
    events_path: str | Path,
) -> tuple[WheelConfig, list[PreparedEvent]]:
    spec_raw = load_json(spec_path, code="E_CONFIG")
    config = parse_config(spec_raw)
    events_raw = load_json(events_path, code="E_EVENT")
    events = parse_events(events_raw, config)
    return config, events

