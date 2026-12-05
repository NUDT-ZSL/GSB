from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ResourceCategory(str, Enum):
    UPLOAD_CHANNEL = "UPLOAD_CHANNEL"
    DEVICE_LOCK = "DEVICE_LOCK"
    SNAPSHOT_HANDLE = "SNAPSHOT_HANDLE"


class SessionState(str, Enum):
    DORMANT = "DORMANT"
    ACTIVE = "ACTIVE"
    EXPIRING = "EXPIRING"
    TIMEOUT = "TIMEOUT"
    RELEASED = "RELEASED"


class ReleaseOutcome(str, Enum):
    ACTUAL_RELEASE = "ACTUAL_RELEASE"
    REFERENCE_DECREMENTED = "REFERENCE_DECREMENTED"


class EventType(str, Enum):
    RENEWAL = "renewal"
    CHUNK = "chunk"
    OFFLINE = "offline"
    TIMEOUT = "timeout"
    ACTIVE_RELEASE = "active_release"


RESOURCE_CATEGORY_LABELS = {
    ResourceCategory.UPLOAD_CHANNEL: "上传通道占位",
    ResourceCategory.DEVICE_LOCK: "设备锁",
    ResourceCategory.SNAPSHOT_HANDLE: "快照句柄",
}

STATE_LABELS = {
    SessionState.DORMANT: "未激活",
    SessionState.ACTIVE: "活跃",
    SessionState.EXPIRING: "临期",
    SessionState.TIMEOUT: "超时",
    SessionState.RELEASED: "已释放",
}


@dataclass(frozen=True)
class MappingNote:
    field_path: str
    raw_value: str
    normalized_value: str
    rule: str


@dataclass(frozen=True)
class ResourceRef:
    canonical_id: str
    category: ResourceCategory
    local_id: str
    schema_enum: str
    logical_key_field: str


@dataclass(frozen=True)
class ReleaseDeclaration:
    order: int
    action: str
    resource_id: str
    target_local: str
    raw_declaration: str


@dataclass(frozen=True)
class SessionConfig:
    session_id: str
    terminal_id: str
    native_session_id: str
    native_terminal_id: str
    lease_ms: int
    warning_ms: int
    resources: tuple[ResourceRef, ...]
    releases: tuple[ReleaseDeclaration, ...]
    provenance: tuple[MappingNote, ...]
    raw_lease_display: str
    raw_warning_display: str


@dataclass(frozen=True)
class NormalizedConfig:
    schema_id: str
    schema_version: str
    source_path: str
    sessions: tuple[SessionConfig, ...]
    resource_index: dict[str, ResourceRef] = field(default_factory=dict)

    def session(self, session_id: str) -> SessionConfig:
        for session in self.sessions:
            if session.session_id == session_id:
                return session
        raise KeyError(session_id)


@dataclass(frozen=True)
class Event:
    seq: int
    time_ms: int
    type: EventType
    session_id: str
    terminal_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def sort_key(self) -> tuple[int, int]:
        return (self.time_ms, self.seq)


@dataclass
class Transition:
    kind: str
    at_ms: int
    event_seq: int | None
    from_state: str | None
    to_state: str | None
    detail: str

    def signature(self) -> tuple[Any, ...]:
        return (
            self.kind,
            self.at_ms,
            self.event_seq,
            self.from_state,
            self.to_state,
            self.detail,
        )


@dataclass(frozen=True)
class EvidenceItem:
    seq: int
    time_ms: int
    event_type: str
    summary: str


@dataclass
class TimeoutAttribution:
    session_id: str
    deadline_ms: int
    timeout_at_ms: int
    trigger_event_seq: int
    trigger_event_type: str
    reason_code: str
    reason_label: str
    evidence: list[EvidenceItem] = field(default_factory=list)
    boundary_renewal_seq: int | None = None
    preempted_renewal_seq: int | None = None
    offline_event_seq: int | None = None
    last_renewal_seq: int | None = None
    release_record_ids: list[str] = field(default_factory=list)


@dataclass
class ReleaseRecord:
    record_id: str
    session_id: str
    order: int
    action: str
    action_label: str
    resource_id: str
    resource_category: str
    target_local: str
    trigger_event_seq: int
    logical_at_ms: int
    outcome: str
    before_status: str
    before_owners: list[str]
    before_ref_count: int
    after_status: str
    after_owners: list[str]
    after_ref_count: int
    note: str

    def signature(self) -> tuple[Any, ...]:
        return (
            self.record_id,
            self.session_id,
            self.order,
            self.action,
            self.resource_id,
            self.trigger_event_seq,
            self.logical_at_ms,
            self.outcome,
            tuple(self.before_owners),
            self.before_ref_count,
            tuple(self.after_owners),
            self.after_ref_count,
        )


@dataclass
class ResourceRuntime:
    resource_id: str
    category: ResourceCategory
    status: str = "UNALLOCATED"
    references: dict[str, dict[str, Any]] = field(default_factory=dict)
    last_owner_session: str | None = None
    last_change_seq: int | None = None
    last_change_at_ms: int | None = None
    release_record_ids: list[str] = field(default_factory=list)

    def active_owners(self) -> list[str]:
        return sorted(
            session_id
            for session_id, reference in self.references.items()
            if reference.get("active")
        )


@dataclass
class SessionRuntime:
    config: SessionConfig
    state: SessionState = SessionState.DORMANT
    activated_at_ms: int | None = None
    activation_seq: int | None = None
    anchor_at_ms: int | None = None
    last_renewal_at_ms: int | None = None
    last_renewal_seq: int | None = None
    deadline_ms: int | None = None
    warning_start_ms: int | None = None
    offline: bool = False
    offline_at_ms: int | None = None
    offline_seq: int | None = None
    transitions: list[Transition] = field(default_factory=list)
    ignored_events: list[dict[str, Any]] = field(default_factory=list)
    attribution: TimeoutAttribution | None = None
    release_record_ids: list[str] = field(default_factory=list)


@dataclass
class EngineResult:
    schema_id: str
    source_path: str
    sessions: dict[str, SessionRuntime]
    resources: dict[str, ResourceRuntime]
    release_records: list[ReleaseRecord]
    event_count: int


@dataclass(frozen=True)
class LedgerEntry:
    resource_id: str
    observed_status: str
    owner_session_id: str | None
    last_change_event_seq: int | None
    last_change_event_type: str | None
    note: str = ""


@dataclass
class Mismatch:
    session_id: str | None
    event_seq: int | None
    field: str
    actual: str
    expected: str
    basis: str


@dataclass
class ComparisonResult:
    ok: bool
    checked_sessions: int
    checked_events: int
    checked_releases: int
    first_mismatch: Mismatch | None = None
    mismatches: list[Mismatch] = field(default_factory=list)
