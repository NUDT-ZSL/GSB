"""Input normalization for bundles, JSONL streams and companion tables."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


E_INVALID_INPUT = "E_INVALID_INPUT"
E_UNKNOWN_AGENT = "E_UNKNOWN_AGENT"


class InputError(ValueError):
    """A business-level input rejection that must not mutate engine state."""

    def __init__(self, code: str, message: str, *, details: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details is not None:
            result["details"] = self.details
        return result


def _get(item: Mapping[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in item:
            return item[name]
    return default


def _as_int(value: Any, field_name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InputError(E_INVALID_INPUT, f"{field_name} must be an integer")
    if minimum is not None and value < minimum:
        raise InputError(
            E_INVALID_INPUT, f"{field_name} must be >= {minimum}, got {value}"
        )
    return value


def _as_bool(value: Any, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "ready"}:
            return True
        if lowered in {"false", "0", "no", "notready", "not_ready"}:
            return False
    raise InputError(E_INVALID_INPUT, f"{field_name} must be a boolean")


@dataclass(frozen=True, order=True)
class EndpointEvent:
    version: int
    endpoint: str
    ready: bool
    arrival_seq: int
    raw_index: int = field(default=0, compare=False)

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "endpoint": self.endpoint,
            "ready": self.ready,
            "arrival_seq": self.arrival_seq,
        }


@dataclass(frozen=True, order=True)
class SubscriptionInterval:
    agent_id: str
    endpoint: str
    start_version: int = 1
    end_version: int | None = None

    def active_at(self, version: int) -> bool:
        return self.start_version <= version and (
            self.end_version is None or version < self.end_version
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "endpoint": self.endpoint,
            "from_version": self.start_version,
            "to_version": self.end_version,
        }


@dataclass(frozen=True, order=True)
class OfflineWindow:
    agent_id: str
    start_clock: int
    end_clock: int

    def covers(self, clock: int) -> bool:
        return self.start_clock <= clock < self.end_clock

    def as_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "from_clock": self.start_clock,
            "to_clock": self.end_clock,
        }


@dataclass(frozen=True, order=True)
class SnapshotMeta:
    agent_id: str
    version: int
    endpoints: Mapping[str, bool]
    created_clock: int
    reason: str = "periodic"

    def as_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "version": self.version,
            "created_clock": self.created_clock,
            "reason": self.reason,
            "endpoints": dict(sorted(self.endpoints.items())),
        }


@dataclass(frozen=True)
class Bundle:
    events: tuple[EndpointEvent, ...]
    agents: tuple[str, ...]
    subscriptions: tuple[SubscriptionInterval, ...]
    snapshots: tuple[SnapshotMeta, ...]
    initial_endpoints: Mapping[str, bool]
    offline_windows: tuple[OfflineWindow, ...]
    config: Mapping[str, Any]
    truth: Mapping[str, Any] | None = None
    source: str | None = None


def normalize_event(raw: EndpointEvent | Mapping[str, Any], index: int = 0) -> EndpointEvent:
    if isinstance(raw, EndpointEvent):
        return raw
    if not isinstance(raw, Mapping):
        raise InputError(E_INVALID_INPUT, f"event #{index} must be an object")

    version = _as_int(
        _get(raw, "version", "event_version", "eventVersion"),
        f"event #{index} version",
        minimum=1,
    )
    endpoint = _get(raw, "endpoint", "address", "endpoint_address", "endpointAddress")
    if not isinstance(endpoint, str) or not endpoint.strip():
        raise InputError(E_INVALID_INPUT, f"event #{index} endpoint must be non-empty")
    ready = _as_bool(_get(raw, "ready", "is_ready", "ready_state"), f"event #{index} ready")
    arrival_raw = _get(
        raw,
        "arrival_seq",
        "arrival",
        "arrival_sequence",
        "arrival_index",
        "arrivalIndex",
        default=index,
    )
    arrival_seq = _as_int(
        arrival_raw,
        f"event #{index} arrival_seq",
        minimum=0,
    )
    return EndpointEvent(
        version=version,
        endpoint=endpoint.strip(),
        ready=ready,
        arrival_seq=arrival_seq,
        raw_index=index,
    )


def _normalize_interval(raw: Mapping[str, Any], index: int) -> SubscriptionInterval:
    agent_id = _get(raw, "agent_id", "agent", "agentId")
    endpoint = _get(raw, "endpoint", "address", "endpoint_address")
    if not isinstance(agent_id, str) or not agent_id:
        raise InputError(E_INVALID_INPUT, f"subscription #{index} agent_id is invalid")
    if not isinstance(endpoint, str) or not endpoint:
        raise InputError(E_INVALID_INPUT, f"subscription #{index} endpoint is invalid")
    start = _as_int(
        _get(
            raw,
            "start_version",
            "from_version",
            "effective_version",
            "version",
            default=1,
        ),
        f"subscription #{index} start_version",
        minimum=0,
    )
    end_raw = _get(raw, "end_version", "to_version", "until_version", "expires_version")
    end = None if end_raw is None else _as_int(end_raw, f"subscription #{index} end_version", minimum=1)
    if start < 1:
        start = 1
    if end is not None and end < start:
        raise InputError(
            E_INVALID_INPUT,
            f"subscription #{index} ends before it starts ({start}..{end})",
        )
    return SubscriptionInterval(agent_id, endpoint, start, end)


def _intervals_from_changes(
    changes: Sequence[Mapping[str, Any]], known_agents: set[str] | None
) -> list[SubscriptionInterval]:
    """Convert subscribe/unsubscribe directives to non-overlapping intervals."""

    normalized: dict[tuple[str, str], list[tuple[int, str]]] = {}
    for index, raw in enumerate(changes):
        agent_id = _get(raw, "agent_id", "agent", "agentId")
        endpoint = _get(raw, "endpoint", "address")
        action = _get(raw, "action", "operation", "kind")
        version = _as_int(
            _get(raw, "version", "effective_version", "at_version"),
            f"subscription change #{index} version",
            minimum=0,
        )
        if not isinstance(agent_id, str) or not agent_id:
            raise InputError(
                E_INVALID_INPUT, f"subscription change #{index} agent_id is invalid"
            )
        if known_agents is not None and agent_id not in known_agents:
            raise InputError(
                E_UNKNOWN_AGENT,
                f"unknown agent {agent_id!r} in subscription change",
                details={"agent_id": agent_id, "index": index},
            )
        if not isinstance(endpoint, str) or not endpoint:
            raise InputError(
                E_INVALID_INPUT, f"subscription change #{index} endpoint is invalid"
            )
        if not isinstance(action, str) or action.lower() not in {
            "subscribe",
            "unsubscribe",
            "on",
            "off",
        }:
            raise InputError(
                E_INVALID_INPUT, f"subscription change #{index} action is invalid"
            )
        normalized.setdefault((agent_id, endpoint), []).append(
            (version, action.lower())
        )

    intervals: list[SubscriptionInterval] = []
    for (agent_id, endpoint), directives in sorted(normalized.items()):
        active_start: int | None = None
        for version, action in sorted(directives):
            subscribing = action in {"subscribe", "on"}
            if subscribing and active_start is None:
                active_start = max(1, version)
            elif not subscribing and active_start is not None:
                intervals.append(
                    SubscriptionInterval(
                        agent_id, endpoint, active_start, max(version, active_start + 1)
                    )
                )
                active_start = None
        if active_start is not None:
            intervals.append(SubscriptionInterval(agent_id, endpoint, active_start, None))
    return intervals


def _subscription_records(
    raw_subscriptions: Any, known_agents: set[str] | None
) -> list[SubscriptionInterval]:
    if raw_subscriptions is None:
        return []

    if isinstance(raw_subscriptions, Mapping):
        # Compact table: {"agent-a": ["endpoint-1", ...]}.
        wrapper_keys = {
            "subscriptions",
            "subscription_table",
            "subscription_changes",
        }
        if wrapper_keys.intersection(raw_subscriptions):
            raw_subscriptions = _get(
                raw_subscriptions,
                "subscriptions",
                "subscription_table",
                "subscription_changes",
                default=[],
            )
        elif all(
            isinstance(value, (list, tuple))
            for value in raw_subscriptions.values()
        ):
            intervals: list[SubscriptionInterval] = []
            for agent_id, endpoints in raw_subscriptions.items():
                if not isinstance(agent_id, str) or not agent_id:
                    raise InputError(E_INVALID_INPUT, "subscription agent_id is invalid")
                if known_agents is not None and agent_id not in known_agents:
                    raise InputError(
                        E_UNKNOWN_AGENT,
                        f"unknown agent {agent_id!r} in subscriptions",
                        details={"agent_id": agent_id},
                    )
                for endpoint in endpoints:
                    if not isinstance(endpoint, str) or not endpoint:
                        raise InputError(E_INVALID_INPUT, "subscription endpoint is invalid")
                    intervals.append(SubscriptionInterval(agent_id, endpoint, 1, None))
            return intervals
        else:
            raise InputError(E_INVALID_INPUT, "subscriptions table is invalid")

    if not isinstance(raw_subscriptions, list):
        raise InputError(E_INVALID_INPUT, "subscriptions must be a list or table")

    if raw_subscriptions and all(
        isinstance(item, Mapping)
        and _get(item, "action", "operation", "kind") is not None
        for item in raw_subscriptions
    ):
        return _intervals_from_changes(raw_subscriptions, known_agents)

    intervals = []
    for index, raw in enumerate(raw_subscriptions):
        if not isinstance(raw, Mapping):
            raise InputError(
                E_INVALID_INPUT, f"subscription #{index} must be an object"
            )
        interval = _normalize_interval(raw, index)
        if known_agents is not None and interval.agent_id not in known_agents:
            raise InputError(
                E_UNKNOWN_AGENT,
                f"unknown agent {interval.agent_id!r} in subscriptions",
                details={"agent_id": interval.agent_id, "index": index},
            )
        intervals.append(interval)
    return intervals


def _merge_intervals(
    intervals: Iterable[SubscriptionInterval],
) -> tuple[SubscriptionInterval, ...]:
    ordered = sorted(
        intervals,
        key=lambda item: (
            item.agent_id,
            item.endpoint,
            item.start_version,
            item.end_version if item.end_version is not None else 2**63,
        ),
    )
    merged: list[SubscriptionInterval] = []
    for interval in ordered:
        if not merged:
            merged.append(interval)
            continue
        previous = merged[-1]
        same_pair = (
            previous.agent_id == interval.agent_id
            and previous.endpoint == interval.endpoint
        )
        overlaps = (
            previous.end_version is None
            or interval.start_version <= previous.end_version
        )
        if same_pair and overlaps:
            if previous.end_version is None:
                continue
            if interval.end_version is None:
                merged[-1] = SubscriptionInterval(
                    previous.agent_id, previous.endpoint, previous.start_version, None
                )
            else:
                merged[-1] = SubscriptionInterval(
                    previous.agent_id,
                    previous.endpoint,
                    previous.start_version,
                    max(previous.end_version, interval.end_version),
                )
        else:
            merged.append(interval)
    return tuple(merged)


def _extract_agent_ids(raw_agents: Any) -> list[str]:
    if raw_agents is None:
        return []
    if not isinstance(raw_agents, list):
        raise InputError(E_INVALID_INPUT, "agents must be a list")
    result: list[str] = []
    for index, item in enumerate(raw_agents):
        if isinstance(item, str):
            agent_id = item
        elif isinstance(item, Mapping):
            agent_id = _get(item, "agent_id", "id", "agent")
        else:
            agent_id = None
        if not isinstance(agent_id, str) or not agent_id:
            raise InputError(E_INVALID_INPUT, f"agent #{index} id is invalid")
        result.append(agent_id)
    if len(set(result)) != len(result):
        raise InputError(E_INVALID_INPUT, "duplicate agent ids")
    return result


def _normalize_offline_windows(
    raw: Any, known_agents: set[str] | None
) -> tuple[OfflineWindow, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise InputError(E_INVALID_INPUT, "offline_windows must be a list")
    windows: list[OfflineWindow] = []
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise InputError(
                E_INVALID_INPUT, f"offline window #{index} must be an object"
            )
        agent_id = _get(item, "agent_id", "agent", "agentId")
        if not isinstance(agent_id, str) or not agent_id:
            raise InputError(
                E_INVALID_INPUT, f"offline window #{index} agent_id is invalid"
            )
        if known_agents is not None and agent_id not in known_agents:
            raise InputError(
                E_UNKNOWN_AGENT,
                f"unknown agent {agent_id!r} in offline windows",
                details={"agent_id": agent_id, "index": index},
            )
        start = _as_int(
            _get(item, "from_clock", "start_clock", "from_version", "start_version"),
            f"offline window #{index} start",
            minimum=0,
        )
        end = _as_int(
            _get(item, "to_clock", "end_clock", "to_version", "end_version"),
            f"offline window #{index} end",
            minimum=0,
        )
        if end <= start:
            raise InputError(
                E_INVALID_INPUT,
                f"offline window #{index} must end after it starts",
            )
        windows.append(OfflineWindow(agent_id, start, end))
    return tuple(sorted(windows))


def _normalize_snapshots(
    raw: Any, known_agents: set[str] | None
) -> tuple[SnapshotMeta, ...]:
    if raw is None:
        return ()
    if isinstance(raw, Mapping):
        raw = _get(raw, "snapshots", "snapshot_metadata", default=[])
    if not isinstance(raw, list):
        raise InputError(E_INVALID_INPUT, "snapshots must be a list")

    snapshots: list[SnapshotMeta] = []
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise InputError(
                E_INVALID_INPUT, f"snapshot #{index} must be an object"
            )
        agent_id = _get(item, "agent_id", "agent", "agentId")
        if not isinstance(agent_id, str) or not agent_id:
            raise InputError(
                E_INVALID_INPUT, f"snapshot #{index} agent_id is invalid"
            )
        if known_agents is not None and agent_id not in known_agents:
            raise InputError(
                E_UNKNOWN_AGENT,
                f"unknown agent {agent_id!r} in snapshots",
                details={"agent_id": agent_id, "index": index},
            )
        version = _as_int(
            _get(item, "version", "snapshot_version"),
            f"snapshot #{index} version",
            minimum=0,
        )
        created_clock = _as_int(
            _get(item, "created_clock", "clock", "arrival_clock", default=version),
            f"snapshot #{index} created_clock",
            minimum=0,
        )
        raw_endpoints = _get(item, "endpoints", "endpoint_states", default={})
        if not isinstance(raw_endpoints, Mapping):
            raise InputError(
                E_INVALID_INPUT, f"snapshot #{index} endpoints must be an object"
            )
        endpoints: dict[str, bool] = {}
        for endpoint, ready in raw_endpoints.items():
            if not isinstance(endpoint, str) or not endpoint:
                raise InputError(
                    E_INVALID_INPUT, f"snapshot #{index} endpoint is invalid"
                )
            endpoints[endpoint] = _as_bool(ready, f"snapshot #{index} ready")
        reason = _get(item, "reason", default="periodic")
        if not isinstance(reason, str):
            reason = str(reason)
        snapshots.append(
            SnapshotMeta(
                agent_id=agent_id,
                version=version,
                endpoints=endpoints,
                created_clock=created_clock,
                reason=reason,
            )
        )
    return tuple(sorted(snapshots, key=lambda s: (s.agent_id, s.version, s.created_clock)))


def _normalize_initial_endpoints(raw: Any) -> dict[str, bool]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise InputError(E_INVALID_INPUT, "initial_endpoints must be an object")
    return {
        str(endpoint): _as_bool(ready, f"initial endpoint {endpoint}")
        for endpoint, ready in sorted(raw.items(), key=lambda pair: str(pair[0]))
    }


def _merge_known_agents(bundle_agents: list[str], *collections: Iterable[str]) -> list[str]:
    known = set(bundle_agents)
    for collection in collections:
        known.update(collection)
    return sorted(known)


def bundle_from_dict(data: Mapping[str, Any], *, source: str | None = None) -> Bundle:
    if not isinstance(data, Mapping):
        raise InputError(E_INVALID_INPUT, "bundle must be an object")

    raw_events = _get(data, "events", "event_stream", default=[])
    if not isinstance(raw_events, list):
        raise InputError(E_INVALID_INPUT, "events must be a list")
    events = tuple(normalize_event(item, index) for index, item in enumerate(raw_events))

    explicit_agents_raw = _get(data, "agents", default=None)
    explicit_agents = _extract_agent_ids(explicit_agents_raw)

    # Derive agents when the caller did not provide an explicit registry.  If an
    # explicit registry exists it remains authoritative, which makes an unknown
    # agent identifier a testable business error.
    known_for_validation: set[str] | None = set(explicit_agents) if explicit_agents_raw is not None else None

    subscriptions = _merge_intervals(
        _subscription_records(
            _get(data, "subscriptions", "subscription_table", "subscription_changes"),
            known_for_validation,
        )
    )
    snapshots = _normalize_snapshots(
        _get(data, "snapshots", "snapshot_metadata"), known_for_validation
    )
    offline_windows = _normalize_offline_windows(
        _get(data, "offline_windows", "availability"), known_for_validation
    )

    if explicit_agents_raw is None:
        agents = _merge_known_agents(
            [],
            (item.agent_id for item in subscriptions),
            (item.agent_id for item in snapshots),
            (item.agent_id for item in offline_windows),
        )
    else:
        agents = explicit_agents

    initial_endpoints = _normalize_initial_endpoints(
        _get(data, "initial_endpoints", "initial_endpoint_states", default={})
    )
    config_raw = _get(data, "config", default={})
    if not isinstance(config_raw, Mapping):
        raise InputError(E_INVALID_INPUT, "config must be an object")
    truth = _get(data, "truth", "reference_truth")
    if truth is not None and not isinstance(truth, Mapping):
        raise InputError(E_INVALID_INPUT, "truth must be an object")

    return Bundle(
        events=events,
        agents=tuple(agents),
        subscriptions=subscriptions,
        snapshots=snapshots,
        initial_endpoints=initial_endpoints,
        offline_windows=offline_windows,
        config=dict(config_raw),
        truth=dict(truth) if truth is not None else None,
        source=source,
    )


_BUNDLE_EMPTY: dict[str, Any] = {}


def _read_json_file(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise InputError(E_INVALID_INPUT, f"input file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(
            E_INVALID_INPUT, f"invalid JSON in {path}: {exc}", details={"path": str(path)}
        ) from exc


def load_event_jsonl(path: str | Path) -> tuple[EndpointEvent, ...]:
    source = Path(path)
    events: list[EndpointEvent] = []
    try:
        with source.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    raw = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise InputError(
                        E_INVALID_INPUT,
                        f"invalid JSONL at {source}:{line_number}: {exc}",
                    ) from exc
                events.append(normalize_event(raw, len(events)))
    except FileNotFoundError as exc:
        raise InputError(E_INVALID_INPUT, f"input file not found: {source}") from exc
    return tuple(events)


def load_bundle(path_or_data: str | Path | Mapping[str, Any]) -> Bundle:
    """Load a JSON bundle or a JSONL event stream."""

    if isinstance(path_or_data, Mapping):
        return bundle_from_dict(path_or_data, source="<memory>")

    source = Path(path_or_data)
    if source.suffix.lower() == ".jsonl":
        events = load_event_jsonl(source)
        return Bundle(
            events=events,
            agents=(),
            subscriptions=(),
            snapshots=(),
            initial_endpoints={},
            offline_windows=(),
            config={},
            truth=None,
            source=str(source),
        )
    data = _read_json_file(source)
    if isinstance(data, list):
        data = {"events": data}
    if not isinstance(data, Mapping):
        raise InputError(E_INVALID_INPUT, f"bundle {source} must contain an object")
    return bundle_from_dict(data, source=str(source))


def merge_bundles(
    base: Bundle,
    *,
    events: Iterable[EndpointEvent | Mapping[str, Any]] | None = None,
    agents: Iterable[str] | None = None,
    subscriptions: Any = None,
    snapshots: Any = None,
    offline_windows: Any = None,
    initial_endpoints: Mapping[str, bool] | None = None,
    truth: Mapping[str, Any] | None = None,
    config: Mapping[str, Any] | None = None,
    source: str | None = None,
) -> Bundle:
    """Overlay companion files on top of a bundle without losing metadata."""

    merged_agents = set(base.agents)
    if agents is not None:
        merged_agents.update(agents)
    known = set(merged_agents) if agents is not None or base.agents else None

    new_subscriptions = (
        _subscription_records(subscriptions, known) if subscriptions is not None else []
    )
    new_snapshots = (
        _normalize_snapshots(snapshots, known) if snapshots is not None else ()
    )
    new_offline = (
        _normalize_offline_windows(offline_windows, known)
        if offline_windows is not None
        else ()
    )

    if agents is None and not base.agents:
        merged_agents.update(
            {item.agent_id for item in new_subscriptions}
            | {item.agent_id for item in new_snapshots}
            | {item.agent_id for item in new_offline}
        )

    new_events = (
        tuple(
            normalize_event(item, len(base.events) + index)
            for index, item in enumerate(events)
        )
        if events is not None
        else ()
    )
    merged_config = dict(base.config)
    if config:
        merged_config.update(config)
    merged_initial = dict(base.initial_endpoints)
    if initial_endpoints:
        merged_initial.update(initial_endpoints)

    return Bundle(
        events=tuple(sorted(base.events + new_events, key=lambda e: (e.version, e.arrival_seq, e.raw_index))),
        agents=tuple(sorted(merged_agents)),
        subscriptions=_merge_intervals(base.subscriptions + tuple(new_subscriptions)),
        snapshots=tuple(
            sorted(
                dedupe_snapshots(base.snapshots + tuple(new_snapshots)),
                key=lambda s: (s.agent_id, s.version, s.created_clock),
            )
        ),
        initial_endpoints=merged_initial,
        offline_windows=tuple(
            sorted(dedupe_offline(base.offline_windows + tuple(new_offline)))
        ),
        config=merged_config,
        truth=truth if truth is not None else base.truth,
        source=source if source is not None else base.source,
    )


def dedupe_snapshots(items: Iterable[SnapshotMeta]) -> list[SnapshotMeta]:
    result: dict[tuple[str, int, int, str], SnapshotMeta] = {}
    for item in items:
        result[(item.agent_id, item.version, item.created_clock, item.reason)] = item
    return [result[key] for key in sorted(result)]


def dedupe_offline(items: Iterable[OfflineWindow]) -> list[OfflineWindow]:
    result: dict[tuple[str, int, int], OfflineWindow] = {}
    for item in items:
        result[(item.agent_id, item.start_clock, item.end_clock)] = item
    return [result[key] for key in sorted(result)]


def load_companion_events(path: str | Path | None) -> tuple[EndpointEvent, ...]:
    if path is None:
        return ()
    source = Path(path)
    if source.suffix.lower() in {".jsonl", ".ndjson"}:
        return load_event_jsonl(source)
    data = _read_json_file(source)
    if isinstance(data, list):
        raw_events = data
    elif isinstance(data, Mapping):
        raw_events = _get(data, "events", "event_stream", default=[])
    else:
        raise InputError(E_INVALID_INPUT, f"event file {source} has invalid shape")
    if not isinstance(raw_events, list):
        raise InputError(E_INVALID_INPUT, f"event file {source} has no event list")
    return tuple(normalize_event(item, index) for index, item in enumerate(raw_events))


def load_metadata(path: str | Path | None) -> Mapping[str, Any]:
    if path is None:
        return _BUNDLE_EMPTY
    data = _read_json_file(Path(path))
    if not isinstance(data, Mapping):
        raise InputError(E_INVALID_INPUT, f"metadata file {path} must be an object")
    return data
