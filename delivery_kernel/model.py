from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import InputContractError
from .io_utils import (
    first_present,
    get_field,
    parse_bool,
    parse_float,
    parse_int,
    read_json,
)


@dataclass(frozen=True)
class GroupConfig:
    group_id: str
    weight: float = 1.0
    quota_min: int = 0
    quota_max: int = 10_000
    declared_quota: int | None = None
    capacity_per_round: int | None = None
    capacity_per_s: float | None = None
    threshold: int = 100_000
    heartbeat_interval_ms: int = 10_000
    role: str = "generic"
    sla_latency: bool = False
    partitions: tuple[str, ...] = ()
    initial_offsets: dict[str, int] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def weight_scaled(self) -> int:
        return max(1, int(round(self.weight * 1_000_000)))


@dataclass(frozen=True)
class DeliveryConfig:
    round_interval_ms: int = 250
    timeline_interval_ms: int = 1000
    time_unit: str = "ms"
    total_slots: int = 240
    policy_mode: str = "adaptive"
    heartbeat_interval_ms: int = 10_000
    heartbeat_guard: bool = True
    heartbeat_reserve: int = 0
    retry_delay_ms: int = 500
    drain_window_ms: int = 600_000
    recovery_deadline_ms: int = 180_000
    memory_profile: str = "balanced"
    default_threshold: int = 5_000
    stress_windows: tuple[dict[str, Any], ...] = ()
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    def effective_capacity_per_round(self, group: GroupConfig, time_ms: int) -> int | None:
        factor = 1.0
        for window in self.stress_windows:
            start = parse_int(window.get("start_ms", window.get("start", 0)))
            end = parse_int(window.get("end_ms", window.get("end", 0)))
            target = str(window.get("group_id", "")).strip()
            if start <= time_ms < end and (not target or target == group.group_id or target == group.role):
                factor = min(factor, parse_float(window.get("capacity_factor", window.get("factor", 1.0)), 1.0))
        if group.capacity_per_round is not None:
            return max(0, int(group.capacity_per_round * factor))
        if group.capacity_per_s is not None:
            return max(0, int(group.capacity_per_s * self.round_interval_ms / 1000.0 * factor))
        return None


@dataclass(frozen=True)
class InputPaths:
    root: Path
    arrivals: Path | None = None
    groups: Path | None = None
    config: Path | None = None
    events: Path | None = None
    scenario: Path | None = None
    manifest: Path | None = None


ARRIVAL_NAMES = (
    "arrivals.jsonl", "arrival_records.jsonl", "message_arrivals.jsonl", "messages.jsonl",
    "arrivals.json", "messages.json", "arrivals.csv", "messages.csv",
    "arrival_records.csv", "message_arrivals.csv",
)
GROUP_NAMES = (
    "groups.json", "subscription_groups.json", "consumer_groups.json", "group_capabilities.json",
    "capabilities.json", "groups.jsonl", "subscription_groups.jsonl", "consumer_groups.jsonl",
    "groups.csv", "capabilities.csv",
)
CONFIG_NAMES = (
    "delivery_config.json", "config.json", "delivery.json", "quota_config.json", "bus_config.json",
    "delivery_config.yaml", "config.yaml",
)
EVENT_NAMES = (
    "confirmation_events.jsonl", "ack_failure_events.jsonl", "confirmation_failure_events.jsonl",
    "confirmations.jsonl", "ack_events.jsonl", "events.jsonl", "consumer_events.jsonl",
    "confirmation_events.json", "events.json", "ack_events.json", "events.csv",
    "confirmation_events.csv",
)
SCENARIO_NAMES = ("scenario.json", "workload.json", "stress.json", "manifest.json")


def _find_existing(directory: Path, names: tuple[str, ...]) -> Path | None:
    for name in names:
        candidate = directory / name
        if candidate.is_file():
            return candidate
        gz = directory / f"{name}.gz"
        if gz.is_file():
            return gz
    return None


def discover_inputs(input_path: str | Path) -> InputPaths:
    path = Path(input_path).expanduser().resolve()
    if not path.exists():
        raise InputContractError(f"input path does not exist: {path}")
    if path.is_file():
        if path.name == "manifest.json":
            return _paths_from_manifest(path.parent, path)
        raise InputContractError(
            "input must be a directory or manifest.json; a single raw stream cannot provide "
            "group capabilities and delivery configuration"
        )
    manifest = path / "manifest.json"
    if manifest.is_file():
        return _paths_from_manifest(path, manifest)
    return InputPaths(
        root=path,
        arrivals=_find_existing(path, ARRIVAL_NAMES),
        groups=_find_existing(path, GROUP_NAMES),
        config=_find_existing(path, CONFIG_NAMES),
        events=_find_existing(path, EVENT_NAMES),
        scenario=_find_existing(path, ("scenario.json", "workload.json", "stress.json")),
        manifest=None,
    )


def _resolve_manifest_file(root: Path, value: Any) -> Path | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    if not text:
        return None
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = root / candidate
    return candidate.resolve() if candidate.exists() else candidate


