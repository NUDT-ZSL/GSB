from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from .graph import (
    analyse_artifact_dependencies,
    analyse_repo_topology,
    dependency_chain_to_missing,
    dependency_closure,
)
from .model import Artifact, Channel, InventoryEntry, KernelState
from .policies import policy_view, select_rule
from .util import canonical_json, sha256_value, stable_unique


DECISION_VALUES = (
    "mirrorable",
    "missing_dependency",
    "capacity_insufficient",
    "policy_forbidden",
)

DECISION_LABELS = {
    "mirrorable": "可镜像",
    "missing_dependency": "缺前置依赖",
    "capacity_insufficient": "通道容量不足",
    "policy_forbidden": "策略禁止",
}

HARD_FORBIDDEN_REASONS = {
    "POLICY_DENIED",
    "FINGERPRINT_MISMATCH_NO_REPLACE",
    "REPOSITORY_OFFLINE",
    "TOPOLOGY_UNREACHABLE",
    "TOPOLOGY_NODE_MISSING",
    "CHANNEL_REPOSITORY_MISSING",
}

SOFT_FORBIDDEN_REASONS = {
    "POLICY_NOT_SELECTED",
}


class KernelError(RuntimeError):
    """A deterministic, user-facing kernel error."""


def _decision_digest(decision: dict[str, Any]) -> str:
    comparable = {
        key: value
        for key, value in decision.items()
        if key not in {"decision_fingerprint", "decision_index"}
    }
    return sha256_value(comparable)


def _target_entry(
    state: KernelState, channel: Channel, artifact_id: str
) -> InventoryEntry | None:
    return state.inventory.get(channel.repo_id, {}).get(artifact_id)


def _operational_reachable(
    topology: dict[str, Any], source_repo: str, target_repo: str
) -> bool:
    if source_repo == target_repo:
        return bool(
            next(
                (
                    row["online"]
                    for row in topology["repositories"]
                    if row["repo"] == source_repo
                ),
                False,
            )
        )
    return target_repo in topology["operational_reachability"].get(
        source_repo, []
    )


def _structural_reachable(
    topology: dict[str, Any], source_repo: str, target_repo: str
) -> bool:
    if source_repo == target_repo:
        return any(
            row["repo"] == source_repo for row in topology["repositories"]
        )
    return target_repo in topology["structural_reachability"].get(
        source_repo, []
    )


