"""建立 规则编号 -> 监测点 -> 固定窗口 三级索引并对齐触发记录。"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Sequence

from .models import Rule, Sample, Trigger, Window
from .segments import clip
from .windowing import locate_window


@dataclass
class RuleIndex:
    rule: Rule
    point_id: str
    windows: Dict[str, Dict[str, Any]] = field(default_factory=dict)


@dataclass
class IndexedTrigger:
    trigger: Trigger
    window_id: str
    point_id: str
    rule_id: str
    clipped_start_ts: int
    clipped_end_ts: int
    aligned_sample_timestamps: List[int]


def build_index(
    rules: Sequence[Rule],
    triggers: Sequence[Trigger],
    windows: Sequence[Window],
    signals: Dict[str, List[Sample]],
) -> Dict[str, Any]:
    """返回三级索引、逐条触发对齐结果和悬空触发清单。"""
    rule_index: Dict[str, RuleIndex] = {
        rule.rule_id: RuleIndex(rule=rule, point_id=rule.point_id)
        for rule in rules
    }
    aligned: List[IndexedTrigger] = []
    dangling: List[Trigger] = []

    for trigger in triggers:
        window = locate_window(trigger.start_ts, windows)
        if window is None:
            dangling.append(trigger)
            continue

        index_entry = rule_index.get(trigger.rule_id)
        point_id = (
            index_entry.point_id if index_entry is not None else trigger.point_id
        )
        window_bucket = None
        if index_entry is not None:
            window_bucket = index_entry.windows.setdefault(
                window.window_id,
                {"window_id": window.window_id, "trigger_ids": [],
                 "segments": [], "full_segments": [], "trigger_segments": [],
                 "point_id": point_id},
            )

        clipped_segments = clip(
            [(trigger.start_ts, trigger.end_ts)], window.start_ts, window.end_ts
        )
        clipped_start, clipped_end = clipped_segments[0]
        point_samples = signals.get(point_id, [])
        aligned_samples = [
            sample.ts for sample in point_samples
            if clipped_start <= sample.ts < clipped_end
        ]
        indexed = IndexedTrigger(
            trigger=trigger,
            window_id=window.window_id,
            point_id=point_id,
            rule_id=trigger.rule_id,
            clipped_start_ts=clipped_start,
            clipped_end_ts=clipped_end,
            aligned_sample_timestamps=aligned_samples,
        )
        aligned.append(indexed)
        if window_bucket is not None:
            window_bucket["trigger_ids"].append(trigger.trigger_id)
            window_bucket["segments"].append((clipped_start, clipped_end))
            window_bucket["full_segments"].append(
                (trigger.start_ts, trigger.end_ts)
            )
            window_bucket["trigger_segments"].append(
                (trigger.start_ts, trigger.end_ts)
            )
            neighbor = locate_window(trigger.end_ts - 1, windows)
            if neighbor is not None and neighbor.window_id != window.window_id:
                neighbor_bucket = index_entry.windows.setdefault(
                    neighbor.window_id,
                    {"window_id": neighbor.window_id, "trigger_ids": [],
                     "segments": [], "full_segments": [],
                     "trigger_segments": [], "point_id": point_id},
                )
                neighbor_parts = clip(
                    [(trigger.start_ts, trigger.end_ts)],
                    neighbor.start_ts, neighbor.end_ts,
                )
                neighbor_bucket["segments"].extend(neighbor_parts)

    return {
        "rule_index": rule_index,
        "aligned_triggers": aligned,
        "dangling_triggers": dangling,
    }


def serialize_index(index_result: Dict[str, Any]) -> Dict[str, Any]:
    """把索引结构转为可 JSON 持久化的确定性字典。"""
    rules_payload = {}
    for rule_id, entry in sorted(index_result["rule_index"].items()):
        windows_payload = {}
        for window_id in sorted(entry.windows):
            bucket = entry.windows[window_id]
            windows_payload[window_id] = {
                "point_id": bucket["point_id"],
                "trigger_ids": sorted(bucket["trigger_ids"]),
                "segments": [list(segment) for segment in sorted(bucket["segments"])],
                "full_segments": [
                    list(segment) for segment in sorted(bucket["full_segments"])
                ],
                "trigger_segments": [
                    list(segment)
                    for segment in sorted(bucket["trigger_segments"])
                ],
            }
        rules_payload[rule_id] = {
            "point_id": entry.point_id,
            "windows": windows_payload,
        }
    aligned_payload = [
        {
            "trigger_id": item.trigger.trigger_id,
            "rule_id": item.rule_id,
            "point_id": item.point_id,
            "window_id": item.window_id,
            "start_ts": item.clipped_start_ts,
            "end_ts": item.clipped_end_ts,
            "aligned_sample_timestamps": item.aligned_sample_timestamps,
        }
        for item in sorted(index_result["aligned_triggers"],
                           key=lambda item: item.trigger.trigger_id)
    ]
    dangling_payload = [
        {
            "trigger_id": trigger.trigger_id,
            "rule_id": trigger.rule_id,
            "point_id": trigger.point_id,
            "start_ts": trigger.start_ts,
            "end_ts": trigger.end_ts,
        }
        for trigger in sorted(index_result["dangling_triggers"],
                              key=lambda trigger: trigger.trigger_id)
    ]
    return {
        "three_level_index": rules_payload,
        "aligned_triggers": aligned_payload,
        "dangling_triggers": dangling_payload,
    }

