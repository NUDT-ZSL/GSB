"""领域模型：资料清单、事件记录、工作流状态与拒收记录。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

SIGNAL_HANDOVER = "HANDOVER_SIGN"
SIGNAL_COMMIT = "UPLOAD_COMMIT"
SIGNAL_SUPPLEMENT = "MATERIAL_SUPPLEMENT"

COND_HANDOVER = "handover_confirmed"
COND_COMMIT = "upload_committed"

KIND_IMAGE_SHARD = "IMAGE_SHARD"
KIND_MILEAGE_STAKE = "MILEAGE_STAKE"
KIND_MEASURE_POINT = "MEASURE_POINT"


class Phase(str, Enum):
    CREATED = "CREATED"
    HANDOVER_CONFIRMED = "HANDOVER_CONFIRMED"
    UPLOAD_COMMITTED = "UPLOAD_COMMITTED"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"


class ReviewStatus(str, Enum):
    BLOCKED = "REVIEW_BLOCKED"
    QUEUED = "REVIEW_QUEUED"
    TIMEOUT_SUSPENDED = "TIMEOUT_SUSPENDED"


class ReasonCode(str, Enum):
    BAD_RECORD = "BAD_RECORD"
    MISSING_REQUIRED_FIELD = "MISSING_REQUIRED_FIELD"
    INVALID_LOGICAL_TIME = "INVALID_LOGICAL_TIME"
    UNKNOWN_BATCH_OWNERSHIP = "UNKNOWN_BATCH_OWNERSHIP"
    TERMINAL_BATCH_MISMATCH = "TERMINAL_BATCH_MISMATCH"
    DUPLICATE_EVENT_ID = "DUPLICATE_EVENT_ID"
    DUPLICATE_MANIFEST = "DUPLICATE_MANIFEST"
    DUPLICATE_LOGICAL_TIME = "DUPLICATE_LOGICAL_TIME"
    NON_MONOTONIC_LOGICAL_TIME = "NON_MONOTONIC_LOGICAL_TIME"
    INVALID_MATERIAL = "INVALID_MATERIAL"


@dataclass
class MaterialItem:
    item_id: str
    kind: str
    name: str
    mileage: str
    resource_ids: list[str] = field(default_factory=list)
    location: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "kind": self.kind,
            "name": self.name,
            "mileage": self.mileage,
            "resource_ids": list(self.resource_ids),
            "location": self.location,
        }


@dataclass
class BatchManifest:
    terminal_id: str
    batch_no: str
    batch_title: str
    created_logical_time: int
    handover_point: str
    materials: list[MaterialItem] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)
    manifest_id: Optional[str] = None

    @property
    def batch_uid(self) -> str:
        return f"{self.terminal_id}/{self.batch_no}"

    @property
    def resource_ids(self) -> list[str]:
        seen: list[str] = []
        for material in self.materials:
            for resource in material.resource_ids:
                if resource not in seen:
                    seen.append(resource)
        return seen

    def material_by_id(self, item_id: str) -> Optional[MaterialItem]:
        for material in self.materials:
            if material.item_id == item_id:
                return material
        return None


@dataclass
class SignalEvent:
    event_id: str
    kind: str
    terminal_id: str
    batch_no: str
    logical_time: int
    source_party: str
    payload: dict[str, Any] = field(default_factory=dict)
    arrival_seq: Optional[int] = None

    @property
    def batch_uid(self) -> str:
        return f"{self.terminal_id}/{self.batch_no}"


@dataclass
class SupplementRecord:
    supplement_id: str
    terminal_id: str
    batch_no: str
    logical_time: int
    source_party: str
    items: list[MaterialItem] = field(default_factory=list)
    updated_resource_ids: list[str] = field(default_factory=list)
    note: str = ""
    arrival_seq: Optional[int] = None

    @property
    def batch_uid(self) -> str:
        return f"{self.terminal_id}/{self.batch_no}"


@dataclass
class Rejection:
    source_sequence: str
    index: int
    reason_code: str
    reason: str
    event_id: Optional[str] = None
    terminal_id: Optional[str] = None
    batch_no: Optional[str] = None
    logical_time: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_sequence": self.source_sequence,
            "index": self.index,
            "event_id": self.event_id,
            "terminal_id": self.terminal_id,
            "batch_no": self.batch_no,
            "logical_time": self.logical_time,
            "reason_code": self.reason_code,
            "reason": self.reason,
        }


@dataclass
class ConditionEvidence:
    condition: str
    signal_category: str
    satisfied: bool
    basis: str
    event_id: Optional[str] = None
    logical_time: Optional[int] = None
    source_party: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "condition": self.condition,
            "signal_category": self.signal_category,
            "satisfied": self.satisfied,
            "event_id": self.event_id,
            "logical_time": self.logical_time,
            "source_party": self.source_party,
            "basis": self.basis,
        }


@dataclass
class TrajectoryStep:
    step_no: int
    logical_time: int
    event_id: str
    signal_kind: str
    wake_basis: str
    source_party: str
    state_before: str
    state_after: str
    arrival_seq: Optional[int] = None
    signal_category: Optional[str] = None
    tie_group: Optional[str] = None
    tie_adjudication: Optional[str] = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class BatchState:
    manifest: BatchManifest
    first_suspend_logical_time: int
    handover: ConditionEvidence
    commit: ConditionEvidence
    phase: str = Phase.CREATED.value
    review_status: str = ReviewStatus.BLOCKED.value
    current_waiting: list[str] = field(default_factory=list)
    waiting_history: list[str] = field(default_factory=list)
    wait_observations: list[dict[str, Any]] = field(default_factory=list)
    trajectory: list[TrajectoryStep] = field(default_factory=list)
    timeout: bool = False
    timeout_due_time: Optional[int] = None
    timeout_observed_time: Optional[int] = None
    timeout_missing: list[str] = field(default_factory=list)
    ready_logical_time: Optional[int] = None
    tie_adjudicated: bool = False
    supplement_count: int = 0
    added_material_ids: list[str] = field(default_factory=list)
    applied_event_ids: list[str] = field(default_factory=list)

    @property
    def batch_uid(self) -> str:
        return self.manifest.batch_uid

    def is_ready(self) -> bool:
        return self.handover.satisfied and self.commit.satisfied

    def composite_state(self, phase: Optional[str] = None, review: Optional[str] = None) -> str:
        return f"{phase or self.phase}:{review or self.review_status}"

    def snapshot(self) -> dict[str, Any]:
        return {
            "batch_uid": self.batch_uid,
            "terminal_id": self.manifest.terminal_id,
            "batch_no": self.manifest.batch_no,
            "phase": self.phase,
            "review_status": self.review_status,
            "handover": self.handover.to_dict(),
            "commit": self.commit.to_dict(),
            "first_suspend_logical_time": self.first_suspend_logical_time,
            "current_waiting": list(self.current_waiting),
            "waiting_history": list(self.waiting_history),
            "wait_observations": [dict(item) for item in self.wait_observations],
            "timeout": self.timeout,
            "timeout_due_time": self.timeout_due_time,
            "timeout_observed_time": self.timeout_observed_time,
            "timeout_missing": list(self.timeout_missing),
            "ready_logical_time": self.ready_logical_time,
            "tie_adjudicated": self.tie_adjudicated,
            "supplement_count": self.supplement_count,
            "added_material_ids": list(self.added_material_ids),
            "applied_event_ids": list(self.applied_event_ids),
            "trajectory": [step.to_dict() for step in self.trajectory],
        }


@dataclass
class KernelResult:
    timeout_limit: int
    horizon: int
    states: dict[str, BatchState]
    rejections: list[Rejection]
    accepted_sign_count: int = 0
    accepted_receipt_count: int = 0
    accepted_supplement_count: int = 0

    def state_snapshots(self) -> dict[str, dict[str, Any]]:
        return {uid: state.snapshot() for uid, state in self.states.items()}


@dataclass
class ParsedDataset:
    manifests: dict[str, BatchManifest]
    sign_events: list[SignalEvent]
    receipt_events: list[SignalEvent]
    supplements: list[SupplementRecord]
    rejections: list[Rejection]
    horizon: int
    seed: Optional[int] = None
    config: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)
    ground_truth: Optional[dict[str, Any]] = None
    raw: dict[str, Any] = field(default_factory=dict)
