"""不可变数据模型。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReplicaRecord:
    """单张照片副本的不可变记录。"""

    replica_id: str
    file_path: str
    size_bytes: int
    shot_date: str
    directory_label: str


@dataclass(frozen=True, slots=True)
class RejectedLine:
    """解析被拒绝的原始行及原因。"""

    line_number: int
    raw_line: str
    reason: str


@dataclass(frozen=True, slots=True)
class ParseResult:
    accepted: tuple[ReplicaRecord, ...]
    rejected: tuple[RejectedLine, ...]

    @property
    def accepted_count(self) -> int:
        return len(self.accepted)

    @property
    def rejected_count(self) -> int:
        return len(self.rejected)


@dataclass(frozen=True, slots=True)
class DirectoryStat:
    directory_label: str
    replica_count: int
    total_bytes: int


@dataclass(frozen=True, slots=True)
class NodeStat:
    node: str
    replica_count: int
    replica_ids: tuple[str, ...]
    total_bytes: int


@dataclass(frozen=True, slots=True)
class DirectoryEstimate:
    directory_label: str
    sample_count: int
    sampled_bytes: int
    estimated_bytes: int
    true_bytes: int
    relative_error: float
    low_confidence: bool
    effective_bytes: int


@dataclass(frozen=True, slots=True)
class OverloadDecision:
    directory_label: str
    true_bytes: int
    effective_bytes: int
    low_confidence: bool
    ratio_to_average: float
    subpartition_count: int


@dataclass(frozen=True, slots=True)
class SubPartition:
    subpartition_id: str
    directory_label: str
    bucket_index: int
    replica_ids: tuple[str, ...]
    replica_count: int
    total_bytes: int


@dataclass(frozen=True, slots=True)
class AssignmentStep:
    subpartition_id: str
    directory_label: str
    total_bytes: int
    chosen_node: str
    node_load_before: int
    node_load_after: int


@dataclass(frozen=True, slots=True)
class ReplicaMove:
    replica_id: str
    file_path: str
    directory_label: str
    old_node: str
    new_node: str
