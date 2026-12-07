"""Gold-sample evaluation for extracted rename events."""

import json
import os

ERR_GOLD_MISSING = "E_GOLD_MISSING"
ERR_GOLD_FORMAT = "E_GOLD_FORMAT"

REQUIRED_FIELDS = ("transcript_id", "sentence_index",
                   "old_name", "new_name", "time")


class GoldError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def load_gold(path):
    if not os.path.exists(path):
        raise GoldError(ERR_GOLD_MISSING,
                        "人工标注样本文件缺失: %s" % path)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise GoldError(ERR_GOLD_FORMAT,
                        "人工标注样本不是合法 JSON: %s" % exc)
    events = data.get("gold_events") if isinstance(data, dict) else None
    if not isinstance(events, list):
        raise GoldError(ERR_GOLD_FORMAT,
                        "人工标注样本缺少 gold_events 列表")
    for i, g in enumerate(events):
        if not isinstance(g, dict) or any(k not in g for k in REQUIRED_FIELDS):
            raise GoldError(
                ERR_GOLD_FORMAT,
                "人工标注样本第 %d 条缺少必填字段 %s" % (i, REQUIRED_FIELDS))
        if not isinstance(g["transcript_id"], str) \
                or not isinstance(g["sentence_index"], int):
            raise GoldError(
                ERR_GOLD_FORMAT,
                "人工标注样本第 %d 条字段类型不符" % i)
    return events


def _time_match(gold_time, extracted_time):
    if not gold_time:
        return True
    if not extracted_time:
        return False
    return gold_time in extracted_time or extracted_time in gold_time


def evaluate(gold_events, extracted_events):
    """逐事件核对旧名/新名/时间，并检查证据句支撑。"""
    index = {}
    for ev in extracted_events:
        index.setdefault(
            (ev["transcript_id"], ev["sentence_index"]), []).append(ev)

    correct, missed, misbound = 0, [], []
    for g in gold_events:
        key = (g["transcript_id"], g["sentence_index"])
        candidates = index.get(key, [])
        if not candidates:
            missed.append({
                "transcript_id": g["transcript_id"],
                "sentence_index": g["sentence_index"],
                "gold": g,
                "reason": "漏检：该位置未抽取出事件",
            })
            continue
        best, best_errs = None, None
        for cand in candidates:
            errs = []
            if (g["old_name"] or None) != (cand["old_name"] or None):
                errs.append("old_name: 标注=%s 抽取=%s" % (
                    g["old_name"], cand["old_name"]))
            if (g["new_name"] or None) != (cand["new_name"] or None):
                errs.append("new_name: 标注=%s 抽取=%s" % (
                    g["new_name"], cand["new_name"]))
            if not _time_match(g["time"], cand["time"]):
                errs.append("time: 标注=%s 抽取=%s" % (
                    g["time"], cand["time"]))
            if cand["new_name"] and not any(
                    cand["new_name"] in e["text"] for e in cand["evidence"]):
                errs.append("evidence: 证据句不包含新名「%s」"
                            % cand["new_name"])
            if best_errs is None or len(errs) < len(best_errs):
                best, best_errs = cand, errs
        if best_errs:
            misbound.append({
                "transcript_id": g["transcript_id"],
                "sentence_index": g["sentence_index"],
                "event_id": best["event_id"],
                "errors": best_errs,
                "reason": "错绑：事件要素或证据支撑与标注不符",
            })
        else:
            correct += 1

    total = len(gold_events)
    return {
        "total_gold": total,
        "correct": correct,
        "accuracy": round(correct / total, 4) if total else 0.0,
        "missed": missed,
        "misbound": misbound,
        "extra_extracted": len(extracted_events) - (
            total - len(missed)) if extracted_events else 0,
    }
