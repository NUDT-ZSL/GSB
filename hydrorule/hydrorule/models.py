"""分析过程使用的核心数据模型。"""

from dataclasses import dataclass
from typing import Optional

ABNORMAL = "abnormal"
NORMAL = "normal"


@dataclass(frozen=True)
class Window:
    """固定分析窗口，区间为左闭右开 [start_ts, end_ts)。"""

    window_id: str
    start_ts: int
    end_ts: int

    def contains(self, ts: int) -> bool:
        return self.start_ts <= ts < self.end_ts


@dataclass(frozen=True)
class Sample:
    """监测点采样；value 为 None 表示该时刻采样无效。"""

    ts: int
    value: Optional[float]


@dataclass(frozen=True)
class Rule:
    """告警规则声明；max_triggers 为该规则声明的窗口内触发次数上限。"""

    rule_id: str
    point_id: str
    max_triggers: Optional[int] = None
    description: str = ""


@dataclass(frozen=True)
class Trigger:
    """一条触发记录，表示 [start_ts, end_ts) 的触发时段。"""

    trigger_id: str
    rule_id: str
    point_id: str
    start_ts: int
    end_ts: int


@dataclass(frozen=True)
class StatusPeriod:
    """检修人员标注的设备状态时段 [start_ts, end_ts)。"""

    label: str
    start_ts: int
    end_ts: int

