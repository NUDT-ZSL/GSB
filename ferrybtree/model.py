"""验票事件记录结构、输入记录流解析与结构化错误清单。"""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any


SERIAL_FIELD = "serial"
VOYAGE_FIELD = "voyage_id"
DOCK_FIELD = "dock_id"
TIME_FIELD = "logic_time"
TYPE_FIELD = "ticket_type"
STATUS_FIELD = "status"

REQUIRED_FIELDS = (
    SERIAL_FIELD,
    VOYAGE_FIELD,
    DOCK_FIELD,
    TIME_FIELD,
    TYPE_FIELD,
    STATUS_FIELD,
)


@dataclass(frozen=True)
class TicketEvent:
    """一条渡轮验票事件记录。

    键由 ``(船次编号, 验票逻辑时刻)`` 组成；流水号是票务库主键。
    """

    serial: str
    voyage_id: str
    dock_id: str
    logic_time: int
    ticket_type: str
    status: str
    line_no: int = 0

    @property
    def key(self) -> tuple[str, int]:
        return (self.voyage_id, int(self.logic_time))

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return data


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def parse_record_line(raw_line: str, line_no: int) -> tuple[TicketEvent | None, dict[str, Any] | None]:
    """解析单行 JSON 记录。

    返回 ``(记录, 错误)``；结构性字段缺失/类型错误返回错误而不是记录。
    """

    stripped = raw_line.strip()
    if not stripped:
        return None, None

    try:
        record = json.loads(stripped)
    except json.JSONDecodeError as exc:
        return None, {
            "line_no": line_no,
            "code": "INVALID_JSON",
            "message": f"第 {line_no} 行不是合法 JSON：{exc.msg}",
            "raw": stripped[:200],
        }

    if not isinstance(record, dict):
        return None, {
            "line_no": line_no,
            "code": "INVALID_RECORD",
            "message": f"第 {line_no} 行记录不是 JSON 对象",
            "raw": stripped[:200],
        }

    voyage_id = record.get(VOYAGE_FIELD)
    if _is_blank(voyage_id):
        return None, {
            "line_no": line_no,
            "code": "MISSING_VOYAGE",
            "message": f"第 {line_no} 行缺少船次编号 {VOYAGE_FIELD}",
            "serial": record.get(SERIAL_FIELD),
            "voyage_id": voyage_id,
            "logic_time": record.get(TIME_FIELD),
        }
    voyage_id = str(voyage_id).strip()

    serial = record.get(SERIAL_FIELD)
    if _is_blank(serial):
        return None, {
            "line_no": line_no,
            "code": "MISSING_SERIAL",
            "message": f"第 {line_no} 行缺少验票流水号 {SERIAL_FIELD}",
            "voyage_id": voyage_id,
        }
    serial = str(serial).strip()

    logic_time = record.get(TIME_FIELD)
    if isinstance(logic_time, bool) or not isinstance(logic_time, int):
        try:
            logic_time = int(logic_time)
        except (TypeError, ValueError):
            return None, {
                "line_no": line_no,
                "code": "INVALID_LOGIC_TIME",
                "message": f"第 {line_no} 行验票逻辑时刻必须是整数，实际为 {logic_time!r}",
                "serial": serial,
                "voyage_id": voyage_id,
            }

    dock_id = str(record.get(DOCK_FIELD, "")).strip()
    ticket_type = str(record.get(TYPE_FIELD, "")).strip()
    status = str(record.get(STATUS_FIELD, "")).strip()

    event = TicketEvent(
        serial=serial,
        voyage_id=voyage_id,
        dock_id=dock_id or "UNKNOWN_DOCK",
        logic_time=logic_time,
        ticket_type=ticket_type or "UNKNOWN_TYPE",
        status=status or "UNKNOWN_STATUS",
        line_no=line_no,
    )
    return event, None


def parse_event_stream(text: str) -> dict[str, Any]:
    """解析整段输入记录流，执行流水号/键唯一性校验。

    重复流水号、船次缺失、键重复的记录进入 ``errors``，不得进入索引。
    错误清单每条都带原始文件行号。
    """

    records: list[TicketEvent] = []
    errors: list[dict[str, Any]] = []
    seen_serials: dict[str, int] = {}
    seen_keys: dict[tuple[str, int], int] = {}
    line_count = 0

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line_count = line_no
        event, structural_error = parse_record_line(raw_line, line_no)
        if structural_error is not None:
            errors.append(structural_error)
            continue
        if event is None:
            continue

        if event.serial in seen_serials:
            errors.append(
                {
                    "line_no": line_no,
                    "code": "DUPLICATE_SERIAL",
                    "message": (
                        f"验票流水号 {event.serial!r} 重复：首次出现于第 "
                        f"{seen_serials[event.serial]} 行"
                    ),
                    "serial": event.serial,
                    "voyage_id": event.voyage_id,
                    "logic_time": event.logic_time,
                    "first_line_no": seen_serials[event.serial],
                }
            )
            continue

        if event.key in seen_keys:
            errors.append(
                {
                    "line_no": line_no,
                    "code": "DUPLICATE_KEY",
                    "message": (
                        f"键 ({event.voyage_id!r}, {event.logic_time}) 重复：首次出现于第 "
                        f"{seen_keys[event.key]} 行"
                    ),
                    "serial": event.serial,
                    "voyage_id": event.voyage_id,
                    "logic_time": event.logic_time,
                    "key": [event.voyage_id, event.logic_time],
                    "first_line_no": seen_keys[event.key],
                }
            )
            continue

        seen_serials[event.serial] = line_no
        seen_keys[event.key] = line_no
        records.append(event)

    return {
        "records": records,
        "errors": errors,
        "line_count": line_count,
        "accepted_count": len(records),
        "error_count": len(errors),
    }


def parse_event_file(path: str | Path) -> dict[str, Any]:
    text = Path(path).read_text(encoding="utf-8")
    result = parse_event_stream(text)
    result["source_path"] = str(path)
    return result


def event_to_jsonable(event: TicketEvent) -> dict[str, Any]:
    return event.to_dict()
