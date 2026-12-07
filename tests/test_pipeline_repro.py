from __future__ import annotations

import json
from pathlib import Path

from skillrag.evaluation import evaluate_heldout
from skillrag.repro import repro_check
from skillrag.training import train
from skillrag.util import read_jsonl
from skillrag.validation import validate_run


def test_validator_passes(corpus: dict[str, Path]) -> None:
    report = validate_run(corpus["data"], corpus["run"])
    assert report["passed"]
    assert report["failure_count"] == 0
    assert report["checks"]["no_skill_snippet_excluded"]["passed"]


def test_same_seed_rebuild_is_byte_identical(corpus: dict[str, Path]) -> None:
    report = repro_check(corpus["data"], seed=7)
    assert report["all_identical"]
    assert all(row["identical"] for row in report["results"])


def test_training_smoke_and_eval(corpus: dict[str, Path]) -> None:
    summary = train(
        corpus["run"],
        seed=7,
        steps=2,
        batch_size=4,
        accum_steps=1,
        base_lr=0.001,
        warmup_steps=1,
        max_len=176,
        d_model=8,
        d_hidden=16,
        checkpoint_every=1,
    )
    assert summary["ce_checks_passed"]
    assert summary["ce_mismatch_count"] == 0
    assert summary["causality_passed"]
    assert summary["padding_mask_passed"]
    assert len(summary["checkpoints"]) >= 2

    eval_report = evaluate_heldout(corpus["run"])
    assert eval_report["overall"]["sample_count"] > 0
    assert eval_report["category_count"] >= 1
    assert len(eval_report["above_overall_categories"]) >= 0
    sample_rows = read_jsonl(corpus["run"] / "eval" / "heldout_sample_ppl.jsonl")
    assert sample_rows
    assert json.loads((corpus["run"] / "eval" / "category_ppl.json").read_text(encoding="utf-8"))[
        "overall"
    ]["ppl"] > 0
