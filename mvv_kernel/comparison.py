"""Cross-check primary graph analysis against the independent reference."""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from .adjudication import adjudicate, victim_key
from .cycles import enumerate_cycles, weakly_connected_components
from .dependencies import build_dependencies
from .generator import manual_comparison_samples
from .model import Sample, Schedule
from .reference_graph import all_elementary_cycles
from .reference_graph import weak_components as reference_weak_components


def comparison_signature(cycle: dict[str, Any]) -> tuple[Any, ...]:
    """Compare transaction order and every edge's dependency type and operation."""

    return (
        tuple(cycle["transactions"]),
        tuple(cycle["dependency_types"]),
        tuple(cycle["objects"]),
        tuple(edge["direct"] for edge in cycle["edges"]),
        tuple(edge["from_op_index"] for edge in cycle["edges"]),
        tuple(edge["to_op_index"] for edge in cycle["edges"]),
        tuple(tuple(edge["intermediate_versions"]) for edge in cycle["edges"]),
    )


def _compare_cycle_sets(
    main_cycles: list[dict[str, Any]],
    reference_cycles: list[dict[str, Any]],
) -> dict[str, Any]:
    main_counter = Counter(comparison_signature(cycle) for cycle in main_cycles)
    reference_counter = Counter(comparison_signature(cycle) for cycle in reference_cycles)
    missing_in_reference = main_counter - reference_counter
    missing_in_main = reference_counter - main_counter

    main_rows = [
        {
            "cycle_id": cycle.get("cycle_id"),
            "transaction_sequence": cycle["transaction_sequence"],
            "dependency_types": cycle["dependency_types"],
            "objects": cycle["objects"],
            "signature": list(comparison_signature(cycle)),
        }
        for cycle in main_cycles
    ]
    reference_rows = [
        {
            "transaction_sequence": cycle["transaction_sequence"],
            "dependency_types": cycle["dependency_types"],
            "objects": cycle["objects"],
            "signature": list(comparison_signature(cycle)),
        }
        for cycle in reference_cycles
    ]
    differences: list[dict[str, Any]] = []
    for signature, count in missing_in_reference.items():
        differences.append(
            {
                "kind": "missing_in_reference",
                "count": count,
                "signature": list(signature),
            }
        )
    for signature, count in missing_in_main.items():
        differences.append(
            {
                "kind": "missing_in_main",
                "count": count,
                "signature": list(signature),
            }
        )
    return {
        "match": not differences,
        "main_cycle_count": len(main_cycles),
        "reference_cycle_count": len(reference_cycles),
        "main_cycles": main_rows,
        "reference_cycles": reference_rows,
        "differences": differences,
    }


def compare_with_reference(
    schedule: Schedule,
    active_tx_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    active = set(active_tx_ids) if active_tx_ids is not None else set(schedule.tx_by_id)
    dependency_data = build_dependencies(schedule, active)
    transactions = {tx_id: schedule.tx_by_id[tx_id] for tx_id in active}
    main_cycles = enumerate_cycles(transactions, dependency_data["edges"])
    reference_cycles = all_elementary_cycles(transactions, dependency_data["edges"])
    main_components = weakly_connected_components(transactions, dependency_data["edges"])
    reference_components = reference_weak_components(transactions, dependency_data["edges"])
    cycle_comparison = _compare_cycle_sets(main_cycles, reference_cycles)
    return {
        "schedule_id": schedule.schedule_id,
        "active_tx_ids": sorted(active),
        "edge_count": dependency_data["dependency_summary"]["edge_count"],
        "main_weak_components": main_components,
        "reference_weak_components": reference_components,
        "weak_components_match": main_components == reference_components,
        **cycle_comparison,
        "all_match": cycle_comparison["match"] and main_components == reference_components,
    }


def _reference_adjudicate(schedule: Schedule) -> dict[str, Any]:
    """Rollback simulation driven only by the reference cycle enumerator."""

    transactions = schedule.tx_by_id
    active = set(transactions)
    rounds: list[list[str]] = []
    rolled_back: list[str] = []
    while True:
        dependency_data = build_dependencies(schedule, active)
        active_transactions = {tx_id: transactions[tx_id] for tx_id in active}
        cycles = all_elementary_cycles(active_transactions, dependency_data["edges"])
        if not cycles:
            break
        victims: list[str] = []
        for cycle in cycles:
            victim = max(
                (active_transactions[tx_id] for tx_id in cycle["transactions"]),
                key=victim_key,
            )
            if victim.tx_id not in victims:
                victims.append(victim.tx_id)
        rounds.append(victims)
        rolled_back.extend(victims)
        active -= set(victims)
    final_cycles = all_elementary_cycles(
        {tx_id: transactions[tx_id] for tx_id in active},
        build_dependencies(schedule, active)["edges"],
    )
    return {
        "rounds": rounds,
        "rolled_back_transactions": rolled_back,
        "final_active_tx_ids": sorted(active, key=lambda tx_id: (transactions[tx_id].timestamp, tx_id)),
        "final_cycle_count": len(final_cycles),
        "final_serializable": not final_cycles,
    }


def _manual_case_check(sample: Sample) -> dict[str, Any]:
    main_result = adjudicate(sample.schedule)
    commit_comparison = compare_with_reference(sample.schedule)
    rollback_comparison = compare_with_reference(
        sample.schedule,
        main_result["final_active_tx_ids"],
    )
    reference_rollback = _reference_adjudicate(sample.schedule)
    main_rollback = {
        "rounds": [
            [record["tx_id"] for record in round_data["rollback_transactions"]]
            for round_data in main_result["rounds"]
        ],
        "rolled_back_transactions": [
            record["tx_id"] for record in main_result["rolled_back_transactions"]
        ],
        "final_active_tx_ids": main_result["final_active_tx_ids"],
        "final_cycle_count": main_result["final_cycle_count"],
        "final_serializable": main_result["final_serializable"],
    }
    return {
        "scenario": sample.schedule.scenario,
        "seed": sample.schedule.seed,
        "commit_branch": {
            "match": commit_comparison["all_match"],
            "main_cycle_count": commit_comparison["main_cycle_count"],
            "reference_cycle_count": commit_comparison["reference_cycle_count"],
            "weak_components_match": commit_comparison["weak_components_match"],
            "differences": commit_comparison["differences"],
        },
        "rollback_branch": {
            "match": main_rollback == reference_rollback and rollback_comparison["all_match"],
            "main": main_rollback,
            "reference": reference_rollback,
            "post_rollback_cycles_match": rollback_comparison["all_match"],
            "post_rollback_differences": rollback_comparison["differences"],
        },
    }


def compare_manual_cases() -> dict[str, Any]:
    cases = [_manual_case_check(sample) for sample in manual_comparison_samples().values()]
    return {
        "cases": cases,
        "all_match": all(case["commit_branch"]["match"] and case["rollback_branch"]["match"] for case in cases),
    }
