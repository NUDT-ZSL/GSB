"""异构日志行解析与字段归一。

支持两种字段布局（字段以 `` | `` 分隔）：

* TLE：时间戳 | 等级 | 设备标识 | 消息体
* DEL：设备标识 | 消息体 | 等级 | 时间戳

时间统一为整数毫秒（UTC 纪元），设备标识归一为 D01 式规范编号，
等级归一为 1..4 整数严重度。无法解析的行返回逐字段的可读错误。
"""

import re
from datetime import datetime, timedelta, timezone

from .config import LAYOUT_DEL, LAYOUT_TLE, SEVERITY_MAP, device_by_id, device_index

SEPARATOR = " | "
MS_PATTERN = re.compile(r"^\d+$")
# 合理的毫秒纪元区间：2000-01-01 ~ 2100-01-01，用来区分时间戳与纯数字设备别名
MS_MIN = 946_684_800_000
MS_MAX = 4_102_444_800_000
ISO_PATTERN = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})"
    r"(?:\.(\d{1,6}))?(Z|[+-]\d{2}:?\d{2})?$"
)


def parse_timestamp(raw):
    """把毫秒整数或带时区文本统一为整数毫秒；失败返回 None。"""
    text = raw.strip()
    if MS_PATTERN.match(text):
        value = int(text)
        return value if MS_MIN <= value <= MS_MAX else None
    match = ISO_PATTERN.match(text)
    if not match:
        return None
    year, month, day, hour, minute, second, fraction, zone = match.groups()
    fraction_ms = 0
    if fraction:
        fraction_ms = int(fraction.ljust(3, "0")[:3])
    tzinfo = timezone.utc
    if zone and zone != "Z":
        sign = 1 if zone[0] == "+" else -1
        zone_text = zone[1:].replace(":", "")
        offset_minutes = int(zone_text[:2]) * 60 + int(zone_text[2:4])
        tzinfo = timezone(sign * timedelta(minutes=offset_minutes))
    try:
        moment = datetime(int(year), int(month), int(day), int(hour), int(minute),
                          int(second), fraction_ms * 1000, tzinfo)
    except ValueError:
        return None
    return int(moment.timestamp() * 1000)


def normalize_device(raw):
    """十六进制串与带前缀分段标识统一为 D01 式编号。"""
    return device_index().get(raw.strip().upper())


def normalize_level(raw):
    return SEVERITY_MAP.get(raw.strip().upper())


def _error(line_no, raw_line, field, position, raw_value, detail):
    return {
        "line_no": line_no,
        "raw_line": raw_line,
        "field": field,
        "position": position,
        "raw_value": raw_value,
        "error": detail,
    }


def _detect_layout(fields):
    first = fields[0].strip()
    # TLE 第三段是设备、DEL 第一段是设备。十六进制设备别名是纯数字串，
    # 与毫秒时间戳形态冲突，因此只有分段式 BAY-* 或 D0x 规范编号才判定为 DEL
    if first.upper().startswith("BAY-") or re.match(r"^D\d{2}$", first.upper()):
        return LAYOUT_DEL
    if len(fields) >= 3 and fields[2].strip().upper() in device_index():
        return LAYOUT_TLE
    if parse_timestamp(first) is not None:
        return LAYOUT_TLE
    return LAYOUT_TLE


def parse_line(raw_line, line_no):
    """解析单行；成功返回 (event_dict, None)，失败返回 (None, error_dict)。"""
    line = raw_line.rstrip("\n")
    fields = line.split(SEPARATOR)
    if len(fields) != 4 or not line.strip():
        return None, _error(line_no, line, "_line", 0, line,
                            "字段数不是 4，期望以 ' | ' 分隔的 4 段布局")

    layout = _detect_layout(fields)
    if layout is None:
        return None, _error(line_no, line, "layout", 1, fields[0],
                            "首字段既不是时间戳也不是已知装置标识，无法识别布局")

    if layout == LAYOUT_TLE:
        ts_raw, level_raw, device_raw, message = (f.strip() for f in fields)
        field_pos = {"timestamp": 1, "level": 2, "device": 3, "message": 4}
    else:
        device_raw, message, level_raw, ts_raw = (f.strip() for f in fields)
        field_pos = {"device": 1, "message": 2, "level": 3, "timestamp": 4}

    device_id = normalize_device(device_raw)
    if device_id is None:
        return None, _error(line_no, line, "device", field_pos["device"],
                            device_raw,
                            "设备标识不在装置清单中，无法归一为规范编号")

    severity = normalize_level(level_raw)
    if severity is None:
        return None, _error(line_no, line, "level", field_pos["level"],
                            level_raw,
                            "事件等级无法映射，支持 INFO/WARN/MINOR/MAJOR 或 1..4")

    ts_ms = parse_timestamp(ts_raw)
    if ts_ms is None:
        return None, _error(line_no, line, "timestamp",
                            field_pos["timestamp"], ts_raw,
                            "时间戳无法解析，应为毫秒整数或带时区的 ISO 文本")

    if not message:
        return None, _error(line_no, line, "message",
                            field_pos["message"], message,
                            "消息体为空，无法提取模式签名")

    device = device_by_id(device_id)
    event = {
        "event_id": f"E{line_no:06d}",
        "line_no": line_no,
        "ts_ms": ts_ms,
        "ts_raw": ts_raw,
        "device_id": device_id,
        "device_alias": device_raw,
        "model": device["model"],
        "firmware": device["firmware"],
        "layout": layout,
        "severity": severity,
        "level_raw": level_raw,
        "message": message,
    }
    return event, None


def parse_lines(raw_lines):
    """批量解析，返回 (events, errors)，event_id 按原始行号可回溯。"""
    events, errors = [], []
    for offset, raw in enumerate(raw_lines, start=1):
        event, error = parse_line(raw, offset)
        if event is not None:
            events.append(event)
        else:
            errors.append(error)
    return events, errors