def _paths_from_manifest(root: Path, manifest_path: Path) -> InputPaths:
    payload = read_json(manifest_path)
    if not isinstance(payload, dict):
        raise InputContractError(f"{manifest_path}: manifest must be a JSON object")
    files = payload.get("files") if isinstance(payload.get("files"), dict) else payload

    def pick(*keys: str, fallback_names: tuple[str, ...] = ()) -> Path | None:
        for key in keys:
            if key in files and files[key] is not None:
                candidate = _resolve_manifest_file(root, files[key])
                if candidate is not None:
                    return candidate
        return _find_existing(root, fallback_names) if fallback_names else None

    return InputPaths(
        root=root,
        manifest=manifest_path,
        arrivals=pick("arrivals", "arrival_records", "messages", fallback_names=ARRIVAL_NAMES),
        groups=pick("groups", "subscription_groups", "consumer_groups", "capabilities", fallback_names=GROUP_NAMES),
        config=pick("config", "delivery_config", "delivery", fallback_names=CONFIG_NAMES),
        events=pick("events", "confirmation_events", "ack_failure_events", "consumer_events", fallback_names=EVENT_NAMES),
        scenario=pick("scenario", "workload", "stress", fallback_names=("scenario.json", "workload.json", "stress.json")),
    )


def _as_dict_list(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        for key in ("groups", "subscription_groups", "consumer_groups", "capabilities", "items"):
            if isinstance(value.get(key), list):
                return [item for item in value[key] if isinstance(item, dict)]
        return [value]
    raise InputContractError("group configuration must be an object or array")


def load_groups(path: Path | None, config: DeliveryConfig | None = None) -> list[GroupConfig]:
    if path is None:
        return [
            GroupConfig("online_judge", weight=4, quota_min=8, quota_max=120, role="online", sla_latency=True),
            GroupConfig("batch_archive", weight=3, quota_min=4, quota_max=100, role="archive"),
            GroupConfig("dashboard", weight=2, quota_min=4, quota_max=80, role="dashboard"),
        ]
    payload = read_json(path)
    rows = _as_dict_list(payload)
    groups: list[GroupConfig] = []
    seen: set[str] = set()
    for index, row in enumerate(rows):
        group_id = str(first_present(row, "group_id", "group_name", default=f"group-{index + 1}")).strip()
        if not group_id:
            group_id = f"group-{index + 1}"
        if group_id in seen:
            raise InputContractError(f"duplicate subscription group: {group_id}")
        seen.add(group_id)
        initial_raw = get_field(row, "initial_offsets", {})
        initial: dict[str, int] = {}
        if isinstance(initial_raw, dict):
            for partition, offset in initial_raw.items():
                initial[str(partition)] = parse_int(offset)
        elif isinstance(initial_raw, list):
            for item in initial_raw:
                if isinstance(item, dict):
                    partition = str(get_field(item, "partition", "default"))
                    initial[partition] = parse_int(get_field(item, "offset", 0))
        partitions_raw = get_field(row, "partitions", ())
        if isinstance(partitions_raw, str):
            partitions = tuple(part for part in re_split(partitions_raw) if part)
        elif isinstance(partitions_raw, list):
            partitions = tuple(str(item) for item in partitions_raw)
        else:
            partitions = ()
        role = str(get_field(row, "role", get_field(row, "group_role", "generic")) or "generic")
        sla = parse_bool(get_field(row, "sla_latency", get_field(row, "latency_sla", False)), False)
        if group_id in {"online_judge", "online-judge", "online", "在线判定", "在线判定组"} or "online" in role or "在线" in group_id:
            role = "online"
            sla = True
        threshold = parse_int(get_field(row, "threshold"), (config.default_threshold if config else 5000))
        groups.append(
            GroupConfig(
                group_id=group_id,
                weight=max(0.000001, parse_float(get_field(row, "weight"), 1.0)),
                quota_min=max(0, parse_int(get_field(row, "quota_min"), 0)),
                quota_max=max(0, parse_int(get_field(row, "quota_max"), 10_000)),
                declared_quota=(parse_int(get_field(row, "declared_quota")) if get_field(row, "declared_quota") is not None else None),
                capacity_per_round=(parse_int(get_field(row, "capacity_per_round")) if get_field(row, "capacity_per_round") is not None else None),
                capacity_per_s=(parse_float(get_field(row, "capacity_per_s")) if get_field(row, "capacity_per_s") is not None else None),
                threshold=threshold,
                heartbeat_interval_ms=parse_int(get_field(row, "heartbeat_interval_ms"), 10_000),
                role=role,
                sla_latency=sla,
                partitions=partitions,
                initial_offsets=initial,
                raw=row,
            )
        )
    if not groups:
        raise InputContractError(f"{path}: no subscription groups declared")
    return groups


def re_split(text: str) -> list[str]:
    import re

    return re.split(r"[\s,;|]+", text)


def load_config(path: Path | None) -> DeliveryConfig:
    if path is None:
        return DeliveryConfig()
    payload = read_json(path)
    if not isinstance(payload, dict):
        raise InputContractError(f"{path}: configuration must be an object")
    windows = payload.get("stress_windows", payload.get("capacity_windows", ()))
    if not isinstance(windows, list):
        windows = []
    return DeliveryConfig(
        round_interval_ms=max(1, parse_int(first_present(payload, "round_interval_ms", "round_interval", default=250), 250)),
        timeline_interval_ms=max(
            1,
            parse_int(first_present(payload, "timeline_interval_ms", "snapshot_interval_ms", default=1000), 1000),
        ),
        time_unit=str(get_field(payload, "time_unit", "ms") or "ms").lower(),
        total_slots=max(
            1,
            parse_int(first_present(payload, "total_slots", "total_quota", "slot_capacity", default=240), 240),
        ),
        policy_mode=str(
            first_present(payload, "policy_mode", "allocation_policy", default="adaptive") or "adaptive"
        ).lower(),
        heartbeat_interval_ms=parse_int(get_field(payload, "heartbeat_interval_ms", default=10_000), 10_000),
        heartbeat_guard=parse_bool(get_field(payload, "heartbeat_guard"), True),
        heartbeat_reserve=parse_int(get_field(payload, "heartbeat_reserve"), 0),
        retry_delay_ms=parse_int(get_field(payload, "retry_delay_ms"), 500),
        drain_window_ms=parse_int(get_field(payload, "drain_window_ms"), 600_000),
        recovery_deadline_ms=parse_int(get_field(payload, "recovery_deadline_ms"), 180_000),
        memory_profile=str(first_present(payload, "memory_profile", "profile", default="balanced") or "balanced").lower(),
        default_threshold=parse_int(
            first_present(payload, "default_threshold", "threshold", default=5000), 5000
        ),
        stress_windows=tuple(item for item in windows if isinstance(item, dict)),
        raw=payload,
    )


class LatencyHistogram:
    __slots__ = ("bins", "overflow", "count", "total", "maximum")

    def __init__(self, max_ms: int = 60_000) -> None:
        self.bins = [0] * (max_ms + 1)
        self.overflow = 0
        self.count = 0
        self.total = 0
        self.maximum = 0

    def add(self, latency_ms: int) -> None:
        value = max(0, int(latency_ms))
        self.count += 1
        self.total += value
        self.maximum = max(self.maximum, value)
        if value < len(self.bins):
            self.bins[value] += 1
        else:
            self.overflow += 1

    def percentile(self, percentile: float) -> int:
        if self.count == 0:
            return 0
        target = percentile / 100.0 * self.count
        cumulative = 0
        for index, value in enumerate(self.bins):
            cumulative += value
            if cumulative >= target:
                return index
        return len(self.bins) - 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "p50_ms": self.percentile(50),
            "p95_ms": self.percentile(95),
            "p99_ms": self.percentile(99),
            "avg_ms": round(self.total / self.count, 3) if self.count else 0,
            "max_ms": self.maximum,
            "overflow_above_ms": len(self.bins) - 1,
            "overflow_count": self.overflow,
        }


