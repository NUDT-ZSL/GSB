from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import yaml


def _rule(
    rule_id: str,
    *,
    topology_key: str = "topology.kubernetes.io/zone",
    max_skew: int = 1,
    policy: str = "DoNotSchedule",
    min_domains: int | None = None,
    pool_ids: list[str] | None = None,
) -> dict[str, Any]:
    rule: dict[str, Any] = {
        "ruleId": rule_id,
        "topologyKey": topology_key,
        "maxSkew": max_skew,
        "whenUnsatisfiable": policy,
    }
    if min_domains is not None:
        rule["minDomains"] = min_domains
    if pool_ids:
        rule["nodePools"] = pool_ids
    return rule


def _node(
    node_id: str,
    pool_id: str,
    zone: str,
    *,
    cpu_cores: int = 16,
    memory_gib: int = 64,
    taints: list[str] | None = None,
    used: dict[str, str] | None = None,
    extra_labels: dict[str, str] | None = None,
) -> dict[str, Any]:
    labels = {
        "topology.kubernetes.io/zone": zone,
        "topology.kubernetes.io/region": "local",
        "topology.kubernetes.io/node-pool": pool_id,
        "node-pool": pool_id,
        "zone": zone,
        "pool": pool_id,
    }
    if extra_labels:
        labels.update(extra_labels)
    node: dict[str, Any] = {
        "nodeId": node_id,
        "name": node_id,
        "poolId": pool_id,
        "zone": zone,
        "labels": labels,
        "capacity": {"cpu": str(cpu_cores), "memory": f"{memory_gib}Gi"},
        "ready": True,
        "status": "Ready",
    }
    if taints:
        node["taints"] = taints
    if used:
        node["used"] = used
    return node


def _pool(pool_id: str, nodes: list[dict[str, Any]], *, zone: str | None = None) -> dict[str, Any]:
    pool: dict[str, Any] = {
        "poolId": pool_id,
        "name": pool_id,
        "labels": {"managed-by": "placement-kernel-generator"},
        "nodes": nodes,
    }
    if zone:
        pool["zone"] = zone
    return pool


def _pod(
    pod_id: str,
    declaration_id: str,
    *,
    workload_id: str,
    version: str,
    cpu: str = "500m",
    memory: str = "1Gi",
    tolerations: list[dict[str, Any]] | None = None,
    labels: dict[str, str] | None = None,
) -> dict[str, Any]:
    pod_labels = {"app": workload_id, "version": version}
    if labels:
        pod_labels.update(labels)
    pod: dict[str, Any] = {
        "podId": pod_id,
        "declarationId": declaration_id,
        "workloadId": workload_id,
        "version": version,
        "labels": pod_labels,
        "resources": {"requests": {"cpu": cpu, "memory": memory}},
    }
    if tolerations:
        pod["tolerations"] = tolerations
    return pod


