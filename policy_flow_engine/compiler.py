"""Address-group expansion and deterministic flow-entry compilation."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Iterable

from .errors import ERROR_CODES, InputDataError
from .inputs import Policy
from .intervals import (
    Interval,
    MatchBox,
    atomic_partition,
    ip_interval_to_text,
    normalize_intervals,
    parse_ipv4_values,
)
from .topology import Topology


class AddressGroupResolver:
    def __init__(self, definitions: dict[str, object]):
        self.definitions = definitions
        self.cache: dict[str, list[Interval]] = {}

    def resolve(self, name: str, entry_id: str, stack: tuple[str, ...] = ()) -> list[Interval]:
        if name in self.cache:
            return list(self.cache[name])
        if name in stack:
            chain = " -> ".join((*stack, name))
            raise InputDataError(
                ERROR_CODES.ADDRESS_GROUP_CYCLE,
                entry_id,
                f"address group reference cycle: {chain}",
                "dst_group",
            )
        if name not in self.definitions:
            raise InputDataError(
                ERROR_CODES.ADDRESS_GROUP_NOT_FOUND,
                entry_id,
                f"address group {name!r} does not exist",
                "dst_group",
            )
        raw = self.definitions[name]
        members: list[object] = []
        refs: list[object] = []
        if isinstance(raw, list):
            members = list(raw)
        elif isinstance(raw, str):
            members = [raw]
        elif isinstance(raw, dict):
            for key in ("members", "segments", "cidrs", "ranges", "addresses"):
                value = raw.get(key)
                if value is not None:
                    members.extend(value if isinstance(value, list) else [value])
            refs_value = raw.get("refs", raw.get("groups", []))
            refs = refs_value if isinstance(refs_value, list) else [refs_value]
            if not members and not refs:
                raise InputDataError(
                    ERROR_CODES.ADDRESS_GROUP_INVALID,
                    entry_id,
                    f"address group {name!r} has no members",
                    "dst_group",
                )
        else:
            raise InputDataError(
                ERROR_CODES.ADDRESS_GROUP_INVALID,
                entry_id,
                f"address group {name!r} must be a list or object",
                "dst_group",
            )

        intervals: list[Interval] = []
        address_members: list[object] = []
        for member in members:
            if isinstance(member, str) and member.startswith(("group:", "@")):
                ref_name = (
                    member.split(":", 1)[-1]
                    if member.startswith("group:")
                    else member[1:]
                )
                refs.append(ref_name)
            elif isinstance(member, dict) and ("ref" in member or "group" in member):
                refs.append(member.get("ref", member.get("group")))
            else:
                address_members.append(member)
        try:
            if address_members:
                intervals.extend(
                    parse_ipv4_values(
                        address_members, entry_id=entry_id, field=f"group:{name}"
                    )
                )
        except InputDataError as exc:
            raise InputDataError(
                ERROR_CODES.ADDRESS_GROUP_INVALID,
                entry_id,
                f"address group {name!r} is invalid: {exc.message}",
                "dst_group",
            ) from exc
        for ref in refs:
            if isinstance(ref, dict):
                ref_name = ref.get("group", ref.get("ref", ref.get("name")))
            else:
                ref_name = ref
            if not isinstance(ref_name, str) or not ref_name:
                raise InputDataError(
                    ERROR_CODES.ADDRESS_GROUP_INVALID,
                    entry_id,
                    f"address group {name!r} has an invalid reference {ref!r}",
                    "dst_group",
                )
            intervals.extend(self.resolve(ref_name, entry_id, (*stack, name)))

        normalized = normalize_intervals(intervals)
        if not normalized:
            raise InputDataError(
                ERROR_CODES.ADDRESS_GROUP_INVALID,
                entry_id,
                f"address group {name!r} resolves to an empty set",
                "dst_group",
            )
        self.cache[name] = normalized
        return list(normalized)


@dataclass
class FlowEntry:
    flow_id: str
    policy_id: str
    priority: int
    decision_key: str
    action: str
    match: MatchBox
    expansion_index: int
    description: str = ""

    @property
    def precedence(self) -> tuple[int, str, str, int]:
        return (self.priority, self.decision_key, self.flow_id, self.expansion_index)

    def to_dict(self) -> dict:
        return {
            "flow_id": self.flow_id,
            "policy_id": self.policy_id,
            "priority": self.priority,
            "decision_key": self.decision_key,
            "action": self.action,
            "match": self.match.to_dict(),
            "expansion_index": self.expansion_index,
        }


@dataclass
class ResolvedPolicy:
    policy: Policy
    src_intervals: list[Interval]
    dst_intervals: list[Interval]

    @property
    def policy_id(self) -> str:
        return self.policy.policy_id


@dataclass
class CompileResult:
    policies: list[ResolvedPolicy]
    flows: list[FlowEntry]
    errors: list[dict]

    @property
    def flows_by_policy(self) -> dict[str, list[FlowEntry]]:
        result: dict[str, list[FlowEntry]] = {}
        for flow in self.flows:
            result.setdefault(flow.policy_id, []).append(flow)
        return result


def _safe_flow_prefix(policy_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", policy_id).strip("_")
    return cleaned[:36] or "policy"


def _make_flow_id(policy_id: str, match: MatchBox) -> str:
    canonical = json.dumps(
        {
            "policy_id": policy_id,
            "match": match.numeric_dict(),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:12]
    return f"F-{_safe_flow_prefix(policy_id)}-{digest}"


def _atoms_for_intervals(
    intervals: Iterable[Interval], atoms: Iterable[Interval]
) -> list[Interval]:
    normalized = normalize_intervals(intervals)
    selected = []
    for atom in atoms:
        if any(
            interval.start <= atom.start and atom.end <= interval.end
            for interval in normalized
        ):
            selected.append(atom)
    return selected


def _validate_same_policy_disjoint(flows: list[FlowEntry]) -> None:
    for index, left in enumerate(flows):
        for right in flows[index + 1 :]:
            if left.match.intersect(right.match) is not None:
                raise InputDataError(
                    ERROR_CODES.INTERNAL_INVARIANT,
                    left.policy_id,
                    f"expanded flows overlap inside one policy: "
                    f"{left.flow_id} and {right.flow_id}",
                    "match",
                )


def compile_policies(
    policies: list[Policy],
    group_definitions: dict[str, object],
    topology: Topology,
    existing_errors: list[dict] | None = None,
) -> CompileResult:
    errors = list(existing_errors or [])
    resolver = AddressGroupResolver(group_definitions)
    resolved: list[ResolvedPolicy] = []

    for policy in policies:
        try:
            src_intervals = list(policy.src_intervals)
            if policy.src_group:
                src_intervals.extend(resolver.resolve(policy.src_group, policy.policy_id))
            src_intervals = normalize_intervals(src_intervals)
            if not src_intervals:
                raise InputDataError(
                    ERROR_CODES.ADDRESS_INVALID,
                    policy.policy_id,
                    "source address set is empty",
                    "src",
                )

            dst_intervals = list(policy.dst_intervals)
            if policy.dst_group:
                dst_intervals.extend(resolver.resolve(policy.dst_group, policy.policy_id))
            dst_intervals = normalize_intervals(dst_intervals)
            if not dst_intervals:
                raise InputDataError(
                    ERROR_CODES.ADDRESS_GROUP_INVALID,
                    policy.policy_id,
                    "destination address set is empty",
                    "dst_group",
                )

            missing_src = topology.missing_endpoint_coverage(src_intervals)
            missing_dst = topology.missing_endpoint_coverage(dst_intervals)
            if missing_src or missing_dst:
                missing = (missing_src + missing_dst)[0]
                raise InputDataError(
                    ERROR_CODES.TOPOLOGY_ENDPOINT_MISSING,
                    policy.policy_id,
                    "topology has no endpoint covering address fragment "
                    f"{ip_interval_to_text(missing)}",
                    "topology",
                )
            resolved.append(ResolvedPolicy(policy, src_intervals, dst_intervals))
        except InputDataError as exc:
            errors.append(exc.to_dict())

    all_destination = [
        interval for item in resolved for interval in item.dst_intervals
    ]
    destination_atoms = atomic_partition(all_destination)
    if resolved and not destination_atoms:
        errors.append(
            {
                "code": ERROR_CODES.INTERNAL_INVARIANT,
                "entry_id": "compiler",
                "message": "destination atom partition is empty",
            }
        )

    flows: list[FlowEntry] = []
    for item in resolved:
        dst_atoms = _atoms_for_intervals(item.dst_intervals, destination_atoms)
        if not dst_atoms:
            errors.append(
                {
                    "code": ERROR_CODES.INTERNAL_INVARIANT,
                    "entry_id": item.policy_id,
                    "message": "policy destination has no atomic match interval",
                }
            )
            continue
        policy_flows: list[FlowEntry] = []
        expansion_index = 0
        for src_interval in item.src_intervals:
            for dst_interval in dst_atoms:
                for protocol in item.policy.protocols:
                    for src_port in item.policy.src_ports:
                        for dst_port in item.policy.dst_ports:
                            match = MatchBox(
                                src_ip=src_interval,
                                dst_ip=dst_interval,
                                protocol=protocol,
                                src_port=src_port,
                                dst_port=dst_port,
                            )
                            flow = FlowEntry(
                                flow_id=_make_flow_id(item.policy_id, match),
                                policy_id=item.policy_id,
                                priority=item.policy.priority,
                                decision_key=item.policy.decision_key,
                                action=item.policy.action,
                                match=match,
                                expansion_index=expansion_index,
                                description=item.policy.description,
                            )
                            policy_flows.append(flow)
                            expansion_index += 1
        try:
            _validate_same_policy_disjoint(policy_flows)
        except InputDataError as exc:
            errors.append(exc.to_dict())
            continue
        flows.extend(policy_flows)

    # Policies that generated no flow are removed from the valid policy set.
    successful_ids = {flow.policy_id for flow in flows}
    resolved = [item for item in resolved if item.policy_id in successful_ids]
    flows.sort(key=lambda flow: flow.precedence)
    return CompileResult(resolved, flows, errors)

