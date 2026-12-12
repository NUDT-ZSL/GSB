from __future__ import annotations

from collections import defaultdict
from typing import Any

from .matching import node_matches_scope, pod_node_matches
from .topology import (
    PRIMARY_TOPOLOGY_KEY,
    build_rule_metrics,
    domain_for_node,
    find_hard_assignment,
    rule_domain_index,
    rule_matches_pod,
)
from .utils import canonical_hash


CATEGORY_RESOURCE = "RESOURCE_INSUFFICIENT"
CATEGORY_TAINT = "TAINT_MISMATCH"
CATEGORY_SELECTOR = "NODE_SELECTOR_MISMATCH"
CATEGORY_DOMAIN = "TOPOLOGY_DOMAIN_INSUFFICIENT"
CATEGORY_CONFLICT = "HARD_CONSTRAINT_CONFLICT"
CATEGORY_HARD_RULE = "HARD_RULE_UNSATISFIABLE"
CATEGORY_TOPOLOGY_BLOCKED = "TOPOLOGY_PLACEMENT_BLOCKED"

CATEGORY_LABELS = {
    CATEGORY_RESOURCE: "资源不足",
    CATEGORY_TAINT: "污点不匹配",
    CATEGORY_SELECTOR: "节点选择器不匹配",
    CATEGORY_DOMAIN: "拓扑域不足",
    CATEGORY_CONFLICT: "硬约束互斥",
    CATEGORY_HARD_RULE: "硬规则本身不可满足",
    CATEGORY_TOPOLOGY_BLOCKED: "拓扑分布暂不可放置",
}


def _resource_fits_state(pod: dict[str, Any], node: dict[str, Any], added: dict[str, dict[str, int]]) -> bool:
    request = pod.get("resource_requests") or {"cpu_milli": 0, "memory_mib": 0}
    free = node.get("free") or {"cpu_milli": 0, "memory_mib": 0}
    current = added.get(node["node_id"], {"cpu_milli": 0, "memory_mib": 0})
    return (
        current.get("cpu_milli", 0) + int(request.get("cpu_milli", 0)) <= int(free.get("cpu_milli", 0))
        and current.get("memory_mib", 0) + int(request.get("memory_mib", 0)) <= int(free.get("memory_mib", 0))
    )


def _build_candidate_map(
    pod: dict[str, Any], declaration: dict[str, Any], nodes: list[dict[str, Any]]
) -> tuple[list[str], list[dict[str, Any]]]:
    eligible: list[str] = []
    diagnostics: list[dict[str, Any]] = []
    for node in sorted(nodes, key=lambda item: item["node_id"]):
        matches, taint_failures, reasons = pod_node_matches(pod, node, declaration)
        scope_ok = True
        scope_reasons: list[str] = []
        for rule in declaration.get("rules", []):
            if not node_matches_scope(node, rule.get("scope") or {}):
                scope_ok = False
                scope_reasons.append(f"rule-scope:{rule['rule_id']}")
        node_diagnostic = {
            "node_id": node["node_id"],
            "eligible": bool(matches and scope_ok),
            "reasons": list(reasons) + scope_reasons,
            "taint_failures": taint_failures,
            "free": node.get("free"),
            "capacity": node.get("capacity"),
        }
        diagnostics.append(node_diagnostic)
        if matches and scope_ok:
            eligible.append(node["node_id"])
    return eligible, diagnostics


