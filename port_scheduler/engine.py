from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import (
    Constraint,
    EventSpec,
    GroupSpec,
    NodeSpec,
    PodSpec,
    ScenarioSpec,
    normalize_scenario,
)
from .labels import selector_matches


@dataclass
class RuntimeNode:
    spec: NodeSpec
    online: bool


@dataclass
class RuntimePod:
    name: str
    labels: dict[str, str]
    node_name: str
    group_id: str | None
    origin: str
    bound_t: int
    topology_labels: dict[str, str] | None = None


@dataclass
class PendingPod:
    pod: PodSpec
    group_id: str
    enqueued_t: int
    seq: int
    source: str
    last_decision: dict[str, Any] | None = None


@dataclass
class TopologyResolution:
    domain: str | None
    issue: dict[str, Any] | None


@dataclass
class ConstraintView:
    constraint: Constraint
    domains: list[str]
    counts: np.ndarray
    nodes_by_domain: dict[str, list[str]]
    pods_by_domain: dict[str, list[str]]
    free_by_domain: dict[str, int]
    matching_pods: list[str]
    global_matching_count: int
    min_count: int
    max_count: int
    observed_skew: int
    no_candidate_domains: bool
    no_matching_pods: bool
    matching_pods_on_unclassified_nodes: bool
    probe: dict[str, Any] = field(default_factory=dict)


@dataclass
class RuntimeState:
    scenario: ScenarioSpec
    nodes: dict[str, RuntimeNode]
    active_pods: dict[str, RuntimePod]
    terminated: set[str]
    pending: list[PendingPod]
    decisions: list[dict[str, Any]]
    attribution: list[dict[str, Any]]
    seen_label_issues: dict[str, dict[str, Any]]
    event_errors: list[dict[str, Any]]
    current_t: int = 0

    def add_attribution(
        self,
        category: str,
        code: str,
        message: str,
        *,
        t: int | None = None,
        group: str | None = None,
        pod: str | None = None,
        **extra: Any,
    ) -> None:
        row: dict[str, Any] = {
            "t": self.current_t if t is None else t,
            "category": category,
            "code": code,
            "message": message,
        }
        if group is not None:
            row["group"] = group
        if pod is not None:
            row["pod"] = pod
        row.update(extra)
        self.attribution.append(row)


def _node_usage(state: RuntimeState, node_name: str) -> int:
    return sum(
        1 for pod in state.active_pods.values() if pod.node_name == node_name
    )


def _node_free(state: RuntimeState, node: RuntimeNode) -> int:
    return max(0, node.spec.capacity - _node_usage(state, node.spec.name))


def _topology_source(node: NodeSpec) -> dict[str, str]:
    if node.topology_labels is not None:
        return node.topology_labels
    return node.labels


def _resolve_node_topology(node: NodeSpec, topology_key: str) -> TopologyResolution:
    source = _topology_source(node)
    available_keys = sorted(source)
    if topology_key not in source:
        mismatch = node.topology_labels is not None or any(
            key.startswith("topology.") for key in source
        )
        code = "topology_key_mismatch" if mismatch else "topology_label_missing"
        return TopologyResolution(
            domain=None,
            issue={
                "scope": "node",
                "node": node.name,
                "topologyKey": topology_key,
                "code": code,
                "availableTopologyKeys": available_keys,
                "message": (
                    f"node {node.name} does not expose topology key {topology_key}; "
                    "it is excluded from every fault-domain distribution"
                ),
            },
        )
    value = source[topology_key]
    if not isinstance(value, str) or not value.strip():
        return TopologyResolution(
            domain=None,
            issue={
                "scope": "node",
                "node": node.name,
                "topologyKey": topology_key,
                "code": "topology_label_empty",
                "availableTopologyKeys": available_keys,
                "message": (
                    f"node {node.name} has an empty topology value for {topology_key}; "
                    "it is excluded from every fault-domain distribution"
                ),
            },
        )
    return TopologyResolution(domain=value, issue=None)


def _pod_topology_issue(
    pod: RuntimePod,
    node_domain: str,
    topology_key: str,
) -> dict[str, Any] | None:
    if pod.topology_labels is None:
        return None
    if topology_key not in pod.topology_labels:
        return {
            "scope": "pod",
            "pod": pod.name,
            "node": pod.node_name,
            "topologyKey": topology_key,
            "code": "pod_topology_label_missing",
            "message": (
                f"pod {pod.name} has a topologyLabels snapshot without {topology_key}; "
                "the pod is excluded from this fault-domain distribution"
            ),
        }
    value = pod.topology_labels[topology_key]
    if not isinstance(value, str) or not value.strip():
        return {
            "scope": "pod",
            "pod": pod.name,
            "node": pod.node_name,
            "topologyKey": topology_key,
            "code": "pod_topology_label_empty",
            "message": (
                f"pod {pod.name} has an empty topology value for {topology_key}; "
                "the pod is excluded from this fault-domain distribution"
            ),
        }
    if value != node_domain:
        return {
            "scope": "pod",
            "pod": pod.name,
            "node": pod.node_name,
            "topologyKey": topology_key,
            "code": "pod_topology_label_mismatch",
            "podDomain": value,
            "nodeDomain": node_domain,
            "message": (
                f"pod {pod.name} reports {topology_key}={value!r} but node "
                f"{pod.node_name} reports {node_domain!r}; the pod is excluded"
            ),
        }
    return None


def _skew_metrics(counts: np.ndarray) -> tuple[int, int, int]:
    if counts.size == 0:
        return 0, 0, 0
    minimum = int(counts.min())
    maximum = int(counts.max())
    return minimum, maximum, maximum - minimum


