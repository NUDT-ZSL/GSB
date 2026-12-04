from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .config import Constraint, EventSpec, GroupSpec, NodeSpec, ScenarioSpec, normalize_scenario
from .labels import selector_matches
from .util import load_json


@dataclass
class RefNode:
    spec: NodeSpec
    online: bool


@dataclass
class RefPod:
    name: str
    labels: dict[str, str]
    topology_labels: dict[str, str] | None
    node_name: str
    group_id: str | None = None


@dataclass
class RefPending:
    name: str
    labels: dict[str, str]
    topology_labels: dict[str, str] | None
    group_id: str
    enqueued_t: int


@dataclass
class RefState:
    scenario: ScenarioSpec
    nodes: dict[str, RefNode]
    active: dict[str, RefPod]
    removed: set[str] = field(default_factory=set)
    pending: list[RefPending] = field(default_factory=list)
    expected_decisions: list[dict[str, Any]] = field(default_factory=list)


def _domain_for_node(node: NodeSpec, topology_key: str) -> str | None:
    source = node.topology_labels if node.topology_labels is not None else node.labels
    value = source.get(topology_key)
    if not isinstance(value, str) or not value:
        return None
    return value


def _pod_domain_ok(
    pod: RefPod,
    node_domain: str,
    topology_key: str,
) -> bool:
    if pod.topology_labels is None:
        return True
    value = pod.topology_labels.get(topology_key)
    return isinstance(value, str) and bool(value) and value == node_domain


def _usage(state: RefState, node_name: str) -> int:
    return sum(1 for pod in state.active.values() if pod.node_name == node_name)


def _free(state: RefState, node: RefNode) -> int:
    return max(0, node.spec.capacity - _usage(state, node.spec.name))


def _count_group_constraint(
    state: RefState,
    group: GroupSpec,
    constraint: Constraint,
) -> tuple[list[str], np.ndarray, dict[str, int], dict[str, list[str]]]:
    nodes_by_domain: dict[str, list[str]] = {}
    for name in sorted(state.nodes):
        node = state.nodes[name]
        if not node.online:
            continue
        domain = _domain_for_node(node.spec, constraint.topology_key)
        if domain is None:
            continue
        nodes_by_domain.setdefault(domain, []).append(name)
    domains = sorted(nodes_by_domain)
    index = {domain: position for position, domain in enumerate(domains)}
    counts = np.zeros(len(domains), dtype=np.int64)
    pods_by_domain: dict[str, list[str]] = {domain: [] for domain in domains}
    for pod_name in sorted(state.active):
        pod = state.active[pod_name]
        if not selector_matches(constraint.selector, pod.labels):
            continue
        node = state.nodes.get(pod.node_name)
        if node is None or not node.online:
            continue
        domain = _domain_for_node(node.spec, constraint.topology_key)
        if domain is None:
            continue
        if not _pod_domain_ok(pod, domain, constraint.topology_key):
            continue
        counts[index[domain]] += 1
        pods_by_domain[domain].append(pod.name)
    free_by_domain = {
        domain: sum(_free(state, state.nodes[name]) for name in node_names)
        for domain, node_names in nodes_by_domain.items()
    }
    return domains, counts, free_by_domain, pods_by_domain


def _probe(
    constraint: Constraint,
    domains: list[str],
    counts: np.ndarray,
) -> tuple[list[dict[str, Any]], list[str], dict[str, int]]:
    if not domains:
        return [], [], {}
    identity = np.eye(len(domains), dtype=np.int64)
    prospective = counts[None, :] + identity
    skews = prospective.max(axis=1) - prospective.min(axis=1)
    rejected: list[dict[str, Any]] = []
    admissible: list[str] = []
    projected: dict[str, int] = {}
    for position, domain in enumerate(domains):
        projected[domain] = int(skews[position])
        if (
            constraint.when_unsatisfiable == "DoNotSchedule"
            and int(skews[position]) > constraint.max_skew
        ):
            rejected.append(
                {
                    "topologyKey": constraint.topology_key,
                    "domain": domain,
                    "projectedSkew": int(skews[position]),
                    "maxSkew": constraint.max_skew,
                }
            )
        else:
            admissible.append(domain)
    return rejected, admissible, projected


