# -*- coding: utf-8 -*-
"""主流程指称聚类：按文本顺序贪心归并，逐簇记录被否决的合并。"""

from .constraints import check_pair, THRESHOLD


def cluster_mentions(mentions):
    """返回 (clusters, vetoes)。

    clusters: [{id, members:[mention], etype, gender, number, cohesion}]
    vetoes:   [{mention, cluster, constraints}] 被硬约束否决的合并记录
    """
    clusters = []
    vetoes = []
    for m in mentions:
        best = None
        for c in clusters:
            ok, score, veto = check_pair(m, c["members"][-1])
            if not ok:
                vetoes.append({
                    "mention": m["id"],
                    "cluster": c["id"],
                    "constraints": veto,
                })
                continue
            if best is None or score > best[1]:
                best = (c, score)
        if best is not None and best[1] >= THRESHOLD:
            best[0]["members"].append(m)
            _refresh(best[0])
        else:
            cid = "C%d" % (len(clusters) + 1)
            clusters.append({"id": cid, "members": [m]})
            _refresh(clusters[-1])
    for c in clusters:
        c["cohesion"] = cohesion(c["members"])
        c["member_ids"] = [m["id"] for m in c["members"]]
    return clusters, vetoes


def cohesion(members):
    """簇内聚度：成员两两相容得分均值；单成员簇取 0.5。"""
    if len(members) < 2:
        return 0.5
    scores = []
    for i in range(len(members)):
        for j in range(i + 1, len(members)):
            ok, score, _ = check_pair(members[j], members[i])
            if ok:
                scores.append(score)
    if not scores:
        return 0.0
    return round(sum(scores) / len(scores), 4)


def _refresh(cluster):
    for key in ("etype", "gender", "number"):
        values = [m[key] for m in cluster["members"] if m.get(key)]
        cluster[key] = values[0] if values else None
