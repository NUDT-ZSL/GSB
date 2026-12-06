from __future__ import annotations

import json

from ecological_lm.trainer import run_local_training


def test_resume_loss_curve_and_final_state_align(experiment):
    plans_file = json.loads((experiment["data_dir"] / "configs" / "parallel_plans.json").read_text())
    partial_id = "test-resume-partial"
    continuous_id = "test-resume-continuous"
    run_local_training(
        experiment["data_dir"],
        experiment["artifact_dir"],
        experiment["initial"],
        plans_file,
        "grad_accum",
        experiment["seed"],
        run_id=partial_id,
        max_updates=2,
    )
    resumed = run_local_training(
        experiment["data_dir"],
        experiment["artifact_dir"],
        experiment["initial"],
        plans_file,
        "grad_accum",
        experiment["seed"],
        run_id=partial_id,
        max_updates=2,
        resume=True,
    )
    continuous = run_local_training(
        experiment["data_dir"],
        experiment["artifact_dir"],
        experiment["initial"],
        plans_file,
        "grad_accum",
        experiment["seed"],
        run_id=continuous_id,
        max_updates=4,
    )
    assert [row["loss"] for row in resumed["loss_curve"]] == [
        row["loss"] for row in continuous["loss_curve"]
    ]
    assert [row["gradient_norm"] for row in resumed["loss_curve"]] == [
        row["gradient_norm"] for row in continuous["loss_curve"]
    ]
    assert resumed["final_state_hash"] == continuous["final_state_hash"]


def test_curriculum_frequency_within_tolerance(experiment):
    schedule = experiment["schedule"]
    assert schedule["curriculum"]["all_within_tolerance"] is True
    assert len(schedule["curriculum"]["sampler_rebuild_events"]) == len(
        schedule["curriculum"]["stages"]
    )
    for stage in schedule["curriculum"]["stages"]:
        assert stage["max_absolute_frequency_deviation"] <= stage["tolerance"]
