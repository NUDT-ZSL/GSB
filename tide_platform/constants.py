"""Shared constants and lightweight result types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

CLASS_LABELS = (
    "正规半日潮",
    "正规全日潮",
    "混合潮",
    "不正规日潮",
)

STATUS_NORMAL = "normal"
STATUS_REJECTED = "rejected"
STATUS_VOID = "void"

STATUS_LABELS = {
    STATUS_NORMAL: "正常判定",
    STATUS_REJECTED: "拒收",
    STATUS_VOID: "作废",
}

TRUE_FLAGS = {
    "1",
    "true",
    "t",
    "yes",
    "y",
    "on",
    "是",
    "有",
    "重传",
    "重复",
    "作废",
}


@dataclass(slots=True)
class Observation:
    """A compact, parsed tide observation."""

    sample_id: str
    station_id: str
    depth_band: str
    values: np.ndarray
    mask: np.ndarray
    tail_padding: int
    arrival_seq: int
    sample_weight: float
    duplicate_flag: bool
    void_flag: bool
    declared_length: int
    content_hash: str
    mask_packed: bool = False
    copy_count: int = 1
    identity: str = ""
    valid_count: int = 0
    status: str = STATUS_NORMAL
    status_reason: str = ""

    def __post_init__(self) -> None:
        if not self.identity:
            self.identity = make_identity(self.sample_id, self.station_id, self.depth_band)
        if not self.valid_count:
            self.valid_count = int(self.valid_mask.sum())

    @property
    def valid_mask(self) -> np.ndarray:
        """Mask after applying the declared tail-padding boundary."""

        length = int(self.values.size)
        if self.mask_packed:
            full = np.unpackbits(self.mask, count=length).astype(bool, copy=False)
        else:
            full = self.mask
        cut = length - min(max(self.tail_padding, 0), length)
        if cut >= length:
            return full
        valid = full.copy()
        if cut > 0:
            valid[cut:] = False
        else:
            valid[:] = False
        return valid

    @property
    def effective_length(self) -> int:
        length = int(self.values.size)
        return length - min(max(self.tail_padding, 0), length)

    @property
    def padding_ratio(self) -> float:
        length = max(int(self.values.size), self.declared_length, 1)
        return min(1.0, max(0.0, float(self.tail_padding) / float(length)))


@dataclass(slots=True)
class Prediction:
    sample_id: str
    station_id: str
    depth_band: str
    identity: str
    window_id: str
    status: str
    status_reason: str
    category: str | None
    category_index: int | None
    probabilities: np.ndarray
    valid_positions: int
    used_bins: int
    sample_weight: float
    effective_weight: float
    valid_weight_sum: float
    copy_count: int
    arrival_seq: int
    padding_ratio: float
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def probability_list(self) -> list[float]:
        return [float(x) for x in self.probabilities]


def make_identity(sample_id: str, station_id: str, depth_band: str) -> str:
    return f"{sample_id}\x1f{station_id}\x1f{depth_band}"


def identity_parts(identity: str) -> tuple[str, str, str]:
    parts = identity.split("\x1f")
    parts.extend([""] * (3 - len(parts)))
    return parts[0], parts[1], parts[2]
