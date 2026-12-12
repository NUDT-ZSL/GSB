from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

_NON_ALPHANUMERIC = re.compile(r"[^a-z0-9]+")


def stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=_json_default)


def _json_default(value: Any) -> Any:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, (set, tuple)):
        return list(value)
    if hasattr(value, "to_dict"):
        return value.to_dict()
    raise TypeError(f"Object is not JSON serializable: {type(value)!r}")


def canonical_hash(value: Any) -> str:
    return hashlib.sha256(stable_json(value).encode("utf-8")).hexdigest()[:16]


def norm_key(name: Any) -> str:
    return _NON_ALPHANUMERIC.sub("", str(name or "").lower())


def get_field(obj: Mapping[str, Any], *names: str, default: Any = None) -> Any:
    if not isinstance(obj, Mapping):
        return default
    normalized = {norm_key(key): value for key, value in obj.items()}
    for name in names:
        key = norm_key(name)
        if key in normalized and normalized[key] is not None:
            return normalized[key]
    return default


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def parse_cpu_millicores(value: Any) -> int:
    if value is None or value == "":
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 1000:
            return int(round(number))
        return int(round(number * 1000))
    text = str(value).strip()
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*([mMuU]?)", text)
    if not match:
        raise ValueError(f"Unsupported CPU quantity: {value!r}")
    number = float(match.group(1))
    unit = match.group(2).lower()
    if unit == "m":
        return int(round(number))
    if unit == "u":
        return int(round(number / 1000))
    return int(round(number * 1000))


def parse_memory_mib(value: Any) -> int:
    if value is None or value == "":
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(round(float(value)))
    text = str(value).strip()
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z]*)", text)
    if not match:
        raise ValueError(f"Unsupported memory quantity: {value!r}")
    number = float(match.group(1))
    unit = match.group(2)
    multiplier = {
        "": 1.0,
        "mi": 1.0,
        "mib": 1.0,
        "mb": 1.0,
        "m": 1.0,
        "ki": 1.0 / 1024.0,
        "kib": 1.0 / 1024.0,
        "kb": 1.0 / 1024.0,
        "k": 1.0 / 1024.0,
        "gi": 1024.0,
        "gib": 1024.0,
        "gb": 1000.0 / 1024.0,
        "g": 1000.0 / 1024.0,
        "ti": 1024.0 * 1024.0,
        "tib": 1024.0 * 1024.0,
        "tb": 1000.0**3 / (1024.0**2),
        "t": 1000.0**3 / (1024.0**2),
    }.get(unit.lower(), 1.0)
    return max(0, int(round(number * multiplier)))


def resource_vector(value: Any, *, cpu_keys: tuple[str, ...] = ("cpu", "cpurequest", "cpurequests"),
                    memory_keys: tuple[str, ...] = ("memory", "memoryrequest", "memoryrequests", "mem")) -> dict[str, int]:
    if isinstance(value, Mapping) and isinstance(value.get("requests"), Mapping):
        request_mapping = value["requests"]
        if any(norm_key(key) in {norm_key(item) for item in ("cpu", "memory", "mem", "cpu_millicores", "memory_mib")} for key in request_mapping):
            value = request_mapping
    if isinstance(value, Mapping):
        cpu_value = None
        memory_value = None
        for key, item in value.items():
            normalized = norm_key(key)
            if normalized in {norm_key(k) for k in cpu_keys}:
                cpu_value = item
            if normalized in {norm_key(k) for k in memory_keys}:
                memory_value = item
        if cpu_value is None:
            cpu_value = get_field(value, "cpu_millicores", "cpu_millis", "cpu_cores", "cpucores")
            if norm_key("cpu_cores") in {norm_key(k) for k in value}:
                cpu = int(round(float(cpu_value) * 1000))
            else:
                cpu = parse_cpu_millicores(cpu_value)
        else:
            cpu = parse_cpu_millicores(cpu_value)
        if memory_value is None:
            memory_value = get_field(value, "memory_mib", "memory_mb", "memorymib", "memorybytes")
            if norm_key("memory_bytes") in {norm_key(k) for k in value}:
                memory = int(round(float(memory_value) / (1024 * 1024)))
            else:
                memory = parse_memory_mib(memory_value)
        else:
            memory = parse_memory_mib(memory_value)
        return {"cpu_milli": cpu, "memory_mib": memory}
    return {"cpu_milli": 0, "memory_mib": 0}
