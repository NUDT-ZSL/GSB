from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable

from .domain import normalize_key
from .lexer import normalize_time_hint
from .model import AnnotationEvent, Athlete
from .textutil import clean_space, normalize_digits, number_to_int


def _sem(value: Any) -> str:
    return normalize_key(value) if value is not None else ""


def canonical_action(value: str) -> str:
    text = _sem(value)
    if any(x in text for x in ("掉桨", "掉频", "失桨", "drop", "paddle")):
        return "paddle_drop"
    if any(x in text for x in ("跟不上", "跟不住", "变型", "变形", "form", "fail", "乱桨")):
        return "form_fail"
    if any(x in text for x in ("节奏未恢复", "节奏没回来", "没回来", "未恢复", "rhythmnot", "norecover")):
        return "rhythm_not_back"
    if any(x in text for x in ("节奏恢复", "节奏回来", "rhythmback", "recover")):
        return "rhythm_back"
    if any(x in text for x in ("稳住", "保持", "稳定", "hold", "steady")):
        return "rate_hold"
    if any(x in text for x in ("提桨频", "提频", "提高", "increase", "rateup", "up")):
        return "rate_up"
    if any(x in text for x in ("降桨频", "降频", "降低", "decrease", "ratedown", "down")):
        return "rate_down"
    return text


def canonical_rate(value: str) -> str:
    text = normalize_digits(clean_space(value)).lower()
    if not text:
        return ""
    if any(x in text for x in ("掉桨", "掉频", "drop", "失桨")):
        return "drop"
    num = number_to_int(_first_number(text))
    if num is not None and 8 <= num <= 80:
        return f"num:{num}"
    if any(x in text for x in ("稳住", "保持", "hold")):
        return "hold"
    if any(x in text for x in ("上升", "提高", "提频", "up")):
        return "up"
    if any(x in text for x in ("下降", "降低", "降频", "down")):
        return "down"
    return normalize_key(text)


def _first_number(text: str) -> str:
    import re

    m = re.search(r"\d+", text)
    return m.group(0) if m else text


def canonical_time(value: str) -> str:
    if not value:
        return ""
    mention = normalize_time_hint(value)
    return mention.key if mention else _sem(value)


def canonical_seat(value: str) -> str:
    text = normalize_digits(clean_space(value)).replace("舷", "")
    return _sem(text)


