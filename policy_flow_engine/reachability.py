"""Topology-aware policy reachability and uncovered-domain analysis."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import Iterable

from .compiler import CompileResult, FlowEntry, ResolvedPolicy
from .conflicts import ConflictResult
from .inputs import RuntimeConfig
from .intervals import (
    Interval,
    MatchBox,
    ip_interval_to_text,
    subtract_boxes,
)
from .topology import Endpoint, Topology


def _protocol_compatible(left: str, right: str) -> bool:
    return left == right or left == "any" or right == "any"


def _flow_matches_point(
    flow: FlowEntry,
    src_ip: int,
    dst_ip: int,
    protocol: str,
    src_port: int,
    dst_port: int,
) -> bool:
    match = flow.match
    return (
        _protocol_compatible(match.protocol, protocol)
        and match.src_ip.start <= src_ip < match.src_ip.end
        and match.dst_ip.start <= dst_ip < match.dst_ip.end
        and match.src_port.start <= src_port < match.src_port.end
        and match.dst_port.start <= dst_port < match.dst_port.end
    )


def _winning_flow(
    effective_flows: list[FlowEntry],
    src_ip: int,
    dst_ip: int,
    protocol: str,
    src_port: int,
    dst_port: int,
) -> FlowEntry | None:
    candidates = [
        flow
        for flow in effective_flows
        if _flow_matches_point(flow, src_ip, dst_ip, protocol, src_port, dst_port)
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda flow: flow.precedence)


def _cuts_for_dimension(
    target: Interval,
    flows: Iterable[FlowEntry],
    dimension: str,
) -> set[int]:
    cuts = {target.start, target.end - 1}
    for flow in flows:
        interval = getattr(flow.match, dimension)
        for value in (interval.start, interval.end - 1):
            if target.start <= value < target.end:
                cuts.add(value)
    return cuts


def _points_in_intersection(interval: Interval, endpoint: Endpoint) -> set[int]:
    points: set[int] = set()
    for network in endpoint.networks:
        start = max(interval.start, network.start)
        end = min(interval.end, network.end)
        if start < end:
            points.add(start)
            points.add(end - 1)
    return points


def _endpoint_pairs(
    flow: FlowEntry, topology: Topology
) -> list[tuple[Endpoint, Endpoint]]:
    sources = topology.endpoints_covering(flow.match.src_ip)
    destinations = topology.endpoints_covering(flow.match.dst_ip)
    return [(source, destination) for source in sources for destination in destinations]


def _probe_points(
    flow: FlowEntry,
    source: Endpoint,
    destination: Endpoint,
    effective_flows: list[FlowEntry],
) -> list[dict]:
    compatible = [
        candidate
        for candidate in effective_flows
        if _protocol_compatible(candidate.match.protocol, flow.match.protocol)
    ]
    src_cuts = _cuts_for_dimension(flow.match.src_ip, compatible, "src_ip")
    dst_cuts = _cuts_for_dimension(flow.match.dst_ip, compatible, "dst_ip")
    sport_cuts = _cuts_for_dimension(flow.match.src_port, compatible, "src_port")
    dport_cuts = _cuts_for_dimension(flow.match.dst_port, compatible, "dst_port")
    src_cuts.update(_points_in_intersection(flow.match.src_ip, source))
    dst_cuts.update(_points_in_intersection(flow.match.dst_ip, destination))
    src_points = sorted(
        point
        for point in src_cuts
        if flow.match.src_ip.start <= point < flow.match.src_ip.end
        and any(network.start <= point < network.end for network in source.networks)
    )
    dst_points = sorted(
        point
        for point in dst_cuts
        if flow.match.dst_ip.start <= point < flow.match.dst_ip.end
        and any(
            network.start <= point < network.end for network in destination.networks
        )
    )
    sport_points = sorted(
        point
        for point in sport_cuts
        if flow.match.src_port.start <= point < flow.match.src_port.end
    )
    dport_points = sorted(
        point
        for point in dport_cuts
        if flow.match.dst_port.start <= point < flow.match.dst_port.end
    )
    return [
        {
            "src_ip": src_ip,
            "dst_ip": dst_ip,
            "src_port": src_port,
            "dst_port": dst_port,
        }
        for src_ip, dst_ip, src_port, dst_port in product(
            src_points, dst_points, sport_points, dport_points
        )
    ]


def _evaluate_probe(
    policy: ResolvedPolicy,
    flow: FlowEntry,
    source: Endpoint,
    destination: Endpoint,
    point: dict,
    topology: Topology,
    effective_flows: list[FlowEntry],
    config: RuntimeConfig,
) -> dict:
    path = topology.find_path(source.node, destination.node)
    probe = {
        "source_endpoint": source.endpoint_id,
        "source_node": source.node,
        "destination_endpoint": destination.endpoint_id,
        "destination_node": destination.node,
        "src_ip": ip_interval_to_text(Interval(point["src_ip"], point["src_ip"] + 1)),
        "dst_ip": ip_interval_to_text(Interval(point["dst_ip"], point["dst_ip"] + 1)),
        "protocol": flow.match.protocol,
        "src_port": point["src_port"],
        "dst_port": point["dst_port"],
        "target_flow_id": flow.flow_id,
    }
    if path is None:
        probe.update(
            {
                "path_nodes": [],
                "hops": [],
                "route_complete": False,
                "covered": False,
                "matched_flow_ids": [],
                "actual_action": "unreachable",
                "action_consistent": False,
                "consistent": False,
                "cause": "path_broken",
            }
        )
        return probe

    hops = []
    blocked = False
    route_covered = True
    matched_flow_ids: list[str] = []
    route_actions: list[str] = []
    for index, node in enumerate(path):
        winner = _winning_flow(
            effective_flows,
            point["src_ip"],
            point["dst_ip"],
            flow.match.protocol,
            point["src_port"],
            point["dst_port"],
        )
        covered = winner is not None
        if winner is None:
            route_covered = False
        action = winner.action if winner else config.default_action
        if winner is not None and winner.flow_id not in matched_flow_ids:
            matched_flow_ids.append(winner.flow_id)
        route_actions.append(action)
        hops.append(
            {
                "hop": index + 1,
                "node": node,
                "matched_flow_id": winner.flow_id if winner else None,
                "matched_policy_id": winner.policy_id if winner else None,
                "action": action,
                "covered": covered,
                "reached": not blocked,
            }
        )
        if action == "deny":
            blocked = True

    actual_action = "deny" if "deny" in route_actions else "allow"
    action_consistent = actual_action == policy.policy.action
    if not route_covered:
        cause = "uncovered"
    elif not action_consistent:
        cause = "shadowed"
    else:
        cause = None
    probe.update(
        {
            "path_nodes": path,
            "hops": hops,
            "route_complete": True,
            "covered": route_covered,
            "matched_flow_ids": matched_flow_ids,
            "actual_action": actual_action,
            "action_consistent": action_consistent,
            "consistent": action_consistent and route_covered,
            "cause": cause,
            "blocked_at_hop": next(
                (hop["hop"] for hop in hops if hop["action"] == "deny"), None
            ),
        }
    )
    return probe


def build_reachability_report(
    compile_result: CompileResult,
    effective_flows: list[FlowEntry],
    topology: Topology,
    config: RuntimeConfig,
) -> dict:
    flows_by_policy = compile_result.flows_by_policy
    records = []
    for resolved in compile_result.policies:
        policy = resolved.policy
        target_flows = flows_by_policy.get(policy.policy_id, [])
        probes: list[dict] = []
        seen_probes: set[tuple] = set()
        for flow in target_flows:
            for source, destination in _endpoint_pairs(flow, topology):
                for point in _probe_points(flow, source, destination, effective_flows):
                    key = (
                        source.endpoint_id,
                        destination.endpoint_id,
                        point["src_ip"],
                        point["dst_ip"],
                        point["src_port"],
                        point["dst_port"],
                        flow.match.protocol,
                    )
                    if key in seen_probes:
                        continue
                    seen_probes.add(key)
                    probes.append(
                        _evaluate_probe(
                            resolved,
                            flow,
                            source,
                            destination,
                            point,
                            topology,
                            effective_flows,
                            config,
                        )
                    )

        if not probes:
            record = {
                "policy_id": policy.policy_id,
                "priority": policy.priority,
                "expected_action": policy.action,
                "actual_action": "unreachable",
                "action_consistent": False,
                "consistent": False,
                "matched": False,
                "hit_flow_ids": [],
                "path_hops": [],
                "path_nodes": [],
                "probe_count": 0,
                "causes": ["path_broken"],
                "probes": [],
            }
            records.append(record)
            continue

        actions = {probe["actual_action"] for probe in probes}
        actual_action = next(iter(actions)) if len(actions) == 1 else "mixed"
        causes = sorted(
            {probe["cause"] for probe in probes if probe.get("cause")}
        )
        if any(probe["actual_action"] == "unreachable" for probe in probes):
            actual_action = "unreachable"
        action_consistent = all(
            probe["action_consistent"] for probe in probes
        ) and policy.action == actual_action
        consistent = all(probe["consistent"] for probe in probes)
        hit_flow_ids: list[str] = []
        for probe in probes:
            for flow_id in probe["matched_flow_ids"]:
                if flow_id not in hit_flow_ids:
                    hit_flow_ids.append(flow_id)
        first = probes[0]
        record = {
            "policy_id": policy.policy_id,
            "priority": policy.priority,
            "expected_action": policy.action,
            "actual_action": actual_action,
            "action_consistent": action_consistent,
            "consistent": consistent,
            "matched": all(probe["covered"] for probe in probes),
            "hit_flow_ids": hit_flow_ids,
            "path_hops": first["hops"],
            "path_nodes": first["path_nodes"],
            "probe_count": len(probes),
            "causes": causes,
            "probes": probes,
        }
        records.append(record)
    return {
        "summary": {
            "policy_count": len(records),
            "consistent_count": sum(1 for item in records if item["consistent"]),
            "inconsistent_count": sum(
                1 for item in records if not item["consistent"]
            ),
        },
        "policies": records,
    }


def _fragment_key(fragment: MatchBox) -> tuple:
    return (
        fragment.src_ip.start,
        fragment.src_ip.end,
        fragment.dst_ip.start,
        fragment.dst_ip.end,
        fragment.protocol,
        fragment.src_port.start,
        fragment.src_port.end,
        fragment.dst_port.start,
        fragment.dst_port.end,
    )


def _dedupe_fragments(fragments: Iterable[MatchBox]) -> list[MatchBox]:
    unique: dict[tuple, MatchBox] = {}
    for fragment in fragments:
        unique.setdefault(_fragment_key(fragment), fragment)
    return sorted(
        unique.values(),
        key=lambda item: (
            item.src_ip.start,
            item.dst_ip.start,
            item.protocol,
            item.src_port.start,
            item.dst_port.start,
        ),
    )


def build_uncovered_report(
    compile_result: CompileResult,
    conflict_result: ConflictResult,
    effective_flows: list[FlowEntry],
) -> dict:
    flows_by_policy = compile_result.flows_by_policy
    effective_ids = {flow.flow_id for flow in effective_flows}
    removed_by_policy: dict[str, list[str]] = {}
    for flow in compile_result.flows:
        if flow.flow_id not in effective_ids:
            removed_by_policy.setdefault(flow.policy_id, []).append(flow.flow_id)

    resolutions_by_policy: dict[str, list[str]] = {}
    for resolution in conflict_result.resolutions:
        for policy_id in resolution.affected_policies:
            resolutions_by_policy.setdefault(policy_id, []).append(
                resolution.resolution_id
            )

    entries = []
    for resolved in compile_result.policies:
        policy = resolved.policy
        targets = flows_by_policy.get(policy.policy_id, [])
        missing: list[MatchBox] = []
        same_action_missing: list[MatchBox] = []
        for target in targets:
            missing.extend(
                subtract_boxes(target.match, [flow.match for flow in effective_flows])
            )
            same_action_missing.extend(
                subtract_boxes(
                    target.match,
                    [flow.match for flow in effective_flows if flow.action == policy.action],
                )
            )
        missing = _dedupe_fragments(missing)
        same_action_missing = _dedupe_fragments(same_action_missing)
        if not missing:
            continue
        removed = sorted(removed_by_policy.get(policy.policy_id, []))
        if targets and not any(flow.flow_id in effective_ids for flow in targets):
            reason = "all_expansion_entries_removed"
        elif removed:
            reason = "partially_removed_expansion_leaves_uncovered_fragments"
        else:
            reason = "no_effective_flow_covers_fragment"
        entries.append(
            {
                "policy_id": policy.policy_id,
                "priority": policy.priority,
                "expected_action": policy.action,
                "missing_fragment_count": len(missing),
                "missing_fragments": [fragment.to_dict() for fragment in missing],
                "same_action_missing_fragment_count": len(same_action_missing),
                "same_action_missing_fragments": [
                    fragment.to_dict() for fragment in same_action_missing
                ],
                "removed_flow_ids": removed,
                "related_resolution_ids": sorted(
                    set(resolutions_by_policy.get(policy.policy_id, []))
                ),
                "reason": reason,
            }
        )
    return {
        "summary": {
            "uncovered_policy_count": len(entries),
            "uncovered_fragment_count": sum(
                item["missing_fragment_count"] for item in entries
            ),
        },
        "policies": entries,
    }


def build_conflict_and_partition_report(
    all_policy_ids: list[str],
    compile_result: CompileResult,
    conflict_result: ConflictResult,
    reachability_report: dict,
    uncovered_report: dict,
    errors: list[dict],
) -> dict:
    valid_ids = {item.policy_id for item in compile_result.policies}
    error_ids = {error["entry_id"] for error in errors}
    uncovered_ids = {item["policy_id"] for item in uncovered_report["policies"]}
    reachability = {
        item["policy_id"]: item for item in reachability_report["policies"]
    }
    pending = [
        conflict
        for conflict in conflict_result.pending_conflicts
        if conflict.left_policy_id not in uncovered_ids
        and conflict.right_policy_id not in uncovered_ids
    ]
    pending_ids_by_policy: dict[str, list[str]] = {}
    for conflict in pending:
        pending_ids_by_policy.setdefault(conflict.left_policy_id, []).append(
            conflict.conflict_id
        )
        pending_ids_by_policy.setdefault(conflict.right_policy_id, []).append(
            conflict.conflict_id
        )

    resolution_ids_by_policy: dict[str, list[str]] = {}
    for resolution in conflict_result.resolutions:
        for policy_id in resolution.affected_policies:
            resolution_ids_by_policy.setdefault(policy_id, []).append(
                resolution.resolution_id
            )

    triage = []
    for policy_id in all_policy_ids:
        if policy_id in uncovered_ids:
            continue
        row = {
            "policy_id": policy_id,
            "bucket": "clear",
            "pending_conflict_ids": sorted(
                set(pending_ids_by_policy.get(policy_id, []))
            ),
            "resolution_ids": sorted(
                set(resolution_ids_by_policy.get(policy_id, []))
            ),
        }
        if policy_id not in valid_ids:
            row["bucket"] = "error_skipped"
            row["error_codes"] = sorted(
                {
                    error["code"]
                    for error in errors
                    if error["entry_id"] == policy_id
                }
            )
            if not row["error_codes"] and policy_id in error_ids:
                row["error_codes"] = [0]
            triage.append(row)
            continue
        reach = reachability.get(policy_id, {})
        causes = reach.get("causes", [])
        if row["pending_conflict_ids"]:
            row["bucket"] = "pending_conflict"
        elif "path_broken" in causes:
            row["bucket"] = "path_interrupted"
        elif not reach.get("consistent", False):
            row["bucket"] = "reachability_mismatch"
        elif row["resolution_ids"]:
            row["bucket"] = "resolved_conflict"
        row["expected_action"] = reach.get("expected_action")
        row["actual_action"] = reach.get("actual_action")
        row["causes"] = causes
        triage.append(row)

    triage_ids = {row["policy_id"] for row in triage}
    duplicate_union = sorted(uncovered_ids & triage_ids)
    missing_union = sorted(set(all_policy_ids) - (uncovered_ids | triage_ids))
    counts: dict[str, int] = {}
    for row in triage:
        counts[row["bucket"]] = counts.get(row["bucket"], 0) + 1
    return {
        "summary": {
            "pending_conflict_count": len(pending),
            "pending_policy_count": len(pending_ids_by_policy),
            "uncovered_policy_count": len(uncovered_ids),
            "error_skipped_policy_count": sum(
                1 for row in triage if row["bucket"] == "error_skipped"
            ),
        },
        "pending_conflicts": [conflict.to_dict() for conflict in pending],
        "policy_triage": triage,
        "bucket_counts": dict(sorted(counts.items())),
        "partition_check": {
            "all_policy_ids": all_policy_ids,
            "uncovered_policy_ids": sorted(uncovered_ids),
            "triage_policy_ids": sorted(triage_ids),
            "duplicate_policy_ids": duplicate_union,
            "missing_policy_ids": missing_union,
            "union_matches_all_original": not duplicate_union and not missing_union,
            "uncovered_and_triage_are_disjoint": not duplicate_union,
        },
    }

