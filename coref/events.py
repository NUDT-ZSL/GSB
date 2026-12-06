# -*- coding: utf-8 -*-
"""事件描述论元归属：结合触发词与已链接指称簇判定施事/受事/地点。"""

COMITATIVE_PREPS = {"与", "和", "跟"}
LOCATION_LOOKBACK = 3


def resolve_events(event_descs, parsed_by_sent, mentions, clusters, links):
    cluster_of = {}
    for c in clusters:
        for m in c["members"]:
            cluster_of[m["id"]] = c
    link_of = {l["cluster"]: l for l in links}
    sent_mentions = {}
    for m in mentions:
        sent_mentions.setdefault(m["sent"], []).append(m)

    results = []
    for ev in event_descs:
        sid = ev["sentence"]
        parsed = parsed_by_sent[sid]
        trigger = ev["trigger"]
        main_verb = parsed["predicate"]
        is_main = main_verb is not None and main_verb["form"] == trigger
        ms = sent_mentions.get(sid, [])

        if parsed["passive"]:
            agent_cands = [m for m in ms if m["gov"] == "被"]
            patient_cands = [m for m in ms if m["role"] == "subject"]
        else:
            agent_cands = [m for m in ms if m["role"] == "subject"]
            patient_cands = [m for m in ms if m["role"] == "object"]
            patient_cands += [m for m in ms if m["gov"] in COMITATIVE_PREPS]
        if not is_main:
            # 触发词非句内主动词：只继承句级施事，不归属受事
            patient_cands = []

        location_cands = [
            m for m in ms
            if m["id"] in cluster_of
            and cluster_of[m["id"]].get("etype") == "LOCATION"
        ]
        inferred = False
        if not location_cands:
            loc = _recent_location(sid, clusters)
            if loc is not None:
                location_cands = [loc]
                inferred = True

        arguments = {
            "agent": _arbitrate(agent_cands, cluster_of, link_of),
            "patient": _arbitrate(patient_cands, cluster_of, link_of),
            "location": _arbitrate(location_cands, cluster_of, link_of),
        }
        if inferred and arguments["location"]["entity"] is not None:
            arguments["location"]["inferred"] = True
        results.append({
            "id": ev["id"],
            "trigger": trigger,
            "sentence": sid,
            "passive": parsed["passive"],
            "arguments": arguments,
        })
    return results


def _recent_location(sid, clusters):
    best = None
    for c in clusters:
        if c.get("etype") != "LOCATION":
            continue
        last = c["members"][-1]
        dist = sid - last["sent"]
        if 0 < dist <= LOCATION_LOOKBACK:
            if best is None or dist < best[0]:
                best = (dist, last)
    return best[1] if best else None


def _arbitrate(cands, cluster_of, link_of):
    """按簇置信度裁决；并列不同实体且置信相同则标待定。"""
    entries = []
    for m in cands:
        c = cluster_of.get(m["id"])
        if c is None:
            continue
        link = link_of.get(c["id"], {})
        entries.append({
            "mention": m["id"],
            "surface": m["surface"],
            "entity": link.get("entity"),
            "confidence": link.get("confidence", 0.0),
        })
    linked = [e for e in entries if e["entity"]]
    if not linked:
        return {"entity": None, "mention": None, "status": "无候选",
                "competitors": entries}
    top_conf = max(e["confidence"] for e in linked)
    tops = [e for e in linked if e["confidence"] == top_conf]
    entities = {e["entity"] for e in tops}
    if len(entities) > 1:
        return {"entity": None, "mention": None, "status": "待定",
                "competitors": tops}
    chosen = tops[0]
    return {"entity": chosen["entity"], "mention": chosen["mention"],
            "surface": chosen["surface"], "confidence": chosen["confidence"],
            "status": "确定", "competitors": entries}