class AnnotationEvaluator:
    def __init__(self, events: Iterable[dict[str, Any]], annotations: Iterable[AnnotationEvent],
                 alias_index: dict[str, Any]):
        self.events = list(events)
        self.annotations = list(annotations)
        self.alias_index = alias_index
        self.by_record: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for event in self.events:
            self.by_record[event["record_id"]].append(event)
        for bucket in self.by_record.values():
            bucket.sort(key=lambda e: (int(e.get("event_order", 0)), e["event_id"]))

    def _resolve_athlete(self, value: str) -> str:
        from .domain import resolve_alias

        mention = resolve_alias(value, self.alias_index)
        if mention and mention.athlete_id:
            return _sem(mention.athlete_id)
        return _sem(value)

    def _resolve_seat(self, value: str) -> str:
        from .domain import resolve_alias

        mention = resolve_alias(value, self.alias_index)
        if mention and (mention.seat_id or mention.seat):
            return canonical_seat(mention.seat_id or mention.seat)
        return canonical_seat(value)

    def _match_one(self, ann: AnnotationEvent, available: list[tuple[int, dict[str, Any]]]) -> tuple[int, dict[str, Any]] | None:
        if not available:
            return None
        pred = []
        if ann.predicate_start is not None and ann.predicate_end is not None:
            pred = [
                (idx, e) for idx, e in available
                if ann.predicate_start < int(e["predicate_end"]) and int(e["predicate_start"]) < ann.predicate_end
            ]
        if not pred and ann.span_start is not None and ann.span_end is not None:
            pred = [
                (idx, e) for idx, e in available
                if ann.span_start < int(e["action_end"]) and int(e["action_start"]) < ann.span_end
            ]
        if not pred and ann.action_type:
            target = canonical_action(ann.action_type)
            pred = [(idx, e) for idx, e in available if canonical_action(e.get("action_type", "")) == target]
        if not pred:
            pred = available[:1]
        return pred[0]

    def evaluate(self) -> dict[str, Any]:
        ann_by_record: dict[str, list[AnnotationEvent]] = defaultdict(list)
        for ann in self.annotations:
            ann_by_record[ann.record_id].append(ann)
        predicted_records = {
            record_id for record_id, bucket in self.by_record.items() if bucket
        }
        annotated_records = set(ann_by_record)
        all_predicted = sum(len(self.by_record.get(rid, [])) for rid in annotated_records)
        total_denom = max(len(self.annotations), all_predicted)
        fields = ("action", "athlete", "seat", "rate", "time")
        correct = Counter()
        pairs = 0
        extra_predictions = 0
        for record_id, anns in ann_by_record.items():
            available = [(idx, e) for idx, e in enumerate(self.by_record.get(record_id, []))]
            used: set[int] = set()
            for ann in anns:
                match = self._match_one(ann, [(i, e) for i, e in available if i not in used])
                if match is None:
                    continue
                idx, event = match
                used.add(idx)
                pairs += 1
                if canonical_action(ann.action_type) == canonical_action(event.get("action_type", "")):
                    correct["action"] += 1
                if self._resolve_athlete(ann.athlete) == _sem(event.get("athlete_id")):
                    correct["athlete"] += 1
                if self._resolve_seat(ann.seat) == canonical_seat(str(event.get("seat_id") or event.get("seat") or "")):
                    correct["seat"] += 1
                if canonical_rate(ann.rate_level) == canonical_rate(str(event.get("rate_level") or "")):
                    correct["rate"] += 1
                if canonical_time(ann.time_window) == (event.get("time_key") or ""):
                    correct["time"] += 1
            extra_predictions += max(0, len(available) - len(used))
        all_five = sum(
            1 for _ in [0]
        )
        # 重新按事件对计算全对条数。
        all_five = 0
        for record_id, anns in ann_by_record.items():
            available = [(idx, e) for idx, e in enumerate(self.by_record.get(record_id, []))]
            used: set[int] = set()
            for ann in anns:
                match = self._match_one(ann, [(i, e) for i, e in available if i not in used])
                if match is None:
                    continue
                idx, event = match
                used.add(idx)
                ok = (
                    canonical_action(ann.action_type) == canonical_action(event.get("action_type", ""))
                    and self._resolve_athlete(ann.athlete) == _sem(event.get("athlete_id"))
                    and self._resolve_seat(ann.seat) == canonical_seat(str(event.get("seat_id") or event.get("seat") or ""))
                    and canonical_rate(ann.rate_level) == canonical_rate(str(event.get("rate_level") or ""))
                    and canonical_time(ann.time_window) == (event.get("time_key") or "")
                )
                if ok:
                    all_five += 1
        # 题面要求的是“与标注一致的事件比例”，以人工标注事件数为分母；
        # 额外预测单独计数，不用来放宽或压低召回。
        denom = max(len(self.annotations), 1)
        accuracy = {kind: correct[kind] / denom for kind in fields}
        all_ratio = all_five / denom
        gaps = {kind: abs(accuracy[kind] - all_ratio) for kind in ("athlete", "time")}
        passed = (
            all_ratio >= 0.90
            and all(accuracy[k] >= 0.75 for k in fields)
            and all(v <= 0.08 for v in gaps.values())
        )
        return {
            "annotation_events": len(self.annotations),
            "predicted_events_on_annotated_records": all_predicted,
            "matched_pairs": pairs,
            "extra_predictions": extra_predictions,
            "extra_prediction_ratio_of_predictions": round(
                extra_predictions / max(all_predicted, 1), 6
            ),
            "exact_event_ratio": round(all_ratio, 6),
            "category_accuracy": {k: round(v, 6) for k, v in accuracy.items()},
            "category_vs_all_gap": {k: round(v, 6) for k, v in gaps.items()},
            "thresholds": {
                "exact_event_ratio_min": 0.90,
                "category_min": 0.75,
                "athlete_time_gap_max": 0.08,
            },
            "passed": passed,
        }


