"""End-to-end evaluation and embedded-truth verification."""

from __future__ import annotations

from typing import Any

from .adjudication import adjudicate
from .comparison import compare_manual_cases, compare_with_reference
from .cycles import enumerate_cycles
from .dependencies import build_schedule_report
from .generator import generate_sample
from .model import Sample, Schedule


def evaluate_schedule(schedule: Schedule) -> dict[str, Any]:
    initial_graph = build_schedule_report(schedule)
    initial_cycles = enumerate_cycles(schedule.tx_by_id, initial_graph["dependencies"])
    adjudication = adjudicate(schedule)
    final_graph = build_schedule_report(schedule, adjudication["final_active_tx_ids"])
    final_cycles = enumerate_cycles(
        {
            tx_id: schedule.tx_by_id[tx_id]
            for tx_id in adjudication["final_active_tx_ids"]
        },
        final_graph["dependencies"],
    )
    reference = compare_with_reference(schedule)
    return {
        **initial_graph,
        "phase": "initial",
        "detected_cycles": initial_cycles,
        "cycle_count": len(initial_cycles),
        "adjudication": adjudication,
        "final_serializable": adjudication["final_serializable"],
        "conclusion": adjudication["conclusion"],
        "final_graph": {
            "active_tx_ids": adjudication["final_active_tx_ids"],
            "version_chains": final_graph["version_chains"],
            "visibility_table": final_graph["visibility_table"],
            "dependencies": final_graph["dependencies"],
            "dependency_summary": final_graph["dependency_summary"],
            "cycle_count": len(final_cycles),
            "cycles": final_cycles,
        },
        "reference_comparison": reference,
    }


def _truth_cycle_signatures(sample: Sample) -> list[tuple[Any, ...]]:
    signatures = []
    for expected in sample.truth.get("expected_cycles", []):
        signatures.append(
            (
                tuple(expected.get("transactions", [])),
                tuple(expected.get("edge_types", [])),
                tuple(expected.get("objects", [])),
            )
        )
    return signatures


def verify_truth(sample: Sample, report: dict[str, Any]) -> dict[str, Any]:
    actual_cycles = report["detected_cycles"]
    actual_signatures = [
        (
            tuple(cycle["transactions"]),
            tuple(cycle["dependency_types"]),
            tuple(cycle["objects"]),
        )
        for cycle in actual_cycles
    ]
    expected_signatures = _truth_cycle_signatures(sample)
    cycle_match = actual_signatures == expected_signatures
    rolled_back = [record["tx_id"] for record in report["adjudication"]["rolled_back_transactions"]]
    expected_rollbacks = list(sample.truth.get("expected_rollbacks", []))
    rollback_match = rolled_back == expected_rollbacks
    actual_rounds = [
        [record["tx_id"] for record in round_data["rollback_transactions"]]
        for round_data in report["adjudication"]["rounds"]
    ]
    expected_rounds = list(sample.truth.get("expected_rounds", []))
    rounds_match = actual_rounds == expected_rounds
    return {
        "cycle_match": cycle_match,
        "expected_cycles": [
            {"transactions": list(item[0]), "edge_types": list(item[1]), "objects": list(item[2])}
            for item in expected_signatures
        ],
        "actual_cycles": [
            {"transactions": list(item[0]), "edge_types": list(item[1]), "objects": list(item[2])}
            for item in actual_signatures
        ],
        "rollback_match": rollback_match,
        "expected_rollbacks": expected_rollbacks,
        "actual_rollbacks": rolled_back,
        "rounds_match": rounds_match,
        "expected_rounds": expected_rounds,
        "actual_rounds": actual_rounds,
        "final_serializable_match": (
            report["final_serializable"] == sample.truth.get("final_serializable", True)
        ),
        "all_match": cycle_match and rollback_match and rounds_match,
    }


def evaluate_sample(seed: int, scenario: str | None = None) -> dict[str, Any]:
    sample = generate_sample(seed, scenario)
    report = evaluate_schedule(sample.schedule)
    truth_check = verify_truth(sample, report)
    manual_comparison = compare_manual_cases()
    return {
        **report,
        "sample": {
            "seed": seed,
            "scenario": sample.schedule.scenario,
            "truth": dict(sample.truth),
            "definition": {
                "schedule": sample.definition.get("schedule", []),
                "notes": sample.definition.get("notes", []),
            },
        },
        "truth_check": truth_check,
        "manual_reference_comparison": manual_comparison,
        "all_checks_passed": (
            truth_check["all_match"]
            and truth_check["final_serializable_match"]
            and report["reference_comparison"]["all_match"]
            and manual_comparison["all_match"]
        ),
    }
