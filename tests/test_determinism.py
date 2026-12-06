import json

from craft_adjudication.generator import DEFAULT_SEED
from craft_adjudication.pipeline import Pipeline


def _run(tmp_path, suffix):
    pipe = Pipeline(tmp_path / suffix)
    pipe.run_all(DEFAULT_SEED, 0)
    return {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in (tmp_path / suffix / "data").glob("*.json")
    }


def test_same_seed_field_for_field_identical(tmp_path):
    first = _run(tmp_path, "a")
    second = _run(tmp_path, "b")
    assert first.keys() == second.keys()
    for name in first:
        assert first[name] == second[name]


def test_different_seed_changes_work_record(tmp_path):
    first = _run(tmp_path, "a")
    pipe_b = Pipeline(tmp_path / "b")
    pipe_b.run_all(DEFAULT_SEED + 1, 0)
    second = {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in (tmp_path / "b" / "data").glob("*.json")
    }
    assert (
        first["sample_package.json"]["samples"]
        != second["sample_package.json"]["samples"]
    )


def test_pending_backlog_is_separate_and_complete(pipeline):
    pending = pipeline.report["pending_backlog"]
    codes = {item["reason_code"] for item in pending}
    assert codes == {
        "PENDING_MISSING_TRUTH",
        "PENDING_ORPHAN_CANDIDATE",
        "PENDING_BLANK_TEXT",
    }
    judged_ids = {item["candidate_id"] for item in pipeline.judgments}
    pending_ids = {item["candidate_id"] for item in pending}
    assert judged_ids.isdisjoint(pending_ids)
