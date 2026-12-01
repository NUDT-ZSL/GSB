"""Pytest wrapper around the deterministic acceptance checks.

Run with: ``python3 -m pytest tests -q`` or ``python3 -m skillrec.acceptance``.
"""

from __future__ import annotations

import pytest

from skillrec import acceptance as acc


def test_hand_graph_validates():
    assert acc.check_hand_graph_valid()["nodes"] == 13


def test_hand_exact_neighbors_ranking_contributions():
    result = acc.check_hand_exact_accounting()
    assert result["neighbour_pairs"] == [
        ("e0", "s1"), ("e1", "s2"), ("e8", "s4"), ("e9", "s3"), ("e5", "r1"), ("e6", "r2")
    ]


def test_overbudget_quota_downweighting():
    result = acc.check_overbudget_quota_downweighting()
    assert result["selected"] == [("e8", "s4"), ("e5", "r1")]


def test_coverage_and_degradation_markers():
    result = acc.check_coverage_and_degradation_markers()
    assert result["marker_counts"]["EMPTY_NEIGHBORHOOD"] == 1
    assert result["marker_counts"]["PREFERENCE_DEGRADED"] == 2


def test_determinism_repeat_and_shard_merge():
    assert acc.check_determinism_and_shards()["repeat_equal"] is True


def test_invalid_graph_error_objects_and_exit_code():
    result = acc.check_invalid_graph_errors_and_exit_codes()
    assert set(result["cli_exit_codes"]) == {"dangling", "missing_node", "duplicate", "degree"}


def test_generated_graph_integration():
    result = acc.check_generated_graph_integration()
    assert result["max_degree"] >= 30
    assert result["contribution_records"] > 0


def test_cli_repeat_and_shard_e2e():
    assert acc.check_cli_repeat_and_shard_e2e()["cli_shard_merge_consistent"] is True


def test_full_acceptance_report_all_pass():
    report = acc.run_all(write_report=False)
    failed = [check["name"] for check in report["checks"] if not check["ok"]]
    assert not failed, f"failing acceptance checks: {failed}"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
