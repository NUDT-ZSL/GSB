"""工单槽位抽取与多次出现合并。

槽位定义（JSON）支持：
- include 关键词触发；digit 类型把连续数字词合并为号码；
- 多值槽（multi_value）聚合全部出现；
- 冲突策略 merge_rule：
    keep_latest  以最后一次确认为准，并保留历史值；
    keep_all     保留全部值；
    flag_conflict  值不一致时显式打冲突标记，不能只取首次出现。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .transcribe import TokenEvent
from .vocab import DIGIT_IDS

DIGIT_TO_CHAR = {
    "零": "0",
    "一": "1",
    "二": "2",
    "三": "3",
    "四": "4",
    "五": "5",
    "六": "6",
    "七": "7",
    "八": "8",
    "九": "9",
}


@dataclass
class SlotOccurrence:
    value: str
    speaker: str
    start: float
    end: float

    def to_dict(self) -> dict:
        return {
            "value": self.value,
            "speaker": self.speaker,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
        }


@dataclass
class SlotResult:
    name: str
    value: object
    occurrences: list[SlotOccurrence] = field(default_factory=list)
    conflict: bool = False
    conflict_values: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "value": self.value,
            "conflict": self.conflict,
            "conflict_values": self.conflict_values,
            "occurrences": [item.to_dict() for item in self.occurrences],
        }


def load_slot_definitions(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _digit_runs(events: list[TokenEvent]) -> list[SlotOccurrence]:
    """把时间相邻的数字词（允许 0.25s 内的词间停顿）合并为完整号码。"""
    runs: list[SlotOccurrence] = []
    buffer: list[TokenEvent] = []
    for event in events:
        if event.word_id in DIGIT_IDS:
            if buffer and event.start - buffer[-1].end > 0.25:
                runs.append(_run_to_occurrence(buffer))
                buffer = []
            buffer.append(event)
        else:
            if buffer:
                runs.append(_run_to_occurrence(buffer))
                buffer = []
    if buffer:
        runs.append(_run_to_occurrence(buffer))
    return runs


def _run_to_occurrence(events: list[TokenEvent]) -> SlotOccurrence:
    # 同一段连续数字默认归属说话事件最多的角色
    speakers = [event.speaker for event in events]
    speaker = max(set(speakers), key=speakers.count)
    return SlotOccurrence(
        value="".join(DIGIT_TO_CHAR[event.word] for event in events),
        speaker=speaker,
        start=events[0].start,
        end=events[-1].end,
    )


def _anchored_digit_runs(
    events: list[TokenEvent], anchors: list[str], window_seconds: float
) -> list[SlotOccurrence]:
    """以锚点词（如 联系电话/工单 编号）之后的时间窗抽取数字串。

    避免把通话中不同语境下的号码粘连到同一个槽位。
    """
    runs = _digit_runs(events)
    if not anchors:
        return runs
    anchor_times = [
        event.start for event in events if event.word in anchors
    ]
    anchored: list[SlotOccurrence] = []
    for occurrence in runs:
        if any(
            occurrence.start >= anchor_time
            and occurrence.start - anchor_time <= window_seconds
            for anchor_time in anchor_times
        ):
            anchored.append(occurrence)
    return anchored


def _keyword_occurrences(
    events: list[TokenEvent], keywords: list[str]
) -> list[SlotOccurrence]:
    found: list[SlotOccurrence] = []
    for event in events:
        if event.word in keywords:
            found.append(
                SlotOccurrence(
                    value=event.word,
                    speaker=event.speaker,
                    start=event.start,
                    end=event.end,
                )
            )
    return found


def extract_slots(
    all_events: list[TokenEvent], slot_definition: dict
) -> list[SlotResult]:
    results: list[SlotResult] = []
    ordered_events = sorted(all_events, key=lambda event: event.start)
    # 所有数字串只计算一次，再按最近锚点分配给具体数字槽，
    # 避免联系电话与工单编号互相串值
    all_digit_runs = _digit_runs(ordered_events)

    for slot in slot_definition["slots"]:
        name = slot["name"]
        slot_type = slot.get("type", "keyword")
        if slot_type == "digit":
            occurrences = _nearest_anchor_runs(
                all_digit_runs,
                ordered_events,
                slot.get("anchors", []),
                slot.get("anchor_window_seconds", 4.0),
            )
        else:
            occurrences = _keyword_occurrences(ordered_events, slot["include"])

        result = SlotResult(name=name, value=None, occurrences=occurrences)
        if not occurrences:
            results.append(result)
            continue

        distinct_values: list[str] = []
        for occurrence in occurrences:
            if occurrence.value not in distinct_values:
                distinct_values.append(occurrence.value)

        rule = slot.get("merge_rule", "keep_latest")
        multi_value = bool(slot.get("multi_value", False))

        if multi_value or rule == "keep_all":
            result.value = distinct_values
        elif rule == "flag_conflict":
            result.value = occurrences[-1].value
            if len(distinct_values) > 1:
                result.conflict = True
                result.conflict_values = distinct_values
        else:  # keep_latest
            result.value = occurrences[-1].value
            if len(distinct_values) > 1:
                # 历史值仍完整保留在 occurrences 中，便于复核
                result.conflict_values = distinct_values
        results.append(result)
    return results


def _nearest_anchor_runs(
    runs: list[SlotOccurrence],
    events: list[TokenEvent],
    anchors: list[str],
    window_seconds: float,
) -> list[SlotOccurrence]:
    """把数字串分配给锚点时间距离最近的数字槽。

    多个数字槽（联系电话、工单编号）各自调用本函数，通过比较数字串到
    本槽锚点与到任意锚点的最近距离，保证一个号码只归属一个槽位。
    """
    anchor_times = [
        event.start for event in events if event.word in anchors
    ]
    all_anchor_times = [
        event.start
        for event in events
        if event.word in {"联系电话", "编号", "工单", "电话"}
    ]
    if not anchor_times:
        return []
    assigned: list[SlotOccurrence] = []
    for run in runs:
        own_distance = min(
            (run.start - anchor for anchor in anchor_times),
            key=lambda value: abs(value),
        )
        if own_distance < 0 or own_distance > window_seconds:
            continue
        nearest_any = min(
            abs(run.start - anchor) for anchor in all_anchor_times
        )
        # 只有本槽锚点就是最近锚点时才认领，避免跨槽串号
        if abs(own_distance) <= nearest_any + 1e-9:
            assigned.append(run)
    return assigned
