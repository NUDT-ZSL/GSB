from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .engine import AdjudicationEngine
from .model import (
    Event,
    EventType,
    NormalizedConfig,
    ReleaseDeclaration,
    ResourceCategory,
    ResourceRef,
    SessionConfig,
)
from .referee import ReferenceJudge, compare_engine_to_reference


@dataclass
class EdgeCaseResult:
    name: str
    ok: bool
    detail: str
    comparison: Any = None


def make_session_config(
    session_id: str,
    *,
    terminal_id: str | None = None,
    lease_ms: int = 1_000,
    warning_ms: int = 100,
    resources: tuple[tuple[str, ResourceCategory], ...] = (
        ("res:edge:resource", ResourceCategory.UPLOAD_CHANNEL),
    ),
) -> SessionConfig:
    resource_refs: list[ResourceRef] = []
    releases: list[ReleaseDeclaration] = []
    for order, (resource_id, category) in enumerate(resources, start=1):
        local_id = f"local-{resource_id.split(':')[-1]}"
        resource_refs.append(
            ResourceRef(
                canonical_id=resource_id,
                category=category,
                local_id=local_id,
                schema_enum=category.value,
                logical_key_field="logical_key",
            )
        )
        releases.append(
            ReleaseDeclaration(
                order=order,
                action=f"RELEASE_{category.value}",
                resource_id=resource_id,
                target_local=local_id,
                raw_declaration=f"edge-release:{local_id}",
            )
        )
    return SessionConfig(
        session_id=session_id,
        terminal_id=terminal_id or f"TERM-{session_id}",
        native_session_id=f"NATIVE-{session_id}",
        native_terminal_id=f"NATIVE-{terminal_id or session_id}",
        lease_ms=lease_ms,
        warning_ms=warning_ms,
        resources=tuple(resource_refs),
        releases=tuple(releases),
        provenance=(),
        raw_lease_display=f"{lease_ms}ms",
        raw_warning_display=f"{warning_ms}ms",
    )


def make_edge_config(sessions: list[SessionConfig]) -> NormalizedConfig:
    resource_index: dict[str, ResourceRef] = {}
    for session in sessions:
        for resource in session.resources:
            resource_index.setdefault(resource.canonical_id, resource)
    return NormalizedConfig(
        schema_id="edge-cases/test@1",
        schema_version="test",
        source_path="<edge-cases>",
        sessions=tuple(sessions),
        resource_index=resource_index,
    )


def _event(seq: int, time_ms: int, event_type: EventType, session_id: str, **payload: Any) -> Event:
    return Event(
        seq=seq,
        time_ms=time_ms,
        type=event_type,
        session_id=session_id,
        terminal_id=f"TERM-{session_id}",
        payload=payload,
    )


def _run_case(name: str, config: NormalizedConfig, events: list[Event], assertions: list[str], predicate: bool) -> EdgeCaseResult:
    actual = AdjudicationEngine(config).run(events)
    reference = ReferenceJudge().replay(config, events)
    comparison = compare_engine_to_reference(actual, reference)
    ok = predicate and comparison.ok
    detail = "；".join(assertions)
    if not comparison.ok and comparison.first_mismatch:
        mismatch = comparison.first_mismatch
        detail += (
            f"；参考比对失败 session={mismatch.session_id} seq={mismatch.event_seq} "
            f"field={mismatch.field} basis={mismatch.basis}"
        )
    return EdgeCaseResult(name=name, ok=ok, detail=detail, comparison=comparison)


