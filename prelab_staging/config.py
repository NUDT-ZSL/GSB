"""Policy parsing and normalization.

The simulator works in logical seconds.  Policy files may express timeouts in
seconds or minutes, may omit individual fields, and may use several spellings
for the same capacity count mode.  This module is the only place where those
external forms are converted to the internal model.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any


class ConfigError(ValueError):
    """Raised when a policy bundle is malformed."""


GLOBAL_DEFAULTS: dict[str, Any] = {
    "timeout_value": 60,
    "timeout_unit": "logical_second",
    "capacity_limit": 5,
    "capacity_count_mode": "active_only",
    "eviction_priority": "oldest_first",
}

SECOND_UNITS = {
    "s",
    "sec",
    "secs",
    "second",
    "seconds",
    "logical_second",
    "logical_seconds",
    "logical-sec",
    "逻辑秒",
}
MINUTE_UNITS = {
    "m",
    "min",
    "mins",
    "minute",
    "minutes",
    "logical_minute",
    "logical_minutes",
    "logical-min",
    "逻辑分钟",
}
ACTIVE_ONLY_MODES = {
    "active",
    "active_only",
    "active-only",
    "exclude_evicted",
    "current_only",
    "仅在桶",
    "不含已淘汰",
}
INCLUDE_EVICTED_MODES = {
    "all",
    "include_evicted",
    "include-evicted",
    "with_evicted",
    "active_and_evicted",
    "含已淘汰",
    "包含已淘汰",
}
OLDEST_FIRST_PRIORITIES = {"oldest", "oldest_first", "fifo", "最旧优先"}
LATEST_FIRST_PRIORITIES = {"latest", "latest_first", "lifo", "最新优先"}
EXPIRING_FIRST_PRIORITIES = {
    "expiring",
    "expiring_first",
    "deadline_first",
    "最早到期优先",
}


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{field} must be a non-empty string")
    return value.strip()


def _int(value: Any, field: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool):
        raise ConfigError(f"{field} must be an integer")
    try:
        converted = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{field} must be an integer, got {value!r}") from exc
    if converted != value and str(converted) != str(value).strip():
        raise ConfigError(f"{field} must be an integer, got {value!r}")
    if converted < minimum:
        raise ConfigError(f"{field} must be >= {minimum}, got {converted}")
    return converted


def _timeout_seconds(value: Any, unit: Any, field: str) -> int:
    if isinstance(value, bool):
        raise ConfigError(f"{field}.timeout.value must be numeric")
    try:
        numeric = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ConfigError(f"{field}.timeout.value must be numeric") from exc
    if not numeric.is_finite() or numeric < 0:
        raise ConfigError(f"{field}.timeout.value must be finite and >= 0")

    normalized_unit = str(unit).strip().lower()
    if normalized_unit in SECOND_UNITS:
        seconds = numeric
    elif normalized_unit in MINUTE_UNITS:
        seconds = numeric * 60
    else:
        raise ConfigError(
            f"{field}.timeout.unit must be a logical second/minute alias, "
            f"got {unit!r}"
        )
    if seconds != seconds.to_integral_value():
        raise ConfigError(
            f"{field}.timeout resolves to {seconds} logical seconds; "
            "logical time is integral, so the value must resolve to an integer"
        )
    return int(seconds)


def _normalize_count_mode(value: Any, field: str) -> str:
    token = str(value).strip().lower()
    if token in ACTIVE_ONLY_MODES:
        return "ACTIVE_ONLY"
    if token in INCLUDE_EVICTED_MODES:
        return "INCLUDE_EVICTED"
    raise ConfigError(
        f"{field} must describe active_only or include_evicted capacity, "
        f"got {value!r}"
    )


def _normalize_priority(value: Any, field: str) -> str:
    token = str(value).strip().lower()
    if token in OLDEST_FIRST_PRIORITIES:
        return "OLDEST_FIRST"
    if token in LATEST_FIRST_PRIORITIES:
        return "LATEST_FIRST"
    if token in EXPIRING_FIRST_PRIORITIES:
        return "EXPIRING_FIRST"
    raise ConfigError(
        f"{field} must describe an eviction priority, got {value!r}"
    )


def _section(container: dict[str, Any], key: str) -> dict[str, Any]:
    value = container.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{key} must be an object")
    return value


def _pick(
    policy_section: dict[str, Any],
    defaults_section: dict[str, Any],
    field: str,
    global_value: Any,
) -> tuple[Any, str]:
    value = policy_section.get(field)
    if value is not None:
        return value, "policy"
    value = defaults_section.get(field)
    if value is not None:
        return value, "defaults"
    return global_value, "global"


def normalize_policy(raw: dict[str, Any], index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ConfigError(f"policies[{index}] must be an object")
    policy_id = _text(raw.get("policy_id"), f"policies[{index}].policy_id")
    department = _text(raw.get("department"), f"policies[{index}].department")
    revision = _int(raw.get("revision", 1), f"policies[{index}].revision", minimum=1)

    timeout_raw = _section(raw, "timeout")
    capacity_raw = _section(raw, "capacity")
    defaults = _section(raw, "defaults")
    default_timeout = _section(defaults, "timeout")
    default_capacity = _section(defaults, "capacity")

    timeout_value, timeout_value_source = _pick(
        timeout_raw,
        default_timeout,
        "value",
        GLOBAL_DEFAULTS["timeout_value"],
    )
    timeout_unit, timeout_unit_source = _pick(
        timeout_raw,
        default_timeout,
        "unit",
        GLOBAL_DEFAULTS["timeout_unit"],
    )
    capacity_limit, capacity_limit_source = _pick(
        capacity_raw,
        default_capacity,
        "limit",
        GLOBAL_DEFAULTS["capacity_limit"],
    )
    count_mode, count_mode_source = _pick(
        capacity_raw,
        default_capacity,
        "count_mode",
        GLOBAL_DEFAULTS["capacity_count_mode"],
    )
    priority, priority_source = _pick(
        capacity_raw,
        default_capacity,
        "eviction_priority",
        GLOBAL_DEFAULTS["eviction_priority"],
    )

    normalized = {
        "policy_id": policy_id,
        "department": department,
        "revision": revision,
        "timeout_seconds": _timeout_seconds(
            timeout_value, timeout_unit, f"policies[{index}]"
        ),
        "timeout_unit_normalized": "SECOND",
        "timeout_value_raw": timeout_value,
        "timeout_unit_raw": timeout_unit,
        "capacity_limit": _int(
            capacity_limit, f"policies[{index}].capacity.limit"
        ),
        "capacity_count_mode": _normalize_count_mode(
            count_mode, f"policies[{index}].capacity.count_mode"
        ),
        "eviction_priority": _normalize_priority(
            priority, f"policies[{index}].capacity.eviction_priority"
        ),
        "field_sources": {
            "timeout_value": timeout_value_source,
            "timeout_unit": timeout_unit_source,
            "capacity_limit": capacity_limit_source,
            "capacity_count_mode": count_mode_source,
            "eviction_priority": priority_source,
        },
        "raw": raw,
    }
    return normalized


def normalize_policies(raw_bundle: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw_bundle, dict):
        raise ConfigError("policy bundle must be a JSON object")
    raw_policies = raw_bundle.get("policies")
    if not isinstance(raw_policies, list) or not raw_policies:
        raise ConfigError("policy bundle must contain a non-empty policies array")

    policies = [
        normalize_policy(raw_policy, index)
        for index, raw_policy in enumerate(raw_policies)
    ]
    by_id: dict[str, dict[str, Any]] = {}
    for policy in policies:
        policy_id = policy["policy_id"]
        if policy_id in by_id:
            raise ConfigError(f"duplicate policy_id {policy_id!r}")
        by_id[policy_id] = policy

    initial_raw = raw_bundle.get("initial_policies")
    if not isinstance(initial_raw, dict) or not initial_raw:
        raise ConfigError("policy bundle must contain initial_policies")
    initial: dict[str, str] = {}
    for department, policy_id in initial_raw.items():
        department = _text(department, "initial_policies department")
        policy_id = _text(
            policy_id, f"initial_policies[{department!r}]"
        )
        if department in initial:
            raise ConfigError(f"duplicate initial department {department!r}")
        if policy_id not in by_id:
            raise ConfigError(
                f"initial policy {policy_id!r} for {department!r} is undefined"
            )
        if by_id[policy_id]["department"] != department:
            raise ConfigError(
                f"initial policy {policy_id!r} belongs to "
                f"{by_id[policy_id]['department']!r}, not {department!r}"
            )
        initial[department] = policy_id

    raw_switches = raw_bundle.get("switches", [])
    if raw_switches is None:
        raw_switches = []
    if not isinstance(raw_switches, list):
        raise ConfigError("switches must be an array")
    switches: list[dict[str, Any]] = []
    switch_ids: set[str] = set()
    for index, raw_switch in enumerate(raw_switches):
        if not isinstance(raw_switch, dict):
            raise ConfigError(f"switches[{index}] must be an object")
        switch_id = _text(
            raw_switch.get("switch_id"), f"switches[{index}].switch_id"
        )
        if switch_id in switch_ids:
            raise ConfigError(f"duplicate switch_id {switch_id!r}")
        switch_ids.add(switch_id)
        department = _text(
            raw_switch.get("department"), f"switches[{index}].department"
        )
        if department not in initial:
            raise ConfigError(
                f"switch {switch_id!r} targets department {department!r} "
                "without an initial policy"
            )
        policy_id = _text(
            raw_switch.get("policy_id"), f"switches[{index}].policy_id"
        )
        if policy_id not in by_id:
            raise ConfigError(
                f"switch {switch_id!r} references undefined policy {policy_id!r}"
            )
        if by_id[policy_id]["department"] != department:
            raise ConfigError(
                f"switch {switch_id!r} policy belongs to "
                f"{by_id[policy_id]['department']!r}, not {department!r}"
            )
        switches.append(
            {
                "switch_id": switch_id,
                "department": department,
                "policy_id": policy_id,
                "logical_time": _int(
                    raw_switch.get("logical_time"),
                    f"switches[{index}].logical_time",
                ),
                "sequence": _int(
                    raw_switch.get("sequence", 0),
                    f"switches[{index}].sequence",
                ),
                "reason": str(raw_switch.get("reason", "")),
                "raw": raw_switch,
            }
        )
    switches.sort(
        key=lambda item: (
            item["logical_time"],
            item["sequence"],
            item["switch_id"],
        )
    )

    return {
        "schema_version": 1,
        "logical_time_unit": "SECOND",
        "global_defaults": dict(GLOBAL_DEFAULTS),
        "policies": policies,
        "policies_by_id": {policy["policy_id"]: policy for policy in policies},
        "initial_policies": dict(sorted(initial.items())),
        "switches": switches,
    }


def load_policy_file(path: str) -> dict[str, Any]:
    import json
    from pathlib import Path

    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read policy file {path!r}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"invalid policy JSON in {path!r}: {exc}") from exc
    return normalize_policies(raw)
