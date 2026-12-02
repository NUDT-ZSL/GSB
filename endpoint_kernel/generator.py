"""Deterministic local data generator for endpoint reconciliation tests."""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from .input import EndpointEvent, OfflineWindow, SnapshotMeta, SubscriptionInterval


E_INVALID_CONFIG = "E_INVALID_CONFIG"


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int = 42
    events: int = 1200
    endpoints: int = 24
    agents: int = 6
    max_arrival_delay: int = 18
    duplicate_rate: float = 0.12
    subscription_changes: int = 8
    offline_agents: int = 2
    offline_duration: int = 36
    lag_threshold: int = 24
    delay_limit: int = 25
    scenario: str = "full"

    def validate(self) -> None:
        if self.scenario not in {
            "full",
            "out_of_order",
            "duplicates",
            "gap",
            "subscription",
            "offline",
        }:
            raise ValueError(
                f"unknown scenario {self.scenario!r}; expected full, out_of_order, "
                "duplicates, gap, subscription or offline"
            )
        if self.events < 4:
            raise ValueError("events must be >= 4")
        if self.endpoints < 1:
            raise ValueError("endpoints must be >= 1")
        if self.agents < 1:
            raise ValueError("agents must be >= 1")
        if self.max_arrival_delay < 0:
            raise ValueError("max_arrival_delay must be >= 0")
        if not 0 <= self.duplicate_rate <= 1:
            raise ValueError("duplicate_rate must be between 0 and 1")
        if self.subscription_changes < 0 or self.offline_agents < 0:
            raise ValueError("change and offline counts must be >= 0")
        if self.offline_duration < 1:
            raise ValueError("offline_duration must be >= 1")
        if self.lag_threshold < 0 or self.delay_limit < 0:
            raise ValueError("threshold and delay_limit must be >= 0")
        if self.offline_agents > self.agents:
            raise ValueError("offline_agents cannot exceed agents")


def _endpoint_name(index: int) -> str:
    return f"10.42.{index // 16}.{index % 16}"


def _agent_name(index: int) -> str:
    return f"builder-{index:02d}"


def _active_endpoints(
    subscriptions: Iterable[SubscriptionInterval], agent_id: str, version: int
) -> set[str]:
    return {
        item.endpoint
        for item in subscriptions
        if item.agent_id == agent_id and item.active_at(version)
    }


def _global_state_through(
    events: Iterable[EndpointEvent],
    initial: Mapping[str, bool],
    version: int,
) -> dict[str, bool]:
    state = dict(initial)
    for event in sorted(events, key=lambda item: (item.version, item.arrival_seq)):
        if event.version > version:
            break
        state[event.endpoint] = event.ready
    return state


def _view_through(
    events: Iterable[EndpointEvent],
    subscriptions: Iterable[SubscriptionInterval],
    initial: Mapping[str, bool],
    agent_id: str,
    version: int,
) -> tuple[dict[str, bool], int]:
    """Independent truth replay used only by the generator and tests."""

    ordered = sorted(events, key=lambda item: (item.version, item.arrival_seq))
    global_state = dict(initial)
    view: dict[str, bool] = {}
    active: set[str] = set()
    view_version = 0

    for event in ordered:
        if event.version > version:
            break
        global_state[event.endpoint] = event.ready
        active_after = _active_endpoints(subscriptions, agent_id, event.version)
        added = active_after - active
        removed = active - active_after
        for endpoint in sorted(added):
            if endpoint in global_state:
                view[endpoint] = global_state[endpoint]
        for endpoint in sorted(removed):
            view.pop(endpoint, None)
        if added or removed:
            view_version = event.version
        if event.endpoint in active_after:
            view[event.endpoint] = event.ready
            view_version = event.version
        active = active_after
    return view, view_version