class Planner:
    def __init__(self, state: KernelState):
        self.state = state
        self.policies = policy_view(state)
        self.topology = analyse_repo_topology(state)
        self.dependencies = analyse_artifact_dependencies(state)

    def _base_decision(
        self,
        artifact: Artifact,
        channel: Channel,
        entry: InventoryEntry | None,
        rule: dict[str, Any] | None,
        shadowed_rules: list[dict[str, Any]],
    ) -> dict[str, Any]:
        base = {
            "artifact_id": artifact.artifact_id,
            "coordinate": artifact.coordinate,
            "version": artifact.version,
            "fingerprint": artifact.fingerprint,
            "result_fingerprint": None,
            "size_bytes": artifact.size_bytes,
            "dependencies": list(artifact.dependencies),
            "channel": channel.channel_id,
            "repo": channel.repo_id,
            "policy_action": rule["action"] if rule else "deny",
            "policy_reason": None,
            "policy_source": rule["source"] if rule else None,
            "shadowed_rule_sources": [
                row["source"] for row in shadowed_rules
            ],
            "target_present": entry is not None,
            "target_fingerprint": entry.fingerprint if entry else None,
            "fingerprint_match": bool(
                entry is not None and entry.fingerprint == artifact.fingerprint
            ),
            "needs_write": False,
            "action": "blocked",
            "decision": "policy_forbidden",
            "reason_code": None,
            "first_blocking_dependency": None,
            "root_blocking_cause": None,
            "dependency_path": [],
            "blocking_artifact": artifact.artifact_id,
            "quota_before_bytes": None,
            "quota_projected_bytes": None,
            "quota_after_bytes": None,
            "quota_limit_bytes": channel.disk_quota_bytes,
            "disk_delta_bytes": 0,
            "transfer_bytes": 0,
            "event_seq": artifact.upload_event,
            "decision_fingerprint": None,
        }
        return base

    def _channel_decisions(self, channel_id: str) -> list[dict[str, Any]]:
        channel = self.state.channels[channel_id]
        repo_known = channel.repo_id in set(self.state.repos)
        repo_online = bool(self.state.repo_online.get(channel.repo_id, True))
        occupancy = sum(
            entry.size_bytes
            for entry in self.state.inventory.get(channel.repo_id, {}).values()
        )
        decisions: dict[str, dict[str, Any]] = {}
        ordered_decisions: list[dict[str, Any]] = []
        live_by_id = {
            artifact.artifact_id: artifact
            for artifact in self.state.live_artifacts()
        }

        for component in self.dependencies["dependency_first_components"]:
            cyclic = len(component) > 1 or any(
                artifact_id in self.dependencies["reverse_dependencies"].get(
                    artifact_id, []
                )
                for artifact_id in component
            )
            for artifact_id in component:
                artifact = live_by_id[artifact_id]
                entry = _target_entry(self.state, channel, artifact_id)
                rule, shadowed = select_rule(
                    self.policies, artifact, channel.channel_id
                )
                decision = self._base_decision(
                    artifact, channel, entry, rule, shadowed
                )

                if not repo_known:
                    decision.update(
                        {
                            "decision": "policy_forbidden",
                            "reason_code": "CHANNEL_REPOSITORY_MISSING",
                            "action": "blocked",
                        }
                    )
                    decisions[artifact_id] = decision
                    ordered_decisions.append(decision)
                    continue

                if rule is None:
                    decision.update(
                        {
                            "decision": "policy_forbidden",
                            "reason_code": "POLICY_NOT_SELECTED",
                            "action": "blocked",
                        }
                    )
                    decisions[artifact_id] = decision
                    ordered_decisions.append(decision)
                    continue

                if rule["action"] != "allow":
                    decision.update(
                        {
                            "decision": "policy_forbidden",
                            "reason_code": "POLICY_DENIED",
                            "action": "blocked",
                        }
                    )
                    decisions[artifact_id] = decision
                    ordered_decisions.append(decision)
                    continue

                if not repo_online:
                    decision.update(
                        {
                            "decision": "policy_forbidden",
                            "reason_code": "REPOSITORY_OFFLINE",
                            "action": "blocked",
                        }
                    )
                    decisions[artifact_id] = decision
                    ordered_decisions.append(decision)
                    continue

                if entry is not None and entry.fingerprint == artifact.fingerprint:
                    decision.update(
                        {
                            "decision": "mirrorable",
                            "reason_code": "FINGERPRINT_MATCH",
                            "action": "noop",
                            "needs_write": False,
                            "result_fingerprint": entry.fingerprint,
                            "quota_before_bytes": channel.disk_quota_bytes
                            - occupancy,
                            "quota_projected_bytes": channel.disk_quota_bytes
                            - occupancy,
                            "quota_after_bytes": channel.disk_quota_bytes
                            - occupancy,
                        }
                    )
                    decisions[artifact_id] = decision
                    ordered_decisions.append(decision)
                    continue

                if entry is not None and not bool(rule["allow_replace"]):
                    decision.update(
                        {
                            "decision": "policy_forbidden",
                            "reason_code": "FINGERPRINT_MISMATCH_NO_REPLACE",
                            "action": "blocked",
                        }
                    )
                    decisions[artifact_id] = decision
                    ordered_decisions.append(decision)
                    continue

                source_repo = artifact.source_repo
                if source_repo not in set(self.state.repos):
                    decision.update(
                        {
                            "decision": "policy_forbidden",
                            "reason_code": "TOPOLOGY_NODE_MISSING",
                            "action": "blocked",
                            "topology_business_code": "TOPOLOGY_NODE_MISSING",
                        }
                    )
                    decisions[artifact_id] = decision
                    ordered_decisions.append(decision)
                    continue

                if not _operational_reachable(
                    self.topology, source_repo, channel.repo_id
                ):
                    business_code = (
                        "MISSING_TOPOLOGY_EDGE"
                        if not _structural_reachable(
                            self.topology, source_repo, channel.repo_id
                        )
                        else "PATH_OFFLINE"
                    )
                    decision.update(
                        {
                            "decision": "policy_forbidden",
                            "reason_code": "TOPOLOGY_UNREACHABLE",
                            "action": "blocked",
                            "topology_business_code": business_code,
                            "blocking_artifact": source_repo,
                        }
                    )
                    decisions[artifact_id] = decision
                    ordered_decisions.append(decision)
                    continue

                if cyclic:
                    cycle_dependencies = [
                        dependency_id
                        for dependency_id in artifact.dependencies
                        if dependency_id in component
                    ]
                    first = (
                        cycle_dependencies[0]
                        if cycle_dependencies
                        else (
                            artifact.dependencies[0]
                            if artifact.dependencies
                            else None
                        )
                    )
                    decision.update(
                        {
                            "decision": "missing_dependency",
                            "reason_code": "DEPENDENCY_CYCLE",
                            "action": "blocked",
                            "first_blocking_dependency": first,
                            "root_blocking_cause": first,
                            "dependency_path": [artifact_id, first]
                            if first
                            else [artifact_id],
                        }
                    )
                    decisions[artifact_id] = decision
                    ordered_decisions.append(decision)
                    continue

                blocking_dependency: str | None = None
                root_cause: str | None = None
                dependency_path: list[str] = []
                for dependency_id in artifact.dependencies:
                    dependency = live_by_id.get(dependency_id)
                    if dependency is None:
                        blocking_dependency = dependency_id
                        root_cause = dependency_id
                        dependency_path = [artifact_id, dependency_id]
                        break
                    dependency_entry = _target_entry(
                        self.state, channel, dependency_id
                    )
                    physically_available = bool(
                        dependency_entry is not None
                        and dependency_entry.fingerprint
                        == dependency.fingerprint
                    )
                    dependency_decision = decisions.get(dependency_id)
                    decision_available = bool(
                        dependency_decision
                        and dependency_decision["decision"] == "mirrorable"
                    )
                    if physically_available or decision_available:
                        continue
                    blocking_dependency = dependency_id
                    if dependency_decision:
                        root_cause = (
                            dependency_decision.get("root_blocking_cause")
                            or dependency_decision.get(
                                "first_blocking_dependency"
                            )
                            or dependency_id
                        )
                        dependency_path = [
                            artifact_id,
                            dependency_id,
                            *[
                                item
                                for item in dependency_decision.get(
                                    "dependency_path", []
                                )
                                if item != dependency_id
                            ],
                        ]
                    else:
                        root_cause = dependency_id
                        dependency_path = [artifact_id, dependency_id]
                    break

                if blocking_dependency is not None:
                    decision.update(
                        {
                            "decision": "missing_dependency",
                            "reason_code": "DEPENDENCY_BLOCKED",
                            "action": "blocked",
                            "first_blocking_dependency": blocking_dependency,
                            "root_blocking_cause": root_cause,
                            "dependency_path": stable_unique(dependency_path),
                            "blocking_artifact": blocking_dependency,
                        }
                    )
                    decisions[artifact_id] = decision
                    ordered_decisions.append(decision)
                    continue

                old_size = entry.size_bytes if entry is not None else 0
                disk_delta = artifact.size_bytes - old_size
                projected = occupancy + disk_delta
                decision.update(
                    {
                        "quota_before_bytes": channel.disk_quota_bytes - occupancy,
                        "quota_projected_bytes": channel.disk_quota_bytes
                        - projected,
                        "disk_delta_bytes": disk_delta,
                        "transfer_bytes": artifact.size_bytes,
                        "action": "replace" if entry is not None else "create",
                    }
                )
                if artifact.size_bytes > channel.batch_bandwidth_bytes:
                    decision.update(
                        {
                            "decision": "capacity_insufficient",
                            "reason_code": "ITEM_EXCEEDS_BATCH_BANDWIDTH",
                            "action": "deferred",
                            "blocking_artifact": artifact_id,
                        }
                    )
                    decisions[artifact_id] = decision
                    ordered_decisions.append(decision)
                    continue
                if projected > channel.disk_quota_bytes:
                    decision.update(
                        {
                            "decision": "capacity_insufficient",
                            "reason_code": "CHANNEL_QUOTA_EXCEEDED",
                            "action": "deferred",
                            "blocking_artifact": artifact_id,
                        }
                    )
                    decisions[artifact_id] = decision
                    ordered_decisions.append(decision)
                    continue

                occupancy = projected
                decision.update(
                    {
                        "decision": "mirrorable",
                        "reason_code": (
                            "FINGERPRINT_REPLACEMENT"
                            if entry is not None
                            else "NEW_ARTIFACT"
                        ),
                        "action": "replace" if entry is not None else "create",
                        "needs_write": True,
                        "result_fingerprint": artifact.fingerprint,
                        "quota_after_bytes": channel.disk_quota_bytes
                        - occupancy,
                    }
                )
                decisions[artifact_id] = decision
                ordered_decisions.append(decision)

        for decision in ordered_decisions:
            decision["decision_label"] = DECISION_LABELS[decision["decision"]]
            decision["decision_fingerprint"] = _decision_digest(decision)
        return ordered_decisions

    def channel_plan(self, channel_id: str) -> list[dict[str, Any]]:
        return self._channel_decisions(channel_id)

    def all_decisions(self) -> list[dict[str, Any]]:
        decisions: list[dict[str, Any]] = []
        for channel_id in self.state.channel_order:
            decisions.extend(self.channel_plan(channel_id))
        return decisions


