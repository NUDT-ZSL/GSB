"""数据模型：节点清单、参数变更、探测记录、任务到达流与边界工况。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class ParamChange:
    """探测参数变更：从 effective_tick 起周期/超时预算切换为新值。"""

    effective_tick: int
    new_period: int
    new_timeout_budget_ms: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class NodeSpec:
    """节点清单条目：标识、能力档、探测周期、超时预算与探测预算。"""

    node_id: str
    tier: int
    period: int
    timeout_budget_ms: int
    probe_budget: int
    scenario: str
    param_changes: list[ParamChange] = field(default_factory=list)

    def to_dict(self) -> dict:
        data = asdict(self)
        return data


@dataclass
class ProbeRecord:
    """逐逻辑时刻探测记录；非探测时刻字段为空。"""

    node_id: str
    tick: int
    probed: bool
    response_code: Optional[int]
    latency_ms: Optional[float]
    timed_out: bool
    failed: bool
    effective_period: Optional[int]
    effective_timeout_budget_ms: Optional[int]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TaskArrival:
    """任务到达流：到达时刻、所需能力档、任务标识。"""

    task_id: str
    tick: int
    required_tier: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class BoundaryCase:
    """人工构造的边界工况：直接给出探测成败序列与预期分级。"""

    case_id: str
    description: str
    node_id: str
    fail_sequence: list[bool]
    expected_states: list[str]
    note: str

    def to_dict(self) -> dict:
        return asdict(self)


def node_from_dict(data: dict) -> NodeSpec:
    changes = [ParamChange(**item) for item in data.get("param_changes", [])]
    return NodeSpec(
        node_id=data["node_id"],
        tier=data["tier"],
        period=data["period"],
        timeout_budget_ms=data["timeout_budget_ms"],
        probe_budget=data["probe_budget"],
        scenario=data["scenario"],
        param_changes=changes,
    )
