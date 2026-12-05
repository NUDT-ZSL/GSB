from __future__ import annotations

from typing import Any

from .events import sort_events
from .model import (
    ComparisonResult,
    EngineResult,
    Event,
    EventType,
    EvidenceItem,
    ReleaseOutcome,
    ReleaseRecord,
    ResourceRuntime,
    SessionState,
    SessionRuntime,
    TimeoutAttribution,
    Transition,
    NormalizedConfig,
    RESOURCE_CATEGORY_LABELS,
)
from .rules import (
    CATEGORY_ACTION_LABELS,
    REASON_BOUNDARY_RENEWAL,
    REASON_CHUNK_FIRST_EXPIRED,
    REASON_LEASE_EXPIRED,
    REASON_LABELS,
    REASON_OFFLINE_NO_RENEWAL,
    REASON_PREEMPTED_RENEWAL,
    event_summary,
)


class EngineError(RuntimeError):
    pass


class AdjudicationEngine:
    """Deterministic tested implementation of the session/resource kernel."""

    def __init__(self, config: NormalizedConfig):
        self.config = config
        self.sessions: dict[str, SessionRuntime] = {
            session.session_id: SessionRuntime(config=session)
            for session in config.sessions
        }
        self.resources: dict[str, ResourceRuntime] = {
            resource_id: ResourceRuntime(
                resource_id=resource_id,
                category=resource.category,
            )
            for resource_id, resource in config.resource_index.items()
        }
        self.release_records: list[ReleaseRecord] = []
        self.events: list[Event] = []
        self.events_by_session: dict[str, list[Event]] = {
            session_id: [] for session_id in self.sessions
        }
        self._release_counter = 0

    def run(self, events: list[Event]) -> EngineResult:
        self.events = sort_events(list(events))
        for event in self.events:
            if event.session_id not in self.sessions:
                raise EngineError(
                    f"event seq={event.seq} references unknown session {event.session_id}"
                )
            self.events_by_session[event.session_id].append(event)
        for event in self.events:
            self._handle_event(self.sessions[event.session_id], event)
        return EngineResult(
            schema_id=self.config.schema_id,
            source_path=self.config.source_path,
            sessions=self.sessions,
            resources=self.resources,
            release_records=self.release_records,
            event_count=len(self.events),
        )

    def _append_transition(
        self,
        runtime: SessionRuntime,
        kind: str,
        at_ms: int,
        event_seq: int | None,
        from_state: str | None,
        to_state: str | None,
        detail: str,
    ) -> None:
        runtime.transitions.append(
            Transition(kind, at_ms, event_seq, from_state, to_state, detail)
        )

    def _handle_event(self, runtime: SessionRuntime, event: Event) -> None:
        if runtime.state in (SessionState.TIMEOUT, SessionState.RELEASED):
            runtime.ignored_events.append(
                {
                    "seq": event.seq,
                    "time_ms": event.time_ms,
                    "type": event.type.value,
                    "reason": "session_already_terminated",
                }
            )
            return

        if runtime.deadline_ms is not None and event.time_ms >= runtime.deadline_ms:
            self._timeout_session(runtime, event)
            return

        self._update_expiring(runtime, event)
        self._touch_resource_references(runtime, event)

        if event.type == EventType.OFFLINE:
            if runtime.offline_seq is None:
                runtime.offline = True
                runtime.offline_at_ms = event.time_ms
                runtime.offline_seq = event.seq
            self._append_transition(
                runtime,
                "OFFLINE",
                event.time_ms,
                event.seq,
                runtime.state.value,
                runtime.state.value,
                f"终端离线事件已记录；不改变租约到期时刻：{event_summary(event)}",
            )
        elif event.type == EventType.RENEWAL:
            self._handle_renewal(runtime, event)
        elif event.type == EventType.CHUNK:
            self._handle_chunk(runtime, event)
        elif event.type == EventType.TIMEOUT:
            runtime.ignored_events.append(
                {
                    "seq": event.seq,
                    "time_ms": event.time_ms,
                    "type": event.type.value,
                    "reason": "timeout_event_before_declared_deadline",
                    "deadline_ms": runtime.deadline_ms,
                }
            )
            self._append_transition(
                runtime,
                "TIMEOUT_PROBE_IGNORED",
                event.time_ms,
                event.seq,
                runtime.state.value,
                runtime.state.value,
                f"超时事件早于声明到期时刻 {runtime.deadline_ms}ms，按租约规则忽略",
            )
        elif event.type == EventType.ACTIVE_RELEASE:
            self._active_release(runtime, event)

    def _update_expiring(self, runtime: SessionRuntime, event: Event) -> None:
        if (
            runtime.state == SessionState.ACTIVE
            and runtime.warning_start_ms is not None
            and event.time_ms >= runtime.warning_start_ms
        ):
            previous = runtime.state.value
            runtime.state = SessionState.EXPIRING
            self._append_transition(
                runtime,
                "STATE",
                runtime.warning_start_ms,
                event.seq,
                previous,
                SessionState.EXPIRING.value,
                (
                    f"进入临期窗口；阈值时刻={runtime.warning_start_ms}ms，"
                    f"由 seq={event.seq} @{event.time_ms}ms 的事件观察到"
                ),
            )

    def _activate(self, runtime: SessionRuntime, event: Event, *, renewal: bool) -> None:
        previous = runtime.state.value
        runtime.activated_at_ms = event.time_ms
        runtime.activation_seq = event.seq
        runtime.anchor_at_ms = event.time_ms
        if renewal:
            runtime.last_renewal_at_ms = event.time_ms
            runtime.last_renewal_seq = event.seq
        runtime.deadline_ms = event.time_ms + runtime.config.lease_ms
        runtime.warning_start_ms = runtime.deadline_ms - runtime.config.warning_ms
        runtime.state = SessionState.ACTIVE
        self._append_transition(
            runtime,
            "ACTIVATION",
            event.time_ms,
            event.seq,
            previous,
            SessionState.ACTIVE.value,
            (
                f"首条{'续约' if renewal else '资料分片'}激活会话；"
                f"租约={runtime.config.lease_ms}ms，到期={runtime.deadline_ms}ms"
            ),
        )
        self._acquire_resources(runtime, event)

    def _handle_renewal(self, runtime: SessionRuntime, event: Event) -> None:
        if runtime.state == SessionState.DORMANT:
            self._activate(runtime, event, renewal=True)
            return
        if runtime.state == SessionState.EXPIRING:
            previous = runtime.state.value
            runtime.state = SessionState.ACTIVE
            self._append_transition(
                runtime,
                "STATE",
                event.time_ms,
                event.seq,
                previous,
                SessionState.ACTIVE.value,
                "临期内续约成功，会话恢复活跃",
            )
        runtime.last_renewal_at_ms = event.time_ms
        runtime.last_renewal_seq = event.seq
        runtime.deadline_ms = event.time_ms + runtime.config.lease_ms
        runtime.warning_start_ms = runtime.deadline_ms - runtime.config.warning_ms
        self._append_transition(
            runtime,
            "RENEWAL",
            event.time_ms,
            event.seq,
            SessionState.ACTIVE.value,
            SessionState.ACTIVE.value,
            f"续约刷新到期时刻至 {runtime.deadline_ms}ms；{event_summary(event)}",
        )
        self._acquire_resources(runtime, event)

    def _handle_chunk(self, runtime: SessionRuntime, event: Event) -> None:
        if runtime.state == SessionState.DORMANT:
            self._activate(runtime, event, renewal=False)
            return
        self._append_transition(
            runtime,
            "CHUNK",
            event.time_ms,
            event.seq,
            runtime.state.value,
            runtime.state.value,
            f"资料分片到达但不刷新续约租约；{event_summary(event)}",
        )
        self._acquire_resources(runtime, event)

    def _acquire_resources(self, runtime: SessionRuntime, event: Event) -> None:
        session_id = runtime.config.session_id
        for resource_config in runtime.config.resources:
            resource = self.resources[resource_config.canonical_id]
            reference = resource.references.setdefault(
                session_id,
                {"active": False, "acquired_seq": None, "acquired_at_ms": None},
            )
            if not reference.get("active"):
                reference["active"] = True
                reference["acquired_seq"] = event.seq
                reference["acquired_at_ms"] = event.time_ms
                reference["last_activity_seq"] = event.seq
                if resource.status in ("UNALLOCATED", "RELEASED"):
                    resource.status = "OCCUPIED"
                    resource.last_owner_session = session_id
                    resource.last_change_seq = event.seq
                    resource.last_change_at_ms = event.time_ms
            else:
                reference["last_activity_seq"] = event.seq

    def _touch_resource_references(self, runtime: SessionRuntime, event: Event) -> None:
        for resource_config in runtime.config.resources:
            resource = self.resources[resource_config.canonical_id]
            reference = resource.references.get(runtime.config.session_id)
            if reference and reference.get("active"):
                reference["last_activity_seq"] = event.seq

    def _timeout_session(self, runtime: SessionRuntime, event: Event) -> None:
        previous_state = runtime.state.value
        deadline = runtime.deadline_ms or event.time_ms
        runtime.state = SessionState.TIMEOUT
        self._append_transition(
            runtime,
            "STATE",
            deadline,
            event.seq,
            previous_state,
            SessionState.TIMEOUT.value,
            (
                f"到期判定依据租约 {runtime.config.lease_ms}ms 与最近续约时刻 "
                f"{runtime.last_renewal_at_ms}ms；事件时刻 {event.time_ms}ms "
                f">= 到期时刻 {deadline}ms；{event_summary(event)}"
            ),
        )
        attribution = self._build_attribution(runtime, event, deadline)
        records = self._release_resources(runtime, event, attribution.timeout_at_ms)
        attribution.release_record_ids = [record.record_id for record in records]
        runtime.attribution = attribution
        runtime.state = SessionState.RELEASED
        self._append_transition(
            runtime,
            "STATE",
            deadline,
            event.seq,
            SessionState.TIMEOUT.value,
            SessionState.RELEASED.value,
            f"已按 {len(records)} 条释放声明完成引用处理；释放记录={','.join(attribution.release_record_ids)}",
        )

    def _active_release(self, runtime: SessionRuntime, event: Event) -> None:
        previous_state = runtime.state.value
        records = self._release_resources(runtime, event, event.time_ms)
        runtime.state = SessionState.RELEASED
        self._append_transition(
            runtime,
            "STATE",
            event.time_ms,
            event.seq,
            previous_state,
            SessionState.RELEASED.value,
            f"收到主动释放事件，按 {len(records)} 条声明处理引用；"
            f"释放记录={','.join(runtime.release_record_ids)}",
        )

    def _build_attribution(
        self, runtime: SessionRuntime, trigger: Event, deadline: int
    ) -> TimeoutAttribution:
        session_id = runtime.config.session_id
        session_events = self.events_by_session[session_id]
        boundary_renewal = next(
            (
                event
                for event in session_events
                if event.type == EventType.RENEWAL and event.time_ms == deadline
            ),
            None,
        )
        preempted_renewal: Event | None = None
        if trigger.type == EventType.TIMEOUT and trigger.time_ms == deadline:
            same_time_renewals = [
                event
                for event in session_events
                if event.type == EventType.RENEWAL
                and event.time_ms == deadline
                and event.seq > trigger.seq
            ]
            if same_time_renewals:
                preempted_renewal = min(same_time_renewals, key=lambda item: item.seq)

        offline_events = [
            event
            for event in session_events
            if event.type == EventType.OFFLINE and event.time_ms <= deadline
        ]
        latest_offline = max(offline_events, key=lambda item: (item.time_ms, item.seq), default=None)
        accepted_renewals = [
            event
            for event in session_events
            if event.type == EventType.RENEWAL and event.time_ms < deadline
        ]
        latest_renewal = max(
            accepted_renewals, key=lambda item: (item.time_ms, item.seq), default=None
        )
        renewal_after_offline = []
        if latest_offline is not None:
            renewal_after_offline = [
                event
                for event in accepted_renewals
                if (event.time_ms, event.seq) > (latest_offline.time_ms, latest_offline.seq)
            ]

        if trigger.type == EventType.RENEWAL and trigger.time_ms == deadline:
            reason_code = REASON_BOUNDARY_RENEWAL
            boundary_seq = trigger.seq
        elif preempted_renewal is not None:
            reason_code = REASON_PREEMPTED_RENEWAL
            boundary_seq = boundary_renewal.seq if boundary_renewal else None
        elif latest_offline is not None and not renewal_after_offline:
            reason_code = REASON_OFFLINE_NO_RENEWAL
            boundary_seq = boundary_renewal.seq if boundary_renewal else None
        elif runtime.last_renewal_seq is None:
            reason_code = REASON_CHUNK_FIRST_EXPIRED
            boundary_seq = boundary_renewal.seq if boundary_renewal else None
        else:
            reason_code = REASON_LEASE_EXPIRED
            boundary_seq = boundary_renewal.seq if boundary_renewal else None

        evidence: list[EvidenceItem] = []
        seen: set[int] = set()

        def add(event: Event | None, summary: str | None = None) -> None:
            if event is None or event.seq in seen:
                return
            seen.add(event.seq)
            evidence.append(
                EvidenceItem(
                    seq=event.seq,
                    time_ms=event.time_ms,
                    event_type=event.type.value,
                    summary=summary or event_summary(event),
                )
            )

        add(trigger, f"超时判定触发事件：{event_summary(trigger)}")
        add(latest_renewal, "最近一次在到期前被接受的续约")
        add(latest_offline, "最近一次终端离线事件")
        if boundary_renewal is not None and reason_code == REASON_BOUNDARY_RENEWAL:
            add(boundary_renewal, "到期边界续约：因 time_ms >= deadline 先判超时，续约未刷新")
        if preempted_renewal is not None:
            add(preempted_renewal, "同刻序号更晚的续约：超时事件已先完成处理")
        evidence.sort(key=lambda item: item.seq)

        return TimeoutAttribution(
            session_id=session_id,
            deadline_ms=deadline,
            timeout_at_ms=deadline,
            trigger_event_seq=trigger.seq,
            trigger_event_type=trigger.type.value,
            reason_code=reason_code,
            reason_label=REASON_LABELS[reason_code],
            evidence=evidence,
            boundary_renewal_seq=boundary_seq,
            preempted_renewal_seq=preempted_renewal.seq if preempted_renewal else None,
            offline_event_seq=latest_offline.seq if latest_offline else None,
            last_renewal_seq=latest_renewal.seq if latest_renewal else runtime.last_renewal_seq,
        )

    def _release_resources(
        self,
        runtime: SessionRuntime,
        event: Event,
        logical_at_ms: int,
    ) -> list[ReleaseRecord]:
        records: list[ReleaseRecord] = []
        session_id = runtime.config.session_id
        for declaration in runtime.config.releases:
            resource = self.resources[declaration.resource_id]
            before_owners = resource.active_owners()
            before_count = len(before_owners)
            before_status = resource.status
            reference = resource.references.get(session_id)
            if reference is not None and reference.get("active"):
                reference["active"] = False
                reference["released_seq"] = event.seq
            after_owners = resource.active_owners()
            after_count = len(after_owners)

            self._release_counter += 1
            record_id = f"REL-{self._release_counter:03d}"
            if after_count == 0:
                outcome = ReleaseOutcome.ACTUAL_RELEASE.value
                resource.status = "RELEASED"
                resource.last_owner_session = session_id
                resource.last_change_seq = event.seq
                resource.last_change_at_ms = event.time_ms
                note = (
                    f"释放前引用归属={before_owners}；当前会话是最后一个活跃引用，"
                    "资源执行真正释放"
                )
            else:
                outcome = ReleaseOutcome.REFERENCE_DECREMENTED.value
                resource.status = "OCCUPIED"
                resource.last_change_seq = event.seq
                resource.last_change_at_ms = event.time_ms
                resource.last_owner_session = self._choose_last_owner(resource, after_owners)
                note = (
                    f"释放前引用归属={before_owners}；递减后仍有活跃引用={after_owners}，"
                    "本记录仅为引用计数递减，不执行资源释放"
                )
            category_label = RESOURCE_CATEGORY_LABELS[resource.category]
            record = ReleaseRecord(
                record_id=record_id,
                session_id=session_id,
                order=declaration.order,
                action=declaration.action,
                action_label=CATEGORY_ACTION_LABELS[resource.category],
                resource_id=resource.resource_id,
                resource_category=resource.category.value,
                target_local=declaration.target_local,
                trigger_event_seq=event.seq,
                logical_at_ms=logical_at_ms,
                outcome=outcome,
                before_status=before_status,
                before_owners=before_owners,
                before_ref_count=before_count,
                after_status=resource.status,
                after_owners=after_owners,
                after_ref_count=after_count,
                note=note,
            )
            records.append(record)
            self.release_records.append(record)
            resource.release_record_ids.append(record.record_id)
            runtime.release_record_ids.append(record.record_id)
        return records

    @staticmethod
    def _choose_last_owner(resource: ResourceRuntime, owners: list[str]) -> str:
        def activity_key(session_id: str) -> tuple[int, str]:
            reference = resource.references.get(session_id, {})
            return (
                int(reference.get("last_activity_seq") or reference.get("acquired_seq") or 0),
                session_id,
            )
        return max(owners, key=activity_key)
