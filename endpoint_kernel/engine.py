"""Transactional endpoint visibility engine."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .canonical import E_GAP, canonicalize_events
from .input import (
    E_INVALID_INPUT,
    E_UNKNOWN_AGENT,
    Bundle,
    EndpointEvent,
    InputError,
    OfflineWindow,
    SnapshotMeta,
    SubscriptionInterval,
    normalize_event,
)


E_STORAGE = "E_STORAGE"
E_NO_SNAPSHOT = "E_NO_SNAPSHOT"
E_INTERNAL = "E_INTERNAL"


class KernelError(RuntimeError):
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


@dataclass
class ViewState:
    agent_id: str
    version: int = 0
    endpoints: dict[str, bool] = field(default_factory=dict)
    active_subscriptions: set[str] = field(default_factory=set)
    last_update_clock: int = 0
    defer_count: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "version": self.version,
            "endpoints": dict(sorted(self.endpoints.items())),
            "active_subscriptions": sorted(self.active_subscriptions),
            "last_update_clock": self.last_update_clock,
            "defer_count": self.defer_count,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ViewState":
        return cls(
            agent_id=str(data["agent_id"]),
            version=int(data.get("version", 0)),
            endpoints={
                str(endpoint): bool(ready)
                for endpoint, ready in sorted(
                    data.get("endpoints", {}).items(), key=lambda pair: str(pair[0])
                )
            },
            active_subscriptions=set(data.get("active_subscriptions", [])),
            last_update_clock=int(data.get("last_update_clock", 0)),
            defer_count=int(data.get("defer_count", 0)),
        )


@dataclass
class EngineState:
    commit_seq: int = 0
    global_version: int = 0
    global_arrival_clock: int = 0
    global_endpoints: dict[str, bool] = field(default_factory=dict)
    seen_versions: set[int] = field(default_factory=set)
    event_history: list[EndpointEvent] = field(default_factory=list)
    known_agents: list[str] = field(default_factory=list)
    views: dict[str, ViewState] = field(default_factory=dict)
    subscriptions: list[SubscriptionInterval] = field(default_factory=list)
    snapshots: list[SnapshotMeta] = field(default_factory=list)
    initial_endpoints: dict[str, bool] = field(default_factory=dict)
    offline_windows: list[OfflineWindow] = field(default_factory=list)
    delay_histograms: dict[str, dict[int, int]] = field(default_factory=dict)
    sync_records: list[dict[str, Any]] = field(default_factory=list)
    snapshot_baselines: dict[str, dict[str, Any]] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "commit_seq": self.commit_seq,
            "global_version": self.global_version,
            "global_arrival_clock": self.global_arrival_clock,
            "global_endpoints": dict(sorted(self.global_endpoints.items())),
            "seen_versions": sorted(self.seen_versions),
            "event_history": [event.as_dict() for event in self.event_history],
            "known_agents": sorted(self.known_agents),
            "views": {
                agent: self.views[agent].as_dict()
                for agent in sorted(self.views)
            },
            "subscriptions": [
                item.as_dict()
                for item in sorted(
                    self.subscriptions,
                    key=lambda value: (
                        value.agent_id,
                        value.endpoint,
                        value.start_version,
                        value.end_version if value.end_version is not None else 2**63,
                    ),
                )
            ],
            "snapshots": [
                item.as_dict()
                for item in sorted(
                    self.snapshots,
                    key=lambda value: (
                        value.agent_id,
                        value.version,
                        value.created_clock,
                        value.reason,
                    ),
                )
            ],
            "initial_endpoints": dict(sorted(self.initial_endpoints.items())),
            "offline_windows": [
                item.as_dict()
                for item in sorted(
                    self.offline_windows,
                    key=lambda value: (
                        value.agent_id,
                        value.start_clock,
                        value.end_clock,
                    ),
                )
            ],
            "delay_histograms": {
                agent: {
                    str(delay): histogram[delay]
                    for delay in sorted(histogram)
                    if histogram[delay] > 0
                }
                for agent, histogram in sorted(self.delay_histograms.items())
            },
            "sync_records": self.sync_records,
            "snapshot_baselines": {
                agent: self.snapshot_baselines[agent]
                for agent in sorted(self.snapshot_baselines)
            },
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EngineState":
        if int(data.get("schema_version", 0)) != 1:
            raise KernelError(E_STORAGE, "unsupported persisted state schema")
        state = cls(
            commit_seq=int(data.get("commit_seq", 0)),
            global_version=int(data.get("global_version", 0)),
            global_arrival_clock=int(data.get("global_arrival_clock", 0)),
            global_endpoints={
                str(endpoint): bool(ready)
                for endpoint, ready in sorted(
                    data.get("global_endpoints", {}).items(),
                    key=lambda pair: str(pair[0]),
                )
            },
            seen_versions={int(version) for version in data.get("seen_versions", [])},
            event_history=[
                normalize_event(item, index)
                for index, item in enumerate(data.get("event_history", []))
            ],
            known_agents=sorted(data.get("known_agents", [])),
            views={
                agent: ViewState.from_dict(payload)
                for agent, payload in sorted(
                    data.get("views", {}).items(), key=lambda pair: str(pair[0])
                )
            },
            subscriptions=[
                SubscriptionInterval(
                    item["agent_id"],
                    item["endpoint"],
                    int(item.get("from_version", 1)),
                    (
                        None
                        if item.get("to_version") is None
                        else int(item["to_version"])
                    ),
                )
                for item in data.get("subscriptions", [])
            ],
            snapshots=[
                SnapshotMeta(
                    agent_id=item["agent_id"],
                    version=int(item["version"]),
                    endpoints={
                        str(endpoint): bool(ready)
                        for endpoint, ready in sorted(
                            item.get("endpoints", {}).items(),
                            key=lambda pair: str(pair[0]),
                        )
                    },
                    created_clock=int(item.get("created_clock", item["version"])),
                    reason=str(item.get("reason", "periodic")),
                )
                for item in data.get("snapshots", [])
            ],
            initial_endpoints={
                str(endpoint): bool(ready)
                for endpoint, ready in sorted(
                    data.get("initial_endpoints", {}).items(),
                    key=lambda pair: str(pair[0]),
                )
            },
            offline_windows=[
                OfflineWindow(
                    item["agent_id"],
                    int(item.get("from_clock", item.get("start_clock", 0))),
                    int(item.get("to_clock", item.get("end_clock", 0))),
                )
                for item in data.get("offline_windows", [])
            ],
            delay_histograms={
                agent: {int(delay): int(count) for delay, count in histogram.items()}
                for agent, histogram in sorted(
                    data.get("delay_histograms", {}).items(),
                    key=lambda pair: str(pair[0]),
                )
            },
            sync_records=list(data.get("sync_records", [])),
            snapshot_baselines=dict(data.get("snapshot_baselines", {})),
        )
        for agent in state.known_agents:
            state.views.setdefault(agent, ViewState(agent))
            state.delay_histograms.setdefault(agent, {})
        return state


@dataclass(frozen=True)
class ReplayView:
    version: int
    endpoints: Mapping[str, bool]

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "endpoints": dict(sorted(self.endpoints.items())),
        }


def _active_subscriptions_at(
    subscriptions: Sequence[SubscriptionInterval], agent_id: str, version: int
) -> set[str]:
    return {
        item.endpoint
        for item in subscriptions
        if item.agent_id == agent_id and item.active_at(version)
    }


def _timeline_versions(
    events: Sequence[EndpointEvent],
    subscriptions: Sequence[SubscriptionInterval],
    through_version: int,
) -> list[int]:
    versions = {event.version for event in events if event.version <= through_version}
    for item in subscriptions:
        if 1 <= item.start_version <= through_version:
            versions.add(item.start_version)
        if item.end_version is not None and 1 <= item.end_version <= through_version:
            versions.add(item.end_version)
    return sorted(versions)


def replay_agent_view(
    events: Iterable[EndpointEvent],
    subscriptions: Iterable[SubscriptionInterval],
    initial_endpoints: Mapping[str, bool],
    agent_id: str,
    through_version: int,
) -> ReplayView:
    """Independently replay a global sequence into one agent view.

    This is the reference used to validate snapshot rebuilds.  It does not use
    any persisted view.
    """

    ordered_events = sorted(
        events, key=lambda item: (item.version, item.arrival_seq, item.raw_index)
    )
    subs = sorted(
        subscriptions,
        key=lambda item: (
            item.agent_id,
            item.endpoint,
            item.start_version,
            item.end_version if item.end_version is not None else 2**63,
        ),
    )
    event_by_version = {event.version: event for event in ordered_events}
    checkpoints = _timeline_versions(ordered_events, subs, through_version)

    global_state = dict(initial_endpoints)
    view: dict[str, bool] = {}
    active: set[str] = set()
    view_version = 0
    for version in checkpoints:
        event = event_by_version.get(version)
        if event is not None:
            global_state[event.endpoint] = event.ready
        active_after = _active_subscriptions_at(subs, agent_id, version)
        added = active_after - active
        removed = active - active_after
        for endpoint in sorted(added):
            if endpoint in global_state:
                view[endpoint] = global_state[endpoint]
        for endpoint in sorted(removed):
            view.pop(endpoint, None)
        if added or removed:
            view_version = version
        if event is not None and event.endpoint in active_after:
            view[event.endpoint] = event.ready
            view_version = version
        active = active_after
    return ReplayView(view_version, dict(sorted(view.items())))


def _replay_from_baseline(
    events: Sequence[EndpointEvent],
    subscriptions: Sequence[SubscriptionInterval],
    initial_endpoints: Mapping[str, bool],
    agent_id: str,
    baseline_version: int,
    baseline_endpoints: Mapping[str, bool],
    through_version: int,
) -> dict[str, bool]:
    if through_version <= baseline_version:
        return dict(baseline_endpoints)

    ordered_events = sorted(
        events, key=lambda item: (item.version, item.arrival_seq, item.raw_index)
    )
    subs = sorted(
        subscriptions,
        key=lambda item: (
            item.agent_id,
            item.endpoint,
            item.start_version,
            item.end_version if item.end_version is not None else 2**63,
        ),
    )
    event_by_version = {event.version: event for event in ordered_events}

    global_state = dict(initial_endpoints)
    for event in ordered_events:
        if event.version <= baseline_version:
            global_state[event.endpoint] = event.ready

    view = dict(sorted(baseline_endpoints.items()))
    active = _active_subscriptions_at(subs, agent_id, baseline_version)
    for version in _timeline_versions(ordered_events, subs, through_version):
        if version <= baseline_version:
            continue
        event = event_by_version.get(version)
        if event is not None:
            global_state[event.endpoint] = event.ready
        active_after = _active_subscriptions_at(subs, agent_id, version)
        for endpoint in sorted(active_after - active):
            if endpoint in global_state:
                view[endpoint] = global_state[endpoint]
        for endpoint in sorted(active - active_after):
            view.pop(endpoint, None)
        if event is not None and event.endpoint in active_after:
            view[event.endpoint] = event.ready
        active = active_after
    return dict(sorted(view.items()))


class EndpointKernel:
    """Coordinates canonical ingestion, per-agent views and persistence."""

    def __init__(
        self,
        bundle: Bundle,
        store: Any = None,
        *,
        lag_threshold: int | None = None,
        delay_limit: int | None = None,
        resume: bool = True,
    ) -> None:
        self.bundle = bundle
        self.store = store
        self.restored = False

        config_threshold = bundle.config.get("lag_threshold", 25)
        config_delay_limit = bundle.config.get("delay_limit", 25)
        self.lag_threshold = int(
            lag_threshold if lag_threshold is not None else config_threshold
        )
        self.delay_limit = int(
            delay_limit if delay_limit is not None else config_delay_limit
        )
        if self.lag_threshold < 0 or self.delay_limit < 0:
            raise KernelError(E_INVALID_INPUT, "thresholds must be >= 0")

        persisted = None
        if store is not None and resume:
            persisted = store.load()
        if persisted is not None:
            try:
                self.state = EngineState.from_dict(persisted)
            except (KeyError, TypeError, ValueError) as exc:
                raise KernelError(
                    E_STORAGE, f"failed to restore persisted state: {exc}"
                ) from exc
            self.restored = True
            self._merge_static_input(bundle)
        else:
            known_agents = sorted(set(bundle.agents))
            self.state = EngineState(
                known_agents=known_agents,
                views={agent: ViewState(agent) for agent in known_agents},
                subscriptions=list(bundle.subscriptions),
                snapshots=list(bundle.snapshots),
                initial_endpoints=dict(bundle.initial_endpoints),
                offline_windows=list(bundle.offline_windows),
                delay_histograms={agent: {} for agent in known_agents},
            )
        self.last_canonical: dict[str, Any] | None = None
        self.last_result: dict[str, Any] | None = None

    def _merge_static_input(self, bundle: Bundle) -> None:
        """Merge newly supplied snapshot/config metadata without changing history."""

        self.state.known_agents = sorted(
            set(self.state.known_agents).union(bundle.agents)
        )
        for agent in self.state.known_agents:
            self.state.views.setdefault(agent, ViewState(agent))
            self.state.delay_histograms.setdefault(agent, {})
        if not self.state.subscriptions and bundle.subscriptions:
            self.state.subscriptions = list(bundle.subscriptions)
        if not self.state.initial_endpoints and bundle.initial_endpoints:
            self.state.initial_endpoints = dict(bundle.initial_endpoints)
        if not self.state.offline_windows and bundle.offline_windows:
            self.state.offline_windows = list(bundle.offline_windows)

        existing = {
            (item.agent_id, item.version, item.created_clock, item.reason)
            for item in self.state.snapshots
        }
        for snapshot in bundle.snapshots:
            key = (
                snapshot.agent_id,
                snapshot.version,
                snapshot.created_clock,
                snapshot.reason,
            )
            if key not in existing:
                self.state.snapshots.append(snapshot)
                existing.add(key)
        self.state.snapshots.sort(
            key=lambda item: (item.agent_id, item.version, item.created_clock)
        )

    # ------------------------------------------------------------------
    # ingestion

    def apply_batch(
        self,
        events: Iterable[EndpointEvent | Mapping[str, Any]],
        *,
        agent_ids: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        raw_events = list(events)
        try:
            normalized = [
                item
                if isinstance(item, EndpointEvent)
                else normalize_event(item, index)
                for index, item in enumerate(raw_events)
            ]
        except InputError as exc:
            return self._error_result(exc.code, exc.message, details=exc.details)

        if isinstance(agent_ids, str):
            supplied_agents = {agent_ids}
        else:
            supplied_agents = set(str(item) for item in (agent_ids or ()))
        for raw in raw_events:
            if isinstance(raw, Mapping):
                raw_agent = raw.get("agent_id") or raw.get("agent")
                if raw_agent is not None:
                    supplied_agents.add(str(raw_agent))
        unknown = sorted(supplied_agents - set(self.state.known_agents))
        if unknown:
            return self._error_result(
                E_UNKNOWN_AGENT,
                f"unknown agent(s): {', '.join(unknown)}",
                details={"unknown_agents": unknown},
            )

        canonical = canonicalize_events(
            normalized, seen_versions=self.state.seen_versions
        )
        self.last_canonical = canonical.as_dict()

        if canonical.has_gap:
            return {
                "ok": False,
                "code": E_GAP,
                "message": "event version gap detected; batch rejected atomically",
                "state_mutated": False,
                "warnings": canonical.warnings,
                "canonical": canonical.as_dict(),
                "details": {"holes": [hole.as_dict() for hole in canonical.holes]},
            }

        warnings = list(canonical.warnings)
        new_events: list[EndpointEvent] = []
        for event in canonical.ordered_events:
            if event.version in self.state.seen_versions:
                warnings.append(
                    {
                        "code": "DUPLICATE_VERSION",
                        "severity": "warning",
                        "version": event.version,
                        "reason": "already_committed",
                        "retained_arrival_seq": event.arrival_seq,
                    }
                )
            else:
                new_events.append(event)

        if not new_events:
            result = {
                "ok": True,
                "code": None,
                "message": "no new versions; duplicate notifications ignored",
                "state_mutated": False,
                "warnings": warnings,
                "canonical": canonical.as_dict(),
                "applied_versions": [],
            }
            self.last_result = result
            return result

        working = copy.deepcopy(self.state)
        applied_versions: list[int] = []
        new_sync_count = 0
        try:
            for event in new_events:
                self._apply_event(working, event)
                applied_versions.append(event.version)
                self._auto_sync(working, clock=event.arrival_seq)
                new_sync_count = len(working.sync_records)
            self._auto_sync(working, clock=working.global_arrival_clock)
            working.commit_seq = self.state.commit_seq + 1
        except Exception as exc:  # keep the last successful state intact
            return self._error_result(
                E_INTERNAL,
                f"transaction failed before commit: {exc}",
                details={"applied_versions_in_memory": applied_versions},
            )

        try:
            if self.store is not None:
                self.store.commit(working.as_dict())
        except Exception as exc:
            return self._error_result(
                E_STORAGE,
                f"atomic persistence failed; live state unchanged: {exc}",
            )

        self.state = working
        result = {
            "ok": True,
            "code": None,
            "message": "batch committed",
            "state_mutated": True,
            "warnings": warnings,
            "canonical": canonical.as_dict(),
            "applied_versions": applied_versions,
            "commit_seq": self.state.commit_seq,
            "new_sync_records": new_sync_count,
        }
        self.last_result = result
        return result

    def ingest_bundle(self) -> dict[str, Any]:
        return self.apply_batch(self.bundle.events)

    def _apply_event(self, state: EngineState, event: EndpointEvent) -> None:
        if event.version in state.seen_versions:
            return
        state.global_endpoints[event.endpoint] = event.ready
        state.global_version = max(state.global_version, event.version)
        state.global_arrival_clock = max(state.global_arrival_clock, event.arrival_seq)
        state.seen_versions.add(event.version)
        state.event_history.append(event)

        for agent in sorted(state.views):
            view = state.views[agent]
            active_before = set(view.active_subscriptions)
            active_after = _active_subscriptions_at(
                state.subscriptions, agent, event.version
            )
            added = active_after - active_before
            removed = active_before - active_after
            for endpoint in sorted(added):
                if endpoint in state.global_endpoints:
                    view.endpoints[endpoint] = state.global_endpoints[endpoint]
            for endpoint in sorted(removed):
                view.endpoints.pop(endpoint, None)

            relation_changed = bool(added or removed)
            subscribed_change = event.endpoint in active_after
            if subscribed_change:
                view.endpoints[event.endpoint] = event.ready
                delivery_clock = self._delivery_clock(agent, event.arrival_seq)
                delay = max(0, delivery_clock - event.version)
                self._record_delay(state, agent, delay)
                view.last_update_clock = max(view.last_update_clock, delivery_clock)
                if delivery_clock != event.arrival_seq:
                    view.defer_count += 1
            elif relation_changed:
                view.last_update_clock = max(view.last_update_clock, event.version)

            if relation_changed or subscribed_change:
                view.version = max(view.version, event.version)
            view.active_subscriptions = active_after

    @staticmethod
    def _record_delay(state: EngineState, agent: str, delay: int) -> None:
        histogram = state.delay_histograms.setdefault(agent, {})
        histogram[delay] = histogram.get(delay, 0) + 1

    def _delivery_clock(self, agent: str, arrival_clock: int) -> int:
        clock = max(0, arrival_clock)
        changed = True
        while changed:
            changed = False
            for window in self.state.offline_windows:
                if window.agent_id == agent and window.covers(clock):
                    clock = max(clock, window.end_clock)
                    changed = True
                    break
        return clock

    def _is_online(self, agent: str, clock: int) -> bool:
        return self._delivery_clock(agent, clock) == clock

    # ------------------------------------------------------------------
    # snapshots

    def _latest_snapshot(
        self, state: EngineState, agent: str, through_version: int
    ) -> SnapshotMeta | None:
        candidates = [
            snapshot
            for snapshot in state.snapshots
            if snapshot.agent_id == agent and snapshot.version <= through_version
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda item: (item.version, item.created_clock))

    def _sync_agent_in_state(
        self,
        state: EngineState,
        agent: str,
        *,
        reason: str,
        clock: int,
        force: bool = False,
    ) -> dict[str, Any] | None:
        if agent not in state.views:
            return None
        target_version = state.global_version
        before_version = state.views[agent].version
        if not force and target_version - before_version <= self.lag_threshold:
            return None
        snapshot = self._latest_snapshot(state, agent, target_version)
        if snapshot is None:
            return None

        baseline = dict(snapshot.endpoints)
        rebuilt = _replay_from_baseline(
            state.event_history,
            state.subscriptions,
            state.initial_endpoints,
            agent,
            snapshot.version,
            baseline,
            target_version,
        )
        reference = replay_agent_view(
            state.event_history,
            state.subscriptions,
            state.initial_endpoints,
            agent,
            target_version,
        )
        metadata_consistent = rebuilt == dict(sorted(reference.endpoints.items()))
        fallback_used = False
        if not metadata_consistent:
            rebuilt = dict(sorted(reference.endpoints.items()))
            direct_baseline = replay_agent_view(
                state.event_history,
                state.subscriptions,
                state.initial_endpoints,
                agent,
                snapshot.version,
            )
            baseline = dict(sorted(direct_baseline.endpoints.items()))
            fallback_used = True

        view = state.views[agent]
        view.endpoints = rebuilt
        view.version = max(before_version, target_version)
        view.active_subscriptions = _active_subscriptions_at(
            state.subscriptions, agent, target_version
        )
        view.last_update_clock = max(view.last_update_clock, clock, snapshot.created_clock)

        record = {
            "sequence": len(state.sync_records) + 1,
            "agent_id": agent,
            "reason": reason,
            "trigger_clock": clock,
            "lag_at_trigger": max(0, target_version - before_version),
            "before_version": before_version,
            "after_version": view.version,
            "snapshot_version": snapshot.version,
            "snapshot_reason": snapshot.reason,
            "metadata_consistent": metadata_consistent,
            "consistent_with_direct_replay": True,
            "fallback_used": fallback_used,
            "endpoint_count": len(rebuilt),
        }
        state.sync_records.append(record)
        state.snapshot_baselines[agent] = {
            "source_version": snapshot.version,
            "source_reason": snapshot.reason,
            "baseline_endpoints": dict(sorted(baseline.items())),
            "applied_through_version": target_version,
            "rebuilt_view_version": view.version,
            "fallback_used": fallback_used,
            "last_sync_sequence": record["sequence"],
        }
        return record

    def _auto_sync(self, state: EngineState, clock: int) -> None:
        for agent in sorted(state.views):
            if not self._is_online(agent, clock):
                continue
            self._sync_agent_in_state(
                state, agent, reason="LAG_EXCEEDED", clock=clock
            )

    def sync_agent(self, agent_id: str, *, reason: str = "MANUAL") -> dict[str, Any]:
        if agent_id not in self.state.known_agents:
            return self._error_result(
                E_UNKNOWN_AGENT, f"unknown agent {agent_id!r}", details={"agent_id": agent_id}
            )
        if not any(
            item.agent_id == agent_id for item in self.state.snapshots
        ):
            return self._error_result(
                E_NO_SNAPSHOT,
                f"no snapshot metadata for agent {agent_id!r}",
                details={"agent_id": agent_id},
            )

        working = copy.deepcopy(self.state)
        record = self._sync_agent_in_state(
            working,
            agent_id,
            reason=reason,
            clock=max(working.global_arrival_clock, working.global_version),
            force=True,
        )
        if record is None:
            return self._error_result(
                E_NO_SNAPSHOT,
                f"snapshot rebuild could not be performed for {agent_id!r}",
                details={"agent_id": agent_id},
            )
        working.commit_seq = self.state.commit_seq + 1
        try:
            if self.store is not None:
                self.store.commit(working.as_dict())
        except Exception as exc:
            return self._error_result(
                E_STORAGE, f"atomic persistence failed: {exc}", details={"agent_id": agent_id}
            )
        self.state = working
        return {
            "ok": True,
            "code": None,
            "message": "snapshot rebuild committed",
            "state_mutated": True,
            "sync": record,
            "commit_seq": self.state.commit_seq,
        }

    # ------------------------------------------------------------------
    # reports

    def views_snapshot(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for agent in sorted(self.state.views):
            view = self.state.views[agent]
            result[agent] = {
                "agent_id": agent,
                "version": view.version,
                "endpoints": [
                    {"address": endpoint, "ready": ready}
                    for endpoint, ready in sorted(view.endpoints.items())
                ],
                "active_subscriptions": sorted(
                    _active_subscriptions_at(
                        self.state.subscriptions,
                        agent,
                        max(1, self.state.global_version),
                    )
                ),
                "last_update_clock": view.last_update_clock,
                "deferred_by_offline_count": view.defer_count,
                "lag": max(0, self.state.global_version - view.version),
            }
        return result

    def visibility_report(self) -> dict[str, Any]:
        agents: dict[str, Any] = {}
        over_limit: list[str] = []
        lagging: list[str] = []
        for agent in sorted(self.state.views):
            histogram = self.state.delay_histograms.get(agent, {})
            count = sum(histogram.values())
            total = sum(delay * amount for delay, amount in histogram.items())
            minimum = min(histogram, default=0)
            maximum = max(histogram, default=0)
            p50 = self._quantile(histogram, 0.50)
            p95 = self._quantile(histogram, 0.95)
            over = sum(
                amount for delay, amount in histogram.items() if delay > self.delay_limit
            )
            summary = {
                "count": count,
                "min": minimum if count else 0,
                "max": maximum if count else 0,
                "mean": (total / count) if count else 0.0,
                "p50": p50,
                "p95": p95,
                "over_limit_count": over,
                "over_limit": over > 0,
                "histogram": [
                    {"delay": delay, "count": histogram[delay]}
                    for delay in sorted(histogram)
                    if histogram[delay] > 0
                ],
                "max_delay": maximum if count else 0,
            }
            agents[agent] = summary
            if over:
                over_limit.append(agent)
            if self.state.global_version - self.state.views[agent].version > self.lag_threshold:
                lagging.append(agent)
        return {
            "delay_limit": self.delay_limit,
            "lag_threshold": self.lag_threshold,
            "logical_clock_unit": "integer tick",
            "delay_definition": (
                "view visibility tick minus event version; offline delivery uses "
                "the first following online tick"
            ),
            "agents": agents,
            "over_limit_agents": over_limit,
            "lagging_agents": lagging,
        }

    @staticmethod
    def _quantile(histogram: Mapping[int, int], q: float) -> int:
        count = sum(histogram.values())
        if not count:
            return 0
        rank = max(1, math.ceil(q * count))
        cumulative = 0
        for delay in sorted(histogram):
            cumulative += histogram[delay]
            if cumulative >= rank:
                return delay
        return max(histogram, default=0)

    def differences_report(self) -> dict[str, Any]:
        current_version = max(1, self.state.global_version)
        differences: list[dict[str, Any]] = []
        for agent in sorted(self.state.views):
            view = self.state.views[agent]
            active = _active_subscriptions_at(
                self.state.subscriptions, agent, current_version
            )
            expected = {
                endpoint: self.state.global_endpoints[endpoint]
                for endpoint in active
                if endpoint in self.state.global_endpoints
            }
            for endpoint in sorted(active):
                if endpoint in expected and endpoint not in view.endpoints:
                    differences.append(
                        {
                            "kind": "missing_endpoint",
                            "endpoint": endpoint,
                            "agent_id": agent,
                            "view_version": view.version,
                            "expected_ready": expected[endpoint],
                            "actual_ready": None,
                            "severity": "HIGH",
                        }
                    )
                elif (
                    endpoint in expected
                    and endpoint in view.endpoints
                    and view.endpoints[endpoint] != expected[endpoint]
                ):
                    differences.append(
                        {
                            "kind": "readiness_mismatch",
                            "endpoint": endpoint,
                            "agent_id": agent,
                            "view_version": view.version,
                            "expected_ready": expected[endpoint],
                            "actual_ready": view.endpoints[endpoint],
                            "severity": "CRITICAL",
                        }
                    )
            for endpoint, actual in sorted(view.endpoints.items()):
                if endpoint not in active:
                    differences.append(
                        {
                            "kind": "extra_endpoint",
                            "endpoint": endpoint,
                            "agent_id": agent,
                            "view_version": view.version,
                            "expected_ready": None,
                            "actual_ready": actual,
                            "severity": "MEDIUM",
                        }
                    )

        severity_order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2}
        differences.sort(
            key=lambda item: (
                severity_order[item["severity"]],
                item["agent_id"],
                item["endpoint"],
                item["kind"],
            )
        )
        alerts: list[dict[str, Any]] = []
        for severity in ("CRITICAL", "HIGH", "MEDIUM"):
            selected = [item for item in differences if item["severity"] == severity]
            if not selected:
                continue
            alerts.append(
                {
                    "severity": severity,
                    "count": len(selected),
                    "agents": sorted({item["agent_id"] for item in selected}),
                    "endpoints": sorted({item["endpoint"] for item in selected}),
                    "message": {
                        "CRITICAL": "agent reported a stale readiness state",
                        "HIGH": "subscribed endpoint is missing from an agent view",
                        "MEDIUM": "agent view contains an unsubscribed endpoint",
                    }[severity],
                }
            )
        return {
            "global_version": self.state.global_version,
            "differences": differences,
            "alerts": alerts,
            "inconsistent": bool(differences),
            "difference_count": len(differences),
        }

    def snapshot_report(self) -> dict[str, Any]:
        consistency: dict[str, Any] = {}
        for agent in sorted(self.state.views):
            reference = replay_agent_view(
                self.state.event_history,
                self.state.subscriptions,
                self.state.initial_endpoints,
                agent,
                self.state.global_version,
            )
            actual = dict(sorted(self.state.views[agent].endpoints.items()))
            expected = dict(sorted(reference.endpoints.items()))
            mismatches = []
            for endpoint in sorted(set(expected).union(actual)):
                if endpoint not in expected:
                    mismatches.append(
                        {
                            "endpoint": endpoint,
                            "expected_ready": None,
                            "actual_ready": actual[endpoint],
                        }
                    )
                elif endpoint not in actual:
                    mismatches.append(
                        {
                            "endpoint": endpoint,
                            "expected_ready": expected[endpoint],
                            "actual_ready": None,
                        }
                    )
                elif expected[endpoint] != actual[endpoint]:
                    mismatches.append(
                        {
                            "endpoint": endpoint,
                            "expected_ready": expected[endpoint],
                            "actual_ready": actual[endpoint],
                        }
                    )
            consistency[agent] = {
                "consistent_with_direct_replay": not mismatches,
                "mismatches": mismatches,
                "view_version": self.state.views[agent].version,
            }
        return {
            "sync_count": len(self.state.sync_records),
            "syncs": self.state.sync_records,
            "baselines": {
                agent: self.state.snapshot_baselines[agent]
                for agent in sorted(self.state.snapshot_baselines)
            },
            "consistency": consistency,
            "all_consistent": all(
                item["consistent_with_direct_replay"]
                for item in consistency.values()
            ),
        }

    def truth_comparison(self) -> dict[str, Any] | None:
        truth = self.bundle.truth
        if not truth:
            return None
        global_expected = truth.get("global_endpoints", {})
        global_actual = dict(sorted(self.state.global_endpoints.items()))
        global_mismatches = []
        for endpoint in sorted(set(global_expected).union(global_actual)):
            if endpoint not in global_expected:
                global_mismatches.append(
                    {
                        "endpoint": endpoint,
                        "expected_ready": None,
                        "actual_ready": global_actual[endpoint],
                    }
                )
            elif endpoint not in global_actual:
                global_mismatches.append(
                    {
                        "endpoint": endpoint,
                        "expected_ready": global_expected[endpoint],
                        "actual_ready": None,
                    }
                )
            elif global_expected[endpoint] != global_actual[endpoint]:
                global_mismatches.append(
                    {
                        "endpoint": endpoint,
                        "expected_ready": global_expected[endpoint],
                        "actual_ready": global_actual[endpoint],
                    }
                )

        agent_comparison: dict[str, Any] = {}
        truth_agents = truth.get("agents", {})
        for agent in sorted(self.state.views):
            expected = truth_agents.get(agent, {}).get("endpoints", {})
            actual = dict(sorted(self.state.views[agent].endpoints.items()))
            mismatches = []
            for endpoint in sorted(set(expected).union(actual)):
                if endpoint not in expected:
                    mismatches.append(
                        {
                            "endpoint": endpoint,
                            "expected_ready": None,
                            "actual_ready": actual[endpoint],
                        }
                    )
                elif endpoint not in actual:
                    mismatches.append(
                        {
                            "endpoint": endpoint,
                            "expected_ready": expected[endpoint],
                            "actual_ready": None,
                        }
                    )
                elif expected[endpoint] != actual[endpoint]:
                    mismatches.append(
                        {
                            "endpoint": endpoint,
                            "expected_ready": expected[endpoint],
                            "actual_ready": actual[endpoint],
                        }
                    )
            agent_comparison[agent] = {
                "matches": not mismatches,
                "mismatches": mismatches,
            }
        return {
            "reference_only": True,
            "global_matches": not global_mismatches,
            "global_mismatches": global_mismatches,
            "agents": agent_comparison,
            "all_agents_match": all(
                item["matches"] for item in agent_comparison.values()
            ),
        }

    def report(self) -> dict[str, Any]:
        return {
            "format": "endpoint-visibility-report/v1",
            "restored_from_store": self.restored,
            "commit_seq": self.state.commit_seq,
            "global_version": self.state.global_version,
            "global_arrival_clock": self.state.global_arrival_clock,
            "global_endpoints": [
                {"address": endpoint, "ready": ready}
                for endpoint, ready in sorted(self.state.global_endpoints.items())
            ],
            "known_agents": sorted(self.state.known_agents),
            "committed_version_count": len(self.state.seen_versions),
            "global_event_sequence": [
                {"sequence": index, **event.as_dict()}
                for index, event in enumerate(self.state.event_history)
            ],
            "views": self.views_snapshot(),
            "visibility": self.visibility_report(),
            "difference_report": self.differences_report(),
            "snapshots": self.snapshot_report(),
            "truth_comparison": self.truth_comparison(),
            "last_ingest": self.last_result,
            "canonical": self.last_canonical,
        }

    # ------------------------------------------------------------------

    def _error_result(
        self, code: str, message: str, *, details: Any = None
    ) -> dict[str, Any]:
        result = {
            "ok": False,
            "code": code,
            "message": message,
            "state_mutated": False,
            "details": details or {},
        }
        self.last_result = result
        return result