def evidence_metrics(events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    by_mode: dict[str, dict[str, int]] = defaultdict(lambda: {"events": 0, "anomalies": 0})
    pending_by_mode: dict[str, int] = defaultdict(int)
    issues: list[dict[str, Any]] = []
    for event in events:
        mode = event.get("mode") or "unknown"
        if not event.get("complete"):
            pending_by_mode[mode] += 1
            continue
        by_mode[mode]["events"] += 1
        bad = False
        if not event.get("evidence_ok"):
            bad = True
        for role in ("athlete", "seat", "rate", "time"):
            if event.get(role if role != "rate" else "rate_level") or event.get("rate_level"):
                status = event.get("evidence_paths", {}).get(role, {}).get("status")
                if status in ("missing", "unbound"):
                    bad = True
                    break
        if event.get("speed_response") not in (None, "none"):
            if event.get("evidence_paths", {}).get("speed", {}).get("status") in ("missing", "unbound"):
                bad = True
        if bad:
            by_mode[mode]["anomalies"] += 1
            issues.append(
                {
                    "event_id": event.get("event_id"),
                    "mode": mode,
                    "predicate_start": event.get("predicate_start"),
                    "predicate_end": event.get("predicate_end"),
                    "missing_or_mismatch": [
                        role for role, path in event.get("evidence_paths", {}).items()
                        if path.get("status") in ("missing", "unbound")
                    ],
                }
            )
    result: dict[str, Any] = {"modes": {}, "issues": issues, "pending_events_excluded": dict(pending_by_mode)}
    all_pass = True
    for mode, counts in by_mode.items():
        ratio = counts["anomalies"] / counts["events"] if counts["events"] else 0.0
        limit = 0.05 if mode in ("oral", "handwritten") else 0.03
        ok = ratio <= limit
        all_pass = all_pass and ok
        result["modes"][mode] = {
            "events": counts["events"],
            "anomalies": counts["anomalies"],
            "ratio": round(ratio, 6),
            "limit": limit,
            "passed": ok,
        }
    result["passed"] = all_pass
    return result


def chain_metrics(events: Iterable[dict[str, Any]], chains: Iterable[dict[str, Any]],
                  unbound: Iterable[dict[str, Any]]) -> dict[str, Any]:
    event_list = list(events)
    chain_list = list(chains)
    unbound_list = list(unbound)
    event_ids = {e["event_id"] for e in event_list}
    bound_chain_ids = {eid for c in chain_list for eid in c.get("bound_event_ids", [])}
    pending_chain_ids = {eid for c in chain_list for eid in c.get("pending_event_ids", [])}
    unbound_ids = {e["event_id"] for e in unbound_list}
    expected_bound = {e["event_id"] for e in event_list if e.get("complete")}
    expected_pending = {e["event_id"] for e in event_list if not e.get("complete")}
    overlap = bound_chain_ids & unbound_ids
    duplicates = sum(count - 1 for count in Counter(
        eid for c in chain_list for eid in c.get("ordered_event_ids", [])
    ).values() if count > 1)
    chain_for_athlete = Counter((c["date"], c["sequence_id"], c["athlete_id"]) for c in chain_list)
    split_chains = sum(1 for count in chain_for_athlete.values() if count > 1)
    order_errors = 0
    adjacent_placeholder_errors = 0
    for chain in chain_list:
        ordered = chain.get("ordered_event_ids", [])
        source_order = {
            e["event_id"]: (int(e.get("global_order", 0)), int(e.get("event_order", 0)))
            for e in event_list
        }
        observed = [source_order.get(eid, (0, 0)) for eid in ordered]
        if observed != sorted(observed):
            order_errors += 1
        for node in chain.get("nodes", []):
            keys = {ev.get("time_key") for ev in node.get("events", []) if ev.get("time_key")}
            if len(keys) > 1:
                adjacent_placeholder_errors += 1
    silent_drop = len(event_ids - (bound_chain_ids | pending_chain_ids | unbound_ids))
    duplicate_unbound = sum(count - 1 for count in Counter(e["event_id"] for e in unbound_list).values() if count > 1)
    location_ok = all(
        e.get("record_id") and e.get("source_text") and e.get("predicate_start") is not None and e.get("predicate_end") is not None
        for e in unbound_list
    )
    passed = (
        not overlap
        and duplicates == 0
        and split_chains == 0
        and order_errors == 0
        and adjacent_placeholder_errors == 0
        and unbound_ids == expected_pending
        and bound_chain_ids == expected_bound
        and silent_drop == 0
        and duplicate_unbound == 0
        and location_ok
    )
    return {
        "event_count": len(event_list),
        "chain_count": len(chain_list),
        "unbound_count": len(unbound_list),
        "unbound_bound_overlap": len(overlap),
        "duplicate_chain_event_count": duplicates,
        "split_chain_count": split_chains,
        "order_error_chain_count": order_errors,
        "adjacent_window_merge_count": adjacent_placeholder_errors,
        "silent_drop_count": silent_drop,
        "duplicate_unbound_count": duplicate_unbound,
        "unbound_location_complete": location_ok,
        "partition_matches_completeness": unbound_ids == expected_pending and bound_chain_ids == expected_bound,
        "passed": passed,
    }


def mode_consistency(records: Iterable[Any], events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    event_by_record: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        event_by_record[event["record_id"]].append(event)
    pairs: list[tuple[Any, Any]] = []
    by_content: dict[str, dict[str, Any]] = defaultdict(dict)
    for record in records:
        if record.content_id:
            by_content[record.content_id][record.mode] = record
    for content_id, modes in by_content.items():
        if "oral" in modes and "handwritten" in modes:
            pairs.append((modes["oral"], modes["handwritten"]))
    diff_pairs = 0
    critical_diff = 0
    details: list[dict[str, Any]] = []
    for oral, hand in pairs:
        oe = event_by_record.get(oral.record_id, [])
        he = event_by_record.get(hand.record_id, [])
        ot = sorted(
            (
                canonical_action(e.get("action_type", "")),
                canonical_rate(str(e.get("rate_level", ""))),
                e.get("time_key") or "",
            )
            for e in oe
        )
        ht = sorted(
            (
                canonical_action(e.get("action_type", "")),
                canonical_rate(str(e.get("rate_level", ""))),
                e.get("time_key") or "",
            )
            for e in he
        )
        if ot != ht:
            diff_pairs += 1
            critical = any(action in ("paddle_drop", "form_fail") for action, _, _ in ot + ht)
            if critical:
                critical_diff += 1
            details.append(
                {
                    "content_id": oral.content_id,
                    "oral_record_id": oral.record_id,
                    "handwritten_record_id": hand.record_id,
                    "oral_events": ot,
                    "handwritten_events": ht,
                    "critical_event_difference": critical,
                }
            )
    total_records = sum(1 for _ in records)
    limit = total_records * 0.03
    passed = diff_pairs <= limit and critical_diff == 0
    return {
        "paired_contents": len(pairs),
        "difference_count": diff_pairs,
        "difference_ratio_of_records": round(diff_pairs / total_records, 6) if total_records else 0.0,
        "difference_limit": round(limit, 6),
        "critical_event_differences": critical_diff,
        "details": details[:100],
        "passed": passed,
    }
