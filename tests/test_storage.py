"""Req 7: SQLite persistence and plan-version-aware readback."""

from acoustic_inspector.generator import generate_survey
from acoustic_inspector.pipeline import run_analysis
from acoustic_inspector.storage import init_db, load_run, set_plan_version


def _run_and_store(tmp_path, plan_version="plan_v1"):
    survey = generate_survey(scenario="mixed", plan_version=plan_version)
    conn = init_db(str(tmp_path / "acoustic.db"))
    set_plan_version(conn, survey["room_id"], plan_version)
    result = run_analysis(survey, db_conn=conn)
    return conn, survey, result


def test_roundtrip_by_room_and_batch(tmp_path):
    conn, survey, result = _run_and_store(tmp_path)
    loaded = load_run(conn, survey["room_id"], survey["batch_id"])
    assert loaded is not None
    assert len(loaded["detections"]) == len(result["regions"])
    assert len(loaded["matches"]) == len(result["matches"])
    assert len(loaded["causes"]) == 2 * len(result["cause_rankings"])
    assert loaded["needs_review"] is False
    # a stored match explains why a component was judged: scores + region box
    match = loaded["matches"][0]
    region = next(
        d for d in loaded["detections"] if d["region_id"] == match["region_id"]
    )
    assert match["score"] is not None and match["spectral_similarity"] is not None
    assert region["x0"] is not None and region["center_x"] is not None
    cause = next(
        c for c in loaded["causes"] if c["region_id"] == match["region_id"]
    )
    assert cause["summary"]


def test_plan_version_change_marks_matches_for_review(tmp_path):
    conn, survey, _ = _run_and_store(tmp_path, plan_version="plan_v1")
    set_plan_version(conn, survey["room_id"], "plan_v2")
    loaded = load_run(conn, survey["room_id"], survey["batch_id"])
    assert loaded["needs_review"] is True
    assert loaded["plan_version_at_judgement"] == "plan_v1"
    assert loaded["current_plan_version"] == "plan_v2"
    assert all(m["needs_review"] for m in loaded["matches"])


def test_unknown_room_batch_returns_none(tmp_path):
    conn, _, _ = _run_and_store(tmp_path)
    assert load_run(conn, "room_x", "batch_x") is None
