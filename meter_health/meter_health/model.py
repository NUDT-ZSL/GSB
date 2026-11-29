"""统一采集模型的数据结构定义。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .common import DEFAULT_EDGES


@dataclass(frozen=True)
class MeterPoint:
    """计量点台账条目。"""
    meter_id: str
    station: str            # 供电所
    service_level: int      # 业务等级，数字越小优先级越高（1 最高）
    period: int             # 采集周期（逻辑 tick 数），必须为正整数
    phase: int              # 周期相位偏移：声明时刻为 phase + k*period
    protocol: str           # 规约声明
    terminal: str           # 终端声明


@dataclass(frozen=True)
class RawRecord:
    """逐逻辑时刻上报记录（原始输入）。"""
    meter_id: str
    tick: int               # 逻辑时刻
    data_status: str        # SUCCESS / TIMEOUT / CHECKSUM_ERR / NULL
    latency_ms: int         # 整数毫秒时延
    protocol: str           # 记录携带的规约
    terminal: str           # 记录携带的终端标识


@dataclass(frozen=True)
class CollectionTask:
    """采集任务定义，引用一组计量点。"""
    task_id: str
    meter_ids: tuple[str, ...]


@dataclass(frozen=True)
class HealthSample:
    """某计量点在某逻辑时刻、某链路环节的整型健康分采样。"""
    meter_id: str
    tick: int
    segment: str
    score: int


@dataclass(frozen=True)
class Policy:
    """策略参数（一个评估版本对应一份 Policy）。

    阈值类参数全部使用整数千分比；时长上限使用逻辑 tick。
    """
    version: str
    allowed_gap_ticks: dict[int, int]          # 业务等级 -> 允许缺口时长上限(tick)
    grade_degrade_permille: int                # 降级阈值：最长连续未成功占比
    grade_interrupt_permille: int              # 中断阈值
    unhealthy_score_max: int                   # 健康分 <= 该值视为不健康（技术参数）
    recall_max_retries: int                    # 补采最大重试次数
    recall_base_success_permille: int          # 补采基础成功概率
    recall_retry_gain_permille: int            # 每次重试带来的概率增量
    bypass_switch_score_permille: int          # 旁路切换阈值（按缺口严重占比触发）
    bypass_cost: int
    recall_cost_per_retry: int
    degrade_tier_drop_allowance: dict[int, int]  # 降级档位 -> 允许丢点周期数
    degrade_default_tier: int
    degrade_cost: int
    service_value: dict[int, int]              # 业务等级 -> 业务价值权重
    edges: tuple[dict[str, str], ...] = DEFAULT_EDGES

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["edges"] = [dict(edge) for edge in self.edges]
        return data


@dataclass
class NormalizedModel:
    """归一化后的统一采集模型。"""
    meters: dict[str, MeterPoint]
    # meter_id -> 每个声明周期一条的规整序列
    # 条目: {"slot_index", "tick", "status", "latency_ms", "recorded": bool}
    series: dict[str, list[dict[str, Any]]]
    tasks: list[CollectionTask]
    health: list[HealthSample]
    horizon: int                          # 逻辑时间轴 [0, horizon)
    anomalies: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class Adjustment:
    """策略参数调整声明。"""
    from_version: str
    to_version: str
    changes: dict[str, Any]
    reason: str = ""
