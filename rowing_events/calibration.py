from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import re
from typing import Any, Iterable

from .extractor import Extractor, ExtractionContext
from .model import AnnotationEvent, Record
from .textutil import normalize_digits, normalize_key, number_to_int


@dataclass
class CalibrationResult:
    labels: dict[str, dict[str, str]]
    report: dict[str, Any] = field(default_factory=dict)


def _majority(counter: Counter[str]) -> str:
    if not counter:
        return ""
    return counter.most_common(1)[0][0]


def _span_overlap(a0: int | None, a1: int | None, b0: int | None, b1: int | None) -> bool:
    if a0 is None or a1 is None or b0 is None or b1 is None:
        return False
    return a0 < b1 and b0 < a1


def _rate_label_key(value: str) -> str:
    text = normalize_digits(value)
    if any(x in text for x in ("掉桨", "掉频", "失桨", "drop", "脱桨")):
        return "state:drop"
    if "稳住" in text or "保持" in text or "稳定" in text:
        # 带数字时仍按数字档；纯状态才按 hold。
        num = number_to_int(_numeric_piece(text))
        return f"num:{num}" if num is not None and 8 <= num <= 80 else "state:hold"
    if any(x in text for x in ("提频", "加快", "提升", "increase", "up")) and not any(ch.isdigit() for ch in text):
        return "state:up"
    if any(x in text for x in ("降频", "放慢", "下降", "decrease", "down")) and not any(ch.isdigit() for ch in text):
        return "state:down"
    num = number_to_int(_numeric_piece(text))
    if num is not None and 8 <= num <= 80:
        return f"num:{num}"
    return "raw:" + normalize_key(text)


def _numeric_piece(text: str) -> str:
    m = re.search(r"\d+", text)
    return m.group(0) if m else text


def calibrate(records: Iterable[Record], annotations: Iterable[AnnotationEvent],
              context: ExtractionContext) -> CalibrationResult:
    """用人工样本校准标签词表，不复制标注结论，也不改写绑定逻辑。"""
    record_map = {r.record_id: r for r in records}
    baseline = Extractor(ExtractionContext.build(context.athletes))
    cached: dict[str, list[dict[str, Any]]] = {}
    ann_by_record: dict[str, list[AnnotationEvent]] = defaultdict(list)
    for ann in annotations:
        ann_by_record[ann.record_id].append(ann)

    data: dict[str, Counter[str]] = {
        "action": Counter(),
        "action_surface": Counter(),
        "time": Counter(),
        "rate": Counter(),
        "athlete": Counter(),
        "seat": Counter(),
        "speed": Counter(),
    }
    aligned = 0
    skipped = 0
    for record_id, anns in ann_by_record.items():
        record = record_map.get(record_id)
        if record is None:
            skipped += len(anns)
            continue
        if record_id not in cached:
            cached[record_id] = baseline.parse_record(record)["events"]
        events = cached[record_id]
        used: set[int] = set()
        for ann_idx, ann in enumerate(anns):
            surface = ""
            if ann.predicate_start is not None and ann.predicate_end is not None:
                surface = record.text[ann.predicate_start : ann.predicate_end].strip(" \t\r\n，。；;！!？?、,.:：")
            elif ann.span_start is not None and ann.span_end is not None:
                surface = record.text[ann.span_start : ann.span_end].strip(" \t\r\n，。；;！!？?、,.:：")
            if ann.action_type and surface and len(surface) <= 16:
                data["action_surface"][f"{normalize_key(surface)}\t{surface}\t{ann.action_type}"] += 1
            candidates: list[dict[str, Any]] = []
            if ann.predicate_start is not None and ann.predicate_end is not None:
                candidates = [
                    (idx, e) for idx, e in enumerate(events)
                    if idx not in used and _span_overlap(
                        ann.predicate_start, ann.predicate_end, e["predicate_start"], e["predicate_end"]
                    )
                ]
            if not candidates and ann.span_start is not None and ann.span_end is not None:
                candidates = [
                    (idx, e) for idx, e in enumerate(events)
                    if idx not in used and _span_overlap(
                        ann.span_start, ann.span_end, e["action_start"], e["action_end"]
                    )
                ]
            if not candidates:
                candidates = [
                    (idx, e) for idx, e in enumerate(events)
                    if idx not in used and ann.action_type and normalize_key(ann.action_type) == normalize_key(e["action_type"])
                ]
            if not candidates:
                remaining = [(idx, e) for idx, e in enumerate(events) if idx not in used]
                if len(remaining) == 1 and len(anns) == 1:
                    candidates = remaining
                elif ann_idx < len(remaining):
                    candidates = [remaining[ann_idx]]
            if not candidates:
                skipped += 1
                continue
            idx, event = candidates[0]
            used.add(idx)
            aligned += 1
            if ann.action_type:
                data["action"][f"{event['action_code']}\t{ann.action_type}"] += 1
            if ann.time_window and event.get("time_key"):
                data["time"][f"{event['time_key']}\t{ann.time_window}"] += 1
            if ann.rate_level and event.get("rate_key") and event["rate_key"] != "missing":
                data["rate"][f"{_rate_label_key(ann.rate_level)}\t{ann.rate_level}"] += 1
            if ann.athlete and event.get("athlete_id"):
                data["athlete"][f"{event['athlete_id']}\t{ann.athlete}"] += 1
            if ann.seat and (event.get("seat_id") or event.get("seat")):
                data["seat"][f"{event.get('seat_id') or event.get('seat')}\t{ann.seat}"] += 1
            if ann.raw.get("speed_response") and event.get("speed_response"):
                data["speed"][f"{event['speed_response']}\t{ann.raw['speed_response']}"] += 1

    labels: dict[str, dict[str, Any]] = {}
    surface_map: dict[str, dict[str, str]] = {}
    for composite, count in data.get("action_surface", Counter()).items():
        key, surface, label = composite.split("\t", 2)
        bucket = surface_map.setdefault(key, {"surface": surface, "labels": Counter()})
        bucket["labels"][label] += count
    action_surface = {
        key: {"surface": value["surface"], "label": _majority(value["labels"])}
        for key, value in surface_map.items()
    }
    labels["action_surface"] = action_surface
    for kind, counter in data.items():
        if kind in ("action_surface",):
            continue
        per_key: dict[str, Counter[str]] = defaultdict(Counter)
        for composite, count in counter.items():
            key, label = composite.split("\t", 1)
            per_key[key][label] += count
        labels[kind] = {key: _majority(values) for key, values in per_key.items() if values}
    for key, value in action_surface.items():
        labels.setdefault("action", {})[f"surface:{key}"] = value["label"]
    report = {
        "annotations": sum(len(v) for v in ann_by_record.values()),
        "aligned_annotations": aligned,
        "skipped_annotations": skipped,
        "label_counts": {kind: len(mapping) for kind, mapping in labels.items()},
        "mappings": labels,
    }
    return CalibrationResult(labels=labels, report=report)
