# -*- coding: utf-8 -*-
"""指称簇 -> 单证字段标注规范实体的链接与置信度合成。"""

LINK_THRESHOLD = 0.55


def link_clusters(clusters, entities):
    """对每个簇给出排序候选、最终选定与理由；低置信进入复核清单。"""
    links = []
    review = []
    for c in clusters:
        candidates = []
        for e in entities:
            comp = _components(c, e)
            link_score = (0.45 * comp["name"] + 0.20 * comp["type"]
                          + 0.10 * comp["gender"] + 0.10 * comp["number"]
                          + 0.15 * comp["role"])
            confidence = round(min(1.0, 0.5 * c["cohesion"] + 0.5 * link_score), 4)
            candidates.append({
                "entity": e["id"],
                "confidence": confidence,
                "components": comp,
            })
        candidates.sort(key=lambda x: (-x["confidence"], x["entity"]))
        top = candidates[0] if candidates else None
        selected = None
        reason = "无候选实体"
        if top is not None:
            if top["confidence"] >= LINK_THRESHOLD:
                selected = top["entity"]
                reason = _reason(c, top)
            else:
                reason = _reason(c, top)
                review.append(c["id"])
        links.append({
            "cluster": c["id"],
            "members": c["member_ids"],
            "entity": selected,
            "confidence": top["confidence"] if top else 0.0,
            "candidates": candidates,
            "reason": reason,
        })
    return links, review


def _components(cluster, entity):
    surfaces = [m["surface"] for m in cluster["members"]]
    names = [entity["name"]] + entity.get("aliases", [])
    name = 1.0 if any(s in names for s in surfaces) else 0.0
    if cluster.get("etype") is None:
        type_score = 0.5
    else:
        type_score = 1.0 if cluster["etype"] == entity["type"] else 0.0
    gender = _feat_score(cluster.get("gender"), entity.get("gender"))
    number = _feat_score(cluster.get("number"), entity.get("number"))
    role = _role_score(cluster, entity)
    return {"name": name, "type": type_score, "gender": gender,
            "number": number, "role": role}


def _feat_score(cluster_val, entity_val):
    if not cluster_val or not entity_val:
        return 0.6
    return 1.0 if cluster_val == entity_val else 0.0


def _role_score(cluster, entity):
    roles = {m["role"] for m in cluster["members"]}
    if entity["type"] == "PERSON":
        return 1.0 if "subject" in roles else 0.5
    if entity["type"] == "LOCATION":
        return 1.0 if roles & {"adverbial", "attribute", "subject"} else 0.5
    return 0.5


def _reason(cluster, top):
    comp = top["components"]
    parts = []
    parts.append("别名命中" if comp["name"] else "别名未命中")
    parts.append("类型匹配" if comp["type"] == 1.0 else
                 ("类型未知" if comp["type"] == 0.5 else "类型不符"))
    if comp["gender"] == 0.0:
        parts.append("性别不符")
    if comp["number"] == 0.0:
        parts.append("单复数不符")
    if top["confidence"] >= LINK_THRESHOLD:
        verdict = "选定"
    else:
        verdict = "低于阈值%.2f，转人工复核" % LINK_THRESHOLD
    return ("簇内聚度%.2f，候选%s(%s)，置信度%.3f，%s"
            % (cluster["cohesion"], top["entity"], "、".join(parts),
               top["confidence"], verdict))