def _build_batches(
    state: KernelState, decisions: list[dict[str, Any]]
) -> dict[str, Any]:
    by_channel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    decision_order: dict[str, int] = {}
    for position, decision in enumerate(decisions):
        decision_order[
            f"{decision['channel']}|{decision['artifact_id']}"
        ] = position
        by_channel[decision["channel"]].append(decision)

    batches: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    for channel_id in state.channel_order:
        channel = state.channels[channel_id]
        writes = [
            decision
            for decision in by_channel[channel_id]
            if decision["decision"] == "mirrorable"
            and decision["needs_write"]
        ]
        current_items: list[dict[str, Any]] = []
        current_bytes = 0
        batch_number = 1

        def flush() -> None:
            nonlocal current_items, current_bytes, batch_number
            if not current_items:
                return
            batch_id = f"{channel_id}-batch-{batch_number:03d}"
            batches.append(
                {
                    "batch_id": batch_id,
                    "channel": channel_id,
                    "repo": channel.repo_id,
                    "batch_number": batch_number,
                    "total_bytes": current_bytes,
                    "bandwidth_limit_bytes": channel.batch_bandwidth_bytes,
                    "items": list(current_items),
                }
            )
            for item in current_items:
                item["batch_id"] = batch_id
                item["batch_number"] = batch_number
            batch_number += 1
            current_items = []
            current_bytes = 0

        for decision in writes:
            size = decision["transfer_bytes"]
            if current_items and (
                current_bytes + size > channel.batch_bandwidth_bytes
            ):
                flush()
            if size > channel.batch_bandwidth_bytes:
                diagnostics.append(
                    {
                        "code": "BATCH_BANDWIDTH_EXCEEDED",
                        "channel": channel_id,
                        "artifact_id": decision["artifact_id"],
                    }
                )
                continue
            current_items.append(
                {
                    "artifact_id": decision["artifact_id"],
                    "size_bytes": size,
                    "action": decision["action"],
                    "event_seq": decision["event_seq"],
                }
            )
            current_bytes += size
        flush()

        write_ids = {decision["artifact_id"] for decision in writes}
        write_position = {
            decision["artifact_id"]: decision_order[
                f"{channel_id}|{decision['artifact_id']}"
            ]
            for decision in writes
        }
        for decision in writes:
            for dependency_id in decision["dependencies"]:
                if dependency_id in write_ids and (
                    write_position[dependency_id]
                    >= write_position[decision["artifact_id"]]
                ):
                    diagnostics.append(
                        {
                            "code": "BATCH_DEPENDENCY_ORDER_VIOLATION",
                            "channel": channel_id,
                            "artifact_id": decision["artifact_id"],
                            "dependency_id": dependency_id,
                        }
                    )

    return {
        "batches": batches,
        "batch_count": len(batches),
        "diagnostics": diagnostics,
    }


def _build_deferred(
    state: KernelState, decisions: list[dict[str, Any]]
) -> dict[str, Any]:
    by_channel: dict[str, list[dict[str, Any]]] = {
        channel_id: [] for channel_id in state.channel_order
    }
    for decision in decisions:
        if decision["decision"] != "capacity_insufficient":
            continue
        by_channel[decision["channel"]].append(
            {
                "artifact_id": decision["artifact_id"],
                "coordinate": decision["coordinate"],
                "version": decision["version"],
                "channel": decision["channel"],
                "repo": decision["repo"],
                "size_bytes": decision["size_bytes"],
                "transfer_bytes": decision["transfer_bytes"],
                "reason_code": decision["reason_code"],
                "quota_before_bytes": decision["quota_before_bytes"],
                "quota_projected_bytes": decision["quota_projected_bytes"],
                "event_seq": decision["event_seq"],
            }
        )
    summaries: list[dict[str, Any]] = []
    for channel_id in state.channel_order:
        items = by_channel[channel_id]
        if not items:
            continue
        summaries.append(
            {
                "channel": channel_id,
                "repo": state.channels[channel_id].repo_id,
                "artifact_count": len(items),
                "deferred_total_bytes": sum(
                    item["transfer_bytes"] for item in items
                ),
                "items": items,
            }
        )
    return {
        "items": [
            item for summary in summaries for item in summary["items"]
        ],
        "by_channel": summaries,
        "deferred_total_bytes": sum(
            summary["deferred_total_bytes"] for summary in summaries
        ),
    }


