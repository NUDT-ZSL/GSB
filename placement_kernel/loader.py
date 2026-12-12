from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .errors import InputValidationError
from .matching import normalize_label_selector, normalize_node_scope
from .schema import validate_canonical_dataset
from .utils import as_list, canonical_hash, get_field, norm_key, resource_vector, stable_json


NODE_CONTAINER_KEYS = {
    "nodes", "node", "node_list", "nodelist", "node_pool_list", "nodepools", "node_pools",
    "node_pool_manifest", "nodepoolmanifest", "pools", "node_pools_manifest",
}
DECLARATION_CONTAINER_KEYS = {
    "declarations", "declaration", "workloads", "workload_declarations", "workloaddeclarations",
    "versions", "version_declarations", "versiondeclarations", "deployments", "services",
}
POD_CONTAINER_KEYS = {
    "pods", "pod", "pod_requests", "podrequests", "requests", "pending_pods", "pendingpods",
    "placement_requests", "placementrequests", "pod_reqs",
}
INPUT_SUFFIXES = {".json", ".yaml", ".yml", ".jsonl"}
EXCLUDED_PARTS = {".git", "__pycache__", ".pytest_cache", ".bench", "node_modules", ".venv", "venv", "output", "out"}
EXCLUDED_FILE_NAMES = {"expectations.json", "expected.json", "acceptance-report.json", "summary.json"}

HARD_POLICY_TOKENS = {
    "hard", "hardconstraint", "hard_constraint", "required", "require", "strict",
    "donotschedule", "donotscheduling", "unsatisfiable", "硬约束", "硬", "强制", "必须",
}
SOFT_POLICY_TOKENS = {
    "soft", "softpreference", "soft_preference", "preferred", "preference", "prefer",
    "scheduleanyway", "schedule_anyway", "anyway", "bestEffort", "besteffort",
    "软偏好", "软约束", "软", "偏好",
}


@dataclass
class Dataset:
    nodes: list[dict[str, Any]] = field(default_factory=list)
    declarations: list[dict[str, Any]] = field(default_factory=list)
    pods: list[dict[str, Any]] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)


def parse_file(path: Path) -> list[Any]:
    text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            return [json.loads(text)]
        except json.JSONDecodeError as error:
            raise InputValidationError(f"JSON 解析失败 {path}: {error}") from error
    if suffix == ".jsonl":
        documents = []
        for line_number, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if line:
                try:
                    documents.append(json.loads(line))
                except json.JSONDecodeError as error:
                    raise InputValidationError(f"JSONL 解析失败 {path}:{line_number}: {error}") from error
        return documents
    try:
        return list(yaml.safe_load_all(text))
    except yaml.YAMLError as error:
        raise InputValidationError(f"YAML 解析失败 {path}: {error}") from error


def discover_files(input_path: Path) -> list[Path]:
    if input_path.is_file():
        return [input_path]
    if not input_path.exists():
        raise InputValidationError(f"输入路径不存在: {input_path}")
    files = []
    for path in sorted(input_path.rglob("*"), key=lambda item: str(item)):
        if not path.is_file() or path.suffix.lower() not in INPUT_SUFFIXES:
            continue
        if path.name in EXCLUDED_FILE_NAMES or path.name.endswith(".expected.json"):
            continue
        relative_parts = set(path.relative_to(input_path).parts)
        if relative_parts & EXCLUDED_PARTS:
            continue
        files.append(path)
    return files


def _looks_like_node(record: Mapping[str, Any]) -> bool:
    markers = {"node_id", "nodeid", "node_name", "nodename", "node"}
    if any(norm_key(key) in markers for key in record):
        return True
    has_resource = any(norm_key(key) in {"capacity", "allocatable", "resources", "resource", "capacity_resources"} for key in record)
    has_topology = any(norm_key(key) in {"zone", "availabilityzone", "az", "topology", "topology_key", "topologykey", "labels", "taints"} for key in record)
    return has_resource and has_topology


def _looks_like_declaration(record: Mapping[str, Any]) -> bool:
    normalized_keys = {norm_key(key) for key in record}
    strong_rule_markers = {
        "topologyspreadconstraints", "topology_spread_constraints", "topologyconstraints",
        "topology_rules", "whenunsatisfiable", "maxskew",
    }
    if normalized_keys & strong_rule_markers:
        return True
    if "version" in record and any(norm_key(key) in {"replicas", "replica_count", "replicaCount", "count", "rules"} for key in record):
        return True
    if ("declarationid" in normalized_keys or "declaration_id" in normalized_keys) and (
        "replicas" in record or "replicaCount" in record or "topologySpreadConstraints" in record or "rules" in record
    ):
        return True
    return "workload_declaration" in normalized_keys


