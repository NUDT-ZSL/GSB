"""簇内根因服务/接口候选排序：沿依赖上游方向并结合告警严重级别。

确定性两级裁决，避免加权分在不同量纲间反复摇摆：
  第一级（证据主类）：簇内真实告警节点（direct_alert）优先于未告警的传播解释节点
      （propagated_upstream），保证根因来自可观测证据；
  第二级（类内排序）：上游深度降序 -> 严重级别降序 -> 最早性降序 -> 覆盖度降序
      -> 服务/接口标识升序。上游深度即“沿依赖边到最近下游告警的跳数”，越深越接近源头。

数值分数仍按声明权重合成，用于在输出中展示候选差距与歧义容差判定；
歧义簇仅在最高分的真实告警候选之间、分差不超过声明容差时标记。
"""

from . import config


def _candidate_services(cluster_events, topo):
    alerted = {event["service"] for event in cluster_events}
    reachable = set()
    for service in alerted:
        reachable.update(topo["upstream"].get(service, []))
    return sorted(alerted), sorted(reachable - alerted), alerted


def _nearest_downstream_alert(service, cluster_events, topo):
    best = None
    for event in cluster_events:
        chain = topo["paths"].get((event["service"], service))
        if not chain:
            continue
        hops = len(chain) - 1
        if best is None or hops < best[0] or (
            hops == best[0] and event["logical_clock"] < best[1]["logical_clock"]
        ):
            best = (hops, event, chain)
    return best


def _upstream_depth(service, cluster_events, topo):
    """候选到簇内任一告警的最短“下游告警 -> 候选”依赖跳数。

    对自身告警的节点，取其他下游告警到它的最短路径；没有下游则为 0。
    """
    distances = []
    for event in cluster_events:
        chain = topo["paths"].get((event["service"], service))
        if chain and len(chain) - 1 > 0:
            distances.append(len(chain) - 1)
    return min(distances) if distances else 0


def rank_root_candidates(cluster, events, topo):
    by_id = {event["event_id"]: event for event in events}
    cluster_events = [by_id[member] for member in cluster["members"]]
    direct_services, propagated_services, _alerted = _candidate_services(
        cluster_events, topo)
    candidate_services = direct_services + propagated_services

    earliest_cluster_clock = min(event["logical_clock"] for event in cluster_events)
    latest_cluster_clock = max(event["logical_clock"] for event in cluster_events)
    clock_span = max(1, latest_cluster_clock - earliest_cluster_clock)
    max_sev = config.SEVERITY_LEVELS["critical"]
    hop_values = []
    for service in candidate_services:
        nearest = _nearest_downstream_alert(service, cluster_events, topo)
        if nearest:
            hop_values.append(nearest[0])
    depth_denominator = max(1, max(hop_values, default=1))

    candidates = []
    for service in candidate_services:
        own_events = [event for event in cluster_events if event["service"] == service]
        # 根因候选以“服务 + 通配接口 *”表示服务级根因，具体接口保留在支撑告警里。
        interface_choices = ["*"]
        nearest = _nearest_downstream_alert(service, cluster_events, topo)
        hops = _upstream_depth(service, cluster_events, topo)
        reachable_alert_ids = [
            event["event_id"] for event in cluster_events
            if topo["paths"].get((event["service"], service))
        ]
        coverage_score = len(reachable_alert_ids) / len(cluster_events)

        for interface in interface_choices:
            supporting = [
                event["event_id"] for event in own_events
                if interface == "*" or event["interface"] == interface
            ]
            if own_events:
                scoped = [
                    event for event in own_events
                    if interface == "*" or event["interface"] == interface
                ]
                anchor = max(scoped, key=lambda item: item["severity_value"])
                severity_score = anchor["severity_value"] / max_sev
                earliest = min(event["logical_clock"] for event in scoped)
                propagation = 1.0
                kind = "direct_alert"
                evidence_class = 0
            else:
                anchor = nearest[1]
                propagation = 0.85 ** hops
                severity_score = (anchor["severity_value"] / max_sev) * propagation
                earliest = anchor["logical_clock"]
                kind = "propagated_upstream"
                evidence_class = 1

            early_score = 1.0 - (earliest - earliest_cluster_clock) / clock_span
            depth_score = hops / depth_denominator
            upstream_score = 1.0 if kind == "propagated_upstream" else (
                1.0 if hops > 0 else 0.5)
            score = (
                config.ROOT_W_UPSTREAM * upstream_score
                + config.ROOT_W_SEVERITY * severity_score
                + config.ROOT_W_EARLY * early_score
                + config.ROOT_W_DEPTH * (0.5 * coverage_score + 0.5 * depth_score)
            )
            score = round(min(1.0, max(0.0, score)), 6)

            paths = []
            for event in sorted(cluster_events, key=lambda item: item["event_id"]):
                chain = topo["paths"].get((event["service"], service))
                if chain and len(chain) > 1:
                    paths.append(chain)

            candidates.append({
                "service": service,
                "interface": interface,
                "score": score,
                "evidence_class": evidence_class,
                "sort_key": [
                    evidence_class, -hops, -round(severity_score, 6), -round(early_score, 6),
                    -round(coverage_score, 6),
                    service, interface,
                ],
                "score_breakdown": {
                    "upstream": round(upstream_score, 6),
                    "coverage": round(coverage_score, 6),
                    "severity": round(severity_score, 6),
                    "earliness": round(early_score, 6),
                    "depth": round(depth_score, 6),
                    "propagation": round(propagation, 6),
                    "weights": config.root_weights(),
                },
                "upstream_depth": hops,
                "supporting_alert_ids": supporting,
                "anchor_alert": anchor["event_id"],
                "dependency_paths": paths,
                "ranking_basis": kind,
            })

    candidates.sort(key=lambda item: item["sort_key"])
    direct_candidates = [item for item in candidates if item["evidence_class"] == 0]
    top_pool = direct_candidates if direct_candidates else candidates
    top_depth = top_pool[0]["upstream_depth"] if top_pool else 0
    depth_pool = [item for item in top_pool if item["upstream_depth"] == top_depth]
    leader = depth_pool[0]
    top_score = leader["score"] if depth_pool else 0.0
    leader_breakdown = leader["score_breakdown"]
    tied = []
    for item in depth_pool:
        breakdown = item["score_breakdown"]
        same_evidence = (
            item["upstream_depth"] == leader["upstream_depth"]
            and abs(breakdown["severity"] - leader_breakdown["severity"]) < 1e-9
            and abs(breakdown["earliness"] - leader_breakdown["earliness"]) < 1e-9
        )
        within_tolerance = top_score - item["score"] <= config.AMBIGUITY_TOLERANCE
        if same_evidence and within_tolerance:
            tied.append([item["service"], item["interface"]])
    ambiguous = len(tied) > 1
    return {
        "cluster_id": cluster["final_cluster_id"],
        "candidates": candidates,
        "ambiguous": ambiguous,
        "ambiguity_tolerance": config.AMBIGUITY_TOLERANCE,
        "ambiguity_tie": tied if ambiguous else [],
        "selection_rule": (
            "不强行指定唯一根因，保留歧义候选集合" if ambiguous else "取排序首位候选为首要根因"
        ),
    }
