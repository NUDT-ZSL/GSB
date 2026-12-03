"""同逻辑时刻竞争事件的固定裁决器。

裁决优先级（高到低）：
1. 事件类型序号（见 ``model.EVENT_TYPE_ORDER``，序号大者优先）；
2. 跳序号（小者优先）；
3. 调用开始时刻（早者优先）；
4. 原始事件位置（确定性兜底）。

同类型事件（例如重复重试）不互相压制，全部按序应用；
不同类型且同跳的竞争事件只有排序第一者生效，其余标记为压制；
跨跳事件互不压制，各自独立消耗对应跳预算。
"""

from dataclasses import dataclass, field

from .model import (
    EVENT_COMPLETE,
    EVENT_DISCONNECT,
    EVENT_RETRY,
    EVENT_TIMEOUT,
    EVENT_TYPE_ORDER,
)

COMPETING_TYPES = (EVENT_DISCONNECT, EVENT_TIMEOUT, EVENT_RETRY, EVENT_COMPLETE)


def event_key(event):
    return event.source.event_index


@dataclass
class Resolution:
    time: int
    ordered_keys: list
    suppressed_keys: set
    winner_key: object
    bases: list = field(default_factory=list)

    def is_suppressed(self, event):
        return event_key(event) in self.suppressed_keys


class Arbiter:
    """纯函数式裁决器，不持有任何推进状态，便于独立单测。"""

    def resolve_group(self, events, start_time):
        if not events:
            raise ValueError("空事件组无法裁决")
        time_value = events[0].logical_time
        ordered = sorted(
            events,
            key=lambda event: (
                -EVENT_TYPE_ORDER[event.event_type],
                event.hop,
                start_time,
                event_key(event),
            ),
        )
        winner = ordered[0]
        suppressed = set()
        for event in ordered[1:]:
            if (
                event.event_type in COMPETING_TYPES
                and winner.event_type in COMPETING_TYPES
                and event.event_type != winner.event_type
                and event.hop == winner.hop
            ):
                suppressed.add(event_key(event))
        bases = [self._basis(winner, rival, start_time) for rival in ordered[1:]]
        return Resolution(
            time=time_value,
            ordered_keys=[event_key(event) for event in ordered],
            suppressed_keys=suppressed,
            winner_key=event_key(winner),
            bases=bases,
        )

    def _basis(self, winner, rival, start_time):
        winner_seq = EVENT_TYPE_ORDER[winner.event_type]
        rival_seq = EVENT_TYPE_ORDER[rival.event_type]
        if winner_seq != rival_seq:
            level = "event_type_seq"
            comparison = (
                f"{winner.event_type}({winner_seq}) > {rival.event_type}({rival_seq})"
            )
        elif winner.hop != rival.hop:
            level = "hop"
            comparison = f"hop {winner.hop} < hop {rival.hop}"
        else:
            level = "call_start_time"
            comparison = f"start_time {start_time} 同分，按开始时刻与原始位置兜底"
        return {
            "winner_event_index": event_key(winner),
            "rival_event_index": event_key(rival),
            "decided_by": level,
            "comparison": comparison,
            "winner_event_type": winner.event_type,
            "winner_hop": winner.hop,
            "call_start_time": start_time,
        }

    def global_order_key(self, group_time, start_time, call_id):
        """跨调用同刻排序：先逻辑时刻，再调用开始时刻，最后调用标识。"""
        return (group_time, start_time, call_id)