def _looks_like_pod(record: Mapping[str, Any]) -> bool:
    markers = {"pod_id", "podid", "pod_name", "podname", "request_id", "requestid", "uid", "pod"}
    if any(norm_key(key) in markers for key in record):
        return True
    if _looks_like_declaration(record):
        return False
    return any(norm_key(key) in {"declaration_id", "declarationid", "declaration"} for key in record) and (
        "resources" in record or "resource_requests" in record or "spec" in record
    )


def _filename_category(path: Path) -> str | None:
    name = norm_key(path.stem)
    if any(token in name for token in ("node", "pool", "节点", "池")):
        return "node"
    if any(token in name for token in ("declaration", "workload", "version", "声明", "版本")):
        return "declaration"
    if any(token in name for token in ("pod", "request", "请求", "待放置")):
        return "pod"
    return None


def _extract_container_records(data: Any, category: str) -> list[Any] | None:
    if not isinstance(data, dict):
        return None
    keys = {
        "node": NODE_CONTAINER_KEYS,
        "declaration": DECLARATION_CONTAINER_KEYS,
        "pod": POD_CONTAINER_KEYS,
    }[category]
    normalized_keys = {norm_key(key) for key in keys}
    for key, value in data.items():
        if norm_key(key) in normalized_keys:
            if isinstance(value, (list, dict)):
                return as_list(value)
    return None


def classify_documents(path: Path, documents: list[Any]) -> tuple[list[dict], list[dict], list[dict]]:
    nodes: list[dict] = []
    declarations: list[dict] = []
    pods: list[dict] = []
    file_category = _filename_category(path)

    def add_record(record: Any, source_index: int) -> None:
        if not isinstance(record, dict):
            raise InputValidationError(f"{path}: 记录必须是对象，得到 {type(record).__name__}")
        extracted_any = False
        for category in ("node", "declaration", "pod"):
            container = _extract_container_records(record, category)
            if container is not None:
                extracted_any = True
                for child_index, child in enumerate(container):
                    add_record(child, source_index * 1000 + child_index)
        if extracted_any:
            return
        if file_category == "pod" or _looks_like_pod(record):
            pods.append({**record, "_source_file": str(path), "_source_index": source_index})
        elif file_category == "declaration" or _looks_like_declaration(record):
            declarations.append({**record, "_source_file": str(path), "_source_index": source_index})
        elif file_category == "node" or _looks_like_node(record):
            nodes.append({**record, "_source_file": str(path), "_source_index": source_index})
        else:
            raise InputValidationError(f"无法识别 {path} 中的记录类别: {stable_json(record)[:240]}")

    for document_index, document in enumerate(documents):
        if document is None:
            continue
        if isinstance(document, list):
            category = file_category
            if category is None and document:
                first = document[0]
                if isinstance(first, dict):
                    if _looks_like_node(first):
                        category = "node"
                    elif _looks_like_declaration(first):
                        category = "declaration"
                    elif _looks_like_pod(first):
                        category = "pod"
            for index, record in enumerate(document):
                if category == "node":
                    nodes.append({**record, "_source_file": str(path), "_source_index": document_index * 1000 + index})
                elif category == "declaration":
                    declarations.append({**record, "_source_file": str(path), "_source_index": document_index * 1000 + index})
                elif category == "pod":
                    pods.append({**record, "_source_file": str(path), "_source_index": document_index * 1000 + index})
                else:
                    add_record(record, document_index * 1000 + index)
        else:
            add_record(document, document_index * 1000)
    return nodes, declarations, pods


def parse_policy(value: Any, raw: Mapping[str, Any] | None = None) -> str:
    if isinstance(value, bool):
        return "hard" if value else "soft"
    token = norm_key(value)
    if token in HARD_POLICY_TOKENS or any(hard in token for hard in ("donotschedule", "hard", "强制", "硬")):
        return "hard"
    if token in SOFT_POLICY_TOKENS or any(soft in token for soft in ("scheduleanyway", "soft", "偏好", "软")):
        return "soft"
    if raw is not None:
        for key in ("hard", "required", "enforce_hard", "is_hard"):
            if raw.get(key) is True:
                return "hard"
    return "soft"