def _classify_predicate_block(pod: dict[str, Any], diagnostics: list[dict[str, Any]]) -> dict[str, Any]:
    taint_nodes = [item for item in diagnostics if item.get("taint_failures")]
    selector_nodes = [item for item in diagnostics if any(reason in {"node_selector", "node_affinity", "node_pool_scope"} for reason in item.get("reasons", []))]
    if taint_nodes and len(taint_nodes) >= len(diagnostics) * 0.5:
        category = CATEGORY_TAINT
        reason = "候选节点的污点均不被 Pod 或声明容忍列表覆盖"
        evidence = {
            "blocker": "taint",
            "nodes": [
                {"node_id": item["node_id"], "taint_failures": item["taint_failures"]}
                for item in taint_nodes[:20]
            ],
            "tolerations": pod.get("tolerations") or [],
        }
    elif selector_nodes:
        category = CATEGORY_SELECTOR
        reason = "节点标签、节点池范围或亲和性选择条件没有匹配节点"
        evidence = {"blocker": "node_selector", "nodes": [item["node_id"] for item in selector_nodes[:20]]}
    else:
        category = CATEGORY_TAINT if taint_nodes else CATEGORY_SELECTOR
        reason = "没有通过污点、标签或节点池选择的节点"
        evidence = {"blocker": "predicate", "diagnostics": diagnostics[:20]}
    return {"category": category, "category_label": CATEGORY_LABELS[category], "reason": reason, "evidence": evidence}


def _topology_candidate_score(
    pod: dict[str, Any], node: dict[str, Any], declaration: dict[str, Any],
    domain_indexes: dict[str, dict[str, Any]], counts: dict[tuple[str, str, str], int],
    declaration_key: str, added: dict[str, dict[str, int]],
) -> tuple[Any, ...] | None:
    hard_costs: list[tuple[int, int]] = []
    soft_costs: list[tuple[int, int]] = []
    for rule in declaration.get("rules", []):
        if not rule_matches_pod(rule, pod):
            continue
        index = domain_indexes[rule["rule_id"]]
        domain = domain_for_node(node, rule["topology_key"])
        if domain is None or domain not in index["domains"]:
            if rule["policy"] == "hard":
                return None
            domain = f"<missing:{rule['topology_key']}>"
        domains = index["domains"] if domain in index["domains"] else list(index["domains"]) + [domain]
        values = [counts[(declaration_key, rule["rule_id"], domain_name)] + (1 if domain_name == domain else 0) for domain_name in domains]
        skew = max(values) - min(values)
        square_sum = sum(value * value for value in values)
        if rule["policy"] == "hard":
            if skew > int(rule["max_skew"]):
                return None
            hard_costs.append((skew, square_sum))
        else:
            soft_costs.append((skew, square_sum))
    request = pod.get("resource_requests") or {"cpu_milli": 0, "memory_mib": 0}
    free = node.get("free") or {"cpu_milli": 0, "memory_mib": 0}
    current = added.get(node["node_id"], {"cpu_milli": 0, "memory_mib": 0})
    residual_cpu = max(0, int(free.get("cpu_milli", 0)) - current.get("cpu_milli", 0) - int(request.get("cpu_milli", 0)))
    residual_memory = max(0, int(free.get("memory_mib", 0)) - current.get("memory_mib", 0) - int(request.get("memory_mib", 0)))
    capacity_cpu = max(1, int(node.get("capacity", {}).get("cpu_milli", 1)))
    capacity_memory = max(1, int(node.get("capacity", {}).get("memory_mib", 1)))
    resource_cost = residual_cpu / capacity_cpu + residual_memory / capacity_memory
    return (
        max((item[0] for item in hard_costs), default=-1),
        sum(item[1] for item in hard_costs),
        max((item[0] for item in soft_costs), default=-1),
        sum(item[1] for item in soft_costs),
        resource_cost,
        node["node_id"],
    )