def _probe_constraint(
    constraint: Constraint,
    domains: list[str],
    counts: np.ndarray,
    observed_skew: int,
) -> dict[str, Any]:
    if not domains:
        return {
            "topologyKey": constraint.topology_key,
            "whenUnsatisfiable": constraint.when_unsatisfiable,
            "maxSkew": constraint.max_skew,
            "rejectedDomains": [],
            "admissibleDomains": [],
            "projectedSkewByDomain": {},
            "reason": "no candidate fault domain is available",
        }
    identity = np.eye(len(domains), dtype=np.int64)
    prospective_counts = counts[None, :] + identity
    prospective_skews = (
        prospective_counts.max(axis=1) - prospective_counts.min(axis=1)
    )
    projected = {
        domain: int(prospective_skews[index])
        for index, domain in enumerate(domains)
    }
    rejected: list[dict[str, Any]] = []
    admissible: list[str] = []
    for index, domain in enumerate(domains):
        post_skew = int(prospective_skews[index])
        hard_reject = (
            constraint.when_unsatisfiable == "DoNotSchedule"
            and post_skew > constraint.max_skew
        )
        if hard_reject:
            after = counts.copy()
            after[index] += 1
            rejected.append(
                {
                    "domain": domain,
                    "topologyKey": constraint.topology_key,
                    "code": "max_skew_exceeded",
                    "maxSkew": constraint.max_skew,
                    "observedSkewBefore": observed_skew,
                    "projectedSkew": post_skew,
                    "countsBefore": {
                        name: int(counts[pos]) for pos, name in enumerate(domains)
                    },
                    "countsAfter": {
                        name: int(after[pos]) for pos, name in enumerate(domains)
                    },
                    "reason": (
                        f"placing one replica in {domain!r} raises skew to "
                        f"{post_skew}, above maxSkew={constraint.max_skew}"
                    ),
                }
            )
        else:
            admissible.append(domain)
    return {
        "topologyKey": constraint.topology_key,
        "whenUnsatisfiable": constraint.when_unsatisfiable,
        "maxSkew": constraint.max_skew,
        "rejectedDomains": rejected,
        "admissibleDomains": admissible,
        "projectedSkewByDomain": projected,
        "reason": (
            "all candidate domains satisfy the post-placement maxSkew rule"
            if not rejected
            else (
                f"{len(rejected)} domain(s) would exceed maxSkew="
                f"{constraint.max_skew} after placement"
            )
        ),
    }


def _constraint_view(
    state: RuntimeState,
    group: GroupSpec,
    constraint: Constraint,
) -> tuple[ConstraintView, list[dict[str, Any]]]:
    nodes_by_domain: dict[str, list[str]] = {}
    for node_name in sorted(state.nodes):
        node = state.nodes[node_name]
        if not node.online:
            continue
        resolution = _resolve_node_topology(node.spec, constraint.topology_key)
        if resolution.issue is not None:
            continue
        assert resolution.domain is not None
        nodes_by_domain.setdefault(resolution.domain, []).append(node_name)

    domains = sorted(nodes_by_domain)
    domain_index = {domain: index for index, domain in enumerate(domains)}
    counts = np.zeros(len(domains), dtype=np.int64)
    pods_by_domain: dict[str, list[str]] = {domain: [] for domain in domains}
    matching_pods: list[str] = []
    global_matching_count = 0
    issues: list[dict[str, Any]] = []

    for pod_name in sorted(state.active_pods):
        pod = state.active_pods[pod_name]
        if not selector_matches(constraint.selector, pod.labels):
            continue
        global_matching_count += 1
        node = state.nodes.get(pod.node_name)
        if node is None or not node.online:
            issues.append(
                {
                    "scope": "pod",
                    "pod": pod.name,
                    "node": pod.node_name,
                    "topologyKey": constraint.topology_key,
                    "code": "pod_node_not_candidate",
                    "message": (
                        f"pod {pod.name} is on non-candidate node {pod.node_name}; "
                        "it is excluded from the fault-domain distribution"
                    ),
                }
            )
            continue
        resolution = _resolve_node_topology(node.spec, constraint.topology_key)
        if resolution.issue is not None:
            issue = dict(resolution.issue)
            issue["affectedMatchingPods"] = [pod.name]
            issues.append(issue)
            continue
        assert resolution.domain is not None
        pod_issue = _pod_topology_issue(
            pod, resolution.domain, constraint.topology_key
        )
        if pod_issue is not None:
            issues.append(pod_issue)
            continue
        if resolution.domain not in domain_index:
            continue
        counts[domain_index[resolution.domain]] += 1
        pods_by_domain[resolution.domain].append(pod.name)
        matching_pods.append(pod.name)

    free_by_domain: dict[str, int] = {}
    for domain, node_names in nodes_by_domain.items():
        total_free = 0
        for node_name in node_names:
            total_free += _node_free(state, state.nodes[node_name])
        free_by_domain[domain] = total_free

    minimum, maximum, observed = _skew_metrics(counts)
    no_candidate_domains = not domains
    no_matching_pods = global_matching_count == 0
    unclassified = global_matching_count > 0 and len(matching_pods) == 0
    probe = _probe_constraint(constraint, domains, counts, observed)
    view = ConstraintView(
        constraint=constraint,
        domains=domains,
        counts=counts,
        nodes_by_domain=nodes_by_domain,
        pods_by_domain=pods_by_domain,
        free_by_domain=free_by_domain,
        matching_pods=sorted(matching_pods),
        global_matching_count=global_matching_count,
        min_count=minimum,
        max_count=maximum,
        observed_skew=observed,
        no_candidate_domains=no_candidate_domains,
        no_matching_pods=no_matching_pods,
        matching_pods_on_unclassified_nodes=unclassified,
        probe=probe,
    )
    return view, issues