def _merge_labels(*label_sources: Any) -> dict[str, str]:
    merged: dict[str, str] = {}
    for source in label_sources:
        if isinstance(source, Mapping):
            for key, value in source.items():
                merged[str(key)] = str(value)
    return merged


def normalize_taint(raw: Any, index: int, *, pool_taints: list[dict] | None = None) -> dict[str, str]:
    from .matching import parse_taint

    taint = parse_taint(raw)
    if not taint.get("key"):
        raise InputValidationError(f"污点缺少 key: {raw!r}")
    return taint


def normalize_node(raw: dict[str, Any], index: int, pool_defaults: dict[str, Any] | None = None) -> dict[str, Any]:
    pool_defaults = pool_defaults or {}
    metadata = raw.get("metadata") if isinstance(raw.get("metadata"), Mapping) else {}
    node_id = str(get_field(raw, "node_id", "nodeId", "id", "name", "node_name", "nodeName", default="") or "")
    if not node_id:
        node_id = f"node-{index + 1:04d}"

    labels = _merge_labels(pool_defaults.get("labels"), raw.get("labels"), raw.get("node_labels"), metadata.get("labels"))
    pool_id = str(
        get_field(raw, "pool_id", "poolId", "node_pool_id", "nodePoolId", "node_pool", "nodePool", "pool", default="")
        or get_field(pool_defaults, "pool_id", "poolId", "id", "name", default="default-pool")
        or "default-pool"
    )
    zone_value = get_field(raw, "zone", "availability_zone", "availabilityZone", "az", "zone_name", "zoneName", default=None)
    if zone_value is None:
        zone_value = get_field(pool_defaults, "zone", "availability_zone", "az", default=None)
    if zone_value is not None:
        labels.setdefault("zone", str(zone_value))
        labels.setdefault("topology.kubernetes.io/zone", str(zone_value))
        labels.setdefault("topology.gke.io/zone", str(zone_value))
    region_value = get_field(raw, "region", "availability_region", default=None)
    if region_value is not None:
        labels.setdefault("region", str(region_value))
        labels.setdefault("topology.kubernetes.io/region", str(region_value))
    labels.setdefault("node_pool", pool_id)
    labels.setdefault("node-pool", pool_id)
    labels.setdefault("topology.kubernetes.io/node-pool", pool_id)

    taint_records = list(as_list(pool_defaults.get("taints"))) + list(as_list(raw.get("taints")))
    taints = [normalize_taint(item, taint_index) for taint_index, item in enumerate(taint_records)]

    capacity_source = get_field(raw, "allocatable", "capacity", "capacity_resources", "resources", default={})
    if isinstance(capacity_source, Mapping) and ("capacity" in capacity_source or "allocatable" in capacity_source):
        capacity_source = get_field(capacity_source, "allocatable", "capacity", default={})
    capacity = resource_vector(capacity_source if isinstance(capacity_source, Mapping) else {})
    if capacity["cpu_milli"] == 0:
        capacity = resource_vector(get_field(raw, "capacity", "resources", default={}) or {})
    used_source = get_field(raw, "used", "allocated", "allocated_resources", "usage", "requests", "existing_requests", default={})
    used = resource_vector(used_source if isinstance(used_source, Mapping) else {})
    free_source = get_field(raw, "available", "free", "free_resources", "remaining", default=None)
    if free_source is not None:
        free = resource_vector(free_source if isinstance(free_source, Mapping) else {})
    else:
        free = {
            "cpu_milli": max(0, capacity["cpu_milli"] - used["cpu_milli"]),
            "memory_mib": max(0, capacity["memory_mib"] - used["memory_mib"]),
        }

    ready_value = get_field(raw, "ready", default=None)
    status = str(get_field(raw, "status", "state", default="Ready") or "Ready")
    ready = bool(ready_value) if isinstance(ready_value, bool) else norm_key(status) in {"ready", "true", "online", "available"}
    unschedulable = bool(get_field(raw, "unschedulable", "cordoned", "cordon", default=False))

    return {
        "node_id": node_id,
        "pool_id": pool_id,
        "labels": labels,
        "taints": taints,
        "capacity": capacity,
        "used": used,
        "free": free,
        "ready": ready,
        "unschedulable": unschedulable,
        "source_file": str(raw.get("_source_file") or ""),
    }