def run_builtin_edge_cases() -> list[EdgeCaseResult]:
    boundary_config = make_edge_config(
        [make_session_config("EDGE-BOUNDARY", lease_ms=1_000, warning_ms=100)]
    )
    boundary_events = [
        _event(1, 0, EventType.RENEWAL, "EDGE-BOUNDARY", renewal_token="init"),
        _event(2, 1_000, EventType.RENEWAL, "EDGE-BOUNDARY", renewal_token="boundary"),
    ]
    boundary_actual = AdjudicationEngine(boundary_config).run(boundary_events)
    boundary_attr = boundary_actual.sessions["EDGE-BOUNDARY"].attribution
    boundary_record = boundary_actual.release_records[0]
    boundary_ok = (
        boundary_attr is not None
        and boundary_attr.reason_code == "BOUNDARY_RENEWAL_AT_DEADLINE"
        and boundary_attr.boundary_renewal_seq == 2
        and boundary_attr.deadline_ms == 1_000
        and boundary_record.outcome == "ACTUAL_RELEASE"
    )
    boundary_assertions = [
        f"reason={boundary_attr.reason_code if boundary_attr else None}",
        f"boundary_seq={boundary_attr.boundary_renewal_seq if boundary_attr else None}",
        f"release={boundary_record.record_id}:{boundary_record.outcome}",
    ]
    boundary_case = _run_case(
        "边界续约恰在到期时刻到达并判定超时",
        boundary_config,
        boundary_events,
        boundary_assertions,
        boundary_ok,
    )

    offline_config = make_edge_config(
        [make_session_config("EDGE-OFFLINE", lease_ms=5_000, warning_ms=500)]
    )
    offline_events = [
        _event(1, 0, EventType.RENEWAL, "EDGE-OFFLINE"),
        _event(2, 1_000, EventType.OFFLINE, "EDGE-OFFLINE", reason="heartbeat_lost"),
        _event(3, 5_000, EventType.TIMEOUT, "EDGE-OFFLINE", deadline_ms=5_000),
    ]
    offline_actual = AdjudicationEngine(offline_config).run(offline_events)
    offline_attr = offline_actual.sessions["EDGE-OFFLINE"].attribution
    offline_ok = (
        offline_attr is not None
        and offline_attr.reason_code == "OFFLINE_NO_SUBSEQUENT_RENEWAL"
        and offline_attr.offline_event_seq == 2
        and offline_attr.trigger_event_seq == 3
    )
    offline_case = _run_case(
        "终端离线后长期无续约",
        offline_config,
        offline_events,
        [
            f"reason={offline_attr.reason_code if offline_attr else None}",
            f"offline_seq={offline_attr.offline_event_seq if offline_attr else None}",
            f"trigger_seq={offline_attr.trigger_event_seq if offline_attr else None}",
        ],
        offline_ok,
    )

    shared_resource = ("res:edge:shared-lock", ResourceCategory.DEVICE_LOCK)
    shared_config = make_edge_config(
        [
            make_session_config("EDGE-SHARED-A", lease_ms=1_000, warning_ms=100, resources=(shared_resource,)),
            make_session_config("EDGE-SHARED-B", lease_ms=5_000, warning_ms=500, resources=(shared_resource,)),
        ]
    )
    shared_events = [
        _event(1, 0, EventType.RENEWAL, "EDGE-SHARED-A"),
        _event(2, 0, EventType.RENEWAL, "EDGE-SHARED-B"),
        _event(3, 1_000, EventType.TIMEOUT, "EDGE-SHARED-A", deadline_ms=1_000),
        _event(4, 5_000, EventType.TIMEOUT, "EDGE-SHARED-B", deadline_ms=5_000),
    ]
    shared_actual = AdjudicationEngine(shared_config).run(shared_events)
    records = shared_actual.release_records
    first, second = records[0], records[1]
    shared_ok = (
        first.session_id == "EDGE-SHARED-A"
        and first.outcome == "REFERENCE_DECREMENTED"
        and first.before_owners == ["EDGE-SHARED-A", "EDGE-SHARED-B"]
        and first.after_owners == ["EDGE-SHARED-B"]
        and second.session_id == "EDGE-SHARED-B"
        and second.outcome == "ACTUAL_RELEASE"
        and second.before_owners == ["EDGE-SHARED-B"]
        and second.after_owners == []
        and shared_actual.resources[shared_resource[0]].status == "RELEASED"
    )
    shared_case = _run_case(
        "同一资源被多会话交叉引用时引用计数去重",
        shared_config,
        shared_events,
        [
            f"first={first.record_id}:{first.outcome}:{first.before_owners}->{first.after_owners}",
            f"second={second.record_id}:{second.outcome}:{second.before_owners}->{second.after_owners}",
        ],
        shared_ok,
    )

    preempt_config = make_edge_config(
        [make_session_config("EDGE-PREEMPT", lease_ms=1_000, warning_ms=100)]
    )
    preempt_events = [
        _event(1, 0, EventType.RENEWAL, "EDGE-PREEMPT"),
        _event(2, 1_000, EventType.TIMEOUT, "EDGE-PREEMPT", order_hint="timeout_first"),
        _event(3, 1_000, EventType.RENEWAL, "EDGE-PREEMPT", order_hint="renewal_second"),
    ]
    preempt_actual = AdjudicationEngine(preempt_config).run(preempt_events)
    preempt_attr = preempt_actual.sessions["EDGE-PREEMPT"].attribution
    preempt_ok = (
        preempt_attr is not None
        and preempt_attr.reason_code == "SAME_TIME_TIMEOUT_PREEMPTED_RENEWAL"
        and preempt_attr.trigger_event_seq == 2
        and preempt_attr.preempted_renewal_seq == 3
        and len(preempt_actual.sessions["EDGE-PREEMPT"].ignored_events) == 1
    )
    preempt_case = _run_case(
        "同刻超时事件按序号抢先处理续约",
        preempt_config,
        preempt_events,
        [
            f"reason={preempt_attr.reason_code if preempt_attr else None}",
            f"trigger={preempt_attr.trigger_event_seq if preempt_attr else None}",
            f"blocked_renewal={preempt_attr.preempted_renewal_seq if preempt_attr else None}",
        ],
        preempt_ok,
    )

    refresh_config = make_edge_config(
        [make_session_config("EDGE-REFRESH", lease_ms=1_000, warning_ms=100)]
    )
    refresh_events = [
        _event(1, 0, EventType.RENEWAL, "EDGE-REFRESH"),
        _event(2, 999, EventType.RENEWAL, "EDGE-REFRESH"),
        _event(3, 1_999, EventType.TIMEOUT, "EDGE-REFRESH", deadline_ms=1_999),
    ]
    refresh_actual = AdjudicationEngine(refresh_config).run(refresh_events)
    refresh_attr = refresh_actual.sessions["EDGE-REFRESH"].attribution
    refresh_ok = (
        refresh_attr is not None
        and refresh_attr.deadline_ms == 1_999
        and refresh_attr.trigger_event_seq == 3
        and refresh_attr.reason_code == "LEASE_EXPIRED_NO_RENEWAL"
    )
    refresh_case = _run_case(
        "到期前续约正常刷新到期时刻",
        refresh_config,
        refresh_events,
        [f"deadline={refresh_attr.deadline_ms if refresh_attr else None}", f"trigger_seq={refresh_attr.trigger_event_seq if refresh_attr else None}"],
        refresh_ok,
    )

    chunk_config = make_edge_config(
        [make_session_config("EDGE-CHUNK-FIRST", lease_ms=1_000, warning_ms=100)]
    )
    chunk_events = [
        _event(1, 0, EventType.CHUNK, "EDGE-CHUNK-FIRST", shard_id="first"),
        _event(2, 1_000, EventType.TIMEOUT, "EDGE-CHUNK-FIRST", deadline_ms=1_000),
    ]
    chunk_actual = AdjudicationEngine(chunk_config).run(chunk_events)
    chunk_attr = chunk_actual.sessions["EDGE-CHUNK-FIRST"].attribution
    chunk_ok = (
        chunk_attr is not None
        and chunk_attr.reason_code == "CHUNK_FIRST_LEASE_EXPIRED"
        and chunk_actual.sessions["EDGE-CHUNK-FIRST"].activation_seq == 1
    )
    chunk_case = _run_case(
        "首条分片激活后无续约",
        chunk_config,
        chunk_events,
        [f"reason={chunk_attr.reason_code if chunk_attr else None}"],
        chunk_ok,
    )

    active_resource = ("res:edge:active-shared-lock", ResourceCategory.DEVICE_LOCK)
    active_config = make_edge_config(
        [
            make_session_config("EDGE-ACTIVE-A", lease_ms=5_000, warning_ms=500, resources=(active_resource,)),
            make_session_config("EDGE-ACTIVE-B", lease_ms=9_000, warning_ms=900, resources=(active_resource,)),
        ]
    )
    active_events = [
        _event(1, 0, EventType.RENEWAL, "EDGE-ACTIVE-A"),
        _event(2, 0, EventType.RENEWAL, "EDGE-ACTIVE-B"),
        _event(3, 2_000, EventType.ACTIVE_RELEASE, "EDGE-ACTIVE-A", reason="coordinator_merge_release"),
        _event(4, 9_000, EventType.TIMEOUT, "EDGE-ACTIVE-B", deadline_ms=9_000),
    ]
    active_actual = AdjudicationEngine(active_config).run(active_events)
    active_records = active_actual.release_records
    active_first, active_second = active_records[0], active_records[1]
    active_ok = (
        active_actual.sessions["EDGE-ACTIVE-A"].attribution is None
        and active_actual.sessions["EDGE-ACTIVE-A"].state.value == "RELEASED"
        and active_first.session_id == "EDGE-ACTIVE-A"
        and active_first.outcome == "REFERENCE_DECREMENTED"
        and active_first.before_owners == ["EDGE-ACTIVE-A", "EDGE-ACTIVE-B"]
        and active_first.after_owners == ["EDGE-ACTIVE-B"]
        and active_second.session_id == "EDGE-ACTIVE-B"
        and active_second.outcome == "ACTUAL_RELEASE"
        and active_actual.resources[active_resource[0]].status == "RELEASED"
    )
    active_case = _run_case(
        "会话主动释放时共享资源仍按引用计数处理",
        active_config,
        active_events,
        [
            f"first={active_first.record_id}:{active_first.outcome}",
            f"second={active_second.record_id}:{active_second.outcome}",
            "A_attribution=NONE",
        ],
        active_ok,
    )

    return [
        boundary_case,
        offline_case,
        shared_case,
        preempt_case,
        refresh_case,
        chunk_case,
        active_case,
    ]


def all_edge_cases_passed(results: list[EdgeCaseResult]) -> bool:
    return all(result.ok for result in results)