def _greedy_place_group(
    declaration: dict[str, Any],
    pods: list[dict[str, Any]],
    candidate_map: dict[str, list[str]],
    diagnostics_map: dict[str, list[dict[str, Any]]],
    nodes_by_id: dict[str, dict[str, Any]],
    added: dict[str, dict[str, int]],
    counts: dict[tuple[str, str, str], int],
    assignments: dict[str, str],
    blocked_by_pod: dict[str, dict[str, Any]],
) -> None:
    ordered_pods = sorted(
        pods,
        key=lambda pod: (
            len(candidate_map.get(pod["pod_id"], [])),
            -int((pod.get("resource_requests") or {}).get("cpu_milli", 0)),
            pod["pod_id"],
        ),
    )
    domain_indexes = {
        rule["rule_id"]: rule_domain_index(list(nodes_by_id.values()), rule, declaration)
        for rule in declaration.get("rules", [])
    }
    for pod in ordered_pods:
        pod_id = pod["pod_id"]
        best_node: str | None = None
        best_score: tuple[Any, ...] | None = None
        resource_rejections: list[dict[str, Any]] = []
        topology_rejections = 0
        for node_id in candidate_map.get(pod_id, []):
            node = nodes_by_id[node_id]
            if not _resource_fits_state(pod, node, added):
                request = pod.get("resource_requests") or {}
                free = node.get("free") or {}
                current = added.get(node_id, {})
                resource_rejections.append({
                    "node_id": node_id,
                    "request": request,
                    "free": free,
                    "already_allocated": current,
                })
                continue
            score = _topology_candidate_score(pod, node, declaration, domain_indexes, counts, declaration["key"], added)
            if score is None:
                topology_rejections += 1
                continue
            if best_score is None or score < best_score:
                best_score = score
                best_node = node_id
        if best_node is None:
            if resource_rejections and len(resource_rejections) == len(candidate_map.get(pod_id, [])):
                category = CATEGORY_RESOURCE
                reason = "候选拓扑范围内所有通过污点和选择器的节点均不足以容纳 Pod 资源请求"
                candidate_domains = sorted({
                    domain_for_node(nodes_by_id[node_id], PRIMARY_TOPOLOGY_KEY)
                    for node_id in candidate_map.get(pod_id, [])
                    if domain_for_node(nodes_by_id[node_id], PRIMARY_TOPOLOGY_KEY)
                })
                evidence = {
                    "blocker": "resource",
                    "candidate_topology_key": PRIMARY_TOPOLOGY_KEY,
                    "candidate_topology_domains": candidate_domains,
                    "request": pod.get("resource_requests"),
                    "node_resource_checks": resource_rejections[:30],
                }
            elif topology_rejections:
                category = CATEGORY_TOPOLOGY_BLOCKED
                reason = "当前已放置分布下，没有候选节点能保持硬拓扑偏斜上限"
                evidence = {"blocker": "topology", "topology_rejected_nodes": topology_rejections}
            else:
                category = CATEGORY_SELECTOR
                reason = "没有可用候选节点"
                evidence = {"blocker": "no_candidate", "diagnostics": diagnostics_map.get(pod_id, [])[:20]}
            blocked_by_pod[pod_id] = {
                "category": category,
                "category_label": CATEGORY_LABELS[category],
                "reason": reason,
                "evidence": evidence,
            }
            continue

        assignments[pod_id] = best_node
        request = pod.get("resource_requests") or {"cpu_milli": 0, "memory_mib": 0}
        current_added = added.setdefault(best_node, {"cpu_milli": 0, "memory_mib": 0})
        current_added["cpu_milli"] += int(request.get("cpu_milli", 0))
        current_added["memory_mib"] += int(request.get("memory_mib", 0))
        node = nodes_by_id[best_node]
        for rule in declaration.get("rules", []):
            if not rule_matches_pod(rule, pod):
                continue
            domain = domain_for_node(node, rule["topology_key"]) or f"<missing:{rule['topology_key']}>"
            counts[(declaration["key"], rule["rule_id"], domain)] += 1


def _soft_cost(metrics: list[dict[str, Any]]) -> int:
    total = 0
    for metric in metrics:
        if metric["policy"] != "soft":
            continue
        total += int(metric["actual_max_skew"]) * 10000
        total += sum(int(value) * int(value) for value in metric["counts"].values())
    return total


