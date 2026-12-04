from __future__ import annotations

import argparse
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .util import write_json


SUPPORTED_PROFILES = (
    "hard_block",
    "soft_stack",
    "label_missing",
    "no_existing_match",
    "rebalance",
)

PROFILE_BRANCHES = {
    "hard_block": ["hard_constraint_block"],
    "soft_stack": ["soft_constraint_stacking"],
    "label_missing": ["label_missing"],
    "no_existing_match": ["no_existing_match"],
    "rebalance": ["rebalance_suggestion"],
}


@dataclass(frozen=True)
class ProfileDefaults:
    domains: int
    nodes_per_domain: int
    capacity: int
    rollout_count: int
    max_skew: int
    when_unsatisfiable: str
    existing_counts: tuple[int, ...]
    offline_domains: tuple[int, ...]
    invalid_nodes: int
    scale_down_count: int


PROFILE_DEFAULTS = {
    "hard_block": ProfileDefaults(
        domains=3,
        nodes_per_domain=1,
        capacity=6,
        rollout_count=3,
        max_skew=1,
        when_unsatisfiable="DoNotSchedule",
        existing_counts=(3, 0, 0),
        offline_domains=(2,),
        invalid_nodes=0,
        scale_down_count=0,
    ),
    "soft_stack": ProfileDefaults(
        domains=3,
        nodes_per_domain=1,
        capacity=8,
        rollout_count=5,
        max_skew=1,
        when_unsatisfiable="ScheduleAnyway",
        existing_counts=(1, 1, 0),
        offline_domains=(1, 2),
        invalid_nodes=0,
        scale_down_count=0,
    ),
    "label_missing": ProfileDefaults(
        domains=3,
        nodes_per_domain=1,
        capacity=6,
        rollout_count=2,
        max_skew=1,
        when_unsatisfiable="DoNotSchedule",
        existing_counts=(1, 1, 0),
        offline_domains=(),
        invalid_nodes=2,
        scale_down_count=0,
    ),
    "no_existing_match": ProfileDefaults(
        domains=3,
        nodes_per_domain=1,
        capacity=6,
        rollout_count=3,
        max_skew=1,
        when_unsatisfiable="DoNotSchedule",
        existing_counts=(0, 0, 0),
        offline_domains=(),
        invalid_nodes=0,
        scale_down_count=0,
    ),
    "rebalance": ProfileDefaults(
        domains=3,
        nodes_per_domain=1,
        capacity=8,
        rollout_count=2,
        max_skew=1,
        when_unsatisfiable="DoNotSchedule",
        existing_counts=(4, 1, 1),
        offline_domains=(),
        invalid_nodes=0,
        scale_down_count=1,
    ),
}


def _excel_letters(index: int) -> str:
    value = index
    letters = ""
    while True:
        letters = chr(65 + value % 26) + letters
        value = value // 26 - 1
        if value < 0:
            break
    return letters


def _domain_label(seed: int, index: int) -> str:
    return f"berth-{seed % 997:03d}-{_excel_letters(index)}"


def _node_name(seed: int, domain: str, index: int) -> str:
    return f"node-{seed % 997:03d}-{domain.rsplit('-', 1)[-1].lower()}-{index + 1}"


def _existing_counts(profile: str, domains: int, skew_level: int) -> list[int]:
    defaults = PROFILE_DEFAULTS[profile]
    counts = [0] * domains
    for index in range(min(domains, len(defaults.existing_counts))):
        counts[index] = defaults.existing_counts[index]
    if profile == "hard_block":
        counts[0] = 2 + max(1, skew_level)
    elif profile == "rebalance":
        counts[0] = 3 + max(1, skew_level)
    elif profile in {"soft_stack", "label_missing"}:
        for index in range(domains):
            counts[index] = 1 if index < min(2, domains) else 0
    elif profile == "no_existing_match":
        counts = [0] * domains
    return counts


