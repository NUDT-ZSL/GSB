"""Generator-truth verification helpers."""

from __future__ import annotations

import copy
from typing import Any

from .config import RoastConfig
from .engine import simulate
from .generator import _compact_stage_truth, _scenario_truth
from .replay import local_replay


def verify_sample(
    config: RoastConfig,
    truth: dict[str, Any],
    *,
    revision: dict[str, Any] | None = None,
) -> dict[str, Any]:
    outcome = simulate(config)
    simulation = outcome.to_dict()
    mismatches: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []

    expected_rounds = truth.get("expected_rounds", [])
    actual_rounds = simulation["rounds"]
    if len(expected_rounds) != len(actual_rounds):
        mismatches.append(
            {
                "check": "round_count",
                "expected": len(expected_rounds),
                "actual": len(actual_rounds),
            }
        )
    for expected in expected_rounds:
        actual = next(
            (
                round_record
                for round_record in actual_rounds
                if round_record["round"] == expected["round"]
            ),
            None,
        )
        if actual is None:
            mismatches.append(
                {"check": "round_missing", "round": expected["round"]}
            )
            continue
        for field in (
            "recipe_triggers",
            "effective_card_sequence",
            "state_before",
            "state_after",
        ):
            if expected.get(field) != actual.get(field):
                mismatches.append(
                    {
                        "check": field,
                        "round": expected["round"],
                        "expected": copy.deepcopy(expected.get(field)),
                        "actual": copy.deepcopy(actual.get(field)),
                    }
                )
        actual_deferred = [
            {
                "card_id": deferred["card_id"],
                "cause_card_id": deferred["cause_card_id"],
                "reason_code": deferred["reason_code"],
                "retry_round": actual["round"] + 1,
            }
            for deferred in actual["deferred_cards"]
        ]
        if expected.get("deferred_cards") != actual_deferred:
            mismatches.append(
                {
                    "check": "deferred_cards",
                    "round": expected["round"],
                    "expected": copy.deepcopy(expected.get("deferred_cards")),
                    "actual": actual_deferred,
                }
            )
        checks.append(
            {
                "check": "round_effective_and_state",
                "round": expected["round"],
                "ok": True,
            }
        )

    actual_stage = _compact_stage_truth(simulation["stage_assessment"])
    expected_stage = truth.get("expected_stage_assessment")
    stage_match = expected_stage == actual_stage
    checks.append({"check": "stage_assessment", "ok": stage_match})
    if not stage_match:
        mismatches.append(
            {
                "check": "stage_assessment",
                "expected": copy.deepcopy(expected_stage),
                "actual": actual_stage,
            }
        )

    actual_scenario = _scenario_truth(simulation)
    expected_scenario = truth.get("scenario_truth")
    scenario_match = expected_scenario == actual_scenario
    checks.append({"check": "scenario_truth", "ok": scenario_match})
    if not scenario_match:
        mismatches.append(
            {
                "check": "scenario_truth",
                "expected": copy.deepcopy(expected_scenario),
                "actual": actual_scenario,
            }
        )

    revision_truth = truth.get("revision_truth")
    if revision_truth is not None and revision is not None:
        replay = local_replay(config, revision, baseline=outcome)
        replay_payload = replay.to_dict()["local_replay"]
        expected_revision = {
            "affected_round": revision_truth["affected_round"],
            "expected_diff_count": revision_truth["expected_diff_count"],
            "identical": revision_truth["identical"],
            "stage_conclusion_match": revision_truth[
                "stage_conclusion_match"
            ],
        }
        actual_revision = {
            "affected_round": replay.affected_round,
            "expected_diff_count": replay_payload["diff_count"],
            "identical": replay_payload["identical"],
            "stage_conclusion_match": replay_payload["stage_conclusion_match"],
        }
        revision_match = expected_revision == actual_revision
        checks.append({"check": "revision_local_replay", "ok": revision_match})
        if not revision_match:
            mismatches.append(
                {
                    "check": "revision_local_replay",
                    "expected": expected_revision,
                    "actual": actual_revision,
                }
            )

    return {
        "ok": not mismatches,
        "seed": truth.get("seed"),
        "checks": checks,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
    }