def bounded_weighted_allocation(
    total: int,
    groups: list[GroupConfig],
    weights: dict[str, float] | None = None,
    *,
    lower: str = "quota_min",
    upper: str = "quota_max",
) -> dict[str, int]:
    """Allocate integer slots with weighted largest remainder and bounds."""
    if not groups:
        return {}
    weight_map = weights or {group.group_id: group.weight for group in groups}
    lower_map = {group.group_id: max(0, int(getattr(group, lower))) for group in groups}
    upper_map = {group.group_id: max(lower_map[group.group_id], int(getattr(group, upper))) for group in groups}
    result = {group.group_id: lower_map[group.group_id] for group in groups}
    floor_sum = sum(result.values())
    if floor_sum >= total:
        return result
    remaining = total - floor_sum
    active = [group.group_id for group in groups if result[group.group_id] < upper_map[group.group_id]]
    weight_total = sum(max(0.000001, weight_map.get(group_id, 1.0)) for group_id in active) or 1.0
    raw = {group_id: remaining * max(0.000001, weight_map.get(group_id, 1.0)) / weight_total for group_id in active}
    base = {group_id: min(upper_map[group_id] - result[group_id], int(value)) for group_id, value in raw.items()}
    for group_id, value in base.items():
        result[group_id] += value
    left = remaining - sum(base.values())
    candidates = sorted(
        active,
        key=lambda group_id: (
            -(raw[group_id] - math_floor(raw[group_id])),
            group_id,
        ),
    )
    guard = 0
    while left > 0 and guard < total * 2 + len(groups):
        progressed = False
        for group_id in candidates:
            if left <= 0:
                break
            if result[group_id] < upper_map[group_id]:
                result[group_id] += 1
                left -= 1
                progressed = True
        if not progressed:
            break
        guard += 1
    return result


def math_floor(value: float) -> int:
    import math

    return math.floor(value)
