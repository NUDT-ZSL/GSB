"""领域数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass(frozen=True)
class EdgeRecord:
    """线索依赖边表中的一行（原始边序由 orig_index 保留）。"""

    edge_id: str
    src: str
    dst: str
    weight: float
    orig_index: int


@dataclass(frozen=True)
class PhaseRecord:
    """相位序列中的一行，携带样本类型与已知角度真值字段。"""

    edge_id: str
    phase: float
    kind: str  # normal | boundary | period
    truth: dict[str, Any] = field(default_factory=dict)


@dataclass
class ValidationIssue:
    """逐条校验发现的问题。"""

    edge_id: str
    field_name: str
    value: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {
            "edge_id": self.edge_id,
            "field": self.field_name,
            "value": self.value,
            "reason": self.reason,
        }


@dataclass
class Dataset:
    """生成器产出的样本束。"""

    data_dir: str
    node_ids: list[str]
    edges: list[EdgeRecord]
    phases: dict[str, PhaseRecord]
    manifest: dict[str, Any]

    def phase_in_edge_order(self) -> np.ndarray:
        """按边表原始顺序返回 float64 规范化相位序列。"""
        return np.asarray(
            [self.phases[e.edge_id].phase for e in self.edges],
            dtype=np.float64,
        )

    def kinds_in_edge_order(self) -> list[str]:
        return [self.phases[e.edge_id].kind for e in self.edges]

    def truth_in_edge_order(self, key: str) -> list[Any]:
        return [self.phases[e.edge_id].truth.get(key) for e in self.edges]


@dataclass
class ValidatedGraph:
    """校验通过、可进入算子的规范化图（保持原始边序）。"""

    edge_ids: list[str]
    orig_indices: list[int]
    node_ids: list[str]
    src: list[str]
    dst: list[str]
    weights: np.ndarray
    phases: np.ndarray
    kinds: list[str]
    truth: list[dict[str, Any]]
    issues: list[ValidationIssue]

    @property
    def n_edges(self) -> int:
        return len(self.edge_ids)


@dataclass
class ReductionResult:
    """Cody-Waite 象限折叠 + 常数归约的逐边结果。"""

    q: np.ndarray
    quadrant: np.ndarray
    reduced_angle: np.ndarray
    cw_residual: np.ndarray
    cw_term_count: int
    cw_terms: tuple[float, ...]
    sin_sign: np.ndarray
    cos_sign: np.ndarray
    sin_from_cos: np.ndarray
    cos_from_sin: np.ndarray