def _optimize_soft_balance(
    declaration: dict[str, Any],
    pods: list[dict[str, Any]],
    candidate_map: dict[str, list[str]],
    nodes_by_id: dict[str, dict[str, Any]],
    added: dict[str, dict[str, int]],
    assignments: dict[str, str],
) -> None:
    if not any(rule["policy"] == "soft" for rule in declaration.get("rules", [])):
        return
    domain_indexes = {
        rule["rule_id"]: rule_domain_index(list(nodes_by_id.values()), rule, declaration)
        for rule in declaration.get("rules", [])
    }
    for _ in range(6):
        improved = False
        current_metrics = build_rule_metrics(declaration, pods, assignments, nodes_by_id, domain_indexes)
        current_cost = _soft_cost(current_metrics)
        for pod in sorted(pods, key=lambda item: item["pod_id"]):
            pod_id = pod["pod_id"]
            current_node_id = assignments.get(pod_id)
            if current_node_id is None:
                continue
            request = pod.get("resource_requests") or {"cpu_milli": 0, "memory_mib": 0}
            for target_node_id in sorted(candidate_map.get(pod_id, [])):
                if target_node_id == current_node_id:
                    continue
                target_node = nodes_by_id[target_node_id]
                target_current = added.setdefault(target_node_id, {"cpu_milli": 0, "memory_mib": 0})
                target_free = target_node.get("free") or {}
                if (
                    target_current.get("cpu_milli", 0) + int(request.get("cpu_milli", 0)) > int(target_free.get("cpu_milli", 0))
                    or target_current.get("memory_mib", 0) + int(request.get("memory_mib", 0)) > int(target_free.get("memory_mib", 0))
                ):
                    continue
                source_added = added.setdefault(current_node_id, {"cpu_milli": 0, "memory_mib": 0})
                assignments[pod_id] = target_node_id
                source_added["cpu_milli"] -= int(request.get("cpu_milli", 0))
                source_added["memory_mib"] -= int(request.get("memory_mib", 0))
                target_current["cpu_milli"] += int(request.get("cpu_milli", 0))
                target_current["memory_mib"] += int(request.get("memory_mib", 0))
                metrics = build_rule_metrics(declaration, pods, assignments, nodes_by_id, domain_indexes)
                hard_ok = all(metric["hard_satisfied"] for metric in metrics if metric["policy"] == "hard")
                new_cost = _soft_cost(metrics)
                if hard_ok and new_cost < current_cost:
                    current_node_id = target_node_id
                    current_cost = new_cost
                    improved = True
                else:
                    assignments[pod_id] = current_node_id
                    target_current["cpu_milli"] -= int(request.get("cpu_milli", 0))
                    target_current["memory_mib"] -= int(request.get("memory_mib", 0))
                    source_added["cpu_milli"] += int(request.get("cpu_milli", 0))
                    source_added["memory_mib"] += int(request.get("memory_mib", 0))
        if not improved:
            break


