from __future__ import annotations

import re
from typing import Any

from .errors import NormalizationError


_NUMBER_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
_DURATION_UNITS = {
    "ms": 0.001,
    "毫秒": 0.001,
    "s": 1.0,
    "sec": 1.0,
    "secs": 1.0,
    "second": 1.0,
    "seconds": 1.0,
    "秒": 1.0,
    "m": 60.0,
    "min": 60.0,
    "mins": 60.0,
    "minute": 60.0,
    "minutes": 60.0,
    "分": 60.0,
    "分钟": 60.0,
    "h": 3600.0,
    "hr": 3600.0,
    "hrs": 3600.0,
    "hour": 3600.0,
    "hours": 3600.0,
    "时": 3600.0,
    "小时": 3600.0,
    "d": 86400.0,
    "day": 86400.0,
    "days": 86400.0,
    "天": 86400.0,
    "日": 86400.0,
}
_SIZE_UNITS_MB = {
    "kb": 1.0 / 1024.0,
    "kib": 1.0 / 1024.0,
    "kbps": 1.0 / 1024.0,
    "千字节": 1.0 / 1024.0,
    "mb": 1.0,
    "mib": 1.0,
    "兆": 1.0,
    "megabyte": 1.0,
    "megabytes": 1.0,
    "gb": 1024.0,
    "gib": 1024.0,
    "g": 1024.0,
    "吉": 1024.0,
    "吉字节": 1024.0,
    "gbps": 1024.0,
    "tb": 1024.0**2,
    "tib": 1024.0**2,
    "t": 1024.0**2,
    "太": 1024.0**2,
    "太字节": 1024.0**2,
    "pb": 1024.0**3,
    "pib": 1024.0**3,
}


def _context(value: Any, context: str, job_id: str | None, node_id: str | None, field_name: str | None) -> dict[str, Any]:
    return {"value": value, "context": context, "job_id": job_id, "node_id": node_id, "field": field_name}


def parse_number(
    value: Any,
    *,
    code: str,
    context: str,
    job_id: str | None = None,
    node_id: str | None = None,
    field_name: str | None = None,
) -> float:
    if isinstance(value, bool):
        raise NormalizationError(code, f"布尔值不能作为数值字段 {field_name}", **_context(value, context, job_id, node_id, field_name))
    if isinstance(value, (int, float)):
        result = float(value)
        if result != result or result in (float("inf"), float("-inf")):
            raise NormalizationError(code, f"字段 {field_name} 不是有限数值", **_context(value, context, job_id, node_id, field_name))
        return result
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        match = _NUMBER_RE.search(text)
        if match and match.group(0) == text:
            return float(match.group(0))
        match = _NUMBER_RE.fullmatch(text)
        if match:
            return float(match.group(0))
    raise NormalizationError(
        code,
        f"无法解析字段 {field_name} 的数值声明: {value!r}",
        **_context(value, context, job_id, node_id, field_name),
    )


def parse_duration_seconds(
    value: Any,
    *,
    field_name: str,
    job_id: str | None = None,
    node_id: str | None = None,
    default_unit: str = "s",
) -> float:
    if value is None:
        raise NormalizationError(
            "TIME_FIELD_MISSING",
            f"缺少时间字段 {field_name}",
            job_id=job_id,
            node_id=node_id,
            field_name=field_name,
        )
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value)
        if seconds < 0:
            raise NormalizationError("TIME_VALUE_INVALID", f"时间字段 {field_name} 不能为负数", job_id=job_id, node_id=node_id, field_name=field_name, value=value)
        return seconds
    if isinstance(value, dict):
        amount = value.get("value", value.get("amount"))
        unit = str(value.get("unit", default_unit)).strip().lower()
        base = parse_duration_seconds(amount, field_name=field_name, job_id=job_id, node_id=node_id, default_unit=unit)
        factor = _DURATION_UNITS.get(unit)
        if factor is None:
            raise NormalizationError("TIME_UNIT_UNSUPPORTED", f"不支持的时间单位 {unit!r}", job_id=job_id, node_id=node_id, field_name=field_name, value=value)
        return base * factor
    text = str(value).strip().lower()
    match = re.fullmatch(r"([-+]?(?:\d+(?:\.\d*)?|\.\d+))\s*([a-z\u4e00-\u9fff]*)", text)
    if not match:
        raise NormalizationError("TIME_VALUE_UNPARSEABLE", f"无法解析时间字段 {field_name}: {value!r}", job_id=job_id, node_id=node_id, field_name=field_name, value=value)
    amount = float(match.group(1))
    unit = match.group(2).strip() or default_unit
    factor = _DURATION_UNITS.get(unit)
    if factor is None:
        raise NormalizationError("TIME_UNIT_UNSUPPORTED", f"不支持的时间单位 {unit!r}（字段 {field_name}）", job_id=job_id, node_id=node_id, field_name=field_name, value=value)
    if amount < 0:
        raise NormalizationError("TIME_VALUE_INVALID", f"时间字段 {field_name} 不能为负数", job_id=job_id, node_id=node_id, field_name=field_name, value=value)
    return amount * factor


