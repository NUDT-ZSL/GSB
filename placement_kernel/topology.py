from __future__ import annotations

from collections import defaultdict
from typing import Any

from .matching import labels_match_selector, node_matches_scope


PRIMARY_TOPOLOGY_KEY = "topology.kubernetes.io/zone"


def rule_matches_pod(rule: dict[str, Any], pod: dict[str, Any]) -> bool:
    selector = rule.get("selector") or {}
    match_labels = selector.get("match_labels") or {}
    if not match_labels and not selector.get("match_expressions"):
        return True
    return labels_match_selector(pod.get("labels") or {}, selector)


def scope_nodes(nodes: list[dict[str, Any]], rule: dict[str, Any]) -> list[dict[str, Any]]:
    scope = rule.get("scope") or {"pool_ids": [], "selector": {"match_labels": {}, "match_expressions": []}}
    return [node for node in nodes if node_matches_scope(node, scope)]


def rule_domain_index(
    nodes: list[dict[str, Any]], rule: dict[str, Any], declaration: dict[str, Any] | None = None
) -> dict[str, Any]:
    key = rule["topology_key"]
    scoped = scope_nodes(nodes, rule)
    if declaration is not None:
        declaration_scope = declaration.get("node_scope") or {"pool_ids": [], "selector": {"match_labels": {}, "match_expressions": []}}
        scoped = [node for node in scoped if node_matches_scope(node, declaration_scope)]
    domain_nodes: dict[str, list[str]] = defaultdict(list)
    for node in scoped:
        labels = node.get("labels") or {}
        if key in labels:
            domain = str(labels[key])
            domain_nodes[domain].append(node["node_id"])
    domains = sorted(domain_nodes)
    return {"topology_key": key, "domains": domains, "domain_nodes": dict(domain_nodes), "scope_node_ids": [node["node_id"] for node in scoped]}


def domain_for_node(node: dict[str, Any], topology_key: str) -> str | None:
    value = (node.get("labels") or {}).get(topology_key)
    return None if value is None else str(value)


def skew_from_counts(counts: dict[str, int], domains: list[str]) -> int:
    if not domains:
        return 0
    values = [int(counts.get(domain, 0)) for domain in domains]
    return max(values) - min(values)


