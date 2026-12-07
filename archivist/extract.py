"""以改名谓词触发事件识别，沿依存关系绑定旧名/新名/时间/起因。"""

import re

from .nlp import (
    CAUSE_KEYWORDS, CONNECTORS, EVENT_PREDICATES, NEGATION_PATTERN,
    TIME_PATTERN,
)

CERTAIN_MARKERS = ("我记得", "清清楚楚", "肯定", "亲眼")
UNCERTAIN_MARKERS = ("好像", "大概", "记不清", "不太确定", "可能")
HEARSAY_MARKERS = ("听说", "据说", "听人讲")


def certainty_of(text):
    for m in HEARSAY_MARKERS:
        if m in text:
            return "转述", 0.5
    for m in UNCERTAIN_MARKERS:
        if m in text:
            return "推测", 0.6
    for m in CERTAIN_MARKERS:
        if m in text:
            return "确定", 1.0
    return "平实", 0.85


def role_weight_of(speaker_header):
    if "老住户" in speaker_header:
        return 0.9
    if "家属" in speaker_header or "子女" in speaker_header:
        return 0.6
    return 0.7


def _extract_time(sentence_text):
    found = TIME_PATTERN.findall(sentence_text)
    seen, out = set(), []
    for f in found:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return "；".join(out)


def _extract_cause(sentence_text):
    causes = []
    for clause in re.split(r"[，,；;。！？]", sentence_text):
        if any(k in clause for k in CAUSE_KEYWORDS):
            stripped = clause
            for c in CONNECTORS:
                if stripped.startswith(c):
                    stripped = stripped[len(c):]
            for pred in EVENT_PREDICATES:
                cut = stripped.find(pred)
                if cut > 0:
                    stripped = stripped[:cut]
            for prefix in ("那是", "这是", "是"):
                if stripped.startswith(prefix):
                    stripped = stripped[len(prefix):]
            changed = True
            while changed and stripped:
                changed = False
                for suffix in ("的事", "以后", "的", "了"):
                    if stripped.endswith(suffix):
                        stripped = stripped[:-len(suffix)]
                        changed = True
            if stripped:
                causes.append(stripped)
    return "；".join(causes)


def extract_events(sent_records, transcripts):
    """从结构化句法记录中抽取改名事件候选。"""
    events = []
    for rec in sent_records:
        meta = transcripts[rec["transcript_id"]]
        tokens = rec["tokens"]
        mentions = rec["mentions"]
        text = rec["text"]
        for tok in tokens:
            if tok["form"] not in EVENT_PREDICATES:
                continue
            cut = text.find(tok["form"])
            if NEGATION_PATTERN.search(text[max(0, cut - 4):cut]):
                continue
            pred_idx = tok["index"]
            after = [m for m in mentions if m["token_index"] > pred_idx]
            before = [m for m in mentions if m["token_index"] < pred_idx]
            new_name = after[0]["name"] if after else None
            old_name = before[-1]["name"] if before else None
            cert_label, cert_weight = certainty_of(text)
            event_id = "%s-S%02d-%s@%d" % (
                rec["transcript_id"], rec["sentence_index"],
                tok["form"], pred_idx)
            events.append({
                "event_id": event_id,
                "transcript_id": rec["transcript_id"],
                "sentence_index": rec["sentence_index"],
                "predicate": tok["form"],
                "predicate_token": pred_idx,
                "old_name": old_name,
                "new_name": new_name,
                "old_inferred": False,
                "time": _extract_time(text),
                "cause": _extract_cause(text),
                "participants": [meta["speaker"]],
                "speaker_role_weight": role_weight_of(meta["speaker_header"]),
                "certainty": cert_label,
                "certainty_weight": cert_weight,
                "block_context": meta["block"],
                "evidence": [{
                    "transcript_id": rec["transcript_id"],
                    "sentence_index": rec["sentence_index"],
                    "text": text,
                }],
                "entity_id": None,
            })
    return events