def parse_size_mb(
    value: Any,
    *,
    field_name: str,
    job_id: str | None = None,
    node_id: str | None = None,
    default_unit: str = "mb",
) -> float:
    if value is None:
        raise NormalizationError("SIZE_FIELD_MISSING", f"缺少容量字段 {field_name}", job_id=job_id, node_id=node_id, field_name=field_name)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        amount = float(value)
        factor = _SIZE_UNITS_MB.get(default_unit.lower(), 1.0)
        return amount * factor
    if isinstance(value, dict):
        amount = value.get("value", value.get("amount"))
        unit = str(value.get("unit", default_unit)).strip().lower()
        return parse_size_mb(amount, field_name=field_name, job_id=job_id, node_id=node_id, default_unit=unit)
    text = str(value).strip().lower().replace(",", "").replace(" ", "")
    match = re.fullmatch(r"([-+]?(?:\d+(?:\.\d*)?|\.\d+))([a-z\u4e00-\u9fff]*)", text)
    if not match:
        raise NormalizationError("SIZE_VALUE_UNPARSEABLE", f"无法解析容量字段 {field_name}: {value!r}", job_id=job_id, node_id=node_id, field_name=field_name, value=value)
    amount = float(match.group(1))
    unit = match.group(2) or default_unit
    factor = _SIZE_UNITS_MB.get(unit)
    if factor is None:
        raise NormalizationError("SIZE_UNIT_UNSUPPORTED", f"不支持的容量单位 {unit!r}（字段 {field_name}）", job_id=job_id, node_id=node_id, field_name=field_name, value=value)
    if amount < 0:
        raise NormalizationError("SIZE_VALUE_INVALID", f"容量字段 {field_name} 不能为负数", job_id=job_id, node_id=node_id, field_name=field_name, value=value)
    return amount * factor


def parse_cpu_cores(value: Any, *, field_name: str = "cpu_cores", job_id: str | None = None, node_id: str | None = None) -> float:
    if isinstance(value, dict):
        amount = value.get("cores", value.get("value", value.get("count")))
        unit = str(value.get("unit", "cores")).strip().lower()
        cores = parse_cpu_cores(amount, field_name=field_name, job_id=job_id, node_id=node_id)
        if unit in ("m", "millicores", "milli"):
            cores /= 1000.0
        return cores
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip().lower().replace(" ", "")
    millicore = re.fullmatch(r"(\d+(?:\.\d+)?)m", text)
    if millicore:
        return float(millicore.group(1)) / 1000.0
    product = re.fullmatch(r"(\d+(?:\.\d+)?)(?:x|×)(\d+(?:\.\d+)?)(?:cores?|核|cpu)?", text)
    if product:
        return float(product.group(1)) * float(product.group(2))
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(?:cores?|core|核|cpu|cpus)?", text)
    if match:
        return float(match.group(1))
    raise NormalizationError("CPU_VALUE_UNPARSEABLE", f"无法解析 CPU 核数字段 {field_name}: {value!r}", job_id=job_id, node_id=node_id, field_name=field_name, value=value)


def parse_priority(value: Any) -> int:
    if value is None:
        return 50
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().lower()
    aliases = {
        "critical": 100,
        "urgent": 95,
        "high": 80,
        "p0": 100,
        "p1": 80,
        "p2": 60,
        "p3": 40,
        "p4": 20,
        "low": 20,
        "normal": 50,
        "medium": 50,
        "低": 20,
        "普通": 50,
        "中": 50,
        "高": 80,
        "紧急": 100,
    }
    if text in aliases:
        return aliases[text]
    try:
        return int(float(text))
    except ValueError as exc:
        raise NormalizationError("PRIORITY_VALUE_UNPARSEABLE", f"无法解析优先级: {value!r}", field_name="priority", value=value) from exc


def gpu_model_key(model: str | None) -> str:
    if not model:
        return ""
    text = str(model).lower()
    text = re.sub(r"nvidia|geforce|tesla|quadro|rtx|gtx|amd|radeon|intel|arc", "", text)
    text = re.sub(r"\d+(?:\.\d+)?\s*(?:gb|mb|gigabyte|megabyte)", "", text)
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", text)
    return text