def _build_ledger(
    state: KernelState, decisions: list[dict[str, Any]]
) -> dict[str, Any]:
    channel_ledgers: list[dict[str, Any]] = []
    discrepancies: list[dict[str, Any]] = []
    batch_totals: dict[str, int] = defaultdict(int)
    for decision in decisions:
        if (
            decision["decision"] == "mirrorable"
            and decision["needs_write"]
            and decision.get("batch_id")
        ):
            batch_totals[decision["batch_id"]] += decision["transfer_bytes"]
    for channel_id in state.channel_order:
        channel = state.channels[channel_id]
        channel_decisions = [
            decision for decision in decisions if decision["channel"] == channel_id
        ]
        writes = [
            decision
            for decision in channel_decisions
            if decision["decision"] == "mirrorable"
            and decision["needs_write"]
        ]
        before = sum(
            entry.size_bytes
            for entry in state.inventory.get(channel.repo_id, {}).values()
        )
        mirror_bytes = sum(item["transfer_bytes"] for item in writes)
        disk_delta = sum(item["disk_delta_bytes"] for item in writes)
        after = before + disk_delta
        batch_ids = stable_unique(
            [
                item.get("batch_id", "")
                for item in writes
                if item.get("batch_id")
            ]
        )
        batches = len(batch_ids)
        ledger = {
            "channel": channel_id,
            "repo": channel.repo_id,
            "disk_quota_bytes": channel.disk_quota_bytes,
            "batch_bandwidth_bytes": channel.batch_bandwidth_bytes,
            "disk_occupied_before_bytes": before,
            "disk_occupied_after_bytes": after,
            "disk_delta_bytes": disk_delta,
            "mirror_bytes": mirror_bytes,
            "mirrored_artifact_count": len(writes),
            "bandwidth_used_bytes": mirror_bytes,
            "allocated_batch_capacity_bytes": batches
            * channel.batch_bandwidth_bytes,
            "batch_count": batches,
            "artifact_rows": [
                {
                    "artifact_id": item["artifact_id"],
                    "channel": channel_id,
                    "size_bytes": item["size_bytes"],
                    "transfer_bytes": item["transfer_bytes"],
                    "disk_delta_bytes": item["disk_delta_bytes"],
                    "action": item["action"],
                    "event_seq": item["event_seq"],
                    "batch_id": item.get("batch_id"),
                }
                for item in writes
            ],
            "event_seq_min": min(
                (
                    item["event_seq"]
                    for item in writes
                    if item["event_seq"] is not None
                ),
                default=None,
            ),
            "event_seq_max": max(
                (
                    item["event_seq"]
                    for item in writes
                    if item["event_seq"] is not None
                ),
                default=None,
            ),
        }
        decision_total = sum(
            item["transfer_bytes"] for item in writes
        )
        allocation_total = sum(
            batch_totals.get(batch_id, 0) for batch_id in batch_ids
        )
        checks = {
            "mirror_bytes_equal_decisions": mirror_bytes == decision_total,
            "mirror_bytes_equal_batches": mirror_bytes == allocation_total,
            "disk_after_equal_before_plus_delta": after == before + disk_delta,
            "disk_within_quota": after <= channel.disk_quota_bytes,
        }
        ledger["conservation_checks"] = checks
        ledger["conserved"] = all(checks.values())
        if not ledger["conserved"]:
            discrepancies.append(
                {
                    "source_channel": channel_id,
                    "involved_artifacts": [
                        item["artifact_id"] for item in writes
                    ],
                    "event_sequence": [
                        item["event_seq"]
                        for item in sorted(
                            writes,
                            key=lambda row: (
                                row["event_seq"] is None,
                                row["event_seq"] or -1,
                                row["artifact_id"],
                            ),
                        )
                    ],
                    "failed_checks": [
                        name for name, value in checks.items() if not value
                    ],
                    "mirror_bytes": mirror_bytes,
                    "decision_total": decision_total,
                    "batch_total": allocation_total,
                }
            )
        channel_ledgers.append(ledger)

    totals = {
        "disk_occupied_before_bytes": sum(
            row["disk_occupied_before_bytes"] for row in channel_ledgers
        ),
        "disk_occupied_after_bytes": sum(
            row["disk_occupied_after_bytes"] for row in channel_ledgers
        ),
        "disk_delta_bytes": sum(
            row["disk_delta_bytes"] for row in channel_ledgers
        ),
        "mirror_bytes": sum(row["mirror_bytes"] for row in channel_ledgers),
        "mirrored_artifact_count": sum(
            row["mirrored_artifact_count"] for row in channel_ledgers
        ),
        "bandwidth_used_bytes": sum(
            row["bandwidth_used_bytes"] for row in channel_ledgers
        ),
        "allocated_batch_capacity_bytes": sum(
            row["allocated_batch_capacity_bytes"] for row in channel_ledgers
        ),
        "batch_count": sum(row["batch_count"] for row in channel_ledgers),
    }
    total_decision_bytes = sum(
        item["transfer_bytes"]
        for item in decisions
        if item["decision"] == "mirrorable" and item["needs_write"]
    )
    global_checks = {
        "total_mirror_bytes_equal_decisions": totals["mirror_bytes"]
        == total_decision_bytes,
        "all_channels_conserved": all(
            row["conserved"] for row in channel_ledgers
        ),
    }
    return {
        "channels": channel_ledgers,
        "totals": totals,
        "global_checks": global_checks,
        "conserved": all(global_checks.values()),
        "discrepancies": discrepancies,
    }