def build_rule_metrics(
    declaration: dict[str, Any],
    pods: list[dict[str, Any]],
    assignments: dict[str, str],
    nodes_by_id: dict[str, dict[str, Any]],
    domain_indexes: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    metrics = []
    for rule in declaration.get("rules", []):
        if domain_indexes is not None and rule["rule_id"] in domain_indexes:
            index = domain_indexes[rule["rule_id"]]
        else:
            index = rule_domain_index(list(nodes_by_id.values()), rule, declaration)
        domains = index["domains"]
        counts = {domain: 0 for domain in domains}
        matching_pods = [pod for pod in pods if rule_matches_pod(rule, pod)]
        placed_matching_pod_count = 0
        for pod in matching_pods:
            node_id = assignments.get(pod["pod_id"])
            if node_id is None:
                continue
            placed_matching_pod_count += 1
            domain = domain_for_node(nodes_by_id[node_id], rule["topology_key"])
            if domain is None:
                domain = f"<missing:{rule['topology_key']}>"
                counts.setdefault(domain, 0)
            counts[domain] = counts.get(domain, 0) + 1
        actual_skew = skew_from_counts(counts, domains or list(counts))
        occupied_domains = sum(1 for domain in domains if counts.get(domain, 0) > 0)
        limit = int(rule["max_skew"])
        min_domains = int(rule.get("min_domains") or 1)
        hard_ok = actual_skew <= limit and occupied_domains >= min_domains
        degraded = rule["policy"] == "soft" and (actual_skew > limit or occupied_domains < min_domains)
        overflow_domains = []
        if actual_skew > limit and domains:
            minimum_count = min(counts.get(domain, 0) for domain in domains)
            overflow_threshold = minimum_count + limit
            overflow_domains = [domain for domain in domains if counts.get(domain, 0) > overflow_threshold]
        metrics.append({
            "rule_id": rule["rule_id"],
            "topology_key": rule["topology_key"],
            "policy": rule["policy"],
            "max_skew": limit,
            "min_domains": min_domains,
            "domains": domains,
            "domain_count": len(domains),
            "counts": {domain: counts.get(domain, 0) for domain in domains},
            "occupied_domain_count": occupied_domains,
            "actual_max_skew": actual_skew,
            "satisfied": hard_ok if rule["policy"] == "hard" else actual_skew <= limit and occupied_domains >= min_domains,
            "hard_satisfied": actual_skew <= limit and occupied_domains >= min_domains,
            "degraded": degraded,
            "overflow_domains": overflow_domains,
            "matching_pod_count": len(matching_pods),
            "placed_matching_pod_count": placed_matching_pod_count,
        })
    return metrics


def _candidate_order(pod: dict[str, Any], node_ids: list[str], nodes_by_id: dict[str, dict[str, Any]]) -> list[str]:
    def score(node_id: str) -> tuple[Any, ...]:
        node = nodes_by_id[node_id]
        capacity = node.get("capacity") or {"cpu_milli": 0, "memory_mib": 0}
        return (
            -int(node.get("labels", {}).get("zone", "") == ""),
            int(capacity.get("cpu_milli", 0)),
            int(capacity.get("memory_mib", 0)),
            node_id,
        )
    return sorted(node_ids, key=score)


def find_hard_assignment(
    declaration: dict[str, Any],
    pods: list[dict[str, Any]],
    nodes_by_id: dict[str, dict[str, Any]],
    candidate_ids_by_pod: dict[str, list[str]],
    *,
    initial_added: dict[str, dict[str, int]] | None = None,
    max_visited: int = 200000,
    check_resources: bool = True,
) -> tuple[dict[str, str] | None, dict[str, Any]]:
    hard_rules = [rule for rule in declaration.get("rules", []) if rule["policy"] == "hard"]
    domain_indexes = {
        rule["rule_id"]: rule_domain_index(list(nodes_by_id.values()), rule, declaration)
        for rule in hard_rules
    }
    counts: dict[str, dict[str, int]] = {
        rule["rule_id"]: {domain: 0 for domain in domain_indexes[rule["rule_id"]]["domains"]}
        for rule in hard_rules
    }
    added = {
        node_id: {"cpu_milli": int(resources.get("cpu_milli", 0)), "memory_mib": int(resources.get("memory_mib", 0))}
        for node_id, resources in (initial_added or {}).items()
    }
    assignments: dict[str, str] = {}
    visited = 0
    exhausted = False

    ordered_pods = sorted(
        pods,
        key=lambda pod: (len(candidate_ids_by_pod.get(pod["pod_id"], [])), -int((pod.get("resource_requests") or {}).get("cpu_milli", 0)), pod["pod_id"]),
    )

    def resource_fits(pod: dict[str, Any], node_id: str) -> bool:
        if not check_resources:
            return True
        node = nodes_by_id[node_id]
        free = node.get("free") or {"cpu_milli": 0, "memory_mib": 0}
        current = added.get(node_id, {"cpu_milli": 0, "memory_mib": 0})
        request = pod.get("resource_requests") or {"cpu_milli": 0, "memory_mib": 0}
        return (
            current["cpu_milli"] + int(request.get("cpu_milli", 0)) <= int(free.get("cpu_milli", 0))
            and current["memory_mib"] + int(request.get("memory_mib", 0)) <= int(free.get("memory_mib", 0))
        )

    def prefix_valid(pod: dict[str, Any], node: dict[str, Any]) -> bool:
        for rule in hard_rules:
            if not rule_matches_pod(rule, pod):
                continue
            index = domain_indexes[rule["rule_id"]]
            domain = domain_for_node(node, rule["topology_key"])
            if domain is None or domain not in counts[rule["rule_id"]]:
                return False
            current_counts = counts[rule["rule_id"]]
            if skew_from_counts(current_counts, index["domains"]) > int(rule["max_skew"]):
                return False
            occupied = sum(1 for domain_name in index["domains"] if current_counts.get(domain_name, 0) > 0)
            if occupied > len(index["domains"]):
                return False
        return True

    def dfs(position: int) -> bool:
        nonlocal visited, exhausted
        visited += 1
        if visited > max_visited:
            exhausted = True
            return False
        if position == len(ordered_pods):
            for rule in hard_rules:
                index = domain_indexes[rule["rule_id"]]
                current_counts = counts[rule["rule_id"]]
                if skew_from_counts(current_counts, index["domains"]) > int(rule["max_skew"]):
                    return False
                occupied = sum(1 for domain_name in index["domains"] if current_counts.get(domain_name, 0) > 0)
                if occupied < int(rule.get("min_domains") or 1):
                    return False
            return True
        pod = ordered_pods[position]
        candidates = _candidate_order(pod, candidate_ids_by_pod.get(pod["pod_id"], []), nodes_by_id)
        for node_id in candidates:
            if not resource_fits(pod, node_id):
                continue
            node = nodes_by_id[node_id]
            updates: list[tuple[str, str]] = []
            for rule in hard_rules:
                if not rule_matches_pod(rule, pod):
                    continue
                domain = domain_for_node(node, rule["topology_key"])
                if domain is None:
                    continue
                current = counts[rule["rule_id"]]
                current[domain] = current.get(domain, 0) + 1
                updates.append((rule["rule_id"], domain))
            if not prefix_valid(pod, node):
                for rule_id, domain in reversed(updates):
                    counts[rule_id][domain] -= 1
                continue
            request = pod.get("resource_requests") or {"cpu_milli": 0, "memory_mib": 0}
            current_added = added.setdefault(node_id, {"cpu_milli": 0, "memory_mib": 0})
            current_added["cpu_milli"] += int(request.get("cpu_milli", 0))
            current_added["memory_mib"] += int(request.get("memory_mib", 0))
            assignments[pod["pod_id"]] = node_id
            if dfs(position + 1):
                return True
            del assignments[pod["pod_id"]]
            current_added["cpu_milli"] -= int(request.get("cpu_milli", 0))
            current_added["memory_mib"] -= int(request.get("memory_mib", 0))
            for rule_id, domain in reversed(updates):
                counts[rule_id][domain] -= 1
        return False

    success = dfs(0)
    diagnostic = {"visited": visited, "search_exhausted": exhausted, "hard_rule_ids": [rule["rule_id"] for rule in hard_rules]}
    if success:
        return dict(assignments), diagnostic
    return None, diagnostic
