"""Old-name inference and rename-chain construction."""

import re

_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_year_value(text):
    m = re.search(r"([一二三四五六七八九零〇]{2})年", text or "")
    if m:
        digits = [_CN_DIGIT[c] for c in m.group(1)]
        return 1900 + digits[0] * 10 + digits[1]
    m = re.search(r"((?:19|20)\d{2})年", text or "")
    if m:
        return int(m.group(1))
    return None


def _time_key(time_text):
    year = _cn_year_value(time_text)
    if year is not None:
        return (0, year)
    t = time_text or ""
    if "再后来" in t:
        return (1, 3)
    if "后来" in t:
        return (1, 2)
    if any(k in t for k in ("那年", "当年", "那时候", "小时候", "解放前")):
        return (1, 1)
    return None


def infer_old_names(events, sent_records):
    """旧名缺失的事件：按同一转写稿中此前最近出现的称谓推断。"""
    gaps = []
    timeline = {}
    for rec in sent_records:
        tid = rec["transcript_id"]
        for m in rec["mentions"]:
            timeline.setdefault(tid, []).append(
                (rec["sentence_index"], m["name"]))
    for ev in events:
        if not ev["old_name"]:
            tid = ev["transcript_id"]
            prior_events = [e["new_name"] for e in events
                            if e["transcript_id"] == tid
                            and e["sentence_index"] < ev["sentence_index"]
                            and e["new_name"] and e["new_name"] != ev["new_name"]]
            if prior_events:
                prior = [prior_events[-1]]
            else:
                prior = [n for idx, n in timeline.get(tid, [])
                         if idx < ev["sentence_index"] and n != ev["new_name"]]
            if prior:
                ev["old_name"] = prior[-1]
                ev["old_inferred"] = True
                gaps.append({
                    "type": "旧名推断",
                    "event_id": ev["event_id"],
                    "description": (
                        "事件 %s 旧名未在句内出现，据同稿前文推断为「%s」"
                        % (ev["event_id"], prior[-1])),
                })
            else:
                gaps.append({
                    "type": "旧名缺失",
                    "event_id": ev["event_id"],
                    "description": "事件 %s 缺少可判定的旧名" % ev["event_id"],
                })
        if not ev["new_name"]:
            gaps.append({
                "type": "新名缺失",
                "event_id": ev["event_id"],
                "description": "事件 %s 缺少可判定的新名" % ev["event_id"],
            })
        if not ev["time"]:
            gaps.append({
                "type": "时间缺失",
                "event_id": ev["event_id"],
                "description": "事件 %s 缺少时间线索" % ev["event_id"],
            })
    return gaps


def build_chains(entities, events):
    """把同一实体的多次改名按拓扑与时间线索接续为完整改名链。"""
    by_entity = {}
    for ev in events:
        if ev.get("entity_id"):
            by_entity.setdefault(ev["entity_id"], []).append(ev)

    chains = []
    for entity_id, evs in sorted(by_entity.items()):
        transitions = {}
        for ev in evs:
            if not ev["old_name"] or not ev["new_name"]:
                continue
            key = (ev["old_name"], ev["new_name"])
            tr = transitions.setdefault(key, {
                "old_name": key[0], "new_name": key[1],
                "events": [], "times": [], "causes": [],
            })
            tr["events"].append(ev)
            if ev["time"]:
                tr["times"].append(ev["time"])
            if ev["cause"]:
                tr["causes"].append(ev["cause"])

        ordered, breaks = _order_transitions(list(transitions.values()))
        names = []
        for tr in ordered:
            if not names:
                names.append(tr["old_name"])
            if tr["new_name"] not in names:
                names.append(tr["new_name"])
        entity = entities.get(entity_id, {})
        chains.append({
            "entity_id": entity_id,
            "canonical_name": entity.get("canonical_name"),
            "chain": names,
            "transitions": [{
                "old_name": t["old_name"],
                "new_name": t["new_name"],
                "times": sorted(set(t["times"])),
                "causes": sorted(set(t["causes"])),
                "event_ids": [e["event_id"] for e in t["events"]],
                "evidence": [ev for e in t["events"] for ev in e["evidence"]],
                "participants": sorted({
                    p for e in t["events"] for p in e["participants"]}),
            } for t in ordered],
            "breaks": breaks,
            "merge_rationale": entity.get("rationales", []),
        })
    return chains


def _order_transitions(transitions):
    """拓扑优先、时间线索次之排序；顺序不可判定时输出链中断标记。"""
    if not transitions:
        return [], []
    incoming = {}
    for t in transitions:
        for u in transitions:
            if t is not u and u["new_name"] == t["old_name"]:
                incoming.setdefault(id(t), []).append(u)
    remaining = list(transitions)
    ordered, breaks = [], []
    while remaining:
        heads = [t for t in remaining if not any(
            u in remaining for u in incoming.get(id(t), []))]
        if not heads:
            heads = list(remaining)
        if len(heads) > 1:
            keyed = [(t, _transition_time_key(t)) for t in heads]
            sortable = all(k is not None for _, k in keyed)
            if sortable:
                keyed.sort(key=lambda x: x[1])
                chosen = keyed[0][0]
            else:
                keyed.sort(key=lambda x: x[0]["old_name"])
                chosen = keyed[0][0]
                breaks.append({
                    "type": "链中断",
                    "description": (
                        "改名「%s→%s」与链中其他改名之间缺少可判定的"
                        "时间线索，顺序存疑" % (
                            chosen["old_name"], chosen["new_name"])),
                })
        else:
            chosen = heads[0]
        ordered.append(chosen)
        remaining.remove(chosen)
    return ordered, breaks


def _transition_time_key(transition):
    keys = [_time_key(t) for t in transition["times"]]
    keys = [k for k in keys if k is not None]
    return min(keys) if keys else None
