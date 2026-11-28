"""重复告警与衍生告警裁决；跨业务域且无依赖边的告警对硬性禁止抑制。"""

from .normalize import primary_domain
from .topology import directed_path


def _domain_of(event):
    return primary_domain(event)


def adjudicate(clusters, events, topo, policy):
    by_id = {event["event_id"]: event for event in events}
    windows = policy["suppression_windows"]
    suppression_records = []
    guard_rejections = []
    suppressed_ids = set()

    # 硬护栏审计：所有跨主业务域且双向均无有向依赖边的告警对。
    ordered = sorted(by_id)
    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            ev_a, ev_b = by_id[ordered[i]], by_id[ordered[j]]
            domain_a, domain_b = _domain_of(ev_a), _domain_of(ev_b)
            if domain_a == domain_b or domain_a.startswith(("__", "shared")) \
                    or domain_b.startswith(("__", "shared")):
                continue
            path_ab = directed_path(topo, ev_a["service"], ev_b["service"])
            path_ba = directed_path(topo, ev_b["service"], ev_a["service"])
            if not path_ab and not path_ba:
                guard_rejections.append({
                    "pair": sorted([ev_a["event_id"], ev_b["event_id"]]),
                    "domains": [domain_a, domain_b],
                    "reason": "cross_domain_without_dependency_edge",
                    "decision": "not_suppressed",
                    "hard_guard": policy["hard_guard"],
                })

    for cluster in clusters:
        if cluster["member_count"] < 2:
            continue
        members = cluster["members"]
        # 规则一：同服务同接口 + 同业务域 + 声明窗口内的重复告警。
        groups = {}
        for event_id in members:
            event = by_id[event_id]
            groups.setdefault((event["service"], event["interface"]), []).append(event)
        for key, group in groups.items():
            group.sort(key=lambda item: (item["logical_clock"], item["event_id"]))
            anchor = group[0]
            anchor_domain = _domain_of(anchor)
            window = windows.get(anchor_domain)
            for event in group[1:]:
                clock_delta = event["logical_clock"] - anchor["logical_clock"]
                same_domain = _domain_of(event) == anchor_domain
                if window is not None and same_domain and 0 <= clock_delta <= window:
                    suppression_records.append({
                        "suppressed_event_id": event["event_id"],
                        "kept_event_id": anchor["event_id"],
                        "cluster_id": cluster["final_cluster_id"],
                        "strategy": "duplicate_window",
                        "domain": anchor_domain,
                        "time_basis": {
                            "suppressed_clock": event["logical_clock"],
                            "kept_clock": anchor["logical_clock"],
                            "clock_delta": clock_delta,
                            "declared_window": window,
                        },
                        "dependency_path": [event["service"], anchor["service"]],
                    })
                    suppressed_ids.add(event["event_id"])

        # 规则二：同簇内沿依赖路径被上游根因告警解释的衍生告警。
        for event_id in members:
            if event_id in suppressed_ids:
                continue
            event = by_id[event_id]
            for upstream_id in members:
                if upstream_id == event_id or upstream_id in suppressed_ids:
                    continue
                upstream_event = by_id[upstream_id]
                path = directed_path(topo, event["service"], upstream_event["service"])
                if not path or len(path) < 2:
                    continue
                clock_delta = event["logical_clock"] - upstream_event["logical_clock"]
                if clock_delta < -1:
                    continue
                suppression_records.append({
                    "suppressed_event_id": event_id,
                    "kept_event_id": upstream_id,
                    "cluster_id": cluster["final_cluster_id"],
                    "strategy": "derived_dependency",
                    "domain": _domain_of(event),
                    "time_basis": {
                        "suppressed_clock": event["logical_clock"],
                        "kept_clock": upstream_event["logical_clock"],
                        "clock_delta": clock_delta,
                    },
                    "dependency_path": path,
                })
                suppressed_ids.add(event_id)
                break

    suppression_records.sort(key=lambda item: (
        item["cluster_id"], item["suppressed_event_id"]))
    guard_rejections.sort(key=lambda item: item["pair"])
    return suppression_records, guard_rejections, suppressed_ids
