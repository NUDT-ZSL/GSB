"""业务要求 7、8：评分分档、重复一致性、SQLite 归档与检索。"""

import json

import numpy as np

from shadow_puppet import archive, pipeline, samples, scoring, verify
from shadow_puppet.generator import generate
from shadow_puppet.parser import parse_pose_text


def _report(sample, text):
    parsed = parse_pose_text(text)
    result = generate(
        sample["mask"], sample["coords"], parsed, 7,
        declared_margin=sample["declared_margin"],
    )
    report = verify.verify_generation(
        result["labels"], result["markers"], sample["mask"],
        result["input_coords"], result["generated_coords"], parsed,
        result["oob"], play_area=sample["play_area"],
        structural_result=result["structural_oob"], raise_on_fail=False,
    )
    return report


def test_scoring_formula_recorded(sample):
    report = _report(sample, "静立")
    score = scoring.score_generation(report)
    assert score["formula"].startswith("S = 100")
    assert set(score["weights"]) == {"w_recall", "w_overflow", "w_joint"}
    assert 0.0 <= score["score"] <= 100.0


def test_recommendation_tiers(sample):
    rest = scoring.score_generation(_report(sample, "静立"))
    assert rest["tier"] == "adopt"

    arm_report = _report(sample, "抬左臂持刀亮相")
    arm_score = scoring.score_generation(arm_report)
    if arm_report["joints"]["misaligned"]:
        assert arm_score["tier"] == "fix_joint"

    case = sample["extreme_poses"][0]
    parsed = parse_pose_text(case["text"])
    parsed["angle_ranges"][case["joint"]] = (case["delta"], case["delta"] + 4.0)
    result = generate(sample["mask"], sample["coords"], parsed, 7,
                      declared_margin=sample["declared_margin"])
    extreme_report = verify.verify_generation(
        result["labels"], result["markers"], sample["mask"],
        result["input_coords"], result["generated_coords"], parsed,
        result["oob"], play_area=sample["play_area"],
        structural_result=result["structural_oob"], raise_on_fail=False,
    )
    extreme_score = scoring.score_generation(extreme_report)
    assert extreme_score["tier"] in {"fix_outline", "fix_joint"}


def test_repeated_generation_identical_and_archived(temp_workdir, sample):
    samples.write_sample(sample, temp_workdir + "/samples")
    loaded = samples.load_sample(temp_workdir + "/samples")
    results_dir = temp_workdir + "/results"
    db_path = results_dir + "/gen_records.db"

    first = pipeline.run_once(loaded, "抬左臂持刀亮相", 7, results_dir, db_path)
    second = pipeline.run_once(loaded, "抬左臂持刀亮相", 7, results_dir, db_path)
    assert first["status"] != "error"
    assert first["content_hash"] == second["content_hash"]
    assert first["condition_hash"] == second["condition_hash"]
    assert first["oob"]["entries"] == second["oob"]["entries"]
    assert first["joints"]["per_joint"] == second["joints"]["per_joint"]

    connection = archive.connect(db_path)
    try:
        rows = archive.query_records(connection, role_id="hero", pose_text="左臂")
        assert len(rows) == 2
        assert all(row["content_hash"] == first["content_hash"] for row in rows)
        scored = json.loads(rows[0]["scoring_detail"])
        assert "formula" in scored and "weights" in scored
    finally:
        connection.close()


def test_pipeline_epose_archived_or_returned(temp_workdir, sample):
    samples.write_sample(sample, temp_workdir + "/samples")
    loaded = samples.load_sample(temp_workdir + "/samples")
    output = pipeline.run_once(
        loaded, "抬左臂并左臂后撤向下", 7,
        temp_workdir + "/results", temp_workdir + "/results/gen_records.db",
    )
    assert output["error_code"] == "E_POSE"
    assert output["error"]["conflict_joint"] == "l_shoulder"


def test_demo_end_to_end(temp_workdir):
    sample_obj, outputs = pipeline.run_demo(temp_workdir)
    assert len(outputs) == len(sample_obj["pose_texts"])
    hashes = [out["content_hash"] for out in outputs if "content_hash" in out]
    assert len(hashes) == len(set(hashes))


def test_extreme_demo_flags_failures(temp_workdir):
    outcomes = pipeline.run_extreme(temp_workdir)
    assert len(outcomes) == 2
    for outcome in outcomes:
        assert outcome["failed_metrics"] or outcome["misaligned"]