def _pod(
    name: str,
    labels: dict[str, str],
    *,
    node_name: str | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {"name": name, "labels": dict(labels)}
    if node_name is not None:
        row["nodeName"] = node_name
    return row


def build_scenario(
    *,
    seed: int = 20261204,
    profile: str = "hard_block",
    domains: int | None = None,
    nodes_per_domain: int | None = None,
    capacity: int | None = None,
    rollout_count: int | None = None,
    skew_level: int = 1,
) -> dict[str, Any]:
    if profile not in SUPPORTED_PROFILES:
        raise ValueError(f"unknown profile {profile!r}")
    defaults = PROFILE_DEFAULTS[profile]
    domain_count = domains if domains is not None else defaults.domains
    node_count = (
        nodes_per_domain
        if nodes_per_domain is not None
        else defaults.nodes_per_domain
    )
    node_capacity = capacity if capacity is not None else defaults.capacity
    rollout_total = (
        rollout_count if rollout_count is not None else defaults.rollout_count
    )
    if domain_count < 1:
        raise ValueError("domains must be at least 1")
    if profile == "hard_block" and domain_count < 2:
        raise ValueError("hard_block profile requires at least 2 domains")
    if profile == "rebalance" and domain_count < 2:
        raise ValueError("rebalance profile requires at least 2 domains")
    if node_count < 1:
        raise ValueError("nodes_per_domain must be at least 1")
    if node_capacity < 1:
        raise ValueError("capacity must be at least 1")
    if rollout_total < 0:
        raise ValueError("rollout_count must be non-negative")
    if skew_level < 0:
        raise ValueError("skew_level must be non-negative")

    rng = random.Random(seed)
    suffix = f"{seed % 997:03d}"
    group_id = f"shore-service-{suffix}"
    topology_key = "topology.kubernetes.io/zone"
    domain_ids = [_domain_label(seed, index) for index in range(domain_count)]
    counts = _existing_counts(profile, domain_count, skew_level)
    capacity_base = node_capacity

    nodes: list[dict[str, Any]] = []
    node_domains: dict[str, str] = {}
    per_node_alloc: dict[str, int] = {}
    for domain_index, domain in enumerate(domain_ids):
        for node_index in range(node_count):
            name = _node_name(seed, domain, node_index)
            jitter = rng.randint(0, 1) if profile != "hard_block" else 0
            allocatable = max(1, capacity_base + jitter)
            nodes.append(
                {
                    "name": name,
                    "labels": {
                        "app.kubernetes.io/part-of": "harbor-dispatch",
                        topology_key: domain,
                    },
                    "allocatablePods": allocatable,
                }
            )
            node_domains[name] = domain
            per_node_alloc[name] = allocatable

    invalid_node_names: list[str] = []
    if profile == "label_missing":
        expected_invalid = max(2, defaults.invalid_nodes)
        for index in range(expected_invalid):
            name = f"node-{suffix}-label-defect-{index + 1}"
            labels: dict[str, str] = {
                "app.kubernetes.io/part-of": "harbor-dispatch",
            }
            if index == 0:
                labels["topology.kubernetes.io/rack"] = f"rack-{suffix}-{index + 1}"
            else:
                labels[topology_key] = ""
            nodes.append(
                {
                    "name": name,
                    "labels": labels,
                    "allocatablePods": max(2, capacity_base),
                }
            )
            invalid_node_names.append(name)

    labels = {
        "app": group_id,
        "component": "shore-base-service",
    }
    existing_pods: list[dict[str, Any]] = []
    group_declared_pods: list[dict[str, Any]] = []
    pod_sequence = 0

    def next_name(kind: str) -> str:
        nonlocal pod_sequence
        name = f"{group_id}-{kind}-{pod_sequence:02d}-{suffix}"
        pod_sequence += 1
        return name

    def append_pod(
        *,
        kind: str,
        node_name: str,
        labels_override: dict[str, str] | None = None,
        existing: bool,
    ) -> str:
        name = next_name(kind)
        pod_labels = dict(labels)
        if labels_override:
            pod_labels.update(labels_override)
        pod = _pod(name, pod_labels, node_name=node_name)
        group_declared_pods.append(_pod(name, pod_labels))
        if existing:
            existing_pods.append(pod)
        return name

    if profile != "no_existing_match":
        for domain_index, count in enumerate(counts):
            node_name = _node_name(seed, domain_ids[domain_index], 0)
            for _ in range(count):
                append_pod(kind="existing", node_name=node_name, existing=True)

    if profile == "label_missing":
        for index, node_name in enumerate(invalid_node_names):
            for _ in range(2):
                append_pod(
                    kind="existing-defect",
                    node_name=node_name,
                    labels_override={
                        "placement": f"unclassified-{index + 1}"
                    },
                    existing=True,
                )

    rollout_pods: list[dict[str, Any]] = []
    for index in range(rollout_total):
        name = next_name("rollout")
        pod_labels = dict(labels)
        pod_labels["upgrade"] = f"wave-{index + 1}"
        rollout_pods.append(_pod(name, pod_labels))
        group_declared_pods.append(_pod(name, pod_labels))

    events: list[dict[str, Any]] = []
    event_time = 1
    if profile in {"soft_stack"}:
        for domain_index in defaults.offline_domains:
            if domain_index >= domain_count:
                continue
            for node_index in range(node_count):
                events.append(
                    {
                        "t": event_time,
                        "type": "node_offline",
                        "node": _node_name(seed, domain_ids[domain_index], node_index),
                        "reason": "berth retrofit",
                    }
                )
                event_time += 1
    elif profile == "hard_block":
        for domain_index in defaults.offline_domains:
            if domain_index >= domain_count:
                continue
            for node_index in range(node_count):
                events.append(
                    {
                        "t": event_time,
                        "type": "node_offline",
                        "node": _node_name(seed, domain_ids[domain_index], node_index),
                        "reason": "berth retrofit",
                    }
                )
                event_time += 1

    if profile == "rebalance" and defaults.scale_down_count:
        removable = [pod for pod in existing_pods if pod["name"].find("existing") >= 0]
        removable.sort(key=lambda item: item["name"])
        for pod in removable[: defaults.scale_down_count]:
            events.append(
                {
                    "t": event_time,
                    "type": "scale_down",
                    "group": group_id,
                    "pod": pod["name"],
                    "reason": "retire old replica during rollout",
                }
            )
            event_time += 1

    if rollout_pods:
        events.append(
            {
                "t": event_time,
                "type": "rollout",
                "group": group_id,
                "pods": rollout_pods,
                "reason": "rolling upgrade of shore-base services",
            }
        )
        event_time += 1

    if profile == "hard_block":
        events.append(
            {
                "t": event_time,
                "type": "schedule_pending",
                "group": group_id,
                "reason": "retry blocked rollout pods",
            }
        )

    constraints = [
        {
            "maxSkew": defaults.max_skew,
            "whenUnsatisfiable": defaults.when_unsatisfiable,
            "topologyKey": topology_key,
            "labelSelector": {"matchLabels": {"app": group_id}},
        }
    ]
    scenario = {
        "formatVersion": 1,
        "seed": seed,
        "profile": profile,
        "generator": {
            "kind": "local-deterministic",
            "profile": profile,
            "seed": seed,
            "domains": domain_count,
            "nodesPerDomain": node_count,
            "capacity": node_capacity,
            "rolloutCount": rollout_total,
            "skewLevel": skew_level,
        },
        "groups": [
            {
                "name": group_id,
                "templateLabels": labels,
                "pods": group_declared_pods,
                "topologySpreadConstraints": constraints,
            }
        ],
        "nodes": nodes,
        "existingPods": existing_pods,
        "events": events,
    }
    return scenario


def build_truth(scenario: dict[str, Any]) -> dict[str, Any]:
    profile = scenario["profile"]
    group = scenario["groups"][0]
    topology_key = group["topologySpreadConstraints"][0]["topologyKey"]
    initial_counts: dict[str, int] = {}
    for node in scenario["nodes"]:
        domain = node["labels"].get(topology_key)
        if not isinstance(domain, str) or not domain:
            continue
        initial_counts.setdefault(domain, 0)
    for pod in scenario["existingPods"]:
        node = next(
            (item for item in scenario["nodes"] if item["name"] == pod["nodeName"]),
            None,
        )
        if node is None:
            continue
        domain = node["labels"].get(topology_key)
        if isinstance(domain, str) and domain:
            initial_counts[domain] = initial_counts.get(domain, 0) + 1
    max_skew = group["topologySpreadConstraints"][0]["maxSkew"]
    skews = list(initial_counts.values())
    initial_skew = (max(skews) - min(skews)) if skews else 0
    missing_nodes = [
        node["name"]
        for node in scenario["nodes"]
        if not isinstance(node["labels"].get(topology_key), str)
        or not node["labels"].get(topology_key)
    ]
    return {
        "schemaVersion": 1,
        "seed": scenario["seed"],
        "profile": profile,
        "deterministic": True,
        "expectedBranches": PROFILE_BRANCHES[profile],
        "initialFaultDomainCounts": dict(sorted(initial_counts.items())),
        "initialObservedSkew": initial_skew,
        "initialWithinMaxSkew": initial_skew <= max_skew,
        "maxSkew": max_skew,
        "excludedLabelNodes": sorted(missing_nodes),
        "existingPodCount": len(scenario["existingPods"]),
        "eventCount": len(scenario["events"]),
        "eventTypes": sorted({event["type"] for event in scenario["events"]}),
    }


def generate_samples(
    *,
    out_dir: str | Path,
    seed: int = 20261204,
    profiles: list[str] | None = None,
    domains: int | None = None,
    nodes_per_domain: int | None = None,
    capacity: int | None = None,
    rollout_count: int | None = None,
    skew_level: int = 1,
) -> list[dict[str, Any]]:
    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    selected = profiles or list(SUPPORTED_PROFILES)
    generated: list[dict[str, Any]] = []
    for profile in selected:
        scenario = build_scenario(
            seed=seed,
            profile=profile,
            domains=domains,
            nodes_per_domain=nodes_per_domain,
            capacity=capacity,
            rollout_count=rollout_count,
            skew_level=skew_level,
        )
        truth = build_truth(scenario)
        scenario_path = output / f"{profile}.json"
        truth_path = output / f"{profile}.truth.json"
        write_json(scenario_path, scenario)
        write_json(truth_path, truth)
        generated.append(
            {
                "profile": profile,
                "scenario": str(scenario_path),
                "truth": str(truth_path),
            }
        )
    return generated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate deterministic local harbor scheduling samples."
    )
    parser.add_argument("--out-dir", default="samples", help="output directory")
    parser.add_argument("--seed", type=int, default=20261204)
    parser.add_argument(
        "--profiles",
        nargs="+",
        choices=SUPPORTED_PROFILES,
        default=list(SUPPORTED_PROFILES),
    )
    parser.add_argument("--domains", type=int)
    parser.add_argument("--nodes-per-domain", type=int)
    parser.add_argument("--capacity", type=int)
    parser.add_argument("--rollout-count", type=int)
    parser.add_argument("--skew-level", type=int, default=1)
    args = parser.parse_args(argv)
    try:
        generated = generate_samples(
            out_dir=args.out_dir,
            seed=args.seed,
            profiles=args.profiles,
            domains=args.domains,
            nodes_per_domain=args.nodes_per_domain,
            capacity=args.capacity,
            rollout_count=args.rollout_count,
            skew_level=args.skew_level,
        )
    except ValueError as exc:
        print(f"generator error: {exc}", file=sys.stderr)
        return 2
    for item in generated:
        print(f"generated {item['profile']}: {item['scenario']}")
    return 0
