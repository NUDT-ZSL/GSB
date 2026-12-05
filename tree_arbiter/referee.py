from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .model import (
    ComparisonResult,
    EngineResult,
    Event,
    EventType,
    Mismatch,
    NormalizedConfig,
)
from .rules import (
    REASON_BOUNDARY_RENEWAL,
    REASON_CHUNK_FIRST_EXPIRED,
    REASON_LEASE_EXPIRED,
    REASON_LABELS,
    REASON_OFFLINE_NO_RENEWAL,
    REASON_PREEMPTED_RENEWAL,
)


@dataclass
class ReferenceRun:
    schema_id: str
    event_count: int
    states: dict[str, dict[str, Any]]
    traces: dict[str, list[dict[str, Any]]]
    attributions: dict[str, dict[str, Any]]
    releases: list[dict[str, Any]]
    resources: dict[str, dict[str, Any]]
    final_owners: dict[str, list[str]]
    ignored: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


class ReferenceJudge:
    """Independent dictionary-based reference replay.

    This implementation intentionally does not call ``AdjudicationEngine``. It
    follows the same written rules and is used as the oracle in ``check``.
    """

    def replay(self, config: NormalizedConfig, events: list[Event]) -> ReferenceRun:
        ordered = sorted(events, key=lambda event: event.sort_key)
        session_configs = {session.session_id: session for session in config.sessions}
        states: dict[str, dict[str, Any]] = {}
        traces: dict[str, list[dict[str, Any]]] = {}
        ignored: dict[str, list[dict[str, Any]]] = {}
        for session in config.sessions:
            states[session.session_id] = {
                "state": "DORMANT",
                "activated_at_ms": None,
                "activation_seq": None,
                "anchor_at_ms": None,
                "last_renewal_at_ms": None,
                "last_renewal_seq": None,
                "deadline_ms": None,
                "warning_start_ms": None,
                "offline": False,
                "offline_at_ms": None,
                "offline_seq": None,
                "release_record_ids": [],
            }
            traces[session.session_id] = []
            ignored[session.session_id] = []

        resource_refs: dict[str, dict[str, bool]] = {
            resource_id: {} for resource_id in config.resource_index
        }
        for session in config.sessions:
            for resource in session.resources:
                resource_refs[resource.canonical_id][session.session_id] = False
        resources: dict[str, dict[str, Any]] = {
            resource_id: {
                "status": "UNALLOCATED",
                "last_owner_session": None,
                "last_change_seq": None,
                "last_change_at_ms": None,
                "activity": {},
            }
            for resource_id in config.resource_index
        }
        attributions: dict[str, dict[str, Any]] = {}
        releases: list[dict[str, Any]] = []
        events_by_session: dict[str, list[Event]] = {sid: [] for sid in states}
        for event in ordered:
            if event.session_id not in states:
                raise KeyError(f"reference event seq={event.seq} unknown session")
            events_by_session[event.session_id].append(event)

        release_counter = 0
        for event in ordered:
            sid = event.session_id
            state = states[sid]
            session_config = session_configs[sid]

            if state["state"] in ("TIMEOUT", "RELEASED"):
                ignored[sid].append(
                    {
                        "seq": event.seq,
                        "time_ms": event.time_ms,
                        "type": event.type.value,
                        "reason": "session_already_terminated",
                    }
                )
                continue

            if state["deadline_ms"] is not None and event.time_ms >= state["deadline_ms"]:
                deadline = state["deadline_ms"]
                old_state = state["state"]
                state["state"] = "TIMEOUT"
                traces[sid].append(
                    {
                        "kind": "STATE",
                        "at_ms": deadline,
                        "event_seq": event.seq,
                        "from_state": old_state,
                        "to_state": "TIMEOUT",
                    }
                )
                attribution = self._attribute(
                    sid, event, deadline, events_by_session[sid], state
                )
                attributions[sid] = attribution

                timeout_records, release_counter = self._execute_releases(
                    state,
                    session_config,
                    event,
                    attribution["timeout_at_ms"],
                    resource_refs,
                    resources,
                    release_counter,
                )
                releases.extend(timeout_records)
                attribution["release_record_ids"] = list(state["release_record_ids"])
                state["state"] = "RELEASED"
                traces[sid].append(
                    {
                        "kind": "STATE",
                        "at_ms": deadline,
                        "event_seq": event.seq,
                        "from_state": "TIMEOUT",
                        "to_state": "RELEASED",
                    }
                )
                continue

            if (
                state["state"] == "ACTIVE"
                and state["warning_start_ms"] is not None
                and event.time_ms >= state["warning_start_ms"]
            ):
                traces[sid].append(
                    {
                        "kind": "STATE",
                        "at_ms": state["warning_start_ms"],
                        "event_seq": event.seq,
                        "from_state": "ACTIVE",
                        "to_state": "EXPIRING",
                    }
                )
                state["state"] = "EXPIRING"

            self._touch(state, session_config, event, resource_refs, resources)

            if event.type == EventType.OFFLINE:
                if state["offline_seq"] is None:
                    state["offline"] = True
                    state["offline_at_ms"] = event.time_ms
                    state["offline_seq"] = event.seq
                traces[sid].append(
                    {
                        "kind": "OFFLINE",
                        "at_ms": event.time_ms,
                        "event_seq": event.seq,
                        "from_state": state["state"],
                        "to_state": state["state"],
                    }
                )
            elif event.type == EventType.RENEWAL:
                if state["state"] == "DORMANT":
                    self._activate(
                        state, session_config, event, resource_refs, resources, renewal=True
                    )
                else:
                    if state["state"] == "EXPIRING":
                        traces[sid].append(
                            {
                                "kind": "STATE",
                                "at_ms": event.time_ms,
                                "event_seq": event.seq,
                                "from_state": "EXPIRING",
                                "to_state": "ACTIVE",
                            }
                        )
                        state["state"] = "ACTIVE"
                    state["last_renewal_at_ms"] = event.time_ms
                    state["last_renewal_seq"] = event.seq
                    state["deadline_ms"] = event.time_ms + session_config.lease_ms
                    state["warning_start_ms"] = (
                        state["deadline_ms"] - session_config.warning_ms
                    )
                    traces[sid].append(
                        {
                            "kind": "RENEWAL",
                            "at_ms": event.time_ms,
                            "event_seq": event.seq,
                            "from_state": "ACTIVE",
                            "to_state": "ACTIVE",
                        }
                    )
                    self._acquire(state, session_config, event, resource_refs, resources)
            elif event.type == EventType.CHUNK:
                if state["state"] == "DORMANT":
                    self._activate(
                        state, session_config, event, resource_refs, resources, renewal=False
                    )
                else:
                    traces[sid].append(
                        {
                            "kind": "CHUNK",
                            "at_ms": event.time_ms,
                            "event_seq": event.seq,
                            "from_state": state["state"],
                            "to_state": state["state"],
                        }
                    )
                    self._acquire(state, session_config, event, resource_refs, resources)
            elif event.type == EventType.TIMEOUT:
                ignored[sid].append(
                    {
                        "seq": event.seq,
                        "time_ms": event.time_ms,
                        "type": event.type.value,
                        "reason": "timeout_event_before_declared_deadline",
                        "deadline_ms": state["deadline_ms"],
                    }
                )
                traces[sid].append(
                    {
                        "kind": "TIMEOUT_PROBE_IGNORED",
                        "at_ms": event.time_ms,
                        "event_seq": event.seq,
                        "from_state": state["state"],
                        "to_state": state["state"],
                    }
                )
            elif event.type == EventType.ACTIVE_RELEASE:
                previous_state = state["state"]
                active_records, release_counter = self._execute_releases(
                    state,
                    session_config,
                    event,
                    event.time_ms,
                    resource_refs,
                    resources,
                    release_counter,
                )
                releases.extend(active_records)
                state["state"] = "RELEASED"
                traces[sid].append(
                    {
                        "kind": "STATE",
                        "at_ms": event.time_ms,
                        "event_seq": event.seq,
                        "from_state": previous_state,
                        "to_state": "RELEASED",
                    }
                )

        return ReferenceRun(
            schema_id=config.schema_id,
            event_count=len(ordered),
            states=states,
            traces=traces,
            attributions=attributions,
            releases=releases,
            resources=resources,
            final_owners={
                resource_id: sorted(
                    owner for owner, active in references.items() if active
                )
                for resource_id, references in resource_refs.items()
            },
            ignored=ignored,
        )

    def _execute_releases(
        self,
        state,
        session_config,
        event,
        logical_at_ms,
        resource_refs,
        resources,
        release_counter,
    ) -> tuple[list[dict[str, Any]], int]:
        sid = session_config.session_id
        records: list[dict[str, Any]] = []
        for declaration in session_config.releases:
            rid = declaration.resource_id
            before_owners = sorted(
                owner for owner, active in resource_refs[rid].items() if active
            )
            before_count = len(before_owners)
            before_status = resources[rid]["status"]
            if resource_refs[rid].get(sid, False):
                resource_refs[rid][sid] = False
            after_owners = sorted(
                owner for owner, active in resource_refs[rid].items() if active
            )
            after_count = len(after_owners)
            release_counter += 1
            record_id = f"REL-{release_counter:03d}"
            if after_count == 0:
                outcome = "ACTUAL_RELEASE"
                resources[rid]["status"] = "RELEASED"
                resources[rid]["last_owner_session"] = sid
                resources[rid]["last_change_seq"] = event.seq
                resources[rid]["last_change_at_ms"] = event.time_ms
            else:
                outcome = "REFERENCE_DECREMENTED"
                resources[rid]["status"] = "OCCUPIED"
                resources[rid]["last_change_seq"] = event.seq
                resources[rid]["last_change_at_ms"] = event.time_ms
                owner_activity = resources[rid]["activity"]
                chosen = max(
                    after_owners,
                    key=lambda owner: (
                        int(owner_activity.get(owner, {}).get("last_activity_seq", 0)),
                        owner,
                    ),
                )
                resources[rid]["last_owner_session"] = chosen
            record = {
                "record_id": record_id,
                "session_id": sid,
                "order": declaration.order,
                "action": declaration.action,
                "resource_id": rid,
                "trigger_event_seq": event.seq,
                "logical_at_ms": logical_at_ms,
                "outcome": outcome,
                "before_status": before_status,
                "before_owners": before_owners,
                "before_ref_count": before_count,
                "after_status": resources[rid]["status"],
                "after_owners": after_owners,
                "after_ref_count": after_count,
            }
            records.append(record)
            state["release_record_ids"].append(record_id)
        return records, release_counter

    def _activate(self, state, config, event, resource_refs, resources, *, renewal):
        state["activated_at_ms"] = event.time_ms
        state["activation_seq"] = event.seq
        state["anchor_at_ms"] = event.time_ms
        if renewal:
            state["last_renewal_at_ms"] = event.time_ms
            state["last_renewal_seq"] = event.seq
        state["deadline_ms"] = event.time_ms + config.lease_ms
        state["warning_start_ms"] = state["deadline_ms"] - config.warning_ms
        old = state["state"]
        state["state"] = "ACTIVE"
        # Trace is appended by caller? Here direct append unavailable; use state marker.
        state.setdefault("_activation_trace", []).append(
            {
                "kind": "ACTIVATION",
                "at_ms": event.time_ms,
                "event_seq": event.seq,
                "from_state": old,
                "to_state": "ACTIVE",
            }
        )
        self._acquire(state, config, event, resource_refs, resources)

    def _acquire(self, state, config, event, resource_refs, resources):
        sid = config.session_id
        for resource in config.resources:
            rid = resource.canonical_id
            if not resource_refs[rid].get(sid, False):
                resource_refs[rid][sid] = True
                resources[rid]["activity"].setdefault(sid, {})[
                    "acquired_seq"
                ] = event.seq
                resources[rid]["activity"][sid]["last_activity_seq"] = event.seq
                if resources[rid]["status"] in ("UNALLOCATED", "RELEASED"):
                    resources[rid]["status"] = "OCCUPIED"
                    resources[rid]["last_owner_session"] = sid
                    resources[rid]["last_change_seq"] = event.seq
                    resources[rid]["last_change_at_ms"] = event.time_ms
            else:
                resources[rid]["activity"].setdefault(sid, {})[
                    "last_activity_seq"
                ] = event.seq

    def _touch(self, state, config, event, resource_refs, resources):
        sid = config.session_id
        for resource in config.resources:
            rid = resource.canonical_id
            if resource_refs[rid].get(sid, False):
                resources[rid]["activity"].setdefault(sid, {})[
                    "last_activity_seq"
                ] = event.seq

    def _attribute(self, sid, trigger, deadline, session_events, state):
        boundary = next(
            (e for e in session_events if e.type == EventType.RENEWAL and e.time_ms == deadline),
            None,
        )
        preempted = None
        if trigger.type == EventType.TIMEOUT and trigger.time_ms == deadline:
            candidates = [
                e
                for e in session_events
                if e.type == EventType.RENEWAL and e.time_ms == deadline and e.seq > trigger.seq
            ]
            if candidates:
                preempted = min(candidates, key=lambda e: e.seq)
        offline_events = [
            e for e in session_events if e.type == EventType.OFFLINE and e.time_ms <= deadline
        ]
        latest_offline = max(offline_events, key=lambda e: (e.time_ms, e.seq), default=None)
        accepted = [
            e for e in session_events if e.type == EventType.RENEWAL and e.time_ms < deadline
        ]
        latest_renewal = max(accepted, key=lambda e: (e.time_ms, e.seq), default=None)
        after_offline = []
        if latest_offline is not None:
            after_offline = [
                e for e in accepted if (e.time_ms, e.seq) > (latest_offline.time_ms, latest_offline.seq)
            ]
        if trigger.type == EventType.RENEWAL and trigger.time_ms == deadline:
            code = REASON_BOUNDARY_RENEWAL
            boundary_seq = trigger.seq
        elif preempted is not None:
            code = REASON_PREEMPTED_RENEWAL
            boundary_seq = boundary.seq if boundary else None
        elif latest_offline is not None and not after_offline:
            code = REASON_OFFLINE_NO_RENEWAL
            boundary_seq = boundary.seq if boundary else None
        elif state.get("last_renewal_seq") is None:
            code = REASON_CHUNK_FIRST_EXPIRED
            boundary_seq = boundary.seq if boundary else None
        else:
            code = REASON_LEASE_EXPIRED
            boundary_seq = boundary.seq if boundary else None
        return {
            "session_id": sid,
            "deadline_ms": deadline,
            "timeout_at_ms": deadline,
            "trigger_event_seq": trigger.seq,
            "trigger_event_type": trigger.type.value,
            "reason_code": code,
            "reason_label": REASON_LABELS[code],
            "boundary_renewal_seq": boundary_seq,
            "preempted_renewal_seq": preempted.seq if preempted else None,
            "offline_event_seq": latest_offline.seq if latest_offline else None,
            "last_renewal_seq": latest_renewal.seq if latest_renewal else state.get("last_renewal_seq"),
            "release_record_ids": [],
        }