def _select_node(
    state: RefState,
    group: GroupSpec,
) -> tuple[str | None, list[dict[str, Any]], dict[int, dict[str, Any]]]:
    constraint_data: dict[int, dict[str, Any]] = {}
    for constraint in group.constraints:
        domains, counts, free_by_domain, pods_by_domain = _count_group_constraint(
            state, group, constraint
        )
        rejected, admissible, projected = _probe(constraint, domains, counts)
        constraint_data[constraint.index] = {
            "domains": domains,
            "counts": counts,
            "free": free_by_domain,
            "pods": pods_by_domain,
            "rejected": rejected,
            "admissible": admissible,
            "projected": projected,
            "skew": int(counts.max() - counts.min()) if counts.size else 0,
        }

    candidates: list[dict[str, Any]] = []
    for node_name in sorted(state.nodes):
        node = state.nodes[node_name]
        if not node.online:
            continue
        domains: list[str] = []
        valid = True
        hard_rejected = False
        delta = 0
        for constraint in group.constraints:
            domain = _domain_for_node(node.spec, constraint.topology_key)
            if domain is None:
                valid = False
                break
            data = constraint_data[constraint.index]
            if domain not in data["projected"]:
                valid = False
                break
            domains.append(domain)
            delta += data["projected"][domain] - data["skew"]
            if (
                constraint.when_unsatisfiable == "DoNotSchedule"
                and domain not in data["admissible"]
            ):
                hard_rejected = True
        if not valid or hard_rejected:
            continue
        free_capacity = _free(state, node)
        if free_capacity <= 0:
            continue
        candidates.append(
            {
                "node": node_name,
                "domains": domains,
                "delta": delta,
                "free": free_capacity,
            }
        )
    if not candidates:
        return None, [], constraint_data
    candidates.sort(
        key=lambda item: (
            item["delta"],
            -item["free"],
            tuple(item["domains"]),
            item["node"],
        )
    )
    return candidates[0]["node"], candidates, constraint_data


def _schedule_ref(
    state: RefState, group: GroupSpec, pending: RefPending, t: int
) -> tuple[dict[str, Any], bool, bool]:
    decision: dict[str, Any] = {
        "t": t,
        "group": group.id,
        "pod": pending.name,
        "status": "unbound",
        "node": None,
        "rejectedDomains": [],
    }
    if not group.valid:
        decision.update(status="invalid_constraint", terminal=True)
        return decision, False, True
    if pending.name in state.active or pending.name in state.removed:
        decision.update(status="invalid_pod", terminal=True)
        return decision, False, True
    if group.constraints and any(
        not selector_matches(constraint.selector, pending.labels)
        for constraint in group.constraints
    ):
        decision.update(status="invalid_pod", terminal=True)
        return decision, False, True

    chosen, _, constraint_data = _select_node(state, group)
    rejected = [
        rejected
        for data in constraint_data.values()
        for rejected in data["rejected"]
    ]
    decision["rejectedDomains"] = sorted(
        rejected, key=lambda item: (item["topologyKey"], item["domain"])
    )
    if chosen is None:
        active_nodes = [node for node in state.nodes.values() if node.online]
        any_no_domains = any(
            not data["domains"] for data in constraint_data.values()
        )
        hard_blocked = any(
            group.constraint_for_index(index).when_unsatisfiable == "DoNotSchedule"
            and not data["admissible"]
            for index, data in constraint_data.items()
        )
        capacity_exhausted = bool(active_nodes) and all(
            _free(state, node) <= 0 for node in active_nodes
        )
        if not active_nodes:
            code = "no_active_nodes"
        elif any_no_domains:
            code = "no_candidate_domains"
        elif hard_blocked:
            code = "hard_constraint_blocked"
        elif capacity_exhausted:
            code = "capacity_exhausted"
        else:
            code = "no_eligible_node"
        decision.update(status="unsatisfiable", reasonCode=code)
        return decision, False, False
    state.active[pending.name] = RefPod(
        name=pending.name,
        labels=dict(pending.labels),
        topology_labels=pending.topology_labels,
        node_name=chosen,
        group_id=group.id,
    )
    decision.update(status="bound", node=chosen)
    return decision, True, False


