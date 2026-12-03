"""版本无关的内部调用模型。

时间字段统一为整数毫秒；预算统一为整数重试次数。
来源引用只记录适配器标识与原始记录位置，不保留版本号例外通道。
"""

from dataclasses import dataclass, field

HOPS = ("acquire", "quality", "alert")
HOP_INDEX = {name: idx + 1 for idx, name in enumerate(HOPS)}

# 事件类型序号：裁决器的第一优先依据，数值越大优先级越高。
EVENT_ARRIVE = "arrive"
EVENT_FAIL = "fail"
EVENT_DISCONNECT = "disconnect"
EVENT_TIMEOUT = "timeout"
EVENT_RETRY = "retry"
EVENT_COMPLETE = "complete"
EVENT_TYPE_ORDER = {
    EVENT_ARRIVE: 1,
    EVENT_FAIL: 2,
    EVENT_DISCONNECT: 3,
    EVENT_TIMEOUT: 4,
    EVENT_RETRY: 5,
    EVENT_COMPLETE: 6,
}

# 终态四分类。
TERM_SUCCESS = "success"
TERM_RETRY_EXHAUSTED = "retry_exhausted"
TERM_TIMEOUT = "timeout"
TERM_REJECTED = "rejected"
TERMINALS = (TERM_SUCCESS, TERM_RETRY_EXHAUSTED, TERM_TIMEOUT, TERM_REJECTED)


@dataclass(frozen=True)
class SourceRef:
    adapter_id: str
    record_index: int
    event_index: int | None = None

    def to_dict(self):
        return {
            "adapter_id": self.adapter_id,
            "record_index": self.record_index,
            "event_index": self.event_index,
        }


@dataclass(frozen=True)
class Event:
    call_id: str
    logical_time: int
    event_type: str
    hop: int
    retry_flag: bool
    reason: str
    source: SourceRef

    def to_dict(self):
        return {
            "call_id": self.call_id,
            "logical_time": self.logical_time,
            "event_type": self.event_type,
            "hop": self.hop,
            "retry_flag": self.retry_flag,
            "reason": self.reason,
            "source": self.source.to_dict(),
        }


@dataclass
class CallSpec:
    call_id: str
    start_time: int
    retry_budget: int
    ratios: tuple
    timeout_ms: int
    source: SourceRef
    events: list = field(default_factory=list)
    # 预算切分结果在适配装配阶段即可确定。
    allocation: dict = field(default_factory=dict)

    def to_dict(self, include_events=True):
        data = {
            "call_id": self.call_id,
            "start_time": self.start_time,
            "retry_budget": self.retry_budget,
            "ratios": list(self.ratios),
            "timeout_ms": self.timeout_ms,
            "source": self.source.to_dict(),
            "allocation": self.allocation,
        }
        if include_events:
            data["events"] = [event.to_dict() for event in self.events]
        return data


def split_budget(retry_budget, ratios):
    """三跳各取声明比例向下取整，余数补入采集接入跳。

比例之和必须等于 1（允许极小浮点误差），否则由调用方拒绝。
"""
    if len(ratios) != len(HOPS):
        raise ValueError("ratios must cover exactly three hops")
    base = [int(retry_budget * ratio) for ratio in ratios]
    remainder = retry_budget - sum(base)
    base[0] += remainder
    return {HOPS[idx]: base[idx] for idx in range(len(HOPS))}
