"""以关联强度阈值为合并条件的确定性凝聚式单链聚类。

每个簇维护成员集合与簇内全部告警对强度；每轮合并都记录：
被合并的两个簇、触发合并的告警对、合并后簇的关联强度下界、
合并依据链，使任意一簇都可以仅凭依据链复算复现。
"""

from . import config


def _cluster_pair_strength(members_a, members_b, pair_index):
    """单链强度：两簇之间所有跨簇告警对的最大强度。"""
    best = None
    for id_a in members_a:
        for id_b in members_b:
            record = pair_index[tuple(sorted([id_a, id_b]))]
            if best is None or record["strength"] > best["strength"]:
                best = record
    return best


def _internal_lower_bound(members, pair_index):
    members = sorted(members)
    if len(members) < 2:
        return None
    values = [
        pair_index[(members[i], members[j])]["strength"]
        for i in range(len(members))
        for j in range(i + 1, len(members))
    ]
    return round(min(values), 6)


def run_agglomerative(events, pair_index, threshold=None):
    threshold = config.MERGE_THRESHOLD if threshold is None else threshold
    clusters = {
        event["event_id"]: {
            "cluster_id": event["event_id"],
            "members": [event["event_id"]],
            "merge_chain": [],
        }
        for event in events
    }
    merge_log = []
    round_no = 0

    while True:
        entry, clusters = run_one_merge(clusters, pair_index, threshold, round_no + 1)
        if entry is None:
            break
        round_no += 1
        merge_log.append(entry)

    final_clusters = _finalize_clusters(clusters, events, pair_index)
    return final_clusters, merge_log


def run_one_merge(clusters, pair_index, threshold, round_no):
    """执行一轮确定性合并；无可合并对时返回 (None, clusters)。"""
    candidates = []
    active = sorted(clusters)
    for i in range(len(active)):
        for j in range(i + 1, len(active)):
            cid_a, cid_b = active[i], active[j]
            best = _cluster_pair_strength(
                clusters[cid_a]["members"], clusters[cid_b]["members"], pair_index)
            if best["strength"] >= threshold:
                candidates.append((best["strength"], cid_a, cid_b, best))
    if not candidates:
        return None, clusters

    candidates.sort(key=lambda item: (-item[0], item[1], item[2], item[3]["pair"]))
    strength, cid_a, cid_b, best = candidates[0]
    merged_members = sorted(clusters[cid_a]["members"] + clusters[cid_b]["members"])
    new_cluster_id = f"M{round_no:03d}"
    entry = {
        "round": round_no,
        "merged_clusters": [cid_a, cid_b],
        "new_cluster_id": new_cluster_id,
        "trigger_pair": best["pair"],
        "trigger_strength": best["strength"],
        "post_merge_lower_bound": _internal_lower_bound(merged_members, pair_index),
        "pair_evidence": best,
        "chain": (
            clusters[cid_a]["merge_chain"]
            + clusters[cid_b]["merge_chain"]
            + [{
                "round": round_no,
                "clusters": [cid_a, cid_b],
                "trigger_pair": best["pair"],
                "strength": best["strength"],
            }]
        ),
    }
    clusters[new_cluster_id] = {
        "cluster_id": new_cluster_id,
        "members": merged_members,
        "merge_chain": entry["chain"],
    }
    del clusters[cid_a]
    del clusters[cid_b]
    return entry, clusters


def resume_clusters(events, merge_log):
    """依据已持久化的合并链重建当前活动簇（续算起点）。"""
    clusters = {
        event["event_id"]: {
            "cluster_id": event["event_id"],
            "members": [event["event_id"]],
            "merge_chain": [],
        }
        for event in events
    }
    for entry in merge_log:
        cid_a, cid_b = entry["merged_clusters"]
        new_id = entry["new_cluster_id"]
        clusters[new_id] = {
            "cluster_id": new_id,
            "members": sorted(clusters[cid_a]["members"] + clusters[cid_b]["members"]),
            "merge_chain": entry["chain"],
        }
        del clusters[cid_a]
        del clusters[cid_b]
    return clusters


def _finalize_clusters(active_clusters, events, pair_index):
    clocks = {event["event_id"]: event["logical_clock"] for event in events}
    results = []
    for ordinal, cid in enumerate(sorted(active_clusters), start=1):
        members = sorted(active_clusters[cid]["members"])
        member_clocks = [clocks[member] for member in members]
        results.append({
            "final_cluster_id": f"C{ordinal:04d}",
            "working_id": cid,
            "members": members,
            "member_count": len(members),
            "start_clock": min(member_clocks),
            "end_clock": max(member_clocks),
            "merge_chain": active_clusters[cid]["merge_chain"],
            "internal_lower_bound": _internal_lower_bound(members, pair_index),
        })
    results.sort(key=lambda item: (item["start_clock"], item["final_cluster_id"]))
    return results


def replay_from_chain(events, pair_index, merge_log, threshold=None):
    """仅凭合并依据链从单例重新执行合并，验证簇可复算。"""
    threshold = config.MERGE_THRESHOLD if threshold is None else threshold
    clusters = {
        event["event_id"]: {
            "cluster_id": event["event_id"],
            "members": [event["event_id"]],
            "merge_chain": [],
        }
        for event in events
    }
    for entry in merge_log:
        cid_a, cid_b = entry["merged_clusters"]
        best = _cluster_pair_strength(
            clusters[cid_a]["members"], clusters[cid_b]["members"], pair_index)
        if best["pair"] != entry["trigger_pair"]:
            raise ValueError(f"复算触发对不一致：第 {entry['round']} 轮")
        if abs(best["strength"] - entry["trigger_strength"]) > 1e-9:
            raise ValueError(f"复算强度不一致：第 {entry['round']} 轮")
        if best["strength"] < threshold:
            raise ValueError(f"复算时合并强度低于阈值：第 {entry['round']} 轮")
        new_id = entry["new_cluster_id"]
        clusters[new_id] = {
            "cluster_id": new_id,
            "members": sorted(clusters[cid_a]["members"] + clusters[cid_b]["members"]),
            "merge_chain": [],
        }
        del clusters[cid_a]
        del clusters[cid_b]
    return {cid: cluster["members"] for cid, cluster in clusters.items()}