def generate_dataset_files(out: str | Path, seed: int = 20261212, scale: str = "full") -> dict[str, Any]:
    out_path = Path(out)
    out_path.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    full = scale == "full"
    general_nodes_per_zone = 13 if full else 4
    normal_declaration_count = 10 if full else 2

    node_pools: list[dict[str, Any]] = []
    general_nodes = []
    for zone in ("az-a", "az-b", "az-c"):
        for index in range(general_nodes_per_zone):
            general_nodes.append(_node(f"general-{zone}-{index:02d}", "general", zone, cpu_cores=32, memory_gib=128))
    node_pools.append(_pool("general", general_nodes, zone="az-a"))

    old_nodes = [
        _node("old-a-1", "old-capacity", "old-a", cpu_cores=5, memory_gib=10),
        _node("old-a-2", "old-capacity", "old-a", cpu_cores=5, memory_gib=10),
        _node("old-b-1", "old-capacity", "old-b", cpu_cores=15, memory_gib=20),
        _node("old-b-2", "old-capacity", "old-b", cpu_cores=15, memory_gib=20),
    ]
    node_pools.append(_pool("old-capacity", old_nodes))

    domain_nodes = [
        _node("domain-short-a-1", "domain-short-pool", "ds-a", cpu_cores=8, memory_gib=16),
        _node("domain-short-a-2", "domain-short-pool", "ds-a", cpu_cores=8, memory_gib=16),
        _node("domain-short-b-1", "domain-short-pool", "ds-b", cpu_cores=8, memory_gib=16),
        _node("domain-short-b-2", "domain-short-pool", "ds-b", cpu_cores=8, memory_gib=16),
    ]
    node_pools.append(_pool("domain-short-pool", domain_nodes))

    conflict_nodes = [
        _node("conflict-1", "conflict-diagonal", "za", cpu_cores=16, memory_gib=64,
              extra_labels={"rack": "r1"}),
        _node("conflict-2", "conflict-diagonal", "za", cpu_cores=16, memory_gib=64,
              extra_labels={"rack": "r1"}),
        _node("conflict-3", "conflict-diagonal", "zb", cpu_cores=16, memory_gib=64,
              extra_labels={"rack": "r2"}),
        _node("conflict-4", "conflict-diagonal", "zb", cpu_cores=16, memory_gib=64,
              extra_labels={"rack": "r2"}),
        _node("conflict-5", "conflict-diagonal", "zb", cpu_cores=16, memory_gib=64,
              extra_labels={"rack": "r3"}),
        _node("conflict-6", "conflict-diagonal", "zb", cpu_cores=16, memory_gib=64,
              extra_labels={"rack": "r3"}),
    ]
    node_pools.append(_pool("conflict-diagonal", conflict_nodes))

    taint_nodes = [
        _node("taint-node-1", "taint-blocked-pool", "taint-a", taints=["special-drain=true:NoSchedule"]),
        _node("taint-node-2", "taint-blocked-pool", "taint-a", taints=["special-drain=true:NoSchedule"]),
        _node("taint-node-3", "taint-blocked-pool", "taint-b", taints=["special-drain=true:NoSchedule"]),
    ]
    node_pools.append(_pool("taint-blocked-pool", taint_nodes))

    starved_nodes = [
        _node("starved-1", "resource-starved-pool", "rs-zone", cpu_cores=1, memory_gib=2),
        _node("starved-2", "resource-starved-pool", "rs-zone", cpu_cores=1, memory_gib=2),
    ]
    node_pools.append(_pool("resource-starved-pool", starved_nodes))

    partial_nodes = [
        _node("partial-a-1", "resource-partial-pool", "rp-a", cpu_cores=2, memory_gib=2,
              used={"cpu": "1000m", "memory": "1Gi"}),
        _node("partial-b-1", "resource-partial-pool", "rp-b", cpu_cores=2, memory_gib=2,
              used={"cpu": "1000m", "memory": "1Gi"}),
    ]
    node_pools.append(_pool("resource-partial-pool", partial_nodes))

    declarations: list[dict[str, Any]] = []
    pods: list[dict[str, Any]] = []

    declarations.append({
        "declarationId": "access-new-v2",
        "workloadId": "access-service",
        "version": "v2",
        "labels": {"app": "access-service", "version": "v2", "generation": "new-az"},
        "replicas": 24,
        "nodePoolIds": ["general"],
        "resources": {"requests": {"cpu": "500m", "memory": "1Gi"}},
        "topologySpreadConstraints": [_rule("new-zone-hard", max_skew=1, policy="DoNotSchedule")],
    })
    pods.extend(_pod(f"new-v2-pod-{index:02d}", "access-new-v2", workload_id="access-service", version="v2") for index in range(24))

    declarations.append({
        "declarationId": "access-old-v1",
        "workloadId": "access-service",
        "version": "v1",
        "labels": {"app": "access-service", "version": "v1", "generation": "legacy"},
        "replicas": 40,
        "nodePoolIds": ["old-capacity"],
        "resources": {"requests": {"cpu": "1", "memory": "1Gi"}},
        "topologySpreadConstraints": [_rule("old-zone-soft", max_skew=1, policy="ScheduleAnyway")],
    })
    pods.extend(_pod(f"old-v1-pod-{index:02d}", "access-old-v1", workload_id="access-service", version="v1", cpu="1", memory="1Gi") for index in range(40))

    declarations.append({
        "declarationId": "default-balance",
        "workloadId": "default-balance",
        "version": "v1",
        "replicas": 6,
        "nodePoolIds": ["general"],
        "resources": {"requests": {"cpu": "500m", "memory": "512Mi"}},
        "topologySpreadConstraints": [{"ruleId": "default-zone", "topologyKey": "topology.kubernetes.io/zone"}],
    })
    pods.extend(_pod(f"default-pod-{index:02d}", "default-balance", workload_id="default-balance", version="v1", cpu="500m", memory="512Mi") for index in range(6))

    declarations.append({
        "declarationId": "explicit-balance",
        "workloadId": "explicit-balance",
        "version": "v1",
        "replicas": 6,
        "nodePoolIds": ["general"],
        "resources": {"requests": {"cpu": "500m", "memory": "512Mi"}},
        "topologySpreadConstraints": [_rule("explicit-zone-default", max_skew=1, policy="ScheduleAnyway")],
    })
    pods.extend(_pod(f"explicit-pod-{index:02d}", "explicit-balance", workload_id="explicit-balance", version="v1", cpu="500m", memory="512Mi") for index in range(6))

    for submission, declaration_id in enumerate(("dup-access-submit-a", "dup-access-submit-b")):
        declarations.append({
            "declarationId": declaration_id,
            "workloadId": "dup-access",
            "version": "v7",
            "labels": {"app": "dup-access", "version": "v7"},
            "replicas": 6,
            "submission": submission + 1,
            "nodePoolIds": ["general"],
            "resources": {"requests": {"cpu": "250m", "memory": "256Mi"}},
            "topologySpreadConstraints": [_rule("dup-zone-rule", max_skew=1, policy="DoNotSchedule")],
        })
    for index in range(12):
        ref = "dup-access-submit-a" if index < 6 else "dup-access-submit-b"
        pods.append(_pod(f"dup-v7-pod-{index:02d}", ref, workload_id="dup-access", version="v7", cpu="250m", memory="256Mi"))

    declarations.append({
        "declarationId": "domain-short",
        "workloadId": "domain-short",
        "version": "v1",
        "replicas": 8,
        "nodePoolIds": ["domain-short-pool"],
        "resources": {"requests": {"cpu": "500m", "memory": "1Gi"}},
        "topologySpreadConstraints": [_rule("domain-need-three", max_skew=1, policy="DoNotSchedule", min_domains=3, pool_ids=["domain-short-pool"])],
    })
    pods.extend(_pod(f"domain-short-pod-{index:02d}", "domain-short", workload_id="domain-short", version="v1") for index in range(8))

    declarations.append({
        "declarationId": "conflict-rules",
        "workloadId": "conflict-rules",
        "version": "v1",
        "replicas": 6,
        "nodePoolIds": ["conflict-diagonal"],
        "resources": {"requests": {"cpu": "500m", "memory": "1Gi"}},
        "topologySpreadConstraints": [
            _rule("conflict-zone-zero", topology_key="zone", max_skew=0, policy="DoNotSchedule", pool_ids=["conflict-diagonal"]),
            _rule("conflict-rack-zero", topology_key="rack", max_skew=0, policy="DoNotSchedule", pool_ids=["conflict-diagonal"]),
        ],
    })
    pods.extend(_pod(f"conflict-pod-{index:02d}", "conflict-rules", workload_id="conflict-rules", version="v1") for index in range(6))

    declarations.append({
        "declarationId": "taint-blocked",
        "workloadId": "taint-blocked",
        "version": "v1",
        "replicas": 4,
        "nodePoolIds": ["taint-blocked-pool"],
        "resources": {"requests": {"cpu": "500m", "memory": "1Gi"}},
        "topologySpreadConstraints": [_rule("taint-zone-hard", max_skew=1, policy="DoNotSchedule", pool_ids=["taint-blocked-pool"])],
    })
    pods.extend(_pod(f"taint-pod-{index:02d}", "taint-blocked", workload_id="taint-blocked", version="v1") for index in range(4))

    declarations.append({
        "declarationId": "resource-starved",
        "workloadId": "resource-starved",
        "version": "v1",
        "replicas": 6,
        "nodePoolIds": ["resource-starved-pool"],
        "resources": {"requests": {"cpu": "2", "memory": "4Gi"}},
        "topologySpreadConstraints": [_rule("starved-zone-hard", max_skew=1, policy="DoNotSchedule", pool_ids=["resource-starved-pool"])],
    })
    pods.extend(_pod(f"starved-pod-{index:02d}", "resource-starved", workload_id="resource-starved", version="v1", cpu="2", memory="4Gi") for index in range(6))

    declarations.append({
        "declarationId": "resource-partial",
        "workloadId": "resource-partial",
        "version": "v1",
        "replicas": 8,
        "nodePoolIds": ["resource-partial-pool"],
        "resources": {"requests": {"cpu": "1", "memory": "1Gi"}},
        "topologySpreadConstraints": [_rule("partial-zone-hard", max_skew=1, policy="DoNotSchedule", pool_ids=["resource-partial-pool"])],
    })
    pods.extend(_pod(f"partial-pod-{index:02d}", "resource-partial", workload_id="resource-partial", version="v1", cpu="1", memory="1Gi") for index in range(8))

    cpu_choices = ("250m", "500m", "1")
    memory_choices = ("256Mi", "512Mi", "1Gi")
    for index in range(normal_declaration_count):
        declaration_id = f"load-{index:02d}"
        replica_count = rng.randint(2, 40)
        policy = rng.choice(("DoNotSchedule", "ScheduleAnyway"))
        max_skew = rng.choice((1, 1, 1, 2))
        cpu = rng.choice(cpu_choices)
        memory = rng.choice(memory_choices)
        declarations.append({
            "declarationId": declaration_id,
            "workloadId": f"load-service-{index:02d}",
            "version": "v1",
            "labels": {"app": f"load-service-{index:02d}", "version": "v1"},
            "replicas": replica_count,
            "nodePoolIds": ["general"],
            "resources": {"requests": {"cpu": cpu, "memory": memory}},
            "topologySpreadConstraints": [_rule(f"{declaration_id}-zone", max_skew=max_skew, policy=policy)],
        })
        for pod_index in range(replica_count):
            pods.append(_pod(
                f"{declaration_id}-pod-{pod_index:02d}", declaration_id,
                workload_id=f"load-service-{index:02d}", version="v1", cpu=cpu, memory=memory,
            ))

    expectations = {
        "seed": seed,
        "scale": scale,
        "node_count": sum(len(pool["nodes"]) for pool in node_pools),
        "raw_declaration_records": len(declarations),
        "merged_declaration_count": len({f"{item['workloadId']}::{item['version']}" for item in declarations}),
        "pod_count": len(pods),
        "scenarios": {
            "access-new-v2": {"placed": 24, "hard_max_skew": 1, "zone_counts": {"az-a": 8, "az-b": 8, "az-c": 8}},
            "access-old-v1": {"placed": 40, "soft_max_skew": 20, "degraded_pod_count": 30, "degraded_domain": "old-b", "domain_count": 30},
            "default-balance": {"placed": 6, "normalized_max_skew": 1, "actual_max_skew": 0},
            "explicit-balance": {"placed": 6, "actual_max_skew": 0},
            "dup-access": {"raw_records": 2, "merged_declarations": 1, "pods": 12, "placed": 12},
            "domain-short": {"pods": 8, "status": "unplaceable", "category": "TOPOLOGY_DOMAIN_INSUFFICIENT"},
            "conflict-rules": {"pods": 6, "status": "unplaceable", "category": "HARD_CONSTRAINT_CONFLICT", "rule_count": 2},
            "taint-blocked": {"pods": 4, "status": "queued", "category": "TAINT_MISMATCH"},
            "resource-starved": {"pods": 6, "status": "queued", "category": "RESOURCE_INSUFFICIENT"},
            "resource-partial": {"pods": 8, "placed": 2, "queued": 6, "category": "RESOURCE_INSUFFICIENT"},
        },
        "attribution_counterexample_rate_limit": 0.05,
        "order_difference_rate_limit": 0.01,
        "time_limit_seconds": 90.0,
        "memory_limit_mib": 400.0,
        "relaxed_time_limit_seconds": 140.0,
        "relaxed_memory_limit_mib": 260.0,
    }

    _write_yaml(out_path / "node_pools.yaml", {"apiVersion": "platform.local/v1", "kind": "NodePoolManifest", "nodePools": node_pools})
    _write_yaml(out_path / "workload_declarations.yaml", declarations)
    _write_json(out_path / "pod_requests.json", pods)
    _write_json(out_path / "expectations.json", expectations)
    return expectations


