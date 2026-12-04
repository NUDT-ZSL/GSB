"""裁决台使用的数据结构。

所有时刻均为相对时段起点的整数逻辑毫秒，区间采用左闭右开 ``[start, end)``。
"""

from dataclasses import dataclass, field, asdict
from typing import List


@dataclass(frozen=True)
class DependencyCall:
    """一次依赖调用区间及其资源标识。"""

    resource: str
    start: int
    end: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class RequestRecord:
    """生成器产出的单条逐请求记录。"""

    request_id: str
    interface: str
    bytes_count: int
    arrival_ms: int
    process_start_ms: int
    process_end_ms: int
    dependencies: List[DependencyCall] = field(default_factory=list)
    crafted: bool = False
    crafted_kind: str = ""

    def to_dict(self) -> dict:
        data = asdict(self)
        data["dependencies"] = [dep.to_dict() for dep in self.dependencies]
        return data


@dataclass
class AnomalyRecord:
    """未入账的异常请求及原因。"""

    request_id: str
    interface: str
    reason_code: str
    reason: str
    record: dict

    def to_dict(self) -> dict:
        return {
            "request_id": self.request_id,
            "interface": self.interface,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "record": self.record,
        }


@dataclass
class DecomposedRequest:
    """通过三段分解校验、可入账的请求。"""

    request_id: str
    interface: str
    bytes_count: int
    window_index: int
    window_start_ms: int
    window_end_ms: int
    arrival_ms: int
    process_start_ms: int
    process_end_ms: int
    end_to_end_ms: int
    queue_ms: int
    exec_ms: int
    dependency_ms: int
    union_dependency_ms: int
    is_timeout: bool
    slo_threshold_ms: int
    overshoot_ms: int
    crafted: bool
    crafted_kind: str
    dependencies: List[dict]
    resource_split: dict

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TimeoutAttribution:
    """单条超时请求的主导归因结论。"""

    request_id: str
    interface: str
    window_index: int
    end_to_end_ms: int
    queue_ms: int
    exec_ms: int
    dependency_ms: int
    queue_share: float
    exec_share: float
    dependency_share: float
    dominant: str
    tied_segments: List[str]
    needs_review: bool
    evidence: dict

    def to_dict(self) -> dict:
        return asdict(self)
