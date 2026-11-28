"""Compatibility audit and isolated-event splitting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .clustering import value_relative_difference
from .models import Event, Topology, WindowSeed


@dataclass
class SplitOutcome:
    window_index: int
    origin_seed_id: str
    members: tuple[Event, ...]
    is_main: bool
    split_records: tuple[dict[str, Any], ...]


def pair_incompatibilities(
    left: Event,
    right: Event,
    topology: Topology,
    threshold: float,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if left.lab_id != right.lab_id:
        left_gateway = topology.gateway_of(left.node_id)
        right_gateway = topology.gateway_of(right.node_id)
        connected = topology.gateway_connected(left.node_id, right.node_id)
        if not connected:
            findings.append(
                {
                    "criterion": "cross_lab_disconnected_gateway",
                    "left_event_id": left.event_id,
                    "right_event_id": right.event_id,
                    "left_lab_id": left.lab_id,
                    "right_lab_id": right.lab_id,
                    "left_gateway_id": left_gateway,
                    "right_gateway_id": right_gateway,
                    "gateway_connected": False,
                    "detail": (
                        f"{left.event_id} ({left.lab_id}/{left_gateway}) and "
                        f"{right.event_id} ({right.lab_id}/{right_gateway}) belong to "
                        "different labs with no gateway topology path"
                    ),
                }
            )
    if left.event_type != right.event_type:
        relative = value_relative_difference(left.value, right.value)
        if relative > threshold:
            findings.append(
                {
                    "criterion": "type_value_conflict",
                    "left_event_id": left.event_id,
                    "right_event_id": right.event_id,
                    "left_event_type": left.event_type,
                    "right_event_type": right.event_type,
                    "left_value": round(left.value, 6),
                    "right_value": round(right.value, 6),
                    "value_relative_difference": round(relative, 6),
                    "threshold": threshold,
                    "detail": (
                        f"{left.event_id} ({left.event_type}, value={left.value:.3f}) and "
                        f"{right.event_id} ({right.event_type}, value={right.value:.3f}) "
                        f"have relative difference {relative:.3f} > {threshold:.3f}"
                    ),
                }
            )
    return findings


def _compatible(
    left: Event,
    right: Event,
    topology: Topology,
    threshold: float,
) -> bool:
    return not pair_incompatibilities(left, right, topology, threshold)


def _partition_compatible(
    members: list[Event],
    topology: Topology,
    threshold: float,
) -> list[list[Event]]:
    """Greedy clique partition in true event-time order.

    Every output group is pairwise compatible.  Isolation therefore wins over a
    transitive chain that would otherwise smuggle an incompatible event into a
    cluster through a mediator event.
    """
    groups: list[list[Event]] = []
    for event in sorted(members, key=lambda item: item.canonical_key):
        for group in groups:
            if all(_compatible(event, other, topology, threshold) for other in group):
                group.append(event)
                break
        else:
            groups.append([event])
    return groups


def split_seed(
    seed: WindowSeed,
    topology: Topology,
    threshold: float,
) -> list[SplitOutcome]:
    members = list(seed.members)
    groups = _partition_compatible(members, topology, threshold)
    if len(groups) == 1:
        return [
            SplitOutcome(
                window_index=seed.window_index,
                origin_seed_id=seed.provisional_id,
                members=tuple(groups[0]),
                is_main=True,
                split_records=(),
            )
        ]

    main_group = min(groups, key=lambda group: (-len(group), min(event.canonical_key for event in group)))
    split_groups = [group for group in groups if group is not main_group]
    outcomes: list[SplitOutcome] = []
    main_records: list[dict[str, Any]] = []

    for split_index, group in enumerate(split_groups, start=1):
        basis: list[dict[str, Any]] = []
        for event in group:
            for other in main_group:
                basis.extend(pair_incompatibilities(event, other, topology, threshold))
            for other_group in split_groups:
                if other_group is group:
                    continue
                for other in other_group:
                    basis.extend(pair_incompatibilities(event, other, topology, threshold))
        basis = sorted(
            basis,
            key=lambda item: (
                item["criterion"],
                item["left_event_id"],
                item["right_event_id"],
            ),
        )
        record = {
            "origin_cluster_id": seed.provisional_id,
            "split_group_index": split_index,
            "member_event_ids": [event.event_id for event in group],
            "isolated": len(group) == 1,
            "basis": basis,
            "detail": (
                "one isolated event was removed from the provisional cluster"
                if len(group) == 1
                else f"{len(group)} mutually compatible events were separated from the provisional cluster"
            ),
        }
        outcomes.append(
            SplitOutcome(
                window_index=seed.window_index,
                origin_seed_id=seed.provisional_id,
                members=tuple(sorted(group, key=lambda item: item.canonical_key)),
                is_main=False,
                split_records=(record,),
            )
        )
        main_records.append(
            {
                "origin_cluster_id": seed.provisional_id,
                "split_group_index": split_index,
                "members_removed": [event.event_id for event in group],
                "isolated": len(group) == 1,
                "detail": "members removed by the compatibility split audit",
                "basis_summary": [
                    {
                        "criterion": item["criterion"],
                        "left_event_id": item["left_event_id"],
                        "right_event_id": item["right_event_id"],
                    }
                    for item in basis
                ],
            }
        )

    outcomes.append(
        SplitOutcome(
            window_index=seed.window_index,
            origin_seed_id=seed.provisional_id,
            members=tuple(sorted(main_group, key=lambda item: item.canonical_key)),
            is_main=True,
            split_records=tuple(main_records),
        )
    )
    return outcomes


def split_seeds(
    seeds: Iterable[WindowSeed],
    topology: Topology,
    threshold: float,
) -> tuple[list[SplitOutcome], list[dict[str, Any]]]:
    outcomes: list[SplitOutcome] = []
    records: list[dict[str, Any]] = []
    for seed in seeds:
        seed_outcomes = split_seed(seed, topology, threshold)
        outcomes.extend(seed_outcomes)
        for outcome in seed_outcomes:
            records.extend(item for item in outcome.split_records if not outcome.is_main)
    return outcomes, records
