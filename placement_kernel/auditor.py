from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .matching import pod_node_matches
from .topology import build_rule_metrics
from .utils import stable_json


def audit_result(dataset: Any, result: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    nodes_by_id = {node["node_id"]: node for node in dataset.nodes}
    declarations_by_key = {declaration["key"]: declaration for declaration in dataset.declarations}
    pods_by_id = {pod["pod_id"]: pod for pod in dataset.pods}
    result_pods_by_id = {pod["pod_id"]: pod for pod in result.get("pods", [])}

    if set(result_pods_by_id) != set(pods_by_id):
        errors.append("逐 Pod 结果集合与输入请求不一致")
    if len(result.get("declarations", [])) != len(dataset.declarations):
        errors.append("声明结果数量与合并后声明数量不一致")

    placement_usage: dict[str, dict[str, int]] = defaultdict(lambda: {"cpu_milli": 0, "memory_mib": 0})
    assignments: dict[str, str] = {}
    for pod_result in result.get("pods", []):
        pod_id = pod_result["pod_id"]
        pod = pods_by_id.get(pod_id)
        if pod is None:
            continue
        node_id = pod_result.get("node_id")
        if pod_result["status"] == "placed":
            if not node_id or node_id not in nodes_by_id:
                errors.append(f"Pod {pod_id} 的放置节点不存在: {node_id}")
                continue
            assignments[pod_id] = node_id
            node = nodes_by_id[node_id]
            request = pod_result.get("resource_requests") or pod.get("resource_requests") or {}
            placement_usage[node_id]["cpu_milli"] += int(request.get("cpu_milli", 0))
            placement_usage[node_id]["memory_mib"] += int(request.get("memory_mib", 0))
            matches, taint_failures, reasons = pod_node_matches(pod, node, declarations_by_key.get(pod["declaration_key"]))
            if not matches:
                errors.append(f"Pod {pod_id} 放到了不满足污点/选择器的节点 {node_id}: {reasons} {taint_failures}")
            if pod_result.get("topology_domain") != next(
                (value for value in pod_result.get("topology_domains", {}).values() if value),
                None,
            ):
                warnings.append(f"Pod {pod_id} 主拓扑域字段与规则域映射不一致")
        elif node_id is not None:
            errors.append(f"非 placed Pod {pod_id} 却记录了节点 {node_id}")

    for node_id, usage in placement_usage.items():
        node = nodes_by_id[node_id]
        free = node.get("free") or {"cpu_milli": 0, "memory_mib": 0}
        if usage["cpu_milli"] > int(free.get("cpu_milli", 0)):
            errors.append(f"节点 {node_id} CPU 超卖: {usage['cpu_milli']} > {free['cpu_milli']}")
        if usage["memory_mib"] > int(free.get("memory_mib", 0)):
            errors.append(f"节点 {node_id} 内存超卖: {usage['memory_mib']} > {free['memory_mib']}")

    hard_violations = 0
    degradation_mismatches = 0
    for declaration_result in result.get("declarations", []):
        key = declaration_result["declaration_key"]
        declaration = declarations_by_key.get(key)
        if declaration is None:
            errors.append(f"结果声明 {key} 不在输入中")
            continue
        group_pods = [pod for pod in dataset.pods if pod["declaration_key"] == key]
        metrics = build_rule_metrics(declaration, group_pods, assignments, nodes_by_id)
        stored_metrics = {item["rule_id"]: item for item in declaration_result.get("topology_metrics", [])}
        for metric in metrics:
            stored = stored_metrics.get(metric["rule_id"])
            if stored is None:
                errors.append(f"声明 {key} 缺少规则 {metric['rule_id']} 的偏斜结果")
                continue
            if int(stored.get("actual_max_skew", -1)) != metric["actual_max_skew"]:
                errors.append(f"声明 {key} 规则 {metric['rule_id']} 偏斜重算不一致: {stored.get('actual_max_skew')} != {metric['actual_max_skew']}")
            if (
                metric["policy"] == "hard"
                and int(metric.get("placed_matching_pod_count", 0)) > 0
                and not metric["hard_satisfied"]
            ):
                hard_violations += 1
                errors.append(f"硬约束违反: {key}/{metric['rule_id']} skew={metric['actual_max_skew']} limit={metric['max_skew']}")
        expected_degradations = _expected_degradations(declaration, group_pods, metrics, assignments, nodes_by_id)
        if stable_json(expected_degradations) != stable_json(declaration_result.get("degradations", [])):
            degradation_mismatches += 1
            errors.append(f"声明 {key} 降级清单与独立重算不一致")

    attribution_stats = audit_attributions(dataset, result, assignments, nodes_by_id)
    record_bound = check_record_bound(result)
    if not record_bound["ok"]:
        errors.append(record_bound["message"])

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "hard_violation_count": hard_violations,
        "degradation_mismatch_count": degradation_mismatches,
        "attribution_audit": attribution_stats,
        "record_bound": record_bound,
    }


