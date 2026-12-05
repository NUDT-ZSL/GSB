"""领域数据模型。时间字段均为轮次相对秒（见 config 说明）。"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any


def to_jsonable(obj: Any) -> Any:
    """把 dataclass / 原生容器递归转换为可 json.dumps 的结构。"""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {k: to_jsonable(v) for k, v in dataclasses.asdict(obj).items()}
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, float):
        # 保留 Python 完整浮点往返精度；NaN/Inf 不允许出现在产物中。
        if obj != obj or obj in (float("inf"), float("-inf")):
            raise ValueError("序列化产物中不允许 NaN/Inf")
    return obj


@dataclass(frozen=True)
class StationProfile:
    station_id: str
    tier: str                      # nearshore / midshore / remote
    tier_label: str
    link_rate_bps: float           # 链路速率，字节/秒
    avg_latency_s: float           # 平均时延，秒（每次上报固定附加）
    window_start_offset_s: float   # 在线窗口起点（轮内偏移）
    window_end_offset_s: float     # 在线窗口终点（轮内偏移）
    prior_inclusion_ratio: float   # 仿真开始前的历史纳入比例画像
    distance_km: float             # 距中心节点大致距离，仅用于画像展示


@dataclass(frozen=True)
class CandidateConfig:
    station_id: str
    update_size_bytes: int         # 本轮本地模型更新大小


@dataclass(frozen=True)
class RoundConfig:
    round_idx: int
    candidates: list[CandidateConfig]
    budget_bytes: int              # 本轮上传预算额度（字节）
    agg_close_offset_s: float
    late_cutoff_offset_s: float

    @property
    def candidate_ids(self) -> list[str]:
        return [c.station_id for c in self.candidates]

    def size_of(self, station_id: str) -> int:
        for cand in self.candidates:
            if cand.station_id == station_id:
                return cand.update_size_bytes
        raise KeyError(station_id)


@dataclass(frozen=True)
class ReportEvent:
    """一条确定性上报事件（事件流中的一行）。"""

    round_idx: int
    station_id: str
    event_start_s: float           # 实际上报开始时刻（轮内偏移）
    event_complete_s: float        # 完成/名义完成时刻（轮内偏移）
    size_bytes: int                # 事件实际携带更新大小（载荷缺失时为 0）
    lost: bool                     # 传输丢失标记（中心未收到）
    payload_valid: bool           # 是否携带有效模型载荷
    sample_weight: int            # 该更新携带的本地样本权重
    vector: list[float]           # 模型更新向量
    outcome_kind: str = "normal"   # normal/lost/payload_missing/late_admit/late_reject/settled


@dataclass(frozen=True)
class Scenario:
    """一次固定种子生成的完整确定性场景。"""

    seed: int
    schema_version: str
    stations: list[StationProfile]
    rounds: list[RoundConfig]
    events: list[ReportEvent]

    def events_for_round(self, round_idx: int) -> list[ReportEvent]:
        return [e for e in self.events if e.round_idx == round_idx]

    def event_map_for_round(self, round_idx: int) -> dict[str, ReportEvent]:
        return {e.station_id: e for e in self.events_for_round(round_idx)}

    def station_map(self) -> dict[str, StationProfile]:
        return {s.station_id: s for s in self.stations}


@dataclass
class Estimate:
    round_idx: int
    station_id: str
    update_size_bytes: int
    transfer_seconds: float        # size/rate + avg_latency
    earliest_start_s: float       # = 在线窗口起点
    earliest_complete_s: float    # 最早预计完成时刻（不做窗口错峰）
    window_capacity_bytes: float  # 在线窗口内按速率可传输量
    budget_occupy_bytes: int     # 预算占用（按更新大小计）
    feasible: bool
    infeasible_reasons: list[str] = field(default_factory=list)


@dataclass
class Allocation:
    station_id: str
    order: int                     # 窗口先后序号（0 起）
    assigned_start_s: float
    assigned_end_s: float          # 分配窗口的预计完成时刻
    estimated_complete_s: float
    allocated_bytes: int
    priority_score: tuple[float, float, float]


@dataclass
class PlanExclusion:
    station_id: str
    reason_code: str               # infeasible / window_out_of_bounds / budget_insufficient
    reason_detail: str
    required_bytes: int
    budget_remaining_at_decision: int | None
    estimate: Estimate


@dataclass
class SchedulePlan:
    round_idx: int
    allocations: list[Allocation]
    exclusions: list[PlanExclusion]
    allocated_bytes: int
    budget_bytes: int
    decision_log: list[dict[str, Any]]

    @property
    def selected_ids(self) -> list[str]:
        return [a.station_id for a in self.allocations]

    def exclusion_of(self, station_id: str) -> PlanExclusion | None:
        for exc in self.exclusions:
            if exc.station_id == station_id:
                return exc
        return None


@dataclass
class Ruling:
    station_id: str
    included: bool
    disposition: str               # 见 config.DISP_*
    attribution_code: str | None   # 未纳入时的四类归因代码之一
    reason_detail: str
    lateness_s: float | None
    hist_inclusion_ratio: float
    admitted_by_tolerance: bool = False


@dataclass
class AggregateResult:
    round_idx: int
    stage: str                     # window_close / adjudicated_final
    empty: bool
    empty_reason: str | None
    total_weight: int
    contributing_station_ids: list[str]
    vector: list[float] | None     # 空聚合时为 None（绝不返回零向量冒充结果）


@dataclass
class StationRoundRow:
    """逐站点逐轮的完整账目行（估算 + 计划 + 事件 + 裁决 + 向量）。"""

    round_idx: int
    station_id: str
    tier: str
    candidate: bool
    estimate: Estimate | None
    selected: bool
    plan_order: int | None
    assigned_start_s: float | None
    assigned_end_s: float | None
    plan_exclusion: str | None
    plan_exclusion_detail: str | None
    allocated_bytes: int
    event: ReportEvent | None
    ruling: Ruling | None
    included: bool
    vector: list[float] | None

    @property
    def disposition(self) -> str | None:
        return self.ruling.disposition if self.ruling else None

    @property
    def attribution(self) -> str | None:
        return self.ruling.attribution_code if self.ruling else None