def _ref_events_by_time(scenario: ScenarioSpec) -> dict[int, list[EventSpec]]:
    rows: dict[int, list[EventSpec]] = {}
    for event in scenario.events:
        rows.setdefault(event.t, []).append(event)
    return rows


def _ref_apply_event(state: RefState, event: EventSpec, t: int) -> None:
    if event.kind == "node_offline":
        node = state.nodes.get(event.node or "")
        if node is None or not node.online:
            return
        node.online = False
        for name in sorted(state.active):
            if state.active[name].node_name == node.spec.name:
                pillaged = state.active.pop(name)
                state.removed.add(pillaged.name)
        return
    if event.kind == "rollout":
        group = next(
            (item for item in state.scenario.groups if item.id == event.group_id),
            None,
        )
        if group is None:
            return
        for pod in event.pods:
            if (
                pod.name in state.active
                or pod.name in state.removed
                or any(item.name == pod.name for item in state.pending)
            ):
                continue
            if group.constraints and any(
                not selector_matches(constraint.selector, pod.labels)
                for constraint in group.constraints
            ):
                continue
            state.pending.append(
                RefPending(
                    name=pod.name,
                    labels=dict(pod.labels),
                    topology_labels=pod.topology_labels,
                    group_id=group.id,
                    enqueued_t=t,
                )
            )
        return
    if event.kind == "scale_down":
        names = list(event.pod_names)
        group = next(
            (item for item in state.scenario.groups if item.id == event.group_id),
            None,
        )
        if event.count is not None and group is not None:
            active_candidates = [
                pod.name
                for pod in state.active.values()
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
            active_candidates.sort(
                key=lambda name: (state.active[name].node_name, name),
                reverse=True,
            )
            pending_candidates = sorted(
                [
                    item.name
                    for item in state.pending
                    if item.group_id == group.id
                ],
                reverse=True,
            )
            for name in [*active_candidates, *pending_candidates][: event.count]:
                if name not in names:
                    names.append(name)
        for name in names:
            if name in state.active:
                state.active.pop(name)
                state.removed.add(name)
            else:
                before = len(state.pending)
                state.pending = [item for item in state.pending if item.name != name]
                if len(state.pending) != before:
                    state.removed.add(name)


def reference_recompute(
    scenario: ScenarioSpec,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
    nodes = {
        node.name: RefNode(spec=node, online=node.online)
        for node in scenario.nodes
    }
    state = RefState(
        scenario=scenario,
        nodes=nodes,
        active={},
    )
    for pod in sorted(scenario.existing_pods, key=lambda item: item.name):
        node = nodes.get(pod.node_name or "")
        if node is None or not node.online:
            continue
        state.active[pod.name] = RefPod(
            name=pod.name,
            labels=dict(pod.labels),
            topology_labels=pod.topology_labels,
            node_name=node.spec.name,
            group_id=pod.group_id,
        )
    for group in scenario.groups:
        for pod in group.pending_pods:
            state.pending.append(
                RefPending(
                    name=pod.name,
                    labels=dict(pod.labels),
                    topology_labels=pod.topology_labels,
                    group_id=group.id,
                    enqueued_t=0,
                )
            )

    events_by_time = _ref_events_by_time(scenario)
    times = sorted(set(events_by_time) | {0})
    snapshots: list[dict[str, Any]] = []
    for t in times:
        for event in sorted(
            events_by_time.get(t, []), key=lambda item: (item.t, item.seq)
        ):
            _ref_apply_event(state, event, t)
        retained: list[RefPending] = []
        queue = list(state.pending)
        for pending in queue:
            group = next(
                (item for item in scenario.groups if item.id == pending.group_id),
                None,
            )
            if group is None:
                decision = {
                    "t": t,
                    "group": pending.group_id,
                    "pod": pending.name,
                    "status": "invalid_pod",
                    "node": None,
                    "rejectedDomains": [],
                }
                bound = False
                terminal = True
            else:
                decision, bound, terminal = _schedule_ref(
                    state, group, pending, t
                )
            state.expected_decisions.append(decision)
            if not bound and not terminal:
                retained.append(pending)
        state.pending = retained

        expected_groups: dict[str, Any] = {}
        for group in sorted(scenario.groups, key=lambda item: item.id):
            if not group.valid:
                expected_groups[group.id] = {"valid": False, "constraints": {}}
                continue
            constraints: dict[str, Any] = {}
            for constraint in group.constraints:
                domains, counts, _, _ = _count_group_constraint(
                    state, group, constraint
                )
                rejected, admissible, projected = _probe(
                    constraint, domains, counts
                )
                constraints[str(constraint.index)] = {
                    "counts": {
                        domain: int(counts[position])
                        for position, domain in enumerate(domains)
                    },
                    "rejectedDomains": rejected,
                    "admissibleDomains": admissible,
                    "projectedSkewByDomain": projected,
                }
            expected_groups[group.id] = {
                "valid": True,
                "constraints": constraints,
            }
        snapshots.append({"t": t, "groups": expected_groups})

    final_bindings = {
        name: pod.node_name for name, pod in sorted(state.active.items())
    }
    return state.expected_decisions, snapshots, final_bindings


def _decision_key(decision: dict[str, Any]) -> tuple[int, str, str]:
    return (
        int(decision["t"]),
        str(decision.get("group") or ""),
        str(decision["pod"]),
    )


def _domain_pairs(rejected: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return sorted(
        {
            (
                str(item.get("topologyKey")),
                str(item.get("domain")),
            )
            for item in rejected
        }
    )


def compare(
    scenario: ScenarioSpec,
    result: dict[str, Any],
) -> list[str]:
    expected_decisions, expected_snapshots, expected_bindings = reference_recompute(
        scenario
    )
    differences: list[str] = []

    expected_final = expected_bindings
    actual_final = {
        item["pod"]: item["node"]
        for item in result.get("bindings", [])
    }
    for pod in sorted(set(expected_final) | set(actual_final)):
        expected = expected_final.get(pod)
        actual = actual_final.get(pod)
        if expected != actual:
            differences.append(
                f"binding pod={pod}: actual={actual!r} expected={expected!r}"
            )

    actual_decisions = result.get("decisions", [])
    expected_by_key = {}
    duplicate_expected = []
    for decision in expected_decisions:
        key = _decision_key(decision)
        if key in expected_by_key:
            duplicate_expected.append(key)
        else:
            expected_by_key[key] = decision
    actual_by_key = {}
    for decision in actual_decisions:
        key = _decision_key(decision)
        if key in actual_by_key:
            differences.append(
                f"decision duplicate key t={key[0]} group={key[1]} pod={key[2]}"
            )
        actual_by_key[key] = decision
    for key in sorted(set(expected_by_key) | set(actual_by_key)):
        expected = expected_by_key.get(key)
        actual = actual_by_key.get(key)
        prefix = f"decision t={key[0]} group={key[1]} pod={key[2]}"
        if expected is None:
            differences.append(f"{prefix}: unexpected actual decision")
            continue
        if actual is None:
            differences.append(f"{prefix}: missing decision")
            continue
        if expected.get("status") != actual.get("status"):
            differences.append(
                f"{prefix}: status actual={actual.get('status')!r} "
                f"expected={expected.get('status')!r}"
            )
        if expected.get("node") != actual.get("node"):
            differences.append(
                f"{prefix}: node actual={actual.get('node')!r} "
                f"expected={expected.get('node')!r}"
            )
        expected_rejected = _domain_pairs(expected.get("rejectedDomains", []))
        actual_rejected = _domain_pairs(actual.get("rejectedDomains", []))
        if expected_rejected != actual_rejected:
            differences.append(
                f"{prefix}: rejectedDomains actual={actual_rejected} "
                f"expected={expected_rejected}"
            )
    for duplicate in duplicate_expected:
        differences.append(
            f"reference duplicate decision key t={duplicate[0]} "
            f"group={duplicate[1]} pod={duplicate[2]}"
        )

    expected_snapshot_map = {
        snapshot["t"]: snapshot for snapshot in expected_snapshots
    }
    actual_snapshot_map = {
        snapshot["t"]: snapshot for snapshot in result.get("snapshots", [])
    }
    for t in sorted(set(expected_snapshot_map) | set(actual_snapshot_map)):
        expected_snapshot = expected_snapshot_map.get(t)
        actual_snapshot = actual_snapshot_map.get(t)
        if expected_snapshot is None:
            differences.append(f"snapshot t={t}: unexpected actual snapshot")
            continue
        if actual_snapshot is None:
            differences.append(f"snapshot t={t}: missing snapshot")
            continue
        actual_groups = {
            group["group"]: group for group in actual_snapshot.get("groups", [])
        }
        for group_id, expected_group in expected_snapshot["groups"].items():
            actual_group = actual_groups.get(group_id)
            if actual_group is None:
                differences.append(
                    f"snapshot t={t} group={group_id}: missing account"
                )
                continue
            if expected_group.get("valid") is False:
                continue
            actual_constraints = {
                str(item["index"]): item
                for item in actual_group.get("constraints", [])
            }
            for index, expected_constraint in expected_group["constraints"].items():
                actual_constraint = actual_constraints.get(index)
                prefix = f"snapshot t={t} group={group_id} constraint={index}"
                if actual_constraint is None:
                    differences.append(f"{prefix}: missing constraint account")
                    continue
                if expected_constraint["counts"] != actual_constraint.get("counts"):
                    differences.append(
                        f"{prefix}: counts actual="
                        f"{actual_constraint.get('counts')} expected="
                        f"{expected_constraint['counts']}"
                    )
                actual_probe = actual_constraint.get("admissionProbe", {})
                expected_rejected = _domain_pairs(
                    expected_constraint["rejectedDomains"]
                )
                actual_rejected = _domain_pairs(
                    actual_probe.get("rejectedDomains", [])
                )
                if expected_rejected != actual_rejected:
                    differences.append(
                        f"{prefix}: rejectedDomains actual={actual_rejected} "
                        f"expected={expected_rejected}"
                    )
                expected_admissible = sorted(
                    expected_constraint["admissibleDomains"]
                )
                actual_admissible = sorted(
                    actual_probe.get("admissibleDomains", [])
                )
                if expected_admissible != actual_admissible:
                    differences.append(
                        f"{prefix}: admissibleDomains actual="
                        f"{actual_admissible} expected={expected_admissible}"
                    )
    return differences


def check_run(
    scenario_path: str | Path,
    run_dir_or_file: str | Path,
) -> tuple[int, list[str]]:
    scenario_raw = load_json(Path(scenario_path))
    scenario = normalize_scenario(scenario_raw)
    run_path = Path(run_dir_or_file)
    if run_path.is_dir():
        run_directory = run_path
        run_path = run_directory / "run.json"
    else:
        run_directory = None
    if not run_path.exists():
        return 2, [f"run result not found: {run_path}"]
    result = load_json(run_path)
    if not isinstance(result, dict) or "snapshots" not in result:
        return 2, [f"not a scheduler run result: {run_path}"]
    if run_directory is not None:
        for key, filename in (
            ("bindings", "bindings.json"),
            ("decisions", "decisions.json"),
            ("snapshots", "snapshots.json"),
        ):
            candidate = run_directory / filename
            if candidate.exists():
                result[key] = load_json(candidate)
    differences = compare(scenario, result)
    return (0 if not differences else 1), differences


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Independently recompute and verify a scheduler run."
    )
    parser.add_argument("--scenario", required=True, help="input scenario JSON")
    parser.add_argument(
        "--run-dir",
        required=True,
        help="scheduler output directory or run.json",
    )
    args = parser.parse_args(argv)
    try:
        code, differences = check_run(args.scenario, args.run_dir)
    except Exception as exc:
        print(f"checker input error: {exc}", file=sys.stderr)
        return 2
    if code == 0:
        print("checker: OK (bindings, counts, and rejected domains match)")
        return 0
    print(
        f"checker: {len(differences)} difference(s) found", file=sys.stderr
    )
    for row in differences[:80]:
        print(f"- {row}", file=sys.stderr)
    if len(differences) > 80:
        print(
            f"- ... {len(differences) - 80} more difference(s) omitted",
            file=sys.stderr,
        )
    return code
