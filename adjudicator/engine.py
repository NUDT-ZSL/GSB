from __future__ import annotations

import copy
import heapq
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .models import Instance, ParsedInput, RenewalEvent, format_timestamp
from .parser import parsed_input_summary


ROUTING_RULE = (
    "version_desc,coverage_width_desc,coverage_start_asc,instance_id_asc"
)


@dataclass(slots=True)
class RuntimeInstance:
    instance: Instance
    expires_at: datetime
    lease_state: str | None = None
    version_lagging: bool = False
    winner_instance_id: str | None = None
    exclusion_reason: str | None = None
    excluded_at: str | None = None
    last_recorded_state: str | None = None
    last_recorded_expiry: datetime | None = None
    last_recorded_lag: bool = False
    last_recorded_exclusion: str | None = None
    last_recorded_winner: str | None = None
    trajectory: list[dict[str, Any]] = field(default_factory=list)
    renewal_checks: list[dict[str, Any]] = field(default_factory=list)


class Adjudicator:
    """Monotonic, system-clock-free lease and directory adjudicator."""

    def __init__(self, parsed: ParsedInput):
        self.parsed = parsed
        self.runtimes: dict[str, RuntimeInstance] = {
            instance_id: RuntimeInstance(
                instance=instance,
                expires_at=instance.initial_expires_at,
            )
            for instance_id, instance in sorted(parsed.instances.items())
        }
        self.known_orgs = sorted(set(parsed.org_ids) | {item.org_id for item in parsed.instances.values()})
        self.events_by_time = parsed.events_by_time
        self._queued_times: set[datetime] = set()
        self._time_heap: list[datetime] = []
        self._previous_directory_signature: str | None = None
        self._latest_directory_version = 0
        self._last_visible: dict[str, dict[str, Any]] = {}
        self._fallback: dict[str, dict[str, Any]] = {}
        self._active_since: dict[str, dict[str, str]] = {}
        self.checkpoints: list[dict[str, Any]] = []
        self.snapshots: list[dict[str, Any]] = []
        self._runtime_errors: list[dict[str, Any]] = []

    def _push_time(self, at: datetime) -> None:
        if at not in self._queued_times:
            self._queued_times.add(at)
            heapq.heappush(self._time_heap, at)

    def _queue_time(self, at: datetime, registered_at: datetime) -> None:
        if at >= registered_at:
            self._push_time(at)

    def _queue_instance_checkpoints(self, runtime: RuntimeInstance, expiry: datetime) -> None:
        instance = runtime.instance
        self._queue_time(expiry, instance.registered_at)
        threshold = expiry - timedelta(seconds=instance.grace_seconds)
        if threshold >= instance.registered_at:
            self._queue_time(threshold, instance.registered_at)

    @staticmethod
    def _lease_state(runtime: RuntimeInstance, now: datetime) -> str:
        remaining = (runtime.expires_at - now).total_seconds()
        if remaining <= 0:
            return "expired"
        if remaining <= runtime.instance.grace_seconds:
            return "expiring"
        return "valid"

    def _append_transition(
        self,
        runtime: RuntimeInstance,
        now: datetime,
        *,
        kind: str,
        event_seq: int | None = None,
        accepted: bool | None = None,
        reason: str | None = None,
        force: bool = False,
    ) -> None:
        state = self._lease_state(runtime, now)
        remaining = int((runtime.expires_at - now).total_seconds())
        if (
            not force
            and runtime.last_recorded_state == state
            and runtime.last_recorded_expiry == runtime.expires_at
        ):
            return
        entry = {
            "at": format_timestamp(now),
            "event_seq": event_seq,
            "kind": kind,
            "lease_state": state,
            "lease_expires_at": format_timestamp(runtime.expires_at),
            "remaining_seconds": remaining,
            "version_lagging": runtime.version_lagging,
            "exclusion_reason": runtime.exclusion_reason,
            "winner_instance_id": runtime.winner_instance_id,
        }
        if accepted is not None:
            entry["renewal_accepted"] = accepted
        if reason is not None:
            entry["reason"] = reason
        runtime.trajectory.append(entry)
        runtime.last_recorded_state = state
        runtime.last_recorded_expiry = runtime.expires_at
        runtime.last_recorded_lag = runtime.version_lagging
        runtime.last_recorded_exclusion = runtime.exclusion_reason
        runtime.last_recorded_winner = runtime.winner_instance_id

    def _append_routing_transition(self, runtime: RuntimeInstance, now: datetime) -> None:
        if (
            runtime.last_recorded_lag == runtime.version_lagging
            and runtime.last_recorded_exclusion == runtime.exclusion_reason
            and runtime.last_recorded_winner == runtime.winner_instance_id
        ):
            return
        self._append_transition(
            runtime,
            now,
            kind="routing",
            reason=runtime.exclusion_reason,
            force=True,
        )

    def _record_routing_state(self, runtime: RuntimeInstance, now: datetime) -> None:
        """Merge routing attribution into a same-time lease transition if possible."""
        if (
            runtime.last_recorded_lag == runtime.version_lagging
            and runtime.last_recorded_exclusion == runtime.exclusion_reason
            and runtime.last_recorded_winner == runtime.winner_instance_id
        ):
            return
        state = self._lease_state(runtime, now)
        if runtime.trajectory:
            last = runtime.trajectory[-1]
            if (
                last["at"] == format_timestamp(now)
                and last["lease_state"] == state
                and last["lease_expires_at"] == format_timestamp(runtime.expires_at)
            ):
                last["version_lagging"] = runtime.version_lagging
                last["exclusion_reason"] = runtime.exclusion_reason
                last["winner_instance_id"] = runtime.winner_instance_id
                if runtime.exclusion_reason is not None:
                    last["routing_reason"] = runtime.exclusion_reason
                runtime.last_recorded_lag = runtime.version_lagging
                runtime.last_recorded_exclusion = runtime.exclusion_reason
                runtime.last_recorded_winner = runtime.winner_instance_id
                return
        self._append_routing_transition(runtime, now)

    @staticmethod
    def _active_sort_key(runtime: RuntimeInstance) -> tuple[int, int, Any, str]:
        instance = runtime.instance
        return (
            -instance.version,
            -instance.coverage_width_days,
            instance.coverage_start,
            instance.instance_id,
        )

    def _update_exclusion(
        self,
        runtime: RuntimeInstance,
        *,
        reason: str | None,
        winner: RuntimeInstance | None,
        now: datetime,
    ) -> None:
        old_reason = runtime.exclusion_reason
        runtime.exclusion_reason = reason
        runtime.version_lagging = reason == "version_lagging"
        runtime.winner_instance_id = winner.instance.instance_id if winner is not None else None
        if reason is None:
            runtime.excluded_at = None
        elif old_reason != reason or runtime.excluded_at is None:
            runtime.excluded_at = format_timestamp(now)

    def _build_directory(self, now: datetime) -> dict[str, dict[str, Any]]:
        registered = [
            runtime
            for runtime in self.runtimes.values()
            if runtime.instance.registered_at <= now
        ]
        for runtime in registered:
            runtime.lease_state = self._lease_state(runtime, now)

        directory: dict[str, dict[str, Any]] = {}
        for org_id in self.known_orgs:
            org_runtimes = [item for item in registered if item.instance.org_id == org_id]
            active = [
                item
                for item in org_runtimes
                if item.lease_state in {"valid", "expiring"}
            ]
            active.sort(key=self._active_sort_key)
            winner = active[0] if active else None

            for candidate in active:
                if winner is not None and candidate.instance.instance_id != winner.instance.instance_id:
                    self._update_exclusion(
                        candidate,
                        reason="version_lagging",
                        winner=winner,
                        now=now,
                    )
                else:
                    self._update_exclusion(candidate, reason=None, winner=None, now=now)
            for candidate in org_runtimes:
                if candidate.lease_state == "expired":
                    self._update_exclusion(
                        candidate,
                        reason="lease_expired",
                        winner=winner,
                        now=now,
                    )

            isolation = []
            for candidate in sorted(org_runtimes, key=lambda item: item.instance.instance_id):
                if candidate.exclusion_reason is None:
                    continue
                isolation.append(
                    {
                        "instance_id": candidate.instance.instance_id,
                        "version": candidate.instance.version,
                        "lease_state": candidate.lease_state,
                        "reason": candidate.exclusion_reason,
                        "winner_instance_id": candidate.winner_instance_id,
                        "excluded_at": candidate.excluded_at,
                    }
                )

            if winner is not None:
                previous_exposure = self._active_since.get(org_id)
                if (
                    previous_exposure is not None
                    and previous_exposure["instance_id"] == winner.instance.instance_id
                ):
                    active_since = previous_exposure["judged_at"]
                else:
                    active_since = format_timestamp(now)
                self._active_since[org_id] = {
                    "instance_id": winner.instance.instance_id,
                    "judged_at": active_since,
                }
                self._last_visible[org_id] = {
                    "instance_id": winner.instance.instance_id,
                    "version": winner.instance.version,
                    "coverage": winner.instance.coverage_dict(),
                    "lease_state": winner.lease_state,
                    "selected_at": active_since,
                }
                self._fallback.pop(org_id, None)
                entry = {
                    "org_id": org_id,
                    "available": True,
                    "route_kind": "active",
                    "source_instance_id": winner.instance.instance_id,
                    "source_version": winner.instance.version,
                    "source_coverage": winner.instance.coverage_dict(),
                    "source_lease_state": winner.lease_state,
                    "judged_at": active_since,
                    "fallback": None,
                    "routing_basis": {
                        "rule": ROUTING_RULE,
                        "active_candidates": [
                            {
                                "instance_id": item.instance.instance_id,
                                "version": item.instance.version,
                                "coverage": item.instance.coverage_dict(),
                                "coverage_width_days": item.instance.coverage_width_days,
                                "lease_state": item.lease_state,
                            }
                            for item in active
                        ],
                        "winner_instance_id": winner.instance.instance_id,
                    },
                    "isolation": isolation,
                }
            else:
                self._active_since.pop(org_id, None)
                last_visible = self._last_visible.get(org_id)
                if last_visible is not None:
                    fallback = self._fallback.get(org_id)
                    if fallback is None:
                        fallback = {
                            "reason": "all_registered_instances_excluded",
                            "source_instance_id": last_visible["instance_id"],
                            "source_version": last_visible["version"],
                            "source_coverage": copy.deepcopy(last_visible["coverage"]),
                            "judged_at": format_timestamp(now),
                            "last_visible_at": last_visible["selected_at"],
                        }
                        self._fallback[org_id] = fallback
                    entry = {
                        "org_id": org_id,
                        "available": True,
                        "route_kind": "fallback",
                        "source_instance_id": fallback["source_instance_id"],
                        "source_version": fallback["source_version"],
                        "source_coverage": copy.deepcopy(fallback["source_coverage"]),
                        "source_lease_state": "expired",
                        "judged_at": fallback["judged_at"],
                        "fallback": copy.deepcopy(fallback),
                        "routing_basis": {
                            "rule": "fallback_to_last_visible_when_all_excluded",
                            "reason": "no_active_instances",
                            "source_instance_id": fallback["source_instance_id"],
                            "source_version": fallback["source_version"],
                            "judged_at": fallback["judged_at"],
                        },
                        "isolation": isolation,
                    }
                else:
                    self._fallback.pop(org_id, None)
                    entry = {
                        "org_id": org_id,
                        "available": False,
                        "route_kind": "unavailable",
                        "source_instance_id": None,
                        "source_version": None,
                        "source_coverage": None,
                        "source_lease_state": None,
                        "judged_at": None,
                        "fallback": None,
                        "routing_basis": {
                            "rule": "no_visible_version_ever",
                            "reason": "no_active_instance_and_no_prior_visible_version",
                        },
                        "isolation": isolation,
                    }
            directory[org_id] = entry
        return directory

    @staticmethod
    def _directory_signature(directory: dict[str, dict[str, Any]]) -> str:
        return json.dumps(directory, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def _process_renewal(
        self,
        runtime: RuntimeInstance,
        event: RenewalEvent,
    ) -> None:
        expires_before = runtime.expires_at
        was_expired = expires_before <= event.at
        accepted = event.succeeded and not was_expired
        if accepted:
            runtime.expires_at = expires_before + timedelta(seconds=runtime.instance.lease_seconds)
            self._queue_instance_checkpoints(runtime, runtime.expires_at)
            effect = "extended"
            reason = None
        elif event.succeeded:
            effect = "rejected_after_expiry"
            reason = "lease_already_expired"
        else:
            effect = "failure_no_extension"
            reason = "renewal_failed"

        state_after = self._lease_state(runtime, event.at)
        record = {
            "instance_id": runtime.instance.instance_id,
            "org_id": runtime.instance.org_id,
            "at": format_timestamp(event.at),
            "event_seq": event.event_seq,
            "result": event.result,
            "lease_expired_before": was_expired,
            "accepted": accepted,
            "effect": effect,
            "reason": reason,
            "expires_before": format_timestamp(expires_before),
            "expires_after": format_timestamp(runtime.expires_at),
            "lease_state_after": state_after,
        }
        runtime.renewal_checks.append(record)
        self._append_transition(
            runtime,
            event.at,
            kind="renewal",
            event_seq=event.event_seq,
            accepted=accepted,
            reason=reason,
            force=True,
        )

    def _process_checkpoint(self, now: datetime) -> None:
        for runtime in self.runtimes.values():
            instance = runtime.instance
            if instance.registered_at > now:
                continue
            if runtime.lease_state is None:
                self._append_transition(
                    runtime,
                    now,
                    kind="registration",
                    force=True,
                )

        events = self.events_by_time.get(now, [])
        for event in events:
            runtime = self.runtimes.get(event.instance_id)
            if runtime is None:
                self._runtime_errors.append(
                    {
                        "kind": "renewal",
                        "org_id": None,
                        "instance_id": event.instance_id,
                        "field": "instance_id",
                        "code": "unknown_instance",
                        "message": "续期事件无法定位有效实例",
                    }
                )
                continue
            if runtime.instance.registered_at > now:
                self._runtime_errors.append(
                    {
                        "kind": "renewal",
                        "org_id": runtime.instance.org_id,
                        "instance_id": event.instance_id,
                        "field": "at",
                        "code": "renewal_before_registration",
                        "message": "续期事件早于实例注册时刻",
                    }
                )
                continue
            self._process_renewal(runtime, event)

        for runtime in self.runtimes.values():
            instance = runtime.instance
            if instance.registered_at > now:
                continue
            state = self._lease_state(runtime, now)
            if runtime.lease_state is None or state != runtime.lease_state:
                kind = "lease_expired" if state == "expired" else (
                    "grace_threshold" if state == "expiring" else "lease_state"
                )
                self._append_transition(runtime, now, kind=kind)

        directory = self._build_directory(now)
        for runtime in self.runtimes.values():
            if runtime.instance.registered_at <= now:
                self._record_routing_state(runtime, now)

        signature = self._directory_signature(directory)
        if signature != self._previous_directory_signature:
            self._latest_directory_version += 1
            self._previous_directory_signature = signature
            snapshot = {
                "directory_version": self._latest_directory_version,
                "logical_time": format_timestamp(now),
                "directory": copy.deepcopy(directory),
            }
            self.snapshots.append(snapshot)

        checkpoint_instances = {}
        for instance_id, runtime in sorted(self.runtimes.items()):
            if runtime.instance.registered_at > now:
                continue
            checkpoint_instances[instance_id] = {
                "org_id": runtime.instance.org_id,
                "version": runtime.instance.version,
                "lease_state": runtime.lease_state,
                "lease_expires_at": format_timestamp(runtime.expires_at),
                "remaining_seconds": int((runtime.expires_at - now).total_seconds()),
                "version_lagging": runtime.version_lagging,
                "exclusion_reason": runtime.exclusion_reason,
                "excluded_at": runtime.excluded_at,
                "winner_instance_id": runtime.winner_instance_id,
            }
        self.checkpoints.append(
            {
                "logical_time": format_timestamp(now),
                "event_seqs": [event.event_seq for event in events],
                "directory_version": self._latest_directory_version,
                "instances": checkpoint_instances,
                "directory": copy.deepcopy(directory),
            }
        )

    def run(self) -> dict[str, Any]:
        for runtime in self.runtimes.values():
            self._queue_instance_checkpoints(runtime, runtime.expires_at)
            self._queue_time(runtime.instance.registered_at, runtime.instance.registered_at)
        for event in self.parsed.events:
            self._push_time(event.at)

        while self._time_heap:
            now = heapq.heappop(self._time_heap)
            self._process_checkpoint(now)

        if not self.checkpoints and self.known_orgs:
            # No valid instance implies no dynamic timestamp. Preserve an explicit
            # unavailable directory without inventing a system-clock value.
            empty_directory = self._build_directory(
                datetime.fromisoformat("1970-01-01T00:00:00+00:00")
            )
            self._latest_directory_version = 1
            self._previous_directory_signature = self._directory_signature(empty_directory)
            self.snapshots.append(
                {
                    "directory_version": 1,
                    "logical_time": "1970-01-01T00:00:00Z",
                    "directory": copy.deepcopy(empty_directory),
                }
            )

        lease_output = {}
        for instance_id, runtime in sorted(self.runtimes.items()):
            lease_output[instance_id] = {
                "instance": runtime.instance.identity_dict(),
                "lease_seconds": runtime.instance.lease_seconds,
                "grace_seconds": runtime.instance.grace_seconds,
                "registered_at": format_timestamp(runtime.instance.registered_at),
                "initial_expires_at": format_timestamp(runtime.instance.initial_expires_at),
                "final_expires_at": format_timestamp(runtime.expires_at),
                "final_lease_state": runtime.lease_state,
                "final_version_lagging": runtime.version_lagging,
                "final_exclusion_reason": runtime.exclusion_reason,
                "state_trajectory": runtime.trajectory,
                "renewals": runtime.renewal_checks,
            }

        return {
            "schema_version": 1,
            "clock": "logical-only",
            "routing_rule": ROUTING_RULE,
            "inputs": parsed_input_summary(self.parsed),
            "validation_errors": self._runtime_errors,
            "leases": lease_output,
            "checkpoints": self.checkpoints,
            "snapshots": self.snapshots,
            "latest_directory_version": self._latest_directory_version,
        }


def adjudicate(parsed: ParsedInput) -> dict[str, Any]:
    return Adjudicator(parsed).run()