def _build_cleanup(
    state: KernelState, decisions: list[dict[str, Any]]
) -> dict[str, Any]:
    channel_repo_ids = {
        state.channels[channel_id].repo_id
        for channel_id in state.channel_order
    }
    referenced = set()
    for repo_id in channel_repo_ids:
        referenced.update(state.inventory.get(repo_id, {}).keys())

    by_artifact: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for decision in decisions:
        by_artifact[decision["artifact_id"]].append(decision)

    broken_chains: list[dict[str, Any]] = []
    cleanup_candidates: list[dict[str, Any]] = []
    for artifact in state.live_artifacts():
        chain = dependency_chain_to_missing(artifact, state.artifacts)
        chain_is_deleted = bool(
            chain
            and (
                chain[-1] not in state.artifacts
                or not state.artifacts[chain[-1]].live
            )
        )
        if chain_is_deleted:
            broken_chains.append(
                {
                    "artifact_id": artifact.artifact_id,
                    "chain": chain,
                    "reason_code": "DEPENDENCY_DELETED",
                }
            )

        artifact_decisions = by_artifact.get(artifact.artifact_id, [])
        planned = any(
            decision["decision"] == "mirrorable"
            and decision["needs_write"]
            for decision in artifact_decisions
        )
        deferred = any(
            decision["decision"] == "capacity_insufficient"
            for decision in artifact_decisions
        )
        hard_forbidden = any(
            decision["decision"] == "policy_forbidden"
            and decision["reason_code"] in HARD_FORBIDDEN_REASONS
            for decision in artifact_decisions
        )
        if (
            artifact.artifact_id in referenced
            or planned
            or deferred
            or hard_forbidden
        ):
            continue
        reason_code = (
            "BROKEN_DEPENDENCY_CHAIN"
            if chain_is_deleted
            else "NO_CHANNEL_REFERENCE"
        )
        cleanup_candidates.append(
            {
                "artifact_id": artifact.artifact_id,
                "coordinate": artifact.coordinate,
                "version": artifact.version,
                "size_bytes": artifact.size_bytes,
                "reason_code": reason_code,
                "missing_dependency_chain": chain if chain_is_deleted else [],
                "channel_references": [],
                "channel_decisions": [
                    {
                        "channel": decision["channel"],
                        "decision": decision["decision"],
                        "reason_code": decision["reason_code"],
                    }
                    for decision in artifact_decisions
                ],
                "event_seq": artifact.upload_event,
            }
        )

    cleanup_ids = {row["artifact_id"] for row in cleanup_candidates}
    planned_ids = {
        decision["artifact_id"]
        for decision in decisions
        if decision["decision"] == "mirrorable" and decision["needs_write"]
    }
    deferred_ids = {
        decision["artifact_id"]
        for decision in decisions
        if decision["decision"] == "capacity_insufficient"
    }
    hard_forbidden_ids = {
        decision["artifact_id"]
        for decision in decisions
        if decision["decision"] == "policy_forbidden"
        and decision["reason_code"] in HARD_FORBIDDEN_REASONS
    }
    cleanup_forbidden_reasons = {
        decision["reason_code"]
        for decision in decisions
        if decision["artifact_id"] in cleanup_ids
        and decision["decision"] == "policy_forbidden"
    }
    consistency = {
        "cleanup_not_in_mirror_batches": sorted(cleanup_ids & planned_ids),
        "cleanup_not_deferred": sorted(cleanup_ids & deferred_ids),
        "cleanup_not_hard_forbidden": sorted(
            cleanup_ids & hard_forbidden_ids
        ),
        "forbidden_reasons_outside_soft_not_selected": sorted(
            cleanup_forbidden_reasons - SOFT_FORBIDDEN_REASONS
        ),
    }
    consistency["consistent"] = not any(consistency.values())
    return {
        "candidates": cleanup_candidates,
        "candidate_count": len(cleanup_candidates),
        "candidate_total_bytes": sum(
            row["size_bytes"] for row in cleanup_candidates
        ),
        "broken_reference_chains": broken_chains,
        "consistency_audit": consistency,
    }


def assemble_plan(
    state: KernelState,
    decisions: list[dict[str, Any]],
    planner: Planner | None = None,
) -> dict[str, Any]:
    context = planner or Planner(state)
    indexed = {
        f"{decision['channel']}|{decision['artifact_id']}": decision
        for decision in decisions
    }
    for decision in decisions:
        decision["decision_label"] = DECISION_LABELS[decision["decision"]]
        if not decision.get("decision_fingerprint"):
            decision["decision_fingerprint"] = _decision_digest(decision)

    batch_data = _build_batches(state, decisions)
    batch_map: dict[str, str] = {}
    for batch in batch_data["batches"]:
        for item in batch["items"]:
            batch_map[f"{batch['channel']}|{item['artifact_id']}"] = batch[
                "batch_id"
            ]
    for key, decision in indexed.items():
        if key in batch_map:
            decision["batch_id"] = batch_map[key]

    deferred = _build_deferred(state, decisions)
    ledger = _build_ledger(state, decisions)
    cleanup = _build_cleanup(state, decisions)
    counts = {
        decision_value: sum(
            1
            for decision in decisions
            if decision["decision"] == decision_value
        )
        for decision_value in DECISION_VALUES
    }
    counts["mirrorable_needs_write"] = sum(
        1
        for decision in decisions
        if decision["decision"] == "mirrorable" and decision["needs_write"]
    )
    counts["total"] = len(decisions)
    per_channel = {
        channel_id: {
            decision_value: sum(
                1
                for decision in decisions
                if decision["channel"] == channel_id
                and decision["decision"] == decision_value
            )
            for decision_value in DECISION_VALUES
        }
        for channel_id in state.channel_order
    }
    dependency_cycles = context.dependencies["cycles"]
    business_codes = set(context.topology["business_codes"])
    for decision in decisions:
        if decision.get("topology_business_code"):
            business_codes.add(decision["topology_business_code"])
    for row in cleanup["broken_reference_chains"]:
        business_codes.add(row["reason_code"])

    plan = {
        "state_digest": sha256_value(state.snapshot_dict()),
        "policy": context.policies,
        "topology": context.topology,
        "dependency_graph": {
            key: value
            for key, value in context.dependencies.items()
            if key
            in {
                "nodes",
                "edges",
                "unresolved_dependencies",
                "sccs",
                "dependency_first_components",
                "cycles",
                "cycle_nodes",
            }
        },
        "decisions": decisions,
        "decision_index": indexed,
        "decision_count": len(decisions),
        "summary": {
            "counts": counts,
            "per_channel": per_channel,
        },
        "batches": batch_data["batches"],
        "batch_count": batch_data["batch_count"],
        "batch_diagnostics": batch_data["diagnostics"],
        "deferred": deferred,
        "ledger": ledger,
        "cleanup": cleanup,
        "business_codes": sorted(
            code for code in business_codes if code is not None
        ),
        "diagnostics": [
            *context.topology["diagnostics"],
            *batch_data["diagnostics"],
            *[
                {
                    "code": "DEPENDENCY_CYCLE",
                    "members": cycle,
                }
                for cycle in dependency_cycles
            ],
        ],
    }
    plan["plan_digest"] = sha256_value(
        {
            "state_digest": plan["state_digest"],
            "policy_digest": context.policies["normalization_digest"],
            "decisions": [
                decision["decision_fingerprint"] for decision in decisions
            ],
            "batches": plan["batches"],
            "ledger": plan["ledger"],
            "cleanup": plan["cleanup"],
        }
    )
    return plan