def _generate_subscriptions(
    rng: random.Random,
    agents: list[str],
    endpoints: list[str],
    config: GeneratorConfig,
) -> tuple[list[dict[str, Any]], set[tuple[str, str]]]:
    intervals: list[dict[str, Any]] = []
    active: dict[tuple[str, str], int] = {}

    # Every endpoint starts visible to one agent; a stable subset is also visible
    # to a second agent so comparisons exercise multiple subscriptions.
    for index, endpoint in enumerate(endpoints):
        agent = agents[index % len(agents)]
        active[(agent, endpoint)] = 1
        intervals.append(
            {
                "agent_id": agent,
                "endpoint": endpoint,
                "from_version": 1,
                "to_version": None,
            }
        )
        if index % 5 == 0 and len(agents) > 1:
            second_agent = agents[(index + 1) % len(agents)]
            active[(second_agent, endpoint)] = 1
            intervals.append(
                {
                    "agent_id": second_agent,
                    "endpoint": endpoint,
                    "from_version": 1,
                    "to_version": None,
                }
            )

    changes = config.subscription_changes
    if config.scenario == "subscription":
        changes = max(changes, config.agents * 2)
    changes = min(changes, max(0, config.events // 2))
    versions = sorted(
        {
            max(2, (config.events * (index + 1)) // (changes + 2))
            for index in range(changes)
        }
    )

    for index, version in enumerate(versions):
        agent = agents[index % len(agents)]
        endpoint = endpoints[(index * 3 + config.seed) % len(endpoints)]
        key = (agent, endpoint)
        if key in active:
            start = active.pop(key)
            intervals.append(
                {
                    "agent_id": agent,
                    "endpoint": endpoint,
                    "from_version": start,
                    "to_version": version,
                }
            )
        else:
            active[key] = version
            intervals.append(
                {
                    "agent_id": agent,
                    "endpoint": endpoint,
                    "from_version": version,
                    "to_version": None,
                }
            )

    # Stable ordering makes the serialized subscription table reproducible.
    intervals.sort(
        key=lambda item: (
            item["agent_id"],
            item["endpoint"],
            item["from_version"],
            item["to_version"] if item["to_version"] is not None else 2**63,
        )
    )
    return intervals, set(active)


def _generate_offline_windows(
    rng: random.Random,
    agents: list[str],
    config: GeneratorConfig,
    max_clock: int,
) -> list[dict[str, Any]]:
    count = config.offline_agents
    if config.scenario == "offline":
        count = min(config.agents, max(2, count))
    windows: list[dict[str, Any]] = []
    for index in range(count):
        agent = agents[(index + 1) % len(agents)]
        span = max(1, config.offline_duration)
        base = max(1, config.events // 3 + index * (span + 7))
        start = min(max_clock - 1, base + rng.randrange(0, max(2, span // 2)))
        end = min(max_clock, start + span)
        if end <= start:
            end = start + 1
        windows.append(
            {
                "agent_id": agent,
                "from_clock": start,
                "to_clock": end,
            }
        )
    windows.sort(key=lambda item: (item["from_clock"], item["agent_id"], item["to_clock"]))
    return windows


def _next_available_event_version(
    existing_versions: set[int], target: int
) -> int:
    candidates = [version for version in existing_versions if version <= target]
    return max(candidates, default=min(existing_versions))


def _count_version_inversions(
    arrival_ordered_events: Iterable[EndpointEvent], max_version: int
) -> int:
    """Count earlier-arriving notifications with a higher version.

    Uses a Fenwick tree so large generated streams stay near linearithmic.
    """

    if max_version <= 0:
        return 0
    tree = [0] * (max_version + 2)

    def add(index: int, value: int) -> None:
        while index < len(tree):
            tree[index] += value
            index += index & -index

    def prefix(index: int) -> int:
        total = 0
        while index > 0:
            total += tree[index]
            index -= index & -index
        return total

    inversions = 0
    seen_count = 0
    for event in arrival_ordered_events:
        # Strictly greater versions seen so far form an inversion.
        inversions += seen_count - prefix(event.version)
        add(event.version, 1)
        seen_count += 1
    return inversions


def _generate_snapshots(
    events: list[EndpointEvent],
    subscriptions: list[dict[str, Any]],
    initial: dict[str, bool],
    agents: list[str],
    config: GeneratorConfig,
) -> list[dict[str, Any]]:
    if not events:
        return []
    versions = {event.version for event in events}
    proportions = (0.42, 0.78)
    snapshot_versions = sorted(
        {
            _next_available_event_version(versions, max(1, int(config.events * p)))
            for p in proportions
        }
    )

    intervals = [
        SubscriptionInterval(
            item["agent_id"],
            item["endpoint"],
            item["from_version"],
            item["to_version"],
        )
        for item in subscriptions
    ]
    snapshots: list[dict[str, Any]] = []
    for version in snapshot_versions:
        for index, agent in enumerate(agents):
            view, _ = _view_through(events, intervals, initial, agent, version)
            snapshots.append(
                {
                    "agent_id": agent,
                    "version": version,
                    "created_clock": version + min(4, config.max_arrival_delay),
                    "reason": "periodic",
                    "endpoints": dict(sorted(view.items())),
                }
            )
    return snapshots


def generate_dataset(config: GeneratorConfig) -> dict[str, Any]:
    """Generate a complete bundle and a deliberately invalid gap batch."""

    config.validate()
    rng = random.Random(config.seed)
    agents = [_agent_name(index) for index in range(config.agents)]
    endpoints = [_endpoint_name(index) for index in range(config.endpoints)]
    initial = {endpoint: False for endpoint in endpoints}

    canonical_events: list[EndpointEvent] = []
    readiness = dict(initial)
    for version in range(1, config.events + 1):
        endpoint = endpoints[(version - 1 + config.seed) % len(endpoints)]
        readiness[endpoint] = not readiness[endpoint]
        base_arrival = version + rng.randrange(0, config.max_arrival_delay + 1)
        canonical_events.append(
            EndpointEvent(version, endpoint, readiness[endpoint], base_arrival)
        )

    subscriptions, _ = _generate_subscriptions(rng, agents, endpoints, config)

    # A gap is a missing canonical version.  The full scenario keeps the normal
    # stream valid and emits a separate invalid batch, making both the runnable
    # path and the rejection path reproducible.
    removed_versions: set[int] = set()
    if config.scenario == "gap":
        for index in range(2):
            candidate = max(2, (config.events * (index + 1)) // 3)
            removed_versions.add(candidate)
        removed_versions.discard(config.events)

    event_instances = list(canonical_events)
    duplicate_source_versions: set[int] = set()
    duplicate_rate = config.duplicate_rate
    if config.scenario == "duplicates":
        duplicate_rate = max(duplicate_rate, 0.35)
    if config.scenario == "out_of_order":
        duplicate_rate = 0

    # Ratings are per canonical version, not per already duplicated instance.
    for event in list(canonical_events):
        if event.version in removed_versions:
            continue
        if rng.random() >= duplicate_rate:
            continue
        duplicate_source_versions.add(event.version)
        copies = 1 + (1 if rng.random() < 0.25 else 0)
        for _ in range(copies):
            extra_arrival = event.arrival_seq + 1 + rng.randrange(
                0, max(1, config.max_arrival_delay)
            )
            event_instances.append(
                EndpointEvent(
                    event.version, event.endpoint, event.ready, extra_arrival
                )
            )

    event_instances = [
        event for event in event_instances if event.version not in removed_versions
    ]
    event_instances.sort(
        key=lambda event: (event.arrival_seq, event.version, event.raw_index)
    )
    event_instances = [
        EndpointEvent(
            event.version,
            event.endpoint,
            event.ready,
            event.arrival_seq,
            index,
        )
        for index, event in enumerate(event_instances)
    ]

    max_clock = max(
        (event.arrival_seq for event in event_instances),
        default=config.events,
    )
    offline = _generate_offline_windows(rng, agents, config, max_clock)
    snapshots = _generate_snapshots(
        sorted(canonical_events, key=lambda item: item.version),
        subscriptions,
        initial,
        agents,
        config,
    )
    snapshots = [
        snapshot
        for snapshot in snapshots
        if snapshot["version"] not in removed_versions
    ]

    retained_events = sorted(
        (event for event in canonical_events if event.version not in removed_versions),
        key=lambda item: item.version,
    )
    truth_events = (
        retained_events if config.scenario == "gap" else canonical_events
    )
    intervals = [
        SubscriptionInterval(
            item["agent_id"],
            item["endpoint"],
            item["from_version"],
            item["to_version"],
        )
        for item in subscriptions
    ]
    truth_global = _global_state_through(
        truth_events, initial, max(event.version for event in truth_events)
    )
    truth_agents: dict[str, Any] = {}
    for agent in agents:
        view, version = _view_through(
            truth_events,
            intervals,
            initial,
            agent,
            max(event.version for event in truth_events),
        )
        truth_agents[agent] = {
            "version": version,
            "endpoints": dict(sorted(view.items())),
        }

    max_version = max((event.version for event in retained_events), default=0)
    gap_batch = {
        "events": [
            {
                "version": max_version + 2,
                "endpoint": endpoints[config.seed % len(endpoints)],
                "ready": True,
                "arrival_seq": max_clock + 2,
            }
        ]
    }

    duplicate_instances = len(event_instances) - len(
        {event.version for event in event_instances}
    )
    inversions = _count_version_inversions(
        event_instances, max(event.version for event in event_instances)
    )

    config_dict = asdict(config)
    bundle = {
        "format": "endpoint-visibility-bundle/v1",
        "seed": config.seed,
        "config": config_dict,
        "agents": agents,
        "initial_endpoints": dict(sorted(initial.items())),
        "events": [event.as_dict() for event in event_instances],
        "subscriptions": subscriptions,
        "offline_windows": offline,
        "snapshots": snapshots,
        "truth": {
            "reference_only": True,
            "note": (
                "Generated independently from the production engine; never used "
                "to drive reconciliation."
            ),
            "global_version": max_version,
            "global_endpoints": dict(sorted(truth_global.items())),
            "agents": truth_agents,
        },
        "diagnostics": {
            "canonical_version_count": len(retained_events),
            "notification_instance_count": len(event_instances),
            "duplicate_instance_count": duplicate_instances,
            "duplicate_versions": sorted(duplicate_source_versions),
            "arrival_order_inversions": inversions,
            "removed_versions_for_gap": sorted(removed_versions),
            "offline_agent_count": len(
                {item["agent_id"] for item in offline}
            ),
            "midstream_subscription_count": len(
                [
                    item
                    for item in subscriptions
                    if item["from_version"] != 1
                ]
            ),
            "invalid_gap_batch": gap_batch,
        },
    }
    return bundle


def _json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def write_dataset(bundle: Mapping[str, Any], output_dir: str | Path) -> dict[str, Path]:
    """Write an all-in-one bundle plus the companion files used by acceptance."""

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    events = bundle.get("events", [])
    subscriptions = bundle.get("subscriptions", [])
    snapshots = bundle.get("snapshots", [])
    truth = bundle.get("truth", {})
    gap_batch = bundle.get("diagnostics", {}).get("invalid_gap_batch", {"events": []})

    files = {
        "bundle": out / "bundle.json",
        "events": out / "events.jsonl",
        "subscriptions": out / "subscriptions.json",
        "snapshots": out / "snapshots.json",
        "agents": out / "agents.json",
        "truth": out / "truth.json",
        "gap_batch": out / "invalid_gap_batch.json",
        "manifest": out / "manifest.json",
    }
    files["bundle"].write_bytes(_json_bytes(bundle))
    with files["events"].open("w", encoding="utf-8", newline="\n") as handle:
        for event in events:
            handle.write(json.dumps(event, sort_keys=True, separators=(",", ":")))
            handle.write("\n")
    files["subscriptions"].write_bytes(
        _json_bytes(
            {
                "agents": bundle.get("agents", []),
                "initial_endpoints": bundle.get("initial_endpoints", {}),
                "subscriptions": subscriptions,
                "offline_windows": bundle.get("offline_windows", []),
            }
        )
    )
    files["snapshots"].write_bytes(_json_bytes({"snapshots": snapshots}))
    files["agents"].write_bytes(_json_bytes({"agents": bundle.get("agents", [])}))
    files["truth"].write_bytes(_json_bytes(truth))
    files["gap_batch"].write_bytes(_json_bytes(gap_batch))

    manifest = {
        "files": {
            name: {
                "path": path.name,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "size": path.stat().st_size,
            }
            for name, path in files.items()
            if name != "manifest"
        }
    }
    files["manifest"].write_bytes(_json_bytes(manifest))
    return files
