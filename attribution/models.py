"""归因内核的数据模型与判定阈值常量。

所有时间字段均为秒级浮点时刻；所有持久化浮点统一保留 6 位小数，
以保证同一种子在相同环境下逐字节可复现。
"""

from dataclasses import dataclass, field
from typing import Any

ROUND_NDIGITS = 6
SUM_TOLERANCE = 2e-6

TAIL_RATIO_THRESHOLD = 1.5
COMM_SPIKE_RATIO_THRESHOLD = 1.5
IDLE_RATIO_THRESHOLD = 0.4

ACTION_PREEMPT = "preempt"
ACTION_SCALE_DOWN = "scale_down"
ACTION_COMM_OPT = "comm_optimize"

LIMIT_EXACT = "at_limit"
LIMIT_OVER = "over_limit"

BOTTLENECK_COMPUTE_TAIL = "compute_tail"
BOTTLENECK_COMM_SPIKE = "comm_spike"
BOTTLENECK_HOTSPOT = "comm_hotspot"
BOTTLENECK_QUOTA_CONTENTION = "quota_contention"
BOTTLENECK_QUOTA_OVER = "quota_over_limit"
BOTTLENECK_IDLE_WAIT = "idle_wait"


def rounded(value: float) -> float:
    """统一的浮点截断方式，避免序列化噪声影响复算比对。"""
    return round(float(value), ROUND_NDIGITS)


@dataclass(frozen=True)
class Event:
    """事件流中的一行（计算区间或通信区间）。"""

    event_id: str
    batch_id: str
    step_id: str
    group_id: str
    device_id: str
    event_type: str
    start: float
    end: float
    duration: float
    raw_index: int

    @classmethod
    def from_row(cls, row: dict[str, Any], raw_index: int) -> "Event":
        return cls(
            event_id=str(row["event_id"]),
            batch_id=str(row["batch_id"]),
            step_id=str(row["step_id"]),
            group_id=str(row["group_id"]),
            device_id=str(row["device_id"]),
            event_type=str(row["event_type"]),
            start=float(row["start"]),
            end=float(row["end"]),
            duration=float(row["duration"]),
            raw_index=raw_index,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "batch_id": self.batch_id,
            "step_id": self.step_id,
            "group_id": self.group_id,
            "device_id": self.device_id,
            "event_type": self.event_type,
            "start": rounded(self.start),
            "end": rounded(self.end),
            "duration": rounded(self.duration),
            "raw_index": self.raw_index,
        }


@dataclass(frozen=True)
class Quota:
    """并行组的配额声明与平台阈值。"""

    batch_id: str
    group_id: str
    device_quota: int
    quota_threshold: int

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Quota":
        return cls(
            batch_id=str(row["batch_id"]),
            group_id=str(row["group_id"]),
            device_quota=int(row["device_quota"]),
            quota_threshold=int(row["quota_threshold"]),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "group_id": self.group_id,
            "device_quota": self.device_quota,
            "quota_threshold": self.quota_threshold,
        }


@dataclass(frozen=True)
class DeviceSpec:
    """设备规格台账中的一行。"""

    device_id: str
    group_id: str
    device_type: str
    memory_gb: int
    peak_tflops: float

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "DeviceSpec":
        return cls(
            device_id=str(row["device_id"]),
            group_id=str(row["group_id"]),
            device_type=str(row["device_type"]),
            memory_gb=int(row["memory_gb"]),
            peak_tflops=float(row["peak_tflops"]),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "group_id": self.group_id,
            "device_type": self.device_type,
            "memory_gb": self.memory_gb,
            "peak_tflops": rounded(self.peak_tflops),
        }


@dataclass
class Contradiction:
    """时序矛盾记录，保留原始事件行证据。"""

    code: str
    message: str
    step_id: str
    group_id: str
    device_id: str
    event_ids: list[str]
    evidence: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "step_id": self.step_id,
            "group_id": self.group_id,
            "device_id": self.device_id,
            "event_ids": list(self.event_ids),
            "evidence": [dict(row) for row in self.evidence],
        }


@dataclass
class DeviceStep:
    """单设备单训练步的三区间分解结果。"""

    step_id: str
    group_id: str
    device_id: str
    compute_sec: float
    comm_sec: float
    idle_sec: float
    total_sec: float
    valid: bool
    event_ids: list[str] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "group_id": self.group_id,
            "device_id": self.device_id,
            "compute_sec": rounded(self.compute_sec),
            "comm_sec": rounded(self.comm_sec),
            "idle_sec": rounded(self.idle_sec),
            "total_sec": rounded(self.total_sec),
            "sum_check_ok": bool(self.valid),
            "event_ids": list(self.event_ids),
            "evidence": [dict(row) for row in self.evidence],
        }


@dataclass
class StepWindow:
    """训练步在整个并行组上的全局起止窗口（同步屏障）。"""

    step_id: str
    group_id: str
    start: float
    end: float
    total_sec: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "group_id": self.group_id,
            "start": rounded(self.start),
            "end": rounded(self.end),
            "total_sec": rounded(self.total_sec),
        }