def compute_plan(state: KernelState) -> dict[str, Any]:
    planner = Planner(state)
    return assemble_plan(state, planner.all_decisions(), planner)


def apply_event(state: KernelState, event: dict[str, Any]) -> None:
    event_type = str(event.get("type"))
    sequence = int(event.get("seq", state.event_seq + 1))
    if sequence <= state.event_seq:
        raise KernelError(
            f"事件序号必须严格递增：收到 {sequence}，当前 {state.event_seq}"
        )
    state.event_seq = sequence
    history_row = {"seq": sequence, **dict(event)}
    history_row["type"] = event_type
    state.event_history.append(history_row)

    if event_type in {"upload", "artifact_upload"}:
        artifact_id = str(event["artifact_id"])
        artifact = state.artifacts.get(artifact_id)
        if artifact is None:
            raise KernelError(f"上传事件引用了未声明制品：{artifact_id}")
        repo_id = str(event["repo"])
        if repo_id not in set(state.repos):
            raise KernelError(f"上传事件引用了未知仓库：{repo_id}")
        artifact.live = True
        artifact.deleted_event = None
        artifact.upload_event = sequence
        artifact.source_repo = repo_id
        if "fingerprint" in event:
            artifact.fingerprint = str(event["fingerprint"])
        if "size_bytes" in event:
            artifact.size_bytes = int(event["size_bytes"])
        state.inventory.setdefault(repo_id, {})[artifact_id] = InventoryEntry(
            fingerprint=artifact.fingerprint,
            size_bytes=artifact.size_bytes,
            event_seq=sequence,
        )
        return

    if event_type in {"delete", "artifact_delete"}:
        artifact_id = str(event["artifact_id"])
        artifact = state.artifacts.get(artifact_id)
        if artifact is None:
            raise KernelError(f"删除事件引用了未声明制品：{artifact_id}")
        artifact.live = False
        artifact.deleted_event = sequence
        for entries in state.inventory.values():
            entries.pop(artifact_id, None)
        return

    if event_type in {
        "policy_change",
        "policy_rollback",
        "policy_activate",
    }:
        active_ids = [
            str(document_id)
            for document_id in event.get(
                "active_documents", event.get("to_documents", [])
            )
        ]
        if not active_ids:
            raise KernelError("策略事件缺少 active_documents")
        unknown = [
            document_id
            for document_id in active_ids
            if document_id not in state.policy_documents
        ]
        if unknown:
            raise KernelError(f"策略事件引用了未知文档：{unknown}")
        state.active_policy_ids = active_ids
        return

    if event_type in {"repo_offline", "repo_online"}:
        repo_id = str(event["repo"])
        if repo_id not in set(state.repos):
            raise KernelError(f"仓库状态事件引用了未知仓库：{repo_id}")
        state.repo_online[repo_id] = event_type == "repo_online"
        return

    if event_type == "topology_change":
        for edge in event.get("add_edges", []):
            candidate = {
                "from": str(edge["from"]),
                "to": str(edge["to"]),
            }
            if edge.get("edge_id") is not None:
                candidate["edge_id"] = str(edge["edge_id"])
            if not any(
                existing["from"] == candidate["from"]
                and existing["to"] == candidate["to"]
                for existing in state.edges
            ):
                state.edges.append(candidate)
        removals = {
            (str(edge["from"]), str(edge["to"]))
            for edge in event.get("remove_edges", [])
        }
        state.edges = [
            edge
            for edge in state.edges
            if (edge["from"], edge["to"]) not in removals
        ]
        return

    if event_type == "channel_quota_change":
        channel_id = str(event["channel"])
        channel = state.channels.get(channel_id)
        if channel is None:
            raise KernelError(f"配额事件引用了未知通道：{channel_id}")
        if "disk_quota_bytes" in event:
            channel.disk_quota_bytes = int(event["disk_quota_bytes"])
        if "batch_bandwidth_bytes" in event:
            channel.batch_bandwidth_bytes = int(
                event["batch_bandwidth_bytes"]
            )
        return

    raise KernelError(f"未知事件类型：{event_type}")


def replay_events(
    initial_state: KernelState, events: list[dict[str, Any]]
) -> KernelState:
    state = initial_state.clone()
    for event in events:
        apply_event(state, event)
    return state


def _channel_signatures(
    state: KernelState, planner: Planner
) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {
        channel_id: {} for channel_id in state.channel_order
    }
    for channel_id in state.channel_order:
        channel = state.channels[channel_id]
        repo_known = channel.repo_id in set(state.repos)
        repo_online = bool(state.repo_online.get(channel.repo_id, True))
        for artifact in state.live_artifacts():
            artifact_id = artifact.artifact_id
            entry = state.inventory.get(channel.repo_id, {}).get(artifact_id)
            rule, shadowed = select_rule(
                planner.policies, artifact, channel_id
            )
            operational = (
                _operational_reachable(
                    planner.topology,
                    artifact.source_repo,
                    channel.repo_id,
                )
                if repo_known
                else False
            )
            signature = {
                "artifact_fingerprint": artifact.fingerprint,
                "artifact_size": artifact.size_bytes,
                "dependencies": list(artifact.dependencies),
                "source_repo": artifact.source_repo,
                "repo_known": repo_known,
                "repo_online": repo_online,
                "operational_reachable": operational,
                "target_entry": entry.to_dict() if entry else None,
                "policy_rule": (
                    rule["normalized_digest"] if rule else None
                ),
                "policy_action": rule["action"] if rule else "deny",
                "allow_replace": (
                    bool(rule["allow_replace"]) if rule else False
                ),
                "shadowed_rules": [
                    row["normalized_digest"] for row in shadowed
                ],
                "quota": channel.disk_quota_bytes,
                "bandwidth": channel.batch_bandwidth_bytes,
            }
            result[channel_id][artifact_id] = sha256_value(signature)
    return result