def evaluate_dataset(dataset: Any) -> dict[str, Any]:
    nodes = dataset.nodes
    declarations = dataset.declarations
    pods = dataset.pods
    nodes_by_id = {node["node_id"]: node for node in nodes}
    added: dict[str, dict[str, int]] = {
        node["node_id"]: {"cpu_milli": 0, "memory_mib": 0} for node in nodes
    }
    counts: dict[tuple[str, str, str], int] = defaultdict(int)
    assignments: dict[str, str] = {}
    blocked_by_pod: dict[str, dict[str, Any]] = {}
    declaration_results: list[dict[str, Any]] = []

    for declaration in declarations:
        key = declaration["key"]
        group_pods = [pod for pod in pods if pod["declaration_key"] == key]
        candidate_map: dict[str, list[str]] = {}
        diagnostics_map: dict[str, list[dict[str, Any]]] = {}
        active_pods: list[dict[str, Any]] = []
        for pod in group_pods:
            eligible, diagnostics = _build_candidate_map(pod, declaration, nodes)
            candidate_map[pod["pod_id"]] = eligible
            diagnostics_map[pod["pod_id"]] = diagnostics
            if not eligible:
                in_scope_diagnostics = [
                    diagnostic
                    for diagnostic in diagnostics
                    if node_matches_scope(nodes_by_id[diagnostic["node_id"]], declaration.get("node_scope") or {})
                    and all(
                        node_matches_scope(nodes_by_id[diagnostic["node_id"]], rule.get("scope") or {})
                        for rule in declaration.get("rules", [])
                    )
                ]
                blocked_by_pod[pod["pod_id"]] = _classify_predicate_block(pod, in_scope_diagnostics or diagnostics)
            else:
                active_pods.append(pod)

        domain_issues: list[dict[str, Any]] = []
        for rule in declaration.get("rules", []):
            if rule["policy"] != "hard":
                continue
            index = rule_domain_index(nodes, rule, declaration)
            required_domains = int(rule.get("min_domains") or 1)
            if len(index["domains"]) < required_domains:
                domain_issues.append({
                    "rule_id": rule["rule_id"],
                    "topology_key": rule["topology_key"],
                    "available_domains": index["domains"],
                    "available_domain_count": len(index["domains"]),
                    "required_domain_count": required_domains,
                })

        topo_assignment, topo_diagnostic = find_hard_assignment(
            declaration, active_pods, nodes_by_id, candidate_map,
            check_resources=False, max_visited=120000,
        )
        conflicts: list[dict[str, Any]] = []
        hard_unsatisfiable = False
        if domain_issues:
            hard_unsatisfiable = True
            conflicts.append({
                "conflict_type": "INSUFFICIENT_TOPOLOGY_DOMAINS",
                "rule_ids": [item["rule_id"] for item in domain_issues],
                "message": "可用拓扑域数量不满足硬规则的 minDomains/requiredDomains",
                "details": domain_issues,
            })
            primary_issue = domain_issues[0]
            for pod in group_pods:
                blocked_by_pod[pod["pod_id"]] = {
                    "category": CATEGORY_DOMAIN,
                    "category_label": CATEGORY_LABELS[CATEGORY_DOMAIN],
                    "reason": f"拓扑键 {primary_issue['topology_key']} 只有 {primary_issue['available_domain_count']} 个可用域，少于规则要求的 {primary_issue['required_domain_count']} 个",
                    "evidence": {"details": domain_issues},
                }
        elif topo_assignment is None and active_pods:
            hard_unsatisfiable = True
            hard_rule_ids = topo_diagnostic.get("hard_rule_ids", [rule["rule_id"] for rule in declaration.get("rules", []) if rule["policy"] == "hard"])
            category = CATEGORY_CONFLICT if len(hard_rule_ids) >= 2 else CATEGORY_HARD_RULE
            conflict = {
                "conflict_type": "JOINT_HARD_CONSTRAINTS_UNSATISFIABLE",
                "rule_ids": hard_rule_ids,
                "message": "多条硬拓扑规则在节点标签组合与偏斜上限下不存在联合放置域分配",
                "search_diagnostic": topo_diagnostic,
            }
            conflicts.append(conflict)
            for pod in group_pods:
                blocked_by_pod[pod["pod_id"]] = {
                    "category": category,
                    "category_label": CATEGORY_LABELS[category],
                    "reason": "声明的硬拓扑约束集合在给定节点池上无可行域",
                    "evidence": {
                        "conflict": conflict,
                        "candidate_node_counts": {pod_id: len(candidate_map.get(pod_id, [])) for pod_id in [pod["pod_id"]]},
                    },
                }

        if not hard_unsatisfiable and active_pods:
            _greedy_place_group(
                declaration, active_pods, candidate_map, diagnostics_map,
                nodes_by_id, added, counts, assignments, blocked_by_pod,
            )
            _optimize_soft_balance(
                declaration, active_pods, candidate_map, nodes_by_id, added, assignments,
            )

        metrics = build_rule_metrics(declaration, group_pods, assignments, nodes_by_id)
        degradations = _build_degradation_list(declaration, group_pods, metrics, assignments, nodes_by_id)
        for degradation in degradations:
            degradation.setdefault("declaration_key", key)

        placed_count = sum(1 for pod in group_pods if pod["pod_id"] in assignments)
        hard_violation_count = sum(
            1
            for metric in metrics
            if metric["policy"] == "hard"
            and int(metric.get("placed_matching_pod_count", 0)) > 0
            and not metric["hard_satisfied"]
        )
        if hard_unsatisfiable:
            status = "hard_unsatisfiable"
            hard_satisfiable = False
        elif hard_violation_count == 0 and placed_count == len(group_pods):
            status = "fully_placed"
            hard_satisfiable = True
        elif hard_violation_count == 0:
            status = "partial_queued"
            hard_satisfiable = True
        else:
            status = "hard_violation"
            hard_satisfiable = False

        declaration_results.append({
            "declaration_key": key,
            "declaration_ids": declaration.get("declaration_ids", []),
            "workload_id": declaration.get("workload_id"),
            "version": declaration.get("version"),
            "version_label": declaration.get("version_label"),
            "source_count": declaration.get("source_count", 1),
            "declared_replica_count": declaration.get("replicas", 0),
            "pod_count": len(group_pods),
            "placed_count": placed_count,
            "unplaced_count": len(group_pods) - placed_count,
            "status": status,
            "satisfiable": hard_satisfiable and hard_violation_count == 0,
            "hard_constraints_satisfiable": hard_satisfiable,
            "hard_violation_count": hard_violation_count,
            "topology_metrics": metrics,
            "soft_max_skew": max((metric["actual_max_skew"] for metric in metrics if metric["policy"] == "soft"), default=0),
            "hard_max_skew": max((metric["actual_max_skew"] for metric in metrics if metric["policy"] == "hard"), default=0),
            "degradations": degradations,
            "degradation_count": len(degradations),
            "conflicts": conflicts,
            "rules": [
                {
                    "rule_id": rule["rule_id"],
                    "topology_key": rule["topology_key"],
                    "max_skew": rule["max_skew"],
                    "policy": rule["policy"],
                    "min_domains": rule.get("min_domains", 1),
                }
                for rule in declaration.get("rules", [])
            ],
        })

    pod_results: list[dict[str, Any]] = []
    for pod in pods:
        pod_id = pod["pod_id"]
        declaration = next(item for item in declarations if item["key"] == pod["declaration_key"])
        node_id = assignments.get(pod_id)
        blocked = blocked_by_pod.get(pod_id)
        topology_domains: dict[str, str | None] = {}
        pool_id = None
        node_label_map: dict[str, str] = {}
        if node_id is not None:
            node = nodes_by_id[node_id]
            pool_id = node.get("pool_id")
            node_label_map = dict(node.get("labels") or {})
            for rule in declaration.get("rules", []):
                topology_domains[rule["topology_key"]] = domain_for_node(node, rule["topology_key"])
        primary_domain = topology_domains.get(PRIMARY_TOPOLOGY_KEY)
        if primary_domain is None:
            primary_domain = next((value for value in topology_domains.values() if value), None)

        if node_id is not None:
            status = "placed"
        elif blocked and blocked["category"] in {CATEGORY_DOMAIN, CATEGORY_CONFLICT, CATEGORY_HARD_RULE}:
            status = "unplaceable"
        else:
            status = "queued"

        soft_rule_ids = [
            item["rule_id"]
            for result in declaration_results
            if result["declaration_key"] == declaration["key"]
            for item in result["degradations"]
            if item["pod_id"] == pod_id
        ]
        pod_results.append({
            "pod_id": pod_id,
            "declaration_key": declaration["key"],
            "declaration_ids": declaration.get("declaration_ids", []),
            "workload_id": declaration.get("workload_id"),
            "version": declaration.get("version"),
            "status": status,
            "node_id": node_id,
            "pool_id": pool_id,
            "topology_domain": primary_domain,
            "topology_domains": topology_domains,
            "node_labels": node_label_map,
            "decision": "PLACED" if node_id is not None else ("UNPLACEABLE" if status == "unplaceable" else "QUEUED"),
            "attribution_category": blocked["category"] if blocked else None,
            "attribution_category_label": blocked["category_label"] if blocked else None,
            "attribution_reason": blocked["reason"] if blocked else None,
            "attribution_evidence": blocked["evidence"] if blocked else None,
            "soft_degradation_rule_ids": sorted(set(soft_rule_ids)),
            "resource_requests": pod.get("resource_requests"),
        })

    attributions = []
    for pod in pods:
        blocked = blocked_by_pod.get(pod["pod_id"])
        if not blocked:
            continue
        attributions.append({
            "attribution_id": f"ATTR-{pod['pod_id']}",
            "pod_id": pod["pod_id"],
            "declaration_key": pod["declaration_key"],
            "category": blocked["category"],
            "category_label": blocked["category_label"],
            "reason": blocked["reason"],
            "evidence": blocked["evidence"],
        })

    placed_count = sum(1 for item in pod_results if item["status"] == "placed")
    queued_count = sum(1 for item in pod_results if item["status"] == "queued")
    unplaceable_count = sum(1 for item in pod_results if item["status"] == "unplaceable")
    hard_violation_count = sum(item["hard_violation_count"] for item in declaration_results)
    result = {
        "schema_version": "1.0",
        "batch_key": None,
        "counts": {
            "nodes": len(nodes),
            "declarations": len(declarations),
            "pods": len(pods),
            "placed": placed_count,
            "queued": queued_count,
            "unplaceable": unplaceable_count,
            "attributions": len(attributions),
            "hard_violations": hard_violation_count,
            "degradation_entries": sum(item["degradation_count"] for item in declaration_results),
        },
        "declarations": declaration_results,
        "pods": pod_results,
        "attributions": attributions,
    }
    result["batch_key"] = canonical_hash(
        {"nodes": nodes, "declarations": declarations, "pods": pods}
    )
    return result