def write_update_fixture(root: str | Path, seed: int = 20261212) -> dict[str, Any]:
    root_path = Path(root)
    base = root_path / "base"
    updated = root_path / "updated"
    base.mkdir(parents=True, exist_ok=True)
    updated.mkdir(parents=True, exist_ok=True)

    base_nodes = [
        _node("update-taint-1", "update-taint-pool", "ut-a", taints=["draining=true:NoSchedule"]),
        _node("update-taint-2", "update-taint-pool", "ut-a", taints=["draining=true:NoSchedule"]),
        _node("update-taint-3", "update-taint-pool", "ut-b", taints=["draining=true:NoSchedule"]),
        _node("update-resource-1", "update-resource-pool", "ur-a", cpu_cores=1, memory_gib=2),
        _node("update-resource-2", "update-resource-pool", "ur-b", cpu_cores=1, memory_gib=2),
    ]
    updated_nodes = [
        _node("update-taint-1", "update-taint-pool", "ut-a"),
        _node("update-taint-2", "update-taint-pool", "ut-a"),
        _node("update-taint-3", "update-taint-pool", "ut-b"),
        _node("update-resource-1", "update-resource-pool", "ur-a", cpu_cores=16, memory_gib=64),
        _node("update-resource-2", "update-resource-pool", "ur-b", cpu_cores=16, memory_gib=64),
    ]
    declarations = [
        {
            "declarationId": "update-taint",
            "workloadId": "update-taint",
            "version": "v1",
            "replicas": 4,
            "nodePoolIds": ["update-taint-pool"],
            "resources": {"requests": {"cpu": "500m", "memory": "1Gi"}},
            "topologySpreadConstraints": [_rule("update-taint-zone", max_skew=1, policy="DoNotSchedule", pool_ids=["update-taint-pool"])],
        },
        {
            "declarationId": "update-resource",
            "workloadId": "update-resource",
            "version": "v1",
            "replicas": 6,
            "nodePoolIds": ["update-resource-pool"],
            "resources": {"requests": {"cpu": "2", "memory": "4Gi"}},
            "topologySpreadConstraints": [_rule("update-resource-zone", max_skew=1, policy="DoNotSchedule", pool_ids=["update-resource-pool"])],
        },
    ]
    pods = [
        _pod(f"update-taint-pod-{index}", "update-taint", workload_id="update-taint", version="v1")
        for index in range(4)
    ] + [
        _pod(f"update-resource-pod-{index}", "update-resource", workload_id="update-resource", version="v1", cpu="2", memory="4Gi")
        for index in range(6)
    ]

    for directory, nodes in ((base, base_nodes), (updated, updated_nodes)):
        pools = [_pool("update-taint-pool", nodes[:3]), _pool("update-resource-pool", nodes[3:])]
        _write_yaml(directory / "node_pools.yaml", {"apiVersion": "platform.local/v1", "kind": "NodePoolManifest", "nodePools": pools})
        _write_yaml(directory / "workload_declarations.yaml", declarations)
        _write_json(directory / "pod_requests.json", pods)
    return {"base": str(base), "updated": str(updated), "taint_pods": 4, "resource_pods": 6}


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def _write_yaml(path: Path, value: Any) -> None:
    path.write_text(yaml.safe_dump(value, allow_unicode=True, sort_keys=False, width=120) + "\n", encoding="utf-8")
