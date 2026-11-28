"""降噪账目分区、独立告警边界说明与按业务域汇总的值班处置摘要。"""

from collections import Counter

from .normalize import primary_domain
from .scoring import lookup_pair


def partition_alerts(clusters, suppressed_ids, events, pair_index):
    """把全部告警划分为“降噪清单 / 独立告警集合”两个互斥且完备的分区。"""
    by_id = {event["event_id"]: event for event in events}
    independent = []
    qualified_ids = set()

    for cluster in clusters:
        if cluster["member_count"] >= 2:
            qualified_ids.update(cluster["members"])
        if cluster["member_count"] == 1:
            event_id = cluster["members"][0]
            boundaries = _boundaries(event_id, clusters, pair_index)
            independent.append({
                "event_id": event_id,
                "cluster_id": cluster["final_cluster_id"],
                "service": by_id[event_id]["service"],
                "interface": by_id[event_id]["interface"],
                "logical_clock": by_id[event_id]["logical_clock"],
                "domain": primary_domain(by_id[event_id]),
                "boundary": boundaries,
            })

    reduced_ids = qualified_ids
    independent_ids = {item["event_id"] for item in independent}

    all_ids = set(by_id)
    assert not (suppressed_ids & independent_ids), "被抑制告警不得进入独立告警集合"
    assert not (reduced_ids & independent_ids), "降噪清单与独立告警集合出现重复归属"
    assert reduced_ids | independent_ids == all_ids, "告警分区不完备"

    independent.sort(key=lambda item: (item["logical_clock"], item["event_id"]))
    return {
        "suppressed_ids": sorted(suppressed_ids),
        "reduced_representative_ids": sorted(reduced_ids),
        "independent_ids": sorted(independent_ids),
        "independent_alerts": independent,
    }


def _boundaries(event_id, clusters, pair_index):
    best = None
    for cluster in clusters:
        if cluster["member_count"] < 2:
            continue
        for other_id in cluster["members"]:
            record = lookup_pair(pair_index, event_id, other_id)
            if best is None or record["strength"] > best["max_strength"]:
                best = {
                    "nearest_cluster": cluster["final_cluster_id"],
                    "nearest_event": other_id,
                    "max_strength": record["strength"],
                    "pair_evidence": record,
                }
    if best is None:
        return {"note": "无任何多成员簇可比较"}
    return {
        "nearest_cluster": best["nearest_cluster"],
        "nearest_event": best["nearest_event"],
        "max_strength": best["max_strength"],
        "below_merge_threshold": True,
        "pair_evidence": best["pair_evidence"],
    }


def build_summary(events, clusters, root_results, suppression_records,
                  independent_alerts, conflicts, config_module):
    by_id = {event["event_id"]: event for event in events}
    root_by_cluster = {item["cluster_id"]: item for item in root_results}
    before_counts = {}
    after_counts = {}
    cluster_counts = {}
    ambiguity_counts = {}
    root_distribution = {}

    domains = list(config_module.DOMAINS) + [
        "__unattributed__", "__conflict_multi_domain__",
        "shared:base", "shared:shared"]
    for domain in domains:
        before_counts[domain] = 0
        after_counts[domain] = 0
        cluster_counts[domain] = 0
        ambiguity_counts[domain] = 0
        root_distribution[domain] = {}

    suppressed_ids = {item["suppressed_event_id"] for item in suppression_records}

    for event in events:
        domain = primary_domain(event)
        before_counts[domain] = before_counts.get(domain, 0) + 1
        if event["event_id"] not in suppressed_ids:
            after_counts[domain] = after_counts.get(domain, 0) + 1

    for cluster in clusters:
        if cluster["member_count"] < 2:
            continue
        cluster_domains = [
            primary_domain(by_id[member]) for member in cluster["members"]
        ]
        business_domains = [
            domain for domain in cluster_domains
            if not domain.startswith(("__", "shared"))
        ]
        if business_domains:
            primary = Counter(business_domains).most_common(1)[0][0]
        else:
            primary = sorted(cluster_domains)[0]
        cluster_counts[primary] = cluster_counts.get(primary, 0) + 1
        root_info = root_by_cluster[cluster["final_cluster_id"]]
        if root_info["ambiguous"]:
            ambiguity_counts[primary] = ambiguity_counts.get(primary, 0) + 1
        for candidate in root_info["candidates"]:
            service = candidate["service"]
            root_distribution[primary].setdefault(service, 0)
            root_distribution[primary][service] += 1

    independent_count = len(independent_alerts)
    totals = {
        "alerts_before": len(events),
        "alerts_after_reduction": len(events) - len(suppressed_ids),
        "suppressed": len(suppressed_ids),
        "qualified_clusters": sum(1 for c in clusters if c["member_count"] >= 2),
        "singleton_clusters": sum(1 for c in clusters if c["member_count"] == 1),
        "ambiguous_clusters": sum(1 for item in root_results if item["ambiguous"]),
        "independent_alerts": independent_count,
        "conflict_alerts": len(conflicts),
    }

    # 逐项对齐断言：摘要计数必须与明细一致。
    assert sum(before_counts.values()) == totals["alerts_before"]
    assert sum(after_counts.values()) == totals["alerts_after_reduction"]
    assert sum(cluster_counts.values()) == totals["qualified_clusters"]
    assert sum(ambiguity_counts.values()) == totals["ambiguous_clusters"]

    return {
        "domains": list(config_module.DOMAINS),
        "domain_names": config_module.DOMAIN_NAMES,
        "per_domain": {
            domain: {
                "alerts_before": before_counts.get(domain, 0),
                "alerts_after_reduction": after_counts.get(domain, 0),
                "qualified_clusters": cluster_counts.get(domain, 0),
                "ambiguous_clusters": ambiguity_counts.get(domain, 0),
                "root_candidate_distribution": root_distribution.get(domain, {}),
            }
            for domain in list(config_module.DOMAINS)
            + ["__unattributed__", "__conflict_multi_domain__",
               "shared:base", "shared:shared"]
        },
        "totals": totals,
    }