def _collect_label_issues(
    state: RuntimeState,
    views: dict[str, dict[int, ConstraintView]],
) -> list[dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for group in state.scenario.groups:
        if not group.valid:
            continue
        for constraint in group.constraints:
            for node_name in sorted(state.nodes):
                node = state.nodes[node_name]
                if not node.online:
                    continue
                resolution = _resolve_node_topology(node.spec, constraint.topology_key)
                if resolution.issue is None:
                    continue
                issue = dict(resolution.issue)
                affected = [
                    pod.name
                    for pod in sorted(state.active_pods.values(), key=lambda item: item.name)
                    if pod.node_name == node_name
                    and selector_matches(constraint.selector, pod.labels)
                ]
                issue["group"] = group.id
                issue["affectedMatchingPods"] = affected
                if node.spec.topology_labels is not None:
                    issue["topologyLabels"] = dict(
                        sorted(node.spec.topology_labels.items())
                    )
                key = (
                    f"{group.id}|{constraint.index}|node|{node_name}|"
                    f"{issue['code']}|{constraint.topology_key}"
                )
                rows[key] = issue

            for pod in sorted(state.active_pods.values(), key=lambda item: item.name):
                if not selector_matches(constraint.selector, pod.labels):
                    continue
                node = state.nodes.get(pod.node_name)
                if node is None or not node.online:
                    continue
                node_resolution = _resolve_node_topology(
                    node.spec, constraint.topology_key
                )
                if node_resolution.domain is None:
                    continue
                pod_issue = _pod_topology_issue(
                    pod, node_resolution.domain, constraint.topology_key
                )
                if pod_issue is None:
                    continue
                record = dict(pod_issue)
                record["group"] = group.id
                key = (
                    f"{group.id}|{constraint.index}|pod|{pod.name}|"
                    f"{record['code']}|{constraint.topology_key}"
                )
                rows[key] = record

    return [rows[key] for key in sorted(rows)]


def _build_views(
    state: RuntimeState, group: GroupSpec
) -> tuple[dict[int, ConstraintView], list[dict[str, Any]]]:
    views: dict[int, ConstraintView] = {}
    issues: list[dict[str, Any]] = []
    for constraint in group.constraints:
        view, view_issues = _constraint_view(state, group, constraint)
        views[constraint.index] = view
        issues.extend(view_issues)
    return views, issues


def _candidate_scores(
    state: RuntimeState,
    group: GroupSpec,
    views: dict[int, ConstraintView],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    eligible: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    accepted_by_index = {
        index: set(view.probe.get("admissibleDomains", []))
        for index, view in views.items()
    }

    for node_name in sorted(state.nodes):
        node = state.nodes[node_name]
        if not node.online:
            excluded.append(
                {
                    "node": node_name,
                    "code": "node_offline",
                    "reason": "node is offline",
                }
            )
            continue
        domains: list[str] = []
        domain_refs: list[dict[str, str]] = []
        unsupported = False
        hard_rejected = False
        for constraint in group.constraints:
            resolution = _resolve_node_topology(node.spec, constraint.topology_key)
            if resolution.issue is not None:
                unsupported = True
                excluded.append(
                    {
                        "node": node_name,
                        "code": resolution.issue["code"],
                        "topologyKey": constraint.topology_key,
                        "reason": resolution.issue["message"],
                    }
                )
                break
            assert resolution.domain is not None
            domains.append(resolution.domain)
            domain_refs.append(
                {
                    "topologyKey": constraint.topology_key,
                    "domain": resolution.domain,
                }
            )
            if (
                constraint.when_unsatisfiable == "DoNotSchedule"
                and resolution.domain not in accepted_by_index[constraint.index]
            ):
                hard_rejected = True
        if unsupported:
            continue
        if hard_rejected:
            excluded.append(
                {
                    "node": node_name,
                    "code": "hard_rejected_domain",
                    "domains": domains,
                    "reason": (
                        "the node belongs to a fault domain rejected by "
                        "DoNotSchedule maxSkew admission"
                    ),
                }
            )
            continue
        free_capacity = _node_free(state, node)
        if free_capacity <= 0:
            excluded.append(
                {
                    "node": node_name,
                    "code": "capacity_exhausted",
                    "domains": domains,
                    "reason": (
                        f"node has no free allocatable pod slot "
                        f"(capacity={node.spec.capacity}, usage={_node_usage(state, node_name)})"
                    ),
                }
            )
            continue
        eligible.append(
            {
                "node": node_name,
                "domains": domains,
                "domainRefs": domain_refs,
                "freeCapacity": free_capacity,
            }
        )

    if not eligible:
        return [], excluded

    delta_vector = np.zeros(len(eligible), dtype=np.int64)
    free_vector = np.zeros(len(eligible), dtype=np.int64)
    for position, candidate in enumerate(eligible):
        free_vector[position] = candidate["freeCapacity"]
        for constraint_position, constraint in enumerate(group.constraints):
            domain = candidate["domains"][constraint_position]
            view = views[constraint.index]
            projected = int(view.probe["projectedSkewByDomain"][domain])
            delta_vector[position] += projected - view.observed_skew

    order = sorted(
        range(len(eligible)),
        key=lambda index: (
            int(delta_vector[index]),
            -int(free_vector[index]),
            tuple(eligible[index]["domains"]),
            eligible[index]["node"],
        ),
    )
    ranked: list[dict[str, Any]] = []
    for rank, position in enumerate(order, start=1):
        candidate = dict(eligible[position])
        candidate["rank"] = rank
        candidate["skewDelta"] = int(delta_vector[position])
        candidate["skewDeltas"] = []
        for constraint_position, constraint in enumerate(group.constraints):
            domain = candidate["domains"][constraint_position]
            view = views[constraint.index]
            projected = int(view.probe["projectedSkewByDomain"][domain])
            candidate["skewDeltas"].append(
                {
                    "constraintIndex": constraint.index,
                    "topologyKey": constraint.topology_key,
                    "domain": domain,
                    "delta": projected - view.observed_skew,
                }
            )
        ranked.append(candidate)
    return ranked, excluded


def _schedule_one(
    state: RuntimeState,
    pending: PendingPod,
    group: GroupSpec,
    t: int,
) -> tuple[dict[str, Any], bool]:
    pod = pending.pod
    decision: dict[str, Any] = {
        "t": t,
        "group": group.id,
        "pod": pod.name,
        "labels": dict(sorted(pod.labels.items())),
        "source": pending.source,
        "enqueuedT": pending.enqueued_t,
        "status": "unbound",
        "node": None,
        "domains": [],
        "candidateScores": [],
        "rejectedDomains": [],
        "constraintFilters": [],
        "reason": "",
        "reasonCode": "",
        "retry": False,
        "terminal": False,
    }

    if not group.valid:
        decision.update(
            status="invalid_constraint",
            reasonCode="invalid_constraint",
            reason="the group declaration has invalid topologySpreadConstraints",
            terminal=True,
            retry=False,
        )
        return decision, False

    if pod.name in state.active_pods:
        decision.update(
            status="invalid_pod",
            reasonCode="duplicate_active_pod",
            reason=f"pod {pod.name!r} is already active",
            terminal=True,
        )
        return decision, False
    if pod.name in state.terminated:
        decision.update(
            status="invalid_pod",
            reasonCode="terminated_pod",
            reason=f"pod {pod.name!r} was already scaled down or evicted",
            terminal=True,
        )
        return decision, False
    if group.constraints and any(
        not selector_matches(constraint.selector, pod.labels)
        for constraint in group.constraints
    ):
        decision.update(
            status="invalid_pod",
            reasonCode="selector_mismatch",
            reason="pod labels are not selected by every group constraint",
            terminal=True,
        )
        return decision, False

    views, view_issues = _build_views(state, group)
    filters: list[dict[str, Any]] = []
    for constraint in group.constraints:
        view = views[constraint.index]
        filters.append(
            {
                "constraintIndex": constraint.index,
                "topologyKey": constraint.topology_key,
                "whenUnsatisfiable": constraint.when_unsatisfiable,
                "maxSkew": constraint.max_skew,
                "domains": list(view.domains),
                "countsBefore": {
                    domain: int(view.counts[index])
                    for index, domain in enumerate(view.domains)
                },
                "observedSkewBefore": view.observed_skew,
                "rejectedDomains": list(view.probe.get("rejectedDomains", [])),
                "admissibleDomains": list(
                    view.probe.get("admissibleDomains", [])
                ),
            }
        )
    decision["constraintFilters"] = filters
    decision["rejectedDomains"] = [
        rejected
        for item in filters
        for rejected in item["rejectedDomains"]
    ]

    ranked, excluded = _candidate_scores(state, group, views)
    decision["candidateScores"] = ranked
    decision["excludedNodes"] = excluded
    decision["viewIssues"] = view_issues

    if not ranked:
        active_nodes = [node for node in state.nodes.values() if node.online]
        any_no_domains = any(
            view.no_candidate_domains for view in views.values()
        )
        hard_blocked = any(
            constraint.when_unsatisfiable == "DoNotSchedule"
            and not view.probe.get("admissibleDomains")
            for constraint, view in (
                (group.constraint_for_index(index), views[index])
                for index in views
            )
        )
        capacity_exhausted = all(
            _node_free(state, node) <= 0
            for node in active_nodes
            if any(
                _resolve_node_topology(node.spec, constraint.topology_key).issue
                is None
                for constraint in group.constraints
            )
        ) if active_nodes else False
        if not active_nodes:
            code = "no_active_nodes"
            reason = "no online node is available"
        elif any_no_domains:
            code = "no_candidate_domains"
            reason = "no candidate node carries the required topology label"
        elif hard_blocked:
            code = "hard_constraint_blocked"
            reason = (
                "DoNotSchedule admission rejects every candidate fault domain"
            )
        elif capacity_exhausted:
            code = "capacity_exhausted"
            reason = "every topology-eligible node has exhausted allocatable pod slots"
        else:
            code = "no_eligible_node"
            reason = "topology, admission, and capacity filters removed every node"
        decision.update(
            status="unsatisfiable",
            reasonCode=code,
            reason=reason,
            retry=True,
        )
        return decision, False

    chosen = ranked[0]
    state.active_pods[pod.name] = RuntimePod(
        name=pod.name,
        labels=dict(pod.labels),
        topology_labels=pod.topology_labels,
        node_name=chosen["node"],
        group_id=group.id,
        origin="scheduled",
        bound_t=t,
    )
    decision.update(
        status="bound",
        node=chosen["node"],
        domains=[
            item["domain"] for item in chosen["domainRefs"]
        ],
        domainRefs=chosen["domainRefs"],
        selectedRank=chosen["rank"],
        selectedSkewDelta=chosen["skewDelta"],
        reason=(
            f"selected {chosen['node']} with skew delta "
            f"{chosen['skewDelta']} and {chosen['freeCapacity']} free slot(s)"
        ),
        reasonCode="bound",
        retry=False,
    )
    return decision, True


def _rebalance_for_view(view: ConstraintView) -> list[dict[str, Any]]:
    if view.no_candidate_domains or view.observed_skew <= view.constraint.max_skew:
        return []
    if len(view.domains) < 2:
        return [
            {
                "constraintIndex": view.constraint.index,
                "topologyKey": view.constraint.topology_key,
                "status": "no_rebalance_target",
                "code": "single_fault_domain",
                "currentSkew": view.observed_skew,
                "maxSkew": view.constraint.max_skew,
                "reason": (
                    "only one fault domain remains; moving a replica cannot "
                    "reduce skew"
                ),
            }
        ]

    counts = view.counts
    best: tuple[int, int, int] | None = None
    for source_index, source in enumerate(view.domains):
        if int(counts[source_index]) <= 0:
            continue
        if not view.pods_by_domain.get(source):
            continue
        for destination_index, destination in enumerate(view.domains):
            if destination_index == source_index:
                continue
            if view.free_by_domain.get(destination, 0) <= 0:
                continue
            after = counts.copy()
            after[source_index] -= 1
            after[destination_index] += 1
            projected_skew = int(after.max() - after.min())
            key = (projected_skew, source_index, destination_index)
            if best is None or key < best:
                best = key
    if best is None:
        return [
            {
                "constraintIndex": view.constraint.index,
                "topologyKey": view.constraint.topology_key,
                "status": "no_rebalance_target",
                "code": "no_destination_capacity",
                "currentSkew": view.observed_skew,
                "maxSkew": view.constraint.max_skew,
                "reason": (
                    "no other fault domain has free node capacity for a moved "
                    "replica"
                ),
            }
        ]

    projected_skew, source_index, destination_index = best
    source = view.domains[source_index]
    destination = view.domains[destination_index]
    after = counts.copy()
    after[source_index] -= 1
    after[destination_index] += 1
    return [
        {
            "constraintIndex": view.constraint.index,
            "topologyKey": view.constraint.topology_key,
            "status": "suggested",
            "sourceDomain": source,
            "destinationDomain": destination,
            "moves": 1,
            "sourcePod": sorted(view.pods_by_domain.get(source, []))[0],
            "currentSkew": view.observed_skew,
            "projectedSkew": projected_skew,
            "maxSkew": view.constraint.max_skew,
            "meetsMaxSkew": projected_skew <= view.constraint.max_skew,
            "countsBefore": {
                domain: int(counts[index])
                for index, domain in enumerate(view.domains)
            },
            "countsAfter": {
                domain: int(after[index])
                for index, domain in enumerate(view.domains)
            },
            "destinationFreeCapacity": view.free_by_domain.get(destination, 0),
            "reason": (
                f"move one replica from {source!r} to {destination!r}; "
                f"skew {view.observed_skew} -> {projected_skew}"
            ),
        }
    ]


def _constraint_account(view: ConstraintView) -> dict[str, Any]:
    if view.no_candidate_domains:
        status = "no_candidate_domains"
    elif view.no_matching_pods:
        status = "no_matching_pods"
    elif view.matching_pods_on_unclassified_nodes:
        status = "matching_pods_on_unclassified_nodes"
    elif view.observed_skew > view.constraint.max_skew:
        status = "overlimit"
    else:
        status = "compliant"

    domains = []
    for index, domain in enumerate(view.domains):
        domains.append(
            {
                "domain": domain,
                "count": int(view.counts[index]),
                "nodes": sorted(view.nodes_by_domain.get(domain, [])),
                "freeCapacity": view.free_by_domain.get(domain, 0),
                "matchingPods": sorted(view.pods_by_domain.get(domain, [])),
            }
        )
    return {
        "index": view.constraint.index,
        "maxSkew": view.constraint.max_skew,
        "whenUnsatisfiable": view.constraint.when_unsatisfiable,
        "topologyKey": view.constraint.topology_key,
        "labelSelector": view.constraint.selector,
        "domains": domains,
        "counts": {
            domain: int(view.counts[index])
            for index, domain in enumerate(view.domains)
        },
        "minCount": view.min_count,
        "maxCount": view.max_count,
        "observedSkew": view.observed_skew,
        "withinMaxSkew": view.observed_skew <= view.constraint.max_skew,
        "status": status,
        "skewCompliance": (
            "overlimit"
            if view.observed_skew > view.constraint.max_skew
            else "compliant"
        ),
        "globalMatchingReplicaCount": view.global_matching_count,
        "classifiedMatchingReplicaCount": len(view.matching_pods),
        "matchingPods": view.matching_pods,
        "noExistingMatchConclusion": (
            "labelSelector matches no active replica; all domain counts are zero "
            "and zero skew is not reported as a maxSkew violation"
            if view.no_matching_pods
            else None
        ),
        "admissionProbe": view.probe,
        "rejectedDomains": list(view.probe.get("rejectedDomains", [])),
        "admissibleDomains": list(view.probe.get("admissibleDomains", [])),
    }


def _group_account(
    state: RuntimeState,
    group: GroupSpec,
    decisions: list[dict[str, Any]],
    issues: list[dict[str, Any]],
) -> dict[str, Any]:
    pending = [
        item.pod.name for item in state.pending if item.group_id == group.id
    ]
    if not group.valid:
        return {
            "group": group.id,
            "valid": False,
            "status": "invalid_constraint",
            "constraints": [],
            "issues": group.issues,
            "pendingPods": sorted(pending),
            "decisions": decisions,
            "rebalances": [],
            "noBinding": True,
            "noBindingReason": "invalid topologySpreadConstraint declaration",
        }

    views, view_issues = _build_views(state, group)
    constraints = [
        _constraint_account(views[constraint.index])
        for constraint in group.constraints
    ]
    rebalances: list[dict[str, Any]] = []
    for constraint in group.constraints:
        rebalances.extend(_rebalance_for_view(views[constraint.index]))

    statuses = [item["status"] for item in constraints]
    if "no_candidate_domains" in statuses:
        status = "no_candidate_domains"
    elif "overlimit" in statuses:
        status = "overlimit"
    elif "matching_pods_on_unclassified_nodes" in statuses:
        status = "matching_pods_on_unclassified_nodes"
    elif "no_matching_pods" in statuses:
        status = "no_matching_pods"
    elif not statuses:
        status = "unconstrained"
    else:
        status = "compliant"

    rejected_union: dict[str, dict[str, Any]] = {}
    admissible_union: dict[str, set[str]] = {}
    for constraint in constraints:
        for rejected in constraint["rejectedDomains"]:
            key = f"{constraint['index']}|{rejected['domain']}"
            rejected_union[key] = rejected
        admissible_union[str(constraint["index"])] = set(
            constraint["admissibleDomains"]
        )

    return {
        "group": group.id,
        "valid": True,
        "status": status,
        "constraints": constraints,
        "observedSkew": max(
            (item["observedSkew"] for item in constraints), default=0
        ),
        "withinAllMaxSkew": all(
            item["withinMaxSkew"] for item in constraints
        ),
        "rejectedDomains": [
            rejected_union[key] for key in sorted(rejected_union)
        ],
        "admissibleDomainsByConstraint": {
            key: sorted(values) for key, values in sorted(admissible_union.items())
        },
        "pendingPods": sorted(pending),
        "decisions": decisions,
        "rebalances": rebalances,
        "viewIssues": issues + view_issues,
        "noExistingMatchConclusion": (
            "one or more constraints selected no active replica; observed zero "
            "skew is informational, not a violation"
            if any(item["status"] == "no_matching_pods" for item in constraints)
            else None
        ),
    }


def _initialize_state(scenario: ScenarioSpec) -> RuntimeState:
    nodes = {
        node.name: RuntimeNode(spec=node, online=node.online)
        for node in scenario.nodes
    }
    state = RuntimeState(
        scenario=scenario,
        nodes=nodes,
        active_pods={},
        terminated=set(),
        pending=[],
        decisions=[],
        attribution=[],
        seen_label_issues={},
        event_errors=[],
    )

    for pod in sorted(scenario.existing_pods, key=lambda item: item.name):
        node = nodes.get(pod.node_name or "")
        if node is None:
            state.add_attribution(
                "label_missing",
                "pod_node_not_found",
                (
                    f"existing pod {pod.name} points to unknown node "
                    f"{pod.node_name!r}; it is excluded from the initial distribution"
                ),
                t=0,
                pod=pod.name,
                node=pod.node_name,
            )
            continue
        if not node.online:
            state.add_attribution(
                "node_offline",
                "existing_pod_on_offline_node",
                (
                    f"existing pod {pod.name} is on initially offline node "
                    f"{node.spec.name}; it is excluded from the initial distribution"
                ),
                t=0,
                pod=pod.name,
                node=node.spec.name,
            )
            continue
        state.active_pods[pod.name] = RuntimePod(
            name=pod.name,
            labels=dict(pod.labels),
            topology_labels=pod.topology_labels,
            node_name=node.spec.name,
            group_id=pod.group_id,
            origin="existing",
            bound_t=0,
        )

    for group in scenario.groups:
        for pod in group.pending_pods:
            state.pending.append(
                PendingPod(
                    pod=pod,
                    group_id=group.id,
                    enqueued_t=0,
                    seq=1_000_000 + len(state.pending),
                    source="group.pendingPods",
                )
            )
    return state


def _apply_event(
    state: RuntimeState,
    event: EventSpec,
    t: int,
) -> dict[str, Any]:
    audit: dict[str, Any] = {
        "eventIndex": event.seq,
        "t": t,
        "type": event.kind,
        "group": event.group_id,
        "node": event.node,
        "removedPods": [],
        "removedPendingPods": [],
        "enqueuedPods": [],
        "notes": [],
    }

    if event.kind == "node_offline":
        node = state.nodes.get(event.node or "")
        if node is None:
            code = "unknown_node"
            message = f"node_offline references unknown node {event.node!r}"
            state.event_errors.append(
                {"t": t, "eventIndex": event.seq, "code": code, "message": message}
            )
            state.add_attribution(
                "event_error", code, message, t=t, node=event.node
            )
            audit["notes"].append(message)
            return audit
        if not node.online:
            message = f"node {node.spec.name!r} is already offline"
            audit["notes"].append(message)
            return audit
        node.online = False
        for pod_name in sorted(state.active_pods):
            pod = state.active_pods[pod_name]
            if pod.node_name != node.spec.name:
                continue
            del state.active_pods[pod_name]
            state.terminated.add(pod_name)
            audit["removedPods"].append(
                {"pod": pod.name, "group": pod.group_id, "node": pod.node_name}
            )
        audit["notes"].append(
            f"node {node.spec.name} removed from candidate nodes; "
            "its fault domain is recalculated from remaining online nodes"
        )
        return audit

    if event.kind == "rollout":
        group = next(
            (item for item in state.scenario.groups if item.id == event.group_id),
            None,
        )
        if group is None:
            message = f"rollout references unknown group {event.group_id!r}"
            state.event_errors.append(
                {"t": t, "eventIndex": event.seq, "code": "unknown_group", "message": message}
            )
            state.add_attribution(
                "event_error", "unknown_group", message, t=t, group=event.group_id
            )
            audit["notes"].append(message)
            return audit
        for offset, pod in enumerate(event.pods):
            duplicate = (
                pod.name in state.active_pods
                or pod.name in state.terminated
                or any(item.pod.name == pod.name for item in state.pending)
            )
            if duplicate:
                message = f"rollout pod {pod.name!r} already exists"
                state.event_errors.append(
                    {
                        "t": t,
                        "eventIndex": event.seq,
                        "code": "duplicate_pod",
                        "message": message,
                    }
                )
                state.add_attribution(
                    "event_error",
                    "duplicate_pod",
                    message,
                    t=t,
                    group=group.id,
                    pod=pod.name,
                )
                audit["notes"].append(message)
                continue
            if group.constraints and any(
                not selector_matches(constraint.selector, pod.labels)
                for constraint in group.constraints
            ):
                message = (
                    f"rollout pod {pod.name!r} is not selected by group "
                    f"{group.id!r}"
                )
                state.event_errors.append(
                    {
                        "t": t,
                        "eventIndex": event.seq,
                        "code": "selector_mismatch",
                        "message": message,
                    }
                )
                state.add_attribution(
                    "event_error",
                    "selector_mismatch",
                    message,
                    t=t,
                    group=group.id,
                    pod=pod.name,
                )
                audit["notes"].append(message)
                continue
            state.pending.append(
                PendingPod(
                    pod=pod,
                    group_id=group.id,
                    enqueued_t=t,
                    seq=event.seq * 10_000 + offset,
                    source="rollout",
                )
            )
            audit["enqueuedPods"].append(pod.name)
        return audit

    if event.kind == "scale_down":
        removable: list[str] = list(event.pod_names)
        group = next(
            (item for item in state.scenario.groups if item.id == event.group_id),
            None,
        )
        if event.count is not None and group is not None:
            candidates = [
                pod.name
                for pod in state.active_pods.values()
                if (
                    pod.group_id == group.id
                    or (
                        group.constraints
                        and any(
                            selector_matches(constraint.selector, pod.labels)
                            for constraint in group.constraints
                        )
                    )
                )
            ]
            pending_candidates = [
                item.pod.name
                for item in state.pending
                if item.group_id == group.id
            ]
            candidates.sort(
                key=lambda name: (
                    state.active_pods[name].node_name,
                    name,
                ),
                reverse=True,
            )
            pending_candidates.sort(reverse=True)
            combined = [*candidates, *pending_candidates]
            for name in combined[: event.count]:
                if name not in removable:
                    removable.append(name)

        for name in sorted(set(removable)):
            if name in state.active_pods:
                pod = state.active_pods.pop(name)
                state.terminated.add(name)
                audit["removedPods"].append(
                    {"pod": pod.name, "group": pod.group_id, "node": pod.node_name}
                )
                continue
            before = len(state.pending)
            state.pending = [item for item in state.pending if item.pod.name != name]
            if len(state.pending) != before:
                audit["removedPendingPods"].append(name)
                state.terminated.add(name)
                continue
            if name not in state.terminated:
                message = f"scale_down pod {name!r} was not found"
                state.event_errors.append(
                    {
                        "t": t,
                        "eventIndex": event.seq,
                        "code": "pod_not_found",
                        "message": message,
                    }
                )
                state.add_attribution(
                    "event_error", "pod_not_found", message, t=t, group=event.group_id, pod=name
                )
                audit["notes"].append(message)
        audit["notes"].append(
            "affected fault-domain counts were recalculated after scale_down"
        )
        return audit

    audit["notes"].append("schedule_pending event processed")
    return audit


def _schedule_pending_at(
    state: RuntimeState,
    t: int,
) -> list[dict[str, Any]]:
    local: list[dict[str, Any]] = []
    retained: list[PendingPod] = []
    queue = list(state.pending)
    for pending in queue:
        group = next(
            (item for item in state.scenario.groups if item.id == pending.group_id),
            None,
        )
        if group is None:
            decision = {
                "t": t,
                "group": pending.group_id,
                "pod": pending.pod.name,
                "status": "invalid_pod",
                "reasonCode": "unknown_group",
                "reason": "pending pod belongs to an unknown group",
                "terminal": True,
                "retry": False,
                "node": None,
                "domains": [],
                "candidateScores": [],
                "rejectedDomains": [],
                "constraintFilters": [],
            }
            bound = False
        else:
            decision, bound = _schedule_one(state, pending, group, t)
        pending.last_decision = decision
        state.decisions.append(decision)
        local.append(decision)
        if bound:
            continue
        if decision.get("retry"):
            retained.append(pending)
    state.pending = retained
    return local


def _snapshot_skew_changes(
    previous: dict[str, Any] | None,
    current_groups: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if previous is None:
        return []
    previous_map = {
        item["group"]: item for item in previous.get("groups", [])
    }
    event_types = sorted(
        {item["type"] for item in events if item.get("type")}
    )
    changes: list[dict[str, Any]] = []
    for group in current_groups:
        old_group = previous_map.get(group["group"])
        if not group.get("valid", False) or old_group is None:
            continue
        old_constraints = {
            item["index"]: item for item in old_group.get("constraints", [])
        }
        for constraint in group.get("constraints", []):
            old = old_constraints.get(constraint["index"])
            if old is None:
                continue
            if (
                old.get("counts") != constraint.get("counts")
                or old.get("observedSkew") != constraint.get("observedSkew")
            ):
                changes.append(
                    {
                        "group": group["group"],
                        "constraintIndex": constraint["index"],
                        "topologyKey": constraint["topologyKey"],
                        "beforeCounts": old.get("counts", {}),
                        "afterCounts": constraint.get("counts", {}),
                        "beforeObservedSkew": old.get("observedSkew", 0),
                        "afterObservedSkew": constraint.get("observedSkew", 0),
                        "deltaSkew": (
                            constraint.get("observedSkew", 0)
                            - old.get("observedSkew", 0)
                        ),
                        "causeEvents": event_types,
                    }
                )
    return changes


def _remember_label_issues(
    state: RuntimeState,
    label_issues: list[dict[str, Any]],
) -> None:
    for issue in label_issues:
        key = (
            f"{issue.get('group')}|{issue.get('scope')}|"
            f"{issue.get('node')}|{issue.get('pod')}|"
            f"{issue.get('topologyKey')}|{issue.get('code')}"
        )
        if key not in state.seen_label_issues:
            record = dict(issue)
            record["firstSeenT"] = state.current_t
            record["lastSeenT"] = state.current_t
            state.seen_label_issues[key] = record
        else:
            state.seen_label_issues[key]["lastSeenT"] = state.current_t


def _build_snapshot(
    state: RuntimeState,
    t: int,
    step: int,
    local_decisions: list[dict[str, Any]],
    event_audits: list[dict[str, Any]],
    previous_snapshot: dict[str, Any] | None,
) -> dict[str, Any]:
    state.current_t = t
    all_views: dict[str, dict[int, ConstraintView]] = {}
    group_view_issues: dict[str, list[dict[str, Any]]] = {}
    for group in state.scenario.groups:
        if group.valid:
            views, issues = _build_views(state, group)
            all_views[group.id] = views
            group_view_issues[group.id] = issues
        else:
            all_views[group.id] = {}
            group_view_issues[group.id] = []

    label_issues = _collect_label_issues(state, all_views)
    _remember_label_issues(state, label_issues)

    local_by_group: dict[str, list[dict[str, Any]]] = {}
    for decision in local_decisions:
        local_by_group.setdefault(decision["group"], []).append(decision)

    groups = [
        _group_account(
            state,
            group,
            local_by_group.get(group.id, []),
            group_view_issues.get(group.id, []),
        )
        for group in sorted(state.scenario.groups, key=lambda item: item.id)
    ]
    for group in groups:
        if group["status"] == "no_matching_pods":
            state.add_attribution(
                "no_existing_pods",
                "selector_matches_no_active_pods",
                (
                    f"group {group['group']!r}: labelSelector matches no active "
                    "replica; zero skew is not treated as a violation"
                ),
                t=t,
                group=group["group"],
            )

    skew_changes = _snapshot_skew_changes(
        previous_snapshot, groups, event_audits
    )
    rebalances = [
        {
            "t": t,
            "group": group["group"],
            **suggestion,
        }
        for group in groups
        for suggestion in group.get("rebalances", [])
    ]
    bindings = [
        {
            "pod": decision["pod"],
            "group": decision["group"],
            "node": decision["node"],
            "domains": decision.get("domains", []),
            "reason": decision.get("reason"),
        }
        for decision in local_decisions
        if decision.get("status") == "bound"
    ]
    snapshot = {
        "step": step,
        "t": t,
        "events": event_audits,
        "decisions": local_decisions,
        "bindingsCreated": bindings,
        "groups": groups,
        "labelIssues": label_issues,
        "skewChanges": skew_changes,
        "rebalanceSuggestions": rebalances,
        "pendingPods": sorted(item.pod.name for item in state.pending),
        "activePodCount": len(state.active_pods),
        "unboundThisMoment": [
            decision["pod"]
            for decision in local_decisions
            if decision.get("status") != "bound"
        ],
    }
    return snapshot


def _pod_public(
    pod: PodSpec,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "name": pod.name,
        "labels": dict(sorted(pod.labels.items())),
        "source": pod.source,
    }
    if pod.group_id is not None:
        row["group"] = pod.group_id
    if pod.node_name is not None:
        row["nodeName"] = pod.node_name
    if pod.topology_labels is not None:
        row["topologyLabels"] = dict(sorted(pod.topology_labels.items()))
    return row


def normalized_declaration(scenario: ScenarioSpec) -> dict[str, Any]:
    groups: list[dict[str, Any]] = []
    for group in scenario.groups:
        constraints: list[dict[str, Any]] = []
        for constraint in group.constraints:
            members = group.members_by_constraint.get(constraint.index, [])
            constraints.append(
                {
                    **constraint.as_dict(),
                    "members": [_pod_public(pod) for pod in members],
                    "memberNames": [pod.name for pod in members],
                }
            )
        groups.append(
            {
                "group": group.id,
                "valid": group.valid,
                "constraints": constraints,
                "memberPods": [_pod_public(pod) for pod in group.members],
                "memberNames": [pod.name for pod in group.members],
                "issues": group.issues,
                "selectorExpansionConclusion": (
                    "labelSelector expands to no declared, existing, or event Pod; "
                    "no replica is treated as an existing distribution member"
                    if group.constraints
                    and all(
                        not group.members_by_constraint.get(constraint.index, [])
                        for constraint in group.constraints
                    )
                    else "labelSelector expansion completed"
                ),
            }
        )
    return {
        "seed": scenario.seed,
        "profile": scenario.profile,
        "groups": groups,
        "nodes": [
            {
                "name": node.name,
                "labels": dict(sorted(node.labels.items())),
                "topologyLabels": (
                    None
                    if node.topology_labels is None
                    else dict(sorted(node.topology_labels.items()))
                ),
                "allocatablePods": node.capacity,
                "online": node.online,
            }
            for node in sorted(scenario.nodes, key=lambda item: item.name)
        ],
        "existingPods": [
            _pod_public(pod)
            for pod in sorted(scenario.existing_pods, key=lambda item: item.name)
        ],
        "events": [
            {
                "eventIndex": event.seq,
                "t": event.t,
                "type": event.kind,
                "group": event.group_id,
                "node": event.node,
                "pods": [_pod_public(pod) for pod in event.pods],
                "podNames": event.pod_names,
                "count": event.count,
            }
            for event in sorted(scenario.events, key=lambda item: (item.t, item.seq))
        ],
        "errors": scenario.errors,
        "warnings": scenario.warnings,
    }


def _latest_pending_decision(state: RuntimeState, pod_name: str) -> dict[str, Any] | None:
    rows = [item for item in state.decisions if item["pod"] == pod_name]
    return rows[-1] if rows else None


def _build_summary(
    state: RuntimeState,
    scenario: ScenarioSpec,
    snapshots: list[dict[str, Any]],
) -> dict[str, Any]:
    final_snapshot = snapshots[-1] if snapshots else None
    final_groups = final_snapshot["groups"] if final_snapshot else []
    pending = []
    for item in sorted(state.pending, key=lambda row: row.pod.name):
        latest = item.last_decision or _latest_pending_decision(
            state, item.pod.name
        )
        pending.append(
            {
                "pod": item.pod.name,
                "group": item.group_id,
                "status": latest.get("status") if latest else "not_attempted",
                "reasonCode": latest.get("reasonCode") if latest else None,
                "reason": latest.get("reason") if latest else None,
                "node": latest.get("node") if latest else None,
            }
        )

    bindings = [
        {
            "pod": pod.name,
            "group": pod.group_id,
            "node": pod.node_name,
            "origin": pod.origin,
            "boundT": pod.bound_t,
        }
        for pod in sorted(state.active_pods.values(), key=lambda item: item.name)
    ]
    hard_blocked_pods = [
        item for item in pending if item["reasonCode"] == "hard_constraint_blocked"
    ]
    label_missing = bool(state.seen_label_issues)
    no_existing_match = any(
        constraint.get("status") == "no_matching_pods"
        for snapshot in snapshots
        for group in snapshot.get("groups", [])
        for constraint in group.get("constraints", [])
    )
    soft_stacking = False
    for group in final_groups:
        for constraint in group.get("constraints", []):
            if constraint.get("whenUnsatisfiable") != "ScheduleAnyway":
                continue
            total = sum(constraint.get("counts", {}).values())
            domain_count = len(constraint.get("counts", {}))
            if (
                constraint.get("observedSkew", 0) > constraint.get("maxSkew", 0)
                or (domain_count <= 1 and total > 1)
            ):
                soft_stacking = True

    branch_findings: list[str] = []
    if hard_blocked_pods:
        branch_findings.append("hard_constraint_block")
    if soft_stacking:
        branch_findings.append("soft_constraint_stacking")
    if label_missing:
        branch_findings.append("label_missing")
    if no_existing_match:
        branch_findings.append("no_existing_match")
    if any(
        snapshot.get("rebalanceSuggestions") for snapshot in snapshots
    ):
        branch_findings.append("rebalance_suggestion")

    final_rebalances = (
        final_snapshot.get("rebalanceSuggestions", []) if final_snapshot else []
    )
    final_groups_summary = [
        {
            "group": group["group"],
            "valid": group["valid"],
            "status": group["status"],
            "observedSkew": group.get("observedSkew", 0),
            "withinAllMaxSkew": group.get("withinAllMaxSkew", False),
            "counts": {
                str(constraint["index"]): constraint.get("counts", {})
                for constraint in group.get("constraints", [])
            },
            "pendingPods": group.get("pendingPods", []),
        }
        for group in final_groups
    ]
    return {
        "profile": scenario.profile,
        "seed": scenario.seed,
        "eventTimes": sorted({snapshot["t"] for snapshot in snapshots}),
        "finalT": final_snapshot["t"] if final_snapshot else None,
        "finalGroups": final_groups_summary,
        "bindings": bindings,
        "scheduledBindings": [
            item for item in bindings if item["origin"] == "scheduled"
        ],
        "pendingPods": pending,
        "branchFindings": branch_findings,
        "labelIssues": [
            state.seen_label_issues[key]
            for key in sorted(state.seen_label_issues)
        ],
        "rebalanceSuggestions": final_rebalances,
        "hardBlockedPods": hard_blocked_pods,
        "noExistingMatch": no_existing_match,
        "softStackingDetected": soft_stacking,
        "errorCount": len(scenario.errors),
        "eventErrorCount": len(state.event_errors),
        "decisionCount": len(state.decisions),
    }


def _build_attribution(
    state: RuntimeState,
    scenario: ScenarioSpec,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for issue in scenario.errors:
        rows.append(
            {
                "t": None,
                "category": "invalid_constraint",
                "code": issue.get("code"),
                "message": issue.get("message"),
                "path": issue.get("path"),
            }
        )
    for issue in state.event_errors:
        rows.append(
            {
                "t": issue["t"],
                "category": "event_error",
                "code": issue["code"],
                "message": issue["message"],
                "eventIndex": issue["eventIndex"],
            }
        )
    for key in sorted(state.seen_label_issues):
        issue = state.seen_label_issues[key]
        row = {
            "t": issue["firstSeenT"],
            "category": "label_missing",
            "code": issue["code"],
            "message": issue["message"],
        }
        for field in (
            "group",
            "scope",
            "node",
            "pod",
            "topologyKey",
            "availableTopologyKeys",
            "affectedMatchingPods",
            "firstSeenT",
            "lastSeenT",
        ):
            if field in issue:
                row[field] = issue[field]
        rows.append(row)
    for item in state.attribution:
        rows.append(dict(item))
    for decision in state.decisions:
        if decision.get("status") == "bound":
            continue
        rows.append(
            {
                "t": decision["t"],
                "category": "unbound_pod",
                "code": decision.get("reasonCode"),
                "message": decision.get("reason"),
                "group": decision.get("group"),
                "pod": decision.get("pod"),
                "rejectedDomains": decision.get("rejectedDomains", []),
                "retry": decision.get("retry", False),
            }
        )
    return rows


def run_scenario(
    raw: Any,
    *,
    scenario_spec: ScenarioSpec | None = None,
) -> dict[str, Any]:
    scenario = scenario_spec or normalize_scenario(raw)
    state = _initialize_state(scenario)
    events_by_time: dict[int, list[EventSpec]] = {}
    for event in scenario.events:
        events_by_time.setdefault(event.t, []).append(event)
    times = sorted(set(events_by_time) | {0})

    snapshots: list[dict[str, Any]] = []
    previous: dict[str, Any] | None = None
    for step, t in enumerate(times):
        state.current_t = t
        audit_rows: list[dict[str, Any]] = []
        for event in sorted(
            events_by_time.get(t, []), key=lambda item: (item.t, item.seq)
        ):
            audit_rows.append(_apply_event(state, event, t))
        local_decisions = _schedule_pending_at(state, t)
        snapshot = _build_snapshot(
            state,
            t,
            step,
            local_decisions,
            audit_rows,
            previous,
        )
        snapshots.append(snapshot)
        previous = snapshot

    summary = _build_summary(state, scenario, snapshots)
    attribution = _build_attribution(state, scenario)
    rebalance = [
        suggestion
        for snapshot in snapshots
        for suggestion in snapshot.get("rebalanceSuggestions", [])
    ]
    decisions = list(state.decisions)
    result = {
        "schemaVersion": 1,
        "scenario": {
            "seed": scenario.seed,
            "profile": scenario.profile,
            "valid": scenario.valid,
        },
        "normalized": normalized_declaration(scenario),
        "validation": {
            "valid": scenario.valid,
            "errorCount": len(scenario.errors),
            "errors": scenario.errors,
            "warnings": scenario.warnings,
        },
        "snapshots": snapshots,
        "decisions": decisions,
        "bindings": summary["bindings"],
        "attribution": attribution,
        "rebalanceSuggestions": rebalance,
        "summary": summary,
    }
    return result