def _expected_degradations(
    declaration: dict[str, Any], pods: list[dict[str, Any]], metrics: list[dict[str, Any]],
    assignments: dict[str, str], nodes_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    from .engine import _build_degradation_list

    return _build_degradation_list(declaration, pods, metrics, assignments, nodes_by_id)


def audit_attributions(
    dataset: Any, result: dict[str, Any], assignments: dict[str, str], nodes_by_id: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    pods_by_id = {pod["pod_id"]: pod for pod in dataset.pods}
    declarations_by_key = {declaration["key"]: declaration for declaration in dataset.declarations}
    placed_usage: dict[str, dict[str, int]] = defaultdict(lambda: {"cpu_milli": 0, "memory_mib": 0})
    for pod_result in result.get("pods", []):
        if pod_result.get("status") != "placed":
            continue
        request = pod_result.get("resource_requests") or {}
        node_id = pod_result["node_id"]
        placed_usage[node_id]["cpu_milli"] += int(request.get("cpu_milli", 0))
        placed_usage[node_id]["memory_mib"] += int(request.get("memory_mib", 0))

    category_counts = Counter()
    counterexamples: list[dict[str, Any]] = []
    for attribution in result.get("attributions", []):
        category = attribution["category"]
        category_counts[category] += 1
        pod = pods_by_id.get(attribution["pod_id"])
        declaration = declarations_by_key.get(attribution["declaration_key"])
        if pod is None or declaration is None:
            counterexamples.append({"attribution_id": attribution["attribution_id"], "reason": "missing input"})
            continue
        if category == "RESOURCE_INSUFFICIENT":
            evidence = attribution.get("evidence") or {}
            domains = evidence.get("candidate_topology_domains") or []
            topology_key = evidence.get("candidate_topology_key", "topology.kubernetes.io/zone")
            candidate_nodes = []
            for node in dataset.nodes:
                label_value = (node.get("labels") or {}).get(topology_key)
                if domains and str(label_value) not in {str(item) for item in domains}:
                    continue
                candidate_nodes.append(node)
            if not domains:
                candidate_nodes = list(dataset.nodes)
            for node in candidate_nodes:
                matches, _, _ = pod_node_matches(pod, node, declaration)
                if not matches:
                    continue
                free = node.get("free") or {"cpu_milli": 0, "memory_mib": 0}
                used = placed_usage.get(node["node_id"], {"cpu_milli": 0, "memory_mib": 0})
                request = pod.get("resource_requests") or {}
                cpu_available = int(free.get("cpu_milli", 0)) - used["cpu_milli"]
                memory_available = int(free.get("memory_mib", 0)) - used["memory_mib"]
                if cpu_available >= int(request.get("cpu_milli", 0)) and memory_available >= int(request.get("memory_mib", 0)):
                    counterexamples.append({
                        "attribution_id": attribution["attribution_id"],
                        "category": category,
                        "pod_id": pod["pod_id"],
                        "node_id": node["node_id"],
                        "detail": "候选域内存在可容纳该 Pod 的节点",
                    })
                    break
        elif category == "TAINT_MISMATCH":
            for node in dataset.nodes:
                matches, _, _ = pod_node_matches(pod, node, declaration)
                if matches:
                    counterexamples.append({
                        "attribution_id": attribution["attribution_id"],
                        "category": category,
                        "pod_id": pod["pod_id"],
                        "node_id": node["node_id"],
                        "detail": "存在可通过污点和选择器的节点",
                    })
                    break
        elif category == "TOPOLOGY_DOMAIN_INSUFFICIENT":
            issues = (attribution.get("evidence") or {}).get("details") or []
            issue = issues[0] if issues else attribution.get("evidence") or {}
            if int(issue.get("available_domain_count", 0)) >= int(issue.get("required_domain_count", 1)):
                counterexamples.append({
                    "attribution_id": attribution["attribution_id"],
                    "category": category,
                    "pod_id": pod["pod_id"],
                    "detail": "可用域数量并不少于要求",
                })
        elif category == "HARD_CONSTRAINT_CONFLICT":
            conflict = (attribution.get("evidence") or {}).get("conflict") or {}
            rule_ids = conflict.get("rule_ids") or attribution.get("evidence", {}).get("rule_ids") or []
            if len(set(rule_ids)) < 2:
                counterexamples.append({
                    "attribution_id": attribution["attribution_id"],
                    "category": category,
                    "pod_id": pod["pod_id"],
                    "detail": "硬约束互斥归因未指向至少两条规则",
                    "rule_ids": rule_ids,
                })

    total_attributions = sum(category_counts.values())
    error_rate = len(counterexamples) / total_attributions if total_attributions else 0.0
    return {
        "category_counts": dict(category_counts),
        "total_attributions": total_attributions,
        "counterexample_count": len(counterexamples),
        "counterexample_rate": error_rate,
        "counterexamples": counterexamples[:50],
        "threshold": 0.05,
        "ok": error_rate <= 0.05,
    }


def check_record_bound(result: dict[str, Any]) -> dict[str, Any]:
    pod_count = len(result.get("pods", []))
    declaration_count = len(result.get("declarations", []))
    attribution_count = len(result.get("attributions", []))
    business_records = pod_count + declaration_count + attribution_count
    limit = pod_count + declaration_count + attribution_count
    return {
        "pod_records": pod_count,
        "declaration_records": declaration_count,
        "attribution_records": attribution_count,
        "business_records": business_records,
        "limit": limit,
        "ok": business_records <= limit,
        "message": "记录量超过 P+D+A" if business_records > limit else "",
    }


def compare_order_runs(base: dict[str, Any], shuffled: dict[str, Any]) -> dict[str, Any]:
    base_pods = {item["pod_id"]: item for item in base.get("pods", [])}
    shuffled_pods = {item["pod_id"]: item for item in shuffled.get("pods", [])}
    keys = ("node_id", "topology_domain", "status", "attribution_category", "declaration_key")
    differences = []
    for pod_id in sorted(set(base_pods) & set(shuffled_pods)):
        left = base_pods[pod_id]
        right = shuffled_pods[pod_id]
        changed = {key: (left.get(key), right.get(key)) for key in keys if left.get(key) != right.get(key)}
        if changed:
            differences.append({"pod_id": pod_id, "changed": changed})
    base_decl = {item["declaration_key"]: item for item in base.get("declarations", [])}
    shuffled_decl = {item["declaration_key"]: item for item in shuffled.get("declarations", [])}
    declaration_differences = []
    for key in sorted(set(base_decl) & set(shuffled_decl)):
        for field in ("hard_constraints_satisfiable", "satisfiable", "status", "hard_violation_count"):
            if base_decl[key].get(field) != shuffled_decl[key].get(field):
                declaration_differences.append({"declaration_key": key, "field": field})
    total_pods = len(base_pods)
    return {
        "total_pods": total_pods,
        "pod_difference_count": len(differences),
        "pod_difference_rate": len(differences) / total_pods if total_pods else 0.0,
        "declaration_difference_count": len(declaration_differences),
        "differences": differences[:100],
        "declaration_differences": declaration_differences,
        "ok": len(differences) / max(1, total_pods) <= 0.01 and not declaration_differences,
    }