def _build_degradation_list(
    declaration: dict[str, Any],
    pods: list[dict[str, Any]],
    metrics: list[dict[str, Any]],
    assignments: dict[str, str],
    nodes_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    degradations: list[dict[str, Any]] = []
    rule_by_id = {rule["rule_id"]: rule for rule in declaration.get("rules", [])}
    for metric in metrics:
        if metric["policy"] != "soft" or not metric.get("degraded"):
            continue
        rule = rule_by_id[metric["rule_id"]]
        overflow = set(metric.get("overflow_domains") or [])
        for pod in pods:
            if not rule_matches_pod(rule, pod):
                continue
            node_id = assignments.get(pod["pod_id"])
            if node_id is None:
                continue
            domain = domain_for_node(nodes_by_id[node_id], rule["topology_key"])
            if domain is None or domain not in overflow:
                continue
            degradations.append({
                "degradation_id": f"DEG-{declaration['key']}-{rule['rule_id']}-{pod['pod_id']}",
                "declaration_key": declaration["key"],
                "pod_id": pod["pod_id"],
                "rule_id": rule["rule_id"],
                "topology_key": rule["topology_key"],
                "topology_domain": domain,
                "domain_replica_count": int(metric["counts"].get(domain, 0)),
                "actual_max_skew": int(metric["actual_max_skew"]),
                "max_skew": int(rule["max_skew"]),
            })
    return sorted(degradations, key=lambda item: item["degradation_id"])