def normalize_nodes(raw_nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, record in enumerate(raw_nodes):
        wrapper_nodes = get_field(record, "nodes", "node_list", "members", "node_ids", default=None)
        is_wrapper = isinstance(wrapper_nodes, list) and any(isinstance(item, dict) for item in wrapper_nodes) and (
            bool(get_field(record, "pool_id", "poolId", "id", "name", "node_pool", "nodePool", default=None))
            or bool(get_field(record, "labels", "node_labels", "taints", "zone", "az", default=None))
        )
        if is_wrapper:
            pool_defaults = {
                "pool_id": str(get_field(record, "pool_id", "poolId", "id", "name", "node_pool", "nodePool", default=f"pool-{index + 1}")),
                "labels": get_field(record, "labels", "node_labels", "pool_labels", default={}),
                "taints": get_field(record, "taints", "pool_taints", default=[]),
                "zone": get_field(record, "zone", "availability_zone", "az", default=None),
            }
            for child_index, child in enumerate(wrapper_nodes):
                if isinstance(child, dict):
                    node = normalize_node(child, len(normalized), pool_defaults)
                    normalized.append(node)
        else:
            node = normalize_node(record, index)
            normalized.append(node)
    for node in normalized:
        if node["node_id"] in seen_ids:
            node["node_id"] = f"{node['node_id']}-{canonical_hash(node)}"
        seen_ids.add(node["node_id"])
    return sorted(normalized, key=lambda node: node["node_id"])


def normalize_rule(raw: Mapping[str, Any], index: int, declaration_key: str) -> dict[str, Any]:
    policy_value = get_field(raw, "whenUnsatisfiable", "when_unsatisfiable", "policy", "action", "satisfiability", default="soft")
    policy = parse_policy(policy_value, raw)
    raw_max_skew = get_field(raw, "maxSkew", "max_skew", "skew", "max_skew_value", "skew_limit", default=1)
    max_skew = int(raw_max_skew) if raw_max_skew is not None else 1
    if max_skew < 0:
        raise InputValidationError(f"{declaration_key} 规则 {index + 1} 的 maxSkew 不能为负数")
    topology_key = str(get_field(raw, "topologyKey", "topology_key", "topologykey", "topology", "key", default="topology.kubernetes.io/zone") or "topology.kubernetes.io/zone")
    min_domains = get_field(
        raw, "minDomains", "min_domains", "min_domain_count", "minimum_domains",
        "required_domains", "requiredDomains", "required_domain_count", "domain_count_min", default=None,
    )
    rule_id = str(get_field(raw, "id", "ruleId", "rule_id", "name", default="") or f"{declaration_key}:rule-{index + 1}")
    return {
        "rule_id": rule_id,
        "topology_key": topology_key,
        "max_skew": max_skew,
        "policy": policy,
        "min_domains": int(min_domains) if min_domains is not None else 1,
        "selector": normalize_label_selector(get_field(raw, "labelSelector", "label_selector", "selector", "match_labels", default=None)),
        "scope": normalize_node_scope(get_field(raw, "nodePools", "node_pools", "scope", "node_scope", "pool_ids", default=None)),
        "source_rule_index": index,
    }


def normalize_declaration(raw: dict[str, Any], index: int) -> dict[str, Any]:
    metadata = raw.get("metadata") if isinstance(raw.get("metadata"), Mapping) else {}
    labels = _merge_labels(raw.get("labels"), raw.get("labels_map"), metadata.get("labels"))
    declaration_id = str(
        get_field(raw, "declaration_id", "declarationId", "id", "declaration_name", "name", "workload_declaration_id", default="")
        or f"declaration-{index + 1:03d}"
    )
    workload_id = str(get_field(raw, "workload_id", "workloadId", "workload", "app", "service", "workload_name", default=declaration_id) or declaration_id)
    version = str(get_field(raw, "version", "version_name", "versionName", "tag", "revision", default="v1") or "v1")
    version_label_raw = get_field(raw, "version_label", "versionLabel", "version_labels", default=None)
    if isinstance(version_label_raw, Mapping):
        version_label = {str(k): str(v) for k, v in version_label_raw.items()}
        version_value = version_label.get("version") or version_label.get("v") or version
    elif isinstance(version_label_raw, str) and version_label_raw:
        version_label = version_label_raw
        version_value = labels.get("version") or version_label_raw
    else:
        version_label = {"app": workload_id, "version": version}
        version_value = labels.get("version") or version

    template = get_field(raw, "pod_template", "podTemplate", "template", "pod_spec", "podSpec", "spec", default={})
    if not isinstance(template, Mapping):
        template = {}
    template_spec = template.get("spec") if isinstance(template.get("spec"), Mapping) else template
    resource_source = get_field(raw, "resources", "resource_requests", "resourceRequests", default=None)
    if resource_source is None:
        resource_source = get_field(template, "resources", "resource_requests", default=None)
    if resource_source is None and isinstance(template_spec, Mapping):
        containers = as_list(template_spec.get("containers"))
        if containers and isinstance(containers[0], Mapping):
            resource_source = get_field(containers[0], "resources", default={})
    resource_requests = resource_vector(resource_source if isinstance(resource_source, Mapping) else {})

    tolerations = list(as_list(raw.get("tolerations"))) + list(as_list(template.get("tolerations")))
    if isinstance(template_spec, Mapping):
        tolerations.extend(as_list(template_spec.get("tolerations")))

    node_selector_source = get_field(raw, "node_selector", "nodeSelector", default=None)
    if node_selector_source is None:
        node_selector_source = get_field(template, "node_selector", "nodeSelector", default=None)
    if node_selector_source is None and isinstance(template_spec, Mapping):
        node_selector_source = template_spec.get("nodeSelector")
    affinity_source = get_field(raw, "node_affinity", "nodeAffinity", "affinity", default=None)
    if affinity_source is None and isinstance(template_spec, Mapping):
        affinity_source = template_spec.get("affinity")
    node_scope = normalize_node_scope(get_field(raw, "node_scope", "nodeScope", "node_pool_ids", "nodePoolIds", "node_pools", "nodePools", "pool_ids", "poolIds", default=None))

    rules_raw = get_field(
        raw,
        "topology_spread_constraints", "topologySpreadConstraints", "topology_constraints",
        "topology_rules", "spread_constraints", "constraints", "rules",
        default=[],
    )
    rules = [normalize_rule(rule, rule_index, declaration_id) for rule_index, rule in enumerate(as_list(rules_raw)) if isinstance(rule, Mapping)]
    if not rules:
        raise InputValidationError(f"声明 {declaration_id} 没有拓扑分布规则")

    replicas_value = get_field(raw, "replicas", "replica_count", "replicaCount", "desired_replicas", "count", default=0)
    return {
        "declaration_id": declaration_id,
        "workload_id": workload_id,
        "version": version,
        "version_label": version_label,
        "version_key": f"{workload_id}::{version_value}",
        "key": f"{workload_id}#{version_value}",
        "replicas": max(0, int(replicas_value or 0)),
        "labels": labels,
        "resource_requests": resource_requests,
        "tolerations": tolerations,
        "node_selector": node_selector_source if isinstance(node_selector_source, Mapping) else None,
        "node_affinity": affinity_source if isinstance(affinity_source, Mapping) else None,
        "node_scope": node_scope,
        "rules": rules,
        "source_file": str(raw.get("_source_file") or ""),
        "source_index": int(raw.get("_source_index") or 0),
    }


def merge_declarations(raw_declarations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized = [normalize_declaration(raw, index) for index, raw in enumerate(raw_declarations)]
    groups: dict[str, list[dict[str, Any]]] = {}
    for declaration in normalized:
        groups.setdefault(declaration["version_key"], []).append(declaration)
    merged: list[dict[str, Any]] = []
    for version_key, group in groups.items():
        group.sort(key=lambda item: (item["source_file"], item["source_index"], item["declaration_id"]))
        first = group[0]
        rule_signatures: set[str] = set()
        rules: list[dict[str, Any]] = []
        for declaration in group:
            for rule in declaration["rules"]:
                signature = stable_json({key: value for key, value in rule.items() if key not in {"rule_id", "source_rule_index"}})
                if signature in rule_signatures:
                    continue
                rule_signatures.add(signature)
                rule_copy = dict(rule)
                if len(group) > 1 and rule_copy["rule_id"] in {item["declaration_id"] for item in group}:
                    rule_copy["rule_id"] = f"{first['key']}:rule-{len(rules) + 1}"
                rules.append(rule_copy)
        toleration_signatures = {stable_json(item) for declaration in group for item in declaration["tolerations"]}
        tolerations = sorted(toleration_signatures)
        pool_ids = sorted({pool_id for declaration in group for pool_id in declaration["node_scope"].get("pool_ids", [])})
        labels = {}
        for declaration in group:
            labels.update(declaration["labels"])
        resource_requests = {"cpu_milli": 0, "memory_mib": 0}
        for declaration in group:
            if declaration["resource_requests"]["cpu_milli"] or declaration["resource_requests"]["memory_mib"]:
                resource_requests = declaration["resource_requests"]
                break
        selectors = [item["node_selector"] for item in group if isinstance(item.get("node_selector"), Mapping)]
        node_selector = dict(selectors[0]) if selectors else None
        merged.append({
            "key": first["key"],
            "version_key": version_key,
            "declaration_ids": sorted({item["declaration_id"] for item in group}),
            "workload_id": first["workload_id"],
            "version": first["version"],
            "version_label": first["version_label"],
            "replicas": sum(item["replicas"] for item in group),
            "labels": labels,
            "resource_requests": resource_requests,
            "tolerations": [json.loads(item) for item in tolerations],
            "node_selector": node_selector,
            "node_affinity": first.get("node_affinity"),
            "node_scope": {"pool_ids": pool_ids, "selector": first["node_scope"].get("selector", {"match_labels": {}, "match_expressions": []})},
            "rules": rules,
            "source_count": len(group),
            "source_files": sorted({item["source_file"] for item in group if item["source_file"]}),
        })
    return sorted(merged, key=lambda item: item["key"])


def _extract_pod_resources(raw: dict[str, Any]) -> dict[str, int]:
    source = get_field(raw, "resources", "resource_requests", "resourceRequests", "requests", default=None)
    spec = raw.get("spec") if isinstance(raw.get("spec"), Mapping) else {}
    if source is None and isinstance(spec, Mapping):
        containers = as_list(spec.get("containers"))
        if containers and isinstance(containers[0], Mapping):
            source = get_field(containers[0], "resources", default={})
    return resource_vector(source if isinstance(source, Mapping) else {})


def _declaration_matches_pod(pod: dict[str, Any], declaration: dict[str, Any]) -> bool:
    ref_id = pod.get("declaration_ref_id") or ""
    if ref_id and (ref_id == declaration["key"] or ref_id == declaration["version_key"] or ref_id in declaration["declaration_ids"]):
        return True
    workload = pod.get("workload_id") or ""
    version = pod.get("version") or ""
    if workload and version and workload == declaration["workload_id"] and version == declaration["version"]:
        return True
    pod_labels = pod.get("labels") if isinstance(pod.get("labels"), Mapping) else {}
    if pod_labels:
        if str(pod_labels.get("app") or pod_labels.get("workload") or "") == declaration["workload_id"]:
            pod_version = str(pod_labels.get("version") or pod.get("version") or "")
            if pod_version and pod_version == declaration["version"]:
                return True
        for rule in declaration["rules"]:
            selector = rule.get("selector") or {}
            expected = selector.get("match_labels") or {}
            if expected and all(str(pod_labels.get(key)) == str(value) for key, value in expected.items()):
                return True
    return False


def normalize_pods(raw_pods: list[dict[str, Any]], declarations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pods: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_pods):
        metadata = raw.get("metadata") if isinstance(raw.get("metadata"), Mapping) else {}
        pod_id = str(
            get_field(raw, "pod_id", "podId", "id", "name", "pod_name", "podName", "request_id", "requestId", "uid", default="")
            or get_field(metadata, "name", "uid", default="")
            or f"pod-{index + 1:04d}"
        )
        labels = _merge_labels(raw.get("labels"), metadata.get("labels"))
        spec = raw.get("spec") if isinstance(raw.get("spec"), Mapping) else {}
        tolerations = list(as_list(raw.get("tolerations"))) + list(as_list(spec.get("tolerations")))
        node_selector = raw.get("node_selector") or raw.get("nodeSelector") or spec.get("nodeSelector")
        affinity = raw.get("node_affinity") or raw.get("nodeAffinity") or raw.get("affinity") or spec.get("affinity")
        pod = {
            "pod_id": pod_id,
            "declaration_ref_id": str(get_field(raw, "declaration_id", "declarationId", "declaration", "workload_declaration_id", default="") or ""),
            "workload_id": str(get_field(raw, "workload_id", "workloadId", "workload", "app", default="") or ""),
            "version": str(get_field(raw, "version", "version_label", "versionLabel", default="") or ""),
            "labels": labels,
            "resource_requests": _extract_pod_resources(raw),
            "tolerations": tolerations,
            "node_selector": node_selector if isinstance(node_selector, Mapping) else None,
            "node_affinity": affinity if isinstance(affinity, Mapping) else None,
            "source_file": str(raw.get("_source_file") or ""),
            "source_index": int(raw.get("_source_index") or index),
        }
        matches = [declaration for declaration in declarations if _declaration_matches_pod(pod, declaration)]
        if not matches:
            raise InputValidationError(f"Pod {pod_id} 无法匹配任何工作负载声明: {stable_json({k: pod[k] for k in ('declaration_ref_id', 'workload_id', 'version', 'labels')})}")
        if len(matches) > 1:
            exact = [item for item in matches if pod["declaration_ref_id"] and pod["declaration_ref_id"] in [item["key"], item["version_key"], *item["declaration_ids"]]]
            if exact:
                matches = exact
        declaration = sorted(matches, key=lambda item: item["key"])[0]
        pod["declaration_key"] = declaration["key"]
        if pod["resource_requests"] == {"cpu_milli": 0, "memory_mib": 0}:
            pod["resource_requests"] = dict(declaration["resource_requests"])
        if not pod["tolerations"]:
            pod["tolerations"] = list(declaration["tolerations"])
        if pod["node_selector"] is None and declaration.get("node_selector"):
            pod["node_selector"] = dict(declaration["node_selector"])
        if pod["node_affinity"] is None and declaration.get("node_affinity"):
            pod["node_affinity"] = dict(declaration["node_affinity"])
        if pod_id in seen_ids:
            pod["pod_id"] = f"{pod_id}-{canonical_hash(pod)}"
        seen_ids.add(pod["pod_id"])
        pods.append(pod)
    return sorted(pods, key=lambda pod: pod["pod_id"])


def load_dataset(input_path: str | Path) -> Dataset:
    root = Path(input_path)
    files = discover_files(root)
    if not files:
        raise InputValidationError(f"输入目录/文件中没有 JSON/YAML 数据: {root}")
    raw_nodes: list[dict[str, Any]] = []
    raw_declarations: list[dict[str, Any]] = []
    raw_pods: list[dict[str, Any]] = []
    sources: list[str] = []
    for path in files:
        documents = parse_file(path)
        nodes, declarations, pods = classify_documents(path, documents)
        raw_nodes.extend(nodes)
        raw_declarations.extend(declarations)
        raw_pods.extend(pods)
        sources.append(str(path))
    if not raw_nodes:
        raise InputValidationError("节点池清单为空")
    if not raw_declarations:
        raise InputValidationError("工作负载声明为空")
    if not raw_pods:
        raise InputValidationError("待放置 Pod 请求为空")
    nodes = normalize_nodes(raw_nodes)
    declarations = merge_declarations(raw_declarations)
    pods = normalize_pods(raw_pods, declarations)
    validate_canonical_dataset(nodes, declarations, pods)
    return Dataset(nodes=nodes, declarations=declarations, pods=pods, sources=sources)


def load_bundle(*, nodes_path: str | Path | None = None, declarations_path: str | Path | None = None,
                pods_path: str | Path | None = None) -> Dataset:
    if not all([nodes_path, declarations_path, pods_path]):
        return load_dataset(Path(nodes_path or declarations_path or pods_path or "."))
    raw_nodes: list[dict[str, Any]] = []
    raw_declarations: list[dict[str, Any]] = []
    raw_pods: list[dict[str, Any]] = []
    sources = []
    for path, bucket in ((nodes_path, "node"), (declarations_path, "declaration"), (pods_path, "pod")):
        path = Path(path)
        for document in parse_file(path):
            records = document if isinstance(document, list) else [document]
            for index, record in enumerate(records):
                if not isinstance(record, dict):
                    raise InputValidationError(f"{path} 记录必须是对象")
                tagged = {**record, "_source_file": str(path), "_source_index": index}
                if bucket == "node":
                    raw_nodes.append(tagged)
                elif bucket == "declaration":
                    raw_declarations.append(tagged)
                else:
                    raw_pods.append(tagged)
        sources.append(str(path))
    nodes = normalize_nodes(raw_nodes)
    declarations = merge_declarations(raw_declarations)
    pods = normalize_pods(raw_pods, declarations)
    validate_canonical_dataset(nodes, declarations, pods)
    return Dataset(nodes=nodes, declarations=declarations, pods=pods, sources=sources)
