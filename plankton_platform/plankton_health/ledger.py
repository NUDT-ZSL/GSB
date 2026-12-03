"""切换轨迹账目：仅在档位真正变化时记账，重复同档不重复记录。"""

from __future__ import annotations

from dataclasses import dataclass, asdict

from . import config
from .classifier import Classification


@dataclass
class Transition:
    node_id: str
    tick: int
    direction: str
    from_state: str
    to_state: str
    cause: str
    triggered_threshold: dict
    actual_window_stats: dict

    def to_dict(self) -> dict:
        return asdict(self)


def build_ledger(classifications: dict[str, list[Classification]]) -> list[Transition]:
    transitions: list[Transition] = []
    for node_id in sorted(classifications):
        for item in classifications[node_id]:
            if item.state == item.previous_state:
                continue  # 相邻时刻重复落入同档不得重复记账
            direction = f"{item.previous_state}->{item.state}"
            if item.state == config.HEALTHY:
                # 恢复只允许发生在摘除档滞回恢复边界之下（由分级器保证，此处再校验）
                rec = item.comparisons["remove_recover"]
                if not (rec["streak_ok"] and rec["ratio_ok"]):
                    raise AssertionError(
                        f"{node_id}@{item.tick} 恢复未满足摘除恢复边界: {rec}")
            threshold_snapshot = {
                "degrade_enter": item.comparisons["degrade_enter"],
                "remove_enter": item.comparisons["remove_enter"],
                "remove_recover": item.comparisons["remove_recover"],
                "hysteresis_bands": item.comparisons["hysteresis_bands"],
            }
            transitions.append(Transition(
                node_id=node_id,
                tick=item.tick,
                direction=direction,
                from_state=item.previous_state,
                to_state=item.state,
                cause=item.cause,
                triggered_threshold=threshold_snapshot,
                actual_window_stats=item.comparisons["window_stats"],
            ))
    transitions.sort(key=lambda entry: (entry.tick, entry.node_id))
    return transitions
