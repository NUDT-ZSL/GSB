from __future__ import annotations

import csv
from pathlib import Path

from isolation_replay.loader import (
    load_accounts,
    load_requests,
    load_visibility_matrix,
    load_write_whitelist,
)


ROOT = Path(__file__).resolve().parents[1]


def _truth_rows() -> dict[str, dict[str, str]]:
    with (ROOT / "data" / "requests.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        return {
            row["request_id"]: row
            for row in csv.DictReader(handle)
        }


def test_account_inventory_and_rule_parsing() -> None:
    inventory = load_accounts(ROOT / "data" / "shadow_accounts.csv")
    assert inventory.teams == ("RAMP_A", "RAMP_B", "CARGO_C")
    assert inventory.channel_name("RAMP_A") == "shadow:RAMP_A"
    assert inventory.account_for_equipment("RAMP_A", "EQ-A-01").account_id == (
        "ACCT-RAMP-A-01"
    )

    matrix = load_visibility_matrix(ROOT / "data" / "visibility_matrix.csv")
    whitelist = load_write_whitelist(ROOT / "data" / "write_whitelist.csv")
    assert matrix[0].rule_id == "VIS-RAMP_A-001"
    assert whitelist[0].rule_id == "WL-001"


def test_load_errors_have_source_line_field_and_reason(replay_result) -> None:
    errors = {error.request_id: error for error in replay_result.load_errors}
    truth = _truth_rows()

    load_error_ids = [
        request_id
        for request_id, row in truth.items()
        if row["expected_result"] == "load_error"
    ]
    assert len(errors) == len(load_error_ids) == 10
    for request_id in load_error_ids:
        row = truth[request_id]
        error = errors[request_id]
        assert error.source_file == "requests.csv"
        assert error.source_line > 1
        assert error.field == row["expected_error_field"]
        assert error.reason == row["expected_error_reason"]
        assert error.team == row["source_team"]


def test_valid_requests_keep_original_order_and_monotonic_time(replay_result) -> None:
    required_valid_ids = [
        request_id
        for request_id, row in _truth_rows().items()
        if row["expected_result"] != "load_error"
    ]
    assert [request.request_id for request in replay_result.requests] == required_valid_ids
    assert [request.sequence for request in replay_result.requests] == list(
        range(1, len(required_valid_ids) + 1)
    )
    assert all(
        left.request_time <= right.request_time
        for left, right in zip(
            replay_result.requests, replay_result.requests[1:]
        )
    )


def test_unknown_team_bad_equipment_empty_topic_and_regression_errors(
    replay_result,
) -> None:
    errors = [error.to_dict() for error in replay_result.load_errors]
    assert any(
        error["field"] == "source_team" and error["reason"] == "班组未知"
        for error in errors
    )
    assert any(
        error["field"] == "equipment_id"
        and error["reason"] == "设备编号不在账号清单内"
        for error in errors
    )
    assert any(
        error["field"] == "topic" and error["reason"] == "话题标识为空"
        for error in errors
    )
    assert any(
        error["field"] == "request_time" and error["reason"] == "请求时刻非单调"
        for error in errors
    )