def _live_fingerprint(state: KernelState) -> str:
    return sha256_value(
        {
            artifact_id: {
                "live": artifact.live,
                "fingerprint": artifact.fingerprint,
                "size_bytes": artifact.size_bytes,
                "dependencies": artifact.dependencies,
                "source_repo": artifact.source_repo,
                "deleted_event": artifact.deleted_event,
            }
            for artifact_id, artifact in state.artifacts.items()
        }
    )


def run_incremental(
    initial_state: KernelState,
    events: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]], KernelState]:
    current = initial_state.clone()
    initial_planner = Planner(current)
    inc_plan = assemble_plan(
        current, initial_planner.all_decisions(), initial_planner
    )
    audit: list[dict[str, Any]] = []
    checkpoint_types = {
        "policy_change",
        "policy_rollback",
        "policy_activate",
        "topology_change",
        "repo_offline",
        "repo_online",
    }

    for event in events:
        before = current.clone()
        before_planner = Planner(before)
        apply_event(current, event)
        after_planner = Planner(current)
        event_type = str(event["type"])

        live_changed = _live_fingerprint(before) != _live_fingerprint(current)
        before_signatures = _channel_signatures(before, before_planner)
        after_signatures = _channel_signatures(current, after_planner)
        affected_channels: list[str] = []
        changed_artifacts: set[str] = set()
        for channel_id in current.channel_order:
            before_channel = before_signatures.get(channel_id, {})
            after_channel = after_signatures.get(channel_id, {})
            for artifact_id in set(before_channel) | set(after_channel):
                if before_channel.get(artifact_id) != after_channel.get(
                    artifact_id
                ):
                    changed_artifacts.add(artifact_id)
                    if channel_id not in affected_channels:
                        affected_channels.append(channel_id)
        if live_changed:
            affected_channels = list(current.channel_order)

        reverse_before = before_planner.dependencies[
            "reverse_dependencies"
        ]
        reverse_after = after_planner.dependencies["reverse_dependencies"]
        closure = stable_unique(
            [
                *dependency_closure(changed_artifacts, reverse_before),
                *dependency_closure(changed_artifacts, reverse_after),
            ]
        )
        affected_set = set(affected_channels)
        rebuilt_decisions: list[dict[str, Any]] = []
        recomputed_decision_count = 0
        old_index = inc_plan["decision_index"]
        live_ids = {
            artifact.artifact_id
            for artifact in current.live_artifacts()
        }
        for channel_id in current.channel_order:
            if channel_id in affected_set:
                channel_rows = after_planner.channel_plan(channel_id)
                rebuilt_decisions.extend(channel_rows)
                recomputed_decision_count += len(channel_rows)
            else:
                for artifact_id in current.artifacts:
                    if artifact_id not in live_ids:
                        continue
                    key = f"{channel_id}|{artifact_id}"
                    old_decision = old_index.get(key)
                    if old_decision is not None:
                        rebuilt_decisions.append(dict(old_decision))

        previous_index = old_index
        inc_plan = assemble_plan(
            current, rebuilt_decisions, after_planner
        )
        changed_decisions: list[dict[str, Any]] = []
        new_decisions: list[str] = []
        removed_decisions: list[str] = []
        for key in sorted(
            set(previous_index) | set(inc_plan["decision_index"])
        ):
            before_decision = previous_index.get(key)
            after_decision = inc_plan["decision_index"].get(key)
            if before_decision is None:
                new_decisions.append(key)
            elif after_decision is None:
                removed_decisions.append(key)
            elif (
                before_decision.get("decision_fingerprint")
                != after_decision.get("decision_fingerprint")
            ):
                channel, artifact_id = key.split("|", 1)
                changed_decisions.append(
                    {
                        "channel": channel,
                        "artifact_id": artifact_id,
                        "before_decision": before_decision["decision"],
                        "after_decision": after_decision["decision"],
                        "before_reason": before_decision["reason_code"],
                        "after_reason": after_decision["reason_code"],
                    }
                )
        audit_row = {
            "seq": int(event["seq"]),
            "type": event_type,
            "event": dict(event),
            "seeds": sorted(changed_artifacts),
            "affected_artifacts": closure,
            "affected_channels": affected_channels,
            "recomputed_decisions": recomputed_decision_count,
            "reused_decisions": len(rebuilt_decisions)
            - recomputed_decision_count,
            "changed_decisions": changed_decisions,
            "changed_decisions_count": len(changed_decisions),
            "new_decisions": new_decisions,
            "removed_decisions": removed_decisions,
            "promoted_by_quota_coupling": live_changed,
        }
        if event_type in checkpoint_types:
            full_at_checkpoint = compute_plan(current)
            comparison = compare_plans(inc_plan, full_at_checkpoint)
            audit_row["dual_caliber_check"] = {
                "consistent": comparison["consistent"],
                "mismatch_count": comparison["mismatch_count"],
                "first_divergence": comparison["first_divergence"],
                "mirrorable_match": comparison["mirrorable_match"],
                "deferred_match": comparison["deferred_match"],
                "forbidden_match": comparison["forbidden_match"],
                "first_blocking_dependency_match": comparison[
                    "first_blocking_dependency_match"
                ],
                "ledger_match": comparison["ledger_match"],
                "cleanup_match": comparison["cleanup_match"],
            }
        audit.append(audit_row)

    inc_plan["incremental"] = {
        "event_audit": audit,
        "event_count": len(events),
        "recomputed_decisions_total": sum(
            row["recomputed_decisions"] for row in audit
        ),
        "affected_channel_events": sum(
            1 for row in audit if row["affected_channels"]
        ),
    }
    inc_plan["plan_digest"] = sha256_value(
        {
            "state_digest": inc_plan["state_digest"],
            "policy_digest": inc_plan["policy"]["normalization_digest"],
            "decisions": [
                row["decision_fingerprint"]
                for row in inc_plan["decisions"]
            ],
            "batches": inc_plan["batches"],
            "ledger": inc_plan["ledger"],
            "cleanup": inc_plan["cleanup"],
        }
    )
    return inc_plan, audit, current


