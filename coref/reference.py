# -*- coding: utf-8 -*-
"""独立指称簇参考实现。

与主流程（顺序贪心、最近成员代表）不同，本实现采用平均连接
(average-linkage) 凝聚式聚类：仅当两簇所有跨簇指称对均不触发
硬约束否决、且平均相容得分不低于阈值时才合并。分词与约束定义
与主流程共用同一份代码，聚类判定逻辑独立，用于交叉复核主流程结论。
"""

from .constraints import check_pair, THRESHOLD


def reference_clusters(mentions):
    clusters = [[m] for m in mentions]
    while True:
        best = None
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                score = _merge_score(clusters[i], clusters[j])
                if score is not None and (best is None or score > best[0]):
                    best = (score, i, j)
        if best is None:
            break
        _, i, j = best
        clusters[i] = clusters[i] + clusters[j]
        del clusters[j]
    result = []
    for idx, members in enumerate(clusters):
        members = sorted(members, key=lambda m: (m["sent"], m["start"], m["id"]))
        etype = next((m["etype"] for m in members if m.get("etype")), None)
        result.append({
            "id": "R%d" % (idx + 1),
            "member_ids": [m["id"] for m in members],
            "etype": etype,
        })
    return result


def _merge_score(ca, cb):
    scores = []
    for ma in ca:
        for mb in cb:
            ana, ant = (ma, mb) if _later(ma, mb) else (mb, ma)
            ok, score, _ = check_pair(ana, ant)
            if not ok:
                return None
            scores.append(score)
    if not scores:
        return None
    avg = sum(scores) / len(scores)
    if avg < THRESHOLD:
        return None
    return avg


def _later(a, b):
    return (a["sent"], a["start"], a["id"]) >= (b["sent"], b["start"], b["id"])


def compare_partitions(main_clusters, ref_clusters):
    """逐对比较两种簇划分，返回差异明细。"""
    def pair_set(clusters):
        pairs = set()
        for c in clusters:
            ids = sorted(c["member_ids"])
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    pairs.add((ids[i], ids[j]))
        return pairs

    main_pairs = pair_set(main_clusters)
    ref_pairs = pair_set(ref_clusters)
    only_main = sorted(main_pairs - ref_pairs)
    only_ref = sorted(ref_pairs - main_pairs)
    return {
        "divergent": bool(only_main or only_ref),
        "only_in_main": only_main,
        "only_in_reference": only_ref,
        "main_cluster_count": len(main_clusters),
        "reference_cluster_count": len(ref_clusters),
    }