def compare_engine_to_reference(
    actual: EngineResult, reference: ReferenceRun
) -> ComparisonResult:
    mismatches: list[Mismatch] = []

    def add(
        session_id: str | None,
        event_seq: int | None,
        field: str,
        actual_value: Any,
        expected_value: Any,
        basis: str,
    ) -> None:
        mismatches.append(
            Mismatch(
                session_id=session_id,
                event_seq=event_seq,
                field=field,
                actual=str(actual_value),
                expected=str(expected_value),
                basis=basis,
            )
        )

    if actual.event_count != reference.event_count:
        add(
            None,
            None,
            "event_count",
            actual.event_count,
            reference.event_count,
            "两个判定器必须处理同一排序后的事件序列",
        )

    for sid in sorted(actual.sessions):
        actual_session = actual.sessions[sid]
        ref_state = reference.states.get(sid)
        if ref_state is None:
            add(sid, None, "session_presence", "present", "missing", "参考判定器缺少会话")
            continue
        if actual_session.state.value != ref_state["state"]:
            add(
                sid,
                actual_session.activation_seq,
                "final_state",
                actual_session.state.value,
                ref_state["state"],
                "逐事件重放后的最终会话状态不一致",
            )

        actual_trace = [
            (item.kind, item.at_ms, item.event_seq, item.from_state, item.to_state)
            for item in actual_session.transitions
        ]
        ref_trace = [
            (item["kind"], item["at_ms"], item["event_seq"], item["from_state"], item["to_state"])
            for item in reference.traces[sid]
        ]
        # Activation traces are stored in a side channel by the compact oracle.
        activation_traces = ref_state.get("_activation_trace", [])
        if activation_traces:
            ref_trace = [
                (
                    item["kind"],
                    item["at_ms"],
                    item["event_seq"],
                    item["from_state"],
                    item["to_state"],
                )
                for item in activation_traces
            ] + ref_trace
        if actual_trace != ref_trace:
            event_seq = None
            for index, (left, right) in enumerate(zip(actual_trace, ref_trace)):
                if left != right:
                    event_seq = left[2] if left[2] is not None else right[2]
                    break
            add(
                sid,
                event_seq,
                "state_trajectory",
                actual_trace,
                ref_trace,
                "状态轨迹的类型、生效时刻、事件序号或前后状态不一致",
            )

        actual_attr = actual_session.attribution
        ref_attr = reference.attributions.get(sid)
        if (actual_attr is None) != (ref_attr is None):
            add(
                sid,
                None,
                "timeout_attribution_presence",
                actual_attr is not None,
                ref_attr is not None,
                "一个判定器判定超时而另一个未判定",
            )
        elif actual_attr is not None and ref_attr is not None:
            attr_fields = [
                "deadline_ms",
                "timeout_at_ms",
                "trigger_event_seq",
                "trigger_event_type",
                "reason_code",
                "boundary_renewal_seq",
                "preempted_renewal_seq",
                "offline_event_seq",
                "last_renewal_seq",
                "release_record_ids",
            ]
            for field_name in attr_fields:
                actual_value = getattr(actual_attr, field_name)
                ref_value = ref_attr[field_name]
                if actual_value != ref_value:
                    add(
                        sid,
                        actual_attr.trigger_event_seq,
                        f"attribution.{field_name}",
                        actual_value,
                        ref_value,
                        "超时归属理由所引用的事件序号、到期时刻或原因码不一致",
                    )

    if len(actual.release_records) != len(reference.releases):
        add(
            None,
            None,
            "release_count",
            len(actual.release_records),
            len(reference.releases),
            "释放记录数量不一致",
        )
    for index, (actual_record, ref_record) in enumerate(
        zip(actual.release_records, reference.releases), start=1
    ):
        actual_signature = actual_record.signature()
        ref_signature = (
            ref_record["record_id"],
            ref_record["session_id"],
            ref_record["order"],
            ref_record["action"],
            ref_record["resource_id"],
            ref_record["trigger_event_seq"],
            ref_record["logical_at_ms"],
            ref_record["outcome"],
            tuple(ref_record["before_owners"]),
            ref_record["before_ref_count"],
            tuple(ref_record["after_owners"]),
            ref_record["after_ref_count"],
        )
        if actual_signature != ref_signature:
            add(
                ref_record["session_id"],
                ref_record["trigger_event_seq"],
                f"release_record[{index}]",
                actual_signature,
                ref_signature,
                "释放动作、对象、事件序号、引用快照或实际/递减结果不一致",
            )

    for rid in sorted(actual.resources):
        actual_resource = actual.resources[rid]
        ref_resource = reference.resources.get(rid)
        if ref_resource is None:
            add(None, None, f"resource.{rid}", "missing", "present", "参考判定器缺少资源台账")
            continue
        actual_owners = actual_resource.active_owners()
        ref_owners = reference.final_owners.get(rid, [])
        if actual_resource.status != ref_resource["status"]:
            add(
                None,
                actual_resource.last_change_seq,
                f"resource.{rid}.status",
                actual_resource.status,
                ref_resource["status"],
                "资源最终占用/释放状态不一致",
            )
        if actual_resource.last_change_seq != ref_resource["last_change_seq"]:
            add(
                None,
                actual_resource.last_change_seq,
                f"resource.{rid}.last_change_seq",
                actual_resource.last_change_seq,
                ref_resource["last_change_seq"],
                "资源最后变更事件序号不一致",
            )
        if actual_owners != ref_owners:
            add(
                None,
                actual_resource.last_change_seq,
                f"resource.{rid}.active_owners",
                actual_owners,
                ref_owners,
                "资源最终活跃引用归属不一致",
            )

    return ComparisonResult(
        ok=not mismatches,
        checked_sessions=len(actual.sessions),
        checked_events=actual.event_count,
        checked_releases=len(actual.release_records),
        first_mismatch=mismatches[0] if mismatches else None,
        mismatches=mismatches,
    )
