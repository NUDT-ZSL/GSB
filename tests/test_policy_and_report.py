from __future__ import annotations

import csv
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _truth_rows() -> dict[str, dict[str, str]]:
    with (ROOT / "data" / "requests.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        return {row["request_id"]: row for row in csv.DictReader(handle)}


def test_decisions_match_embedded_truth_labels(replay_result) -> None:
    truth = _truth_rows()
    decision_index = {decision.request_id: decision for decision in replay_result.decisions}
    delivery_index = {
        delivery.request_id: delivery for delivery in replay_result.deliveries
    }
    violation_index = {
        violation.request_id: violation for violation in replay_result.violations
    }

    for request in replay_result.requests:
        row = truth[request.request_id]
        decision = decision_index[request.request_id]
        delivery = delivery_index[request.request_id]
        violation = violation_index.get(request.request_id)

        assert decision.admitted is (row["expected_admitted"] == "true")
        assert delivery.status == row["expected_delivery"]

        expected_refs = [
            ref for ref in row["expected_rule_refs"].split(";") if ref
        ]
        actual_refs = [
            ref
            for ref in (
                decision.subscription_rule_id,
                decision.write_rule_id,
            )
            if ref
        ]
        for expected_ref in expected_refs:
            assert expected_ref in actual_refs

        expected_types = {
            value
            for value in row["expected_violation_types"].split("|")
            if value
        }
        actual_types = set(violation.violation_types) if violation else set()
        assert actual_types == expected_types


def test_both_boundary_rules_are_merged_into_one_evidence_record(
    replay_result,
) -> None:
    truth = _truth_rows()
    both_ids = [
        request_id
        for request_id, row in truth.items()
        if row["expected_violation_types"] == "subscription|write"
    ]
    assert both_ids
    violations = {
        violation.request_id: violation for violation in replay_result.violations
    }
    for request_id in both_ids:
        violation = violations[request_id]
        assert violation.violation_types == ("subscription", "write")
        assert len(violation.boundary_rule_ids) == 2
        assert violation.boundary_rule_ids[0].startswith("MISSING:VISIBILITY:")
        assert violation.boundary_rule_ids[1].startswith(
            "MISSING:WRITE-WHITELIST:"
        )
        assert violation.cross_team is True


def test_whitelisted_write_is_admitted_and_lands_in_target_shadow_channel(
    replay_result,
) -> None:
    truth = _truth_rows()
    whitelisted_ids = [
        request_id
        for request_id, row in truth.items()
        if row["scenario"] == "whitelisted_write"
    ]
    assert len(whitelisted_ids) == 4
    decisions = {
        decision.request_id: decision for decision in replay_result.decisions
    }
    deliveries = {
        delivery.request_id: delivery for delivery in replay_result.deliveries
    }
    for request_id in whitelisted_ids:
        decision = decisions[request_id]
        delivery = deliveries[request_id]
        assert decision.admitted is True
        assert decision.write_rule_id.startswith("WL-")
        assert decision.target_channel == f"shadow:{decision.target_team}"
        assert delivery.delivered is True
        assert delivery.channel_name == decision.target_channel


def test_per_team_report_and_global_reconciliation(replay_result) -> None:
    report = replay_result.report
    assert report["reconciliation"]["ok"] is True
    assert report["summary"]["valid_request_count"] == len(replay_result.requests)
    assert report["summary"]["load_error_count"] == len(replay_result.load_errors)
    assert report["summary"]["delivery_count"] == len(replay_result.deliveries)
    assert report["summary"]["violation_request_count"] == len(
        replay_result.violations
    )
    assert sum(team["valid_request_count"] for team in report["teams"]) == len(
        replay_result.requests
    )
    assert sum(team["load_error_count"] for team in report["teams"]) == len(
        replay_result.load_errors
    )
    assert sum(team["subscription_intercepted_count"] for team in report["teams"]) == (
        report["summary"]["subscription_intercepted_count"]
    )
    assert sum(team["write_intercepted_count"] for team in report["teams"]) == (
        report["summary"]["write_intercepted_count"]
    )
    assert report["recommendation_code"] == "BLOCK"
    assert report["recommendation"] == "阻断"
    assert replay_result.simulator_snapshot["production_channel_used"] is False


def test_every_decision_has_one_delivery(replay_result) -> None:
    assert [decision.request_id for decision in replay_result.decisions] == [
        delivery.request_id for delivery in replay_result.deliveries
    ]
    assert [delivery.delivery_seq for delivery in replay_result.deliveries] == list(
        range(1, len(replay_result.deliveries) + 1)
    )