def _decision_sets(plan: dict[str, Any]) -> dict[str, set[str]]:
    result = {
        decision_value: set() for decision_value in DECISION_VALUES
    }
    for row in plan["decisions"]:
        result[row["decision"]].add(
            f"{row['channel']}|{row['artifact_id']}"
        )
    return result


def compare_plans(
    incremental: dict[str, Any], full: dict[str, Any]
) -> dict[str, Any]:
    inc_index = incremental["decision_index"]
    full_index = full["decision_index"]
    all_keys = set(inc_index) | set(full_index)
    order = {
        f"{row['channel']}|{row['artifact_id']}": position
        for position, row in enumerate(incremental["decisions"])
    }
    for position, row in enumerate(full["decisions"]):
        order.setdefault(
            f"{row['channel']}|{row['artifact_id']}",
            len(order) + position,
        )
    mismatches: list[dict[str, Any]] = []
    for key in sorted(all_keys, key=lambda item: order.get(item, 10**9)):
        left = inc_index.get(key)
        right = full_index.get(key)
        channel, artifact_id = key.split("|", 1)
        if left is None or right is None:
            mismatches.append(
                {
                    "channel": channel,
                    "artifact_id": artifact_id,
                    "field": "missing_decision",
                    "incremental": left is not None,
                    "full": right is not None,
                }
            )
            continue
        fields = [
            field
            for field in sorted(set(left) | set(right))
            if left.get(field) != right.get(field)
        ]
        for field in fields:
            mismatches.append(
                {
                    "channel": channel,
                    "artifact_id": artifact_id,
                    "field": field,
                    "incremental": left.get(field),
                    "full": right.get(field),
                }
            )

    inc_sets = _decision_sets(incremental)
    full_sets = _decision_sets(full)
    set_differences = {
        decision_value: {
            "only_incremental": sorted(
                inc_sets[decision_value] - full_sets[decision_value]
            ),
            "only_full": sorted(
                full_sets[decision_value] - inc_sets[decision_value]
            ),
        }
        for decision_value in DECISION_VALUES
    }
    first_blocking_match = all(
        inc_index.get(key, {}).get("first_blocking_dependency")
        == full_index.get(key, {}).get("first_blocking_dependency")
        for key in all_keys
    )
    fingerprint_match = all(
        inc_index.get(key, {}).get("decision_fingerprint")
        == full_index.get(key, {}).get("decision_fingerprint")
        and inc_index.get(key, {}).get("result_fingerprint")
        == full_index.get(key, {}).get("result_fingerprint")
        for key in all_keys
    )
    ledger_match = canonical_json(
        incremental["ledger"]
    ) == canonical_json(full["ledger"])
    cleanup_match = canonical_json(
        {
            "candidates": incremental["cleanup"]["candidates"],
            "broken_reference_chains": incremental["cleanup"][
                "broken_reference_chains"
            ],
            "consistency_audit": incremental["cleanup"][
                "consistency_audit"
            ],
        }
    ) == canonical_json(
        {
            "candidates": full["cleanup"]["candidates"],
            "broken_reference_chains": full["cleanup"][
                "broken_reference_chains"
            ],
            "consistency_audit": full["cleanup"]["consistency_audit"],
        }
    )
    batch_match = canonical_json(incremental["batches"]) == canonical_json(
        full["batches"]
    )
    deferred_match = canonical_json(
        incremental["deferred"]
    ) == canonical_json(full["deferred"])
    mirrorable_match = (
        inc_sets["mirrorable"] == full_sets["mirrorable"]
    )
    forbidden_match = (
        inc_sets["policy_forbidden"] == full_sets["policy_forbidden"]
    )

    first_divergence = mismatches[0] if mismatches else None
    if first_divergence is None and not mirrorable_match:
        first_divergence = {
            "location_type": "mirrorable_set",
            "incremental_only": set_differences["mirrorable"][
                "only_incremental"
            ],
            "full_only": set_differences["mirrorable"]["only_full"],
        }
    if first_divergence is None and not deferred_match:
        first_divergence = {
            "location_type": "deferred",
            "incremental_total": incremental["deferred"][
                "deferred_total_bytes"
            ],
            "full_total": full["deferred"]["deferred_total_bytes"],
        }
    if first_divergence is None and not ledger_match:
        first_divergence = {"location_type": "ledger"}
    if first_divergence is None and not cleanup_match:
        first_divergence = {"location_type": "cleanup"}
    if first_divergence is None and not batch_match:
        first_divergence = {"location_type": "batches"}

    consistent = (
        not mismatches
        and all(
            not differences["only_incremental"]
            and not differences["only_full"]
            for differences in set_differences.values()
        )
        and first_blocking_match
        and fingerprint_match
        and ledger_match
        and cleanup_match
        and batch_match
        and deferred_match
    )
    return {
        "consistent": consistent,
        "mismatch_count": len(mismatches),
        "first_divergence": first_divergence,
        "mirrorable_match": mirrorable_match,
        "deferred_match": deferred_match,
        "forbidden_match": forbidden_match,
        "first_blocking_dependency_match": first_blocking_match,
        "fingerprint_match": fingerprint_match,
        "ledger_match": ledger_match,
        "cleanup_match": cleanup_match,
        "batch_match": batch_match,
        "decision_set_differences": set_differences,
        "incremental_counts": incremental["summary"]["counts"],
        "full_counts": full["summary"]["counts"],
        "incremental_ledger_totals": incremental["ledger"]["totals"],
        "full_ledger_totals": full["ledger"]["totals"],
    }
