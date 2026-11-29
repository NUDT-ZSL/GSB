"""核心数据模型、原因码与策略声明。"""

from __future__ import annotations

from dataclasses import dataclass, field, replace


# ---- 缺口 / 丢失原因码 ----
class LossReason:
    SWITCH_GAP = "SWITCH_GAP"            # 离线切换窗口内漏报
    GATEWAY_OVERFLOW = "GATEWAY_OVERFLOW"  # 主用网关缓冲溢出拒绝
    BACKUP_OVERFLOW = "BACKUP_OVERFLOW"  # 备用网关缓冲溢出拒绝
    AGG_OVERFLOW = "AGG_OVERFLOW"        # 汇聚节点回压溢出


# ---- 补传结算原因码 ----
class RetransmitCode:
    OK = "OK"                            # 可在时间窗与余量内补传
    WINDOW_EXPIRED = "WINDOW_EXPIRED"    # 超出可补传时间窗
    NO_CAPACITY_MARGIN = "NO_CAPACITY_MARGIN"  # 主/备网关均无足够余量


# ---- 台账校验错误码 ----
class ValidationCode:
    INSTR_GATEWAY_MISSING = "INSTR_GATEWAY_MISSING"
    INSTR_PERIOD_INVALID = "INSTR_PERIOD_INVALID"
    NODE_BUFFER_INVALID = "NODE_BUFFER_INVALID"
    NODE_RATE_INVALID = "NODE_RATE_INVALID"
    AGG_GATEWAY_MISSING = "AGG_GATEWAY_MISSING"
    SERIES_INSTR_UNKNOWN = "SERIES_INSTR_UNKNOWN"
    SERIES_NODE_UNKNOWN = "SERIES_NODE_UNKNOWN"
    SERIES_VALUE_INVALID = "SERIES_VALUE_INVALID"
    SERIES_SUCCESS_EXCEEDS = "SERIES_SUCCESS_EXCEEDS"
    HEALTH_OUT_OF_RANGE = "HEALTH_OUT_OF_RANGE"
    EVENT_GATEWAY_UNKNOWN = "EVENT_GATEWAY_UNKNOWN"
    EVENT_RANGE_INVALID = "EVENT_RANGE_INVALID"


@dataclass(frozen=True)
class Instrument:
    instrument_id: str
    gateway_id: str
    period: int
    importance: int
    payload: int


@dataclass(frozen=True)
class Gateway:
    gateway_id: str
    agg_node_id: str
    buffer_cap: int
    service_rate: int
    is_backup: bool = False
    takeover_rate: int = 0


@dataclass(frozen=True)
class AggNode:
    agg_node_id: str
    buffer_cap: int
    service_rate: int


@dataclass(frozen=True)
class OfflineEvent:
    event_id: str
    gateway_id: str
    start_slot: int
    end_slot: int
    cause: str


@dataclass(frozen=True)
class Policy:
    """策略声明。tweaks 用于增量重算场景的参数变更声明。"""

    switch_window: int = 2
    retransmit_window: int = 2
    surge_ratio: float = 1.5
    health_floor: int = 80
    health_window: int = 3
    baseline_window: int = 6
    overrides: dict = field(default_factory=dict)
    tweaks: tuple = field(default_factory=tuple)

    @classmethod
    def from_dict(cls, data: dict | None) -> "Policy":
        data = data or {}
        tweaks = tuple(tuple(sorted(t.items())) for t in data.get("tweaks", []))
        return cls(
            switch_window=int(data.get("switch_window", 2)),
            retransmit_window=int(data.get("retransmit_window", 2)),
            surge_ratio=float(data.get("surge_ratio", 1.5)),
            health_floor=int(data.get("health_floor", 80)),
            health_window=int(data.get("health_window", 3)),
            baseline_window=int(data.get("baseline_window", 6)),
            overrides=dict(data.get("overrides", {})),
            tweaks=tweaks,
        )

    def gateway_param(self, gateway_id: str, param: str, default: int) -> int:
        override = self.overrides.get(gateway_id, {})
        return int(override.get(param, default))

    def with_tweak(self, tweak: dict) -> "Policy":
        """应用一条参数变更，返回新策略。"""
        param = tweak["param"]
        value = tweak["value"]
        overrides = {gid: dict(ov) for gid, ov in self.overrides.items()}
        simple = {
            "switch_window",
            "retransmit_window",
            "surge_ratio",
            "health_floor",
            "health_window",
            "baseline_window",
        }
        if param in simple:
            return replace(self, **{param: value}, tweaks=self.tweaks + (tuple(sorted(tweak.items())),))
        gateway_id = tweak["gateway_id"]
        overrides.setdefault(gateway_id, {})[param] = value
        return replace(self, overrides=overrides,
                       tweaks=self.tweaks + (tuple(sorted(tweak.items())),))

    def tweaks_dict(self) -> list:
        return [dict(item) for item in self.tweaks]


@dataclass
class Scenario:
    horizon: int
    instruments: dict
    gateways: dict
    aggnodes: dict
    events: list
    offered: dict          # instrument_id -> [按逻辑时隙的上报量]
    observed_success: dict
    observed_delay: dict
    health_gateway: dict   # gateway_id -> [健康分]
    health_agg: dict
    seed: int = 0

    def instruments_of(self, gateway_id: str) -> list:
        return sorted(
            (inst for inst in self.instruments.values() if inst.gateway_id == gateway_id),
            key=lambda item: item.instrument_id,
        )

