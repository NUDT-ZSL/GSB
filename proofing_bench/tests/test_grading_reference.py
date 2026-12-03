import numpy as np

from proofing_bench import config as cfg
from proofing_bench.grading import (
    local_outlier_scores,
    masked_distance,
    template_distances,
)


def test_masked_distance_ignores_nan():
    vector_a = np.array([1.0, 2.0, np.nan, 4.0])
    vector_b = np.array([1.0, 0.0, 9.0, 4.0])
    distance = masked_distance(vector_a, vector_b)
    assert np.isfinite(distance)
    assert abs(distance - np.sqrt((2.0 ** 2) / 3.0)) < 1e-12


def test_normal_batches_grade_correctly(report):
    normal = [
        row for row in report["batch_reports"]
        if not row["contradiction"]
        and row["alignable"]
        and not row["texture_channel_missing"]
        and not row["thermal_channel_missing"]
    ]
    assert all(row["true_stage"] == row["predicted_stage"] for row in normal)
    assert all(0.0 < row["confidence"] <= 1.0 for row in report["batch_reports"])


def test_evidence_three_parts_present(report):
    for row in report["grading"]:
        evidence = row["evidence"]
        assert set(evidence["template_distances"]) == set(cfg.STAGES)
        assert 0.0 <= evidence["local_density_outlier"] <= 1.0
        assert 0.0 <= evidence["consistency_score"] <= 1.0


def test_review_list_sorted_and_thermal_attributed(report):
    review = report["review_list"]
    scores = [entry["consistency_score"] for entry in review]
    assert scores == sorted(scores)
    contradiction_entries = [
        entry for entry in review
        if entry["thermal_preferred_stage"] == cfg.STAGES[-1]
    ]
    assert contradiction_entries
    assert all(
        entry["conflict_view"] == "thermal"
        for entry in contradiction_entries
    )


def test_reference_cross_check_pass(report):
    result = report["reference_cross_check"]
    assert result["verdict_pass"] is True
    assert result["distance_deviation"]["max"] <= cfg.REF_DIST_TOL
    assert result["consistency_deviation"]["max"] <= cfg.REF_CONSISTENCY_TOL
    assert result["assignment_table_identical"] is True
    assert result["disagreement_membership_identical"] is True


def test_local_outlier_in_unit_interval(report):
    # 通过报告中的证据量值间接验证离群度已归一
    values = [
        row["evidence"]["local_density_outlier"]
        for row in report["grading"]
    ]
    assert min(values) >= 0.0
    assert max(values) <= 1.0
