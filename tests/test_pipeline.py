"""Acceptance: end-to-end verification against embedded ground truth with
independent reference-locator cross-checking."""

from acoustic_inspector.generator import generate_survey
from acoustic_inspector.pipeline import run_analysis
from acoustic_inspector.storage import init_db, load_run, set_plan_version


def test_acceptance_mixed_scenario(tmp_path):
    survey = generate_survey(seed=42, scenario="mixed")
    conn = init_db(str(tmp_path / "accept.db"))
    set_plan_version(conn, survey["room_id"], survey["plan_version"])
    result = run_analysis(survey, db_conn=conn)

    # detection boxes verified against embedded defect regions
    counts = result["evaluation"]["counts"]
    assert (counts["missed"], counts["false_alarms"], counts["mismatches"]) == (0, 0, 0)

    # independent reference locator recomputes comparable scores
    cross = result["reference_cross_check"]
    assert cross["matched_pairs"] == cross["compared"] > 0

    # persisted and readable by room + batch
    loaded = load_run(conn, survey["room_id"], survey["batch_id"])
    assert loaded is not None and loaded["detections"]


def test_acceptance_boundary_scenario_scores_cross_checked():
    result = run_analysis(generate_survey(seed=42, scenario="boundary"))
    counts = result["evaluation"]["counts"]
    assert counts["missed"] == 0 and counts["mismatches"] == 0
    cross = result["reference_cross_check"]
    assert cross["matched_pairs"] == cross["compared"] > 0
    assert all(
        p["score_diff"] is not None and p["score_diff"] < 0.2
        for p in cross["pairs"]
    )
