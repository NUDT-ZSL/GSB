"""Fast invariant tests for the adjudication component (small synthetic sets)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import torch

from adjudicator.config import (GRAD_REL_TOL, SCORER_SEED, validate_seed)
from adjudicator.engine import PipelineConfig, SpikePlan, run_pipeline
from adjudicator.errors import BizCode, BusinessError
from adjudicator.model import init_scorer
from adjudicator.reference import reference_score
from adjudicator.scaler import LossScaler


torch.set_num_threads(1)


def make_clip(cid: str, e: int, p: int = 0, seed: int = 0,
              cls: str = "C01", student: int = 0, weight: float = 1.0,
              target: float | None = None) -> dict:
    rng = np.random.default_rng(seed)
    foot = rng.normal(0.0, 0.5, size=(e, 8)).astype(np.float32)
    pad = np.zeros((p, 8), dtype=np.float32)
    full = np.concatenate([foot, pad]) if p else foot
    if target is None:
        teacher_w = rng.normal(0, 1 / np.sqrt(8), size=8)
        target = float(np.tanh(foot.mean(axis=0) @ teacher_w))
    return {
        "clip_id": cid, "student_id": f"S_{cls}_{student:02d}", "class_id": cls,
        "n_foot": e, "n_pad": p, "weight": weight, "arrival_position": 0,
        "target": float(target), "features": full.tolist(),
        "stratum": "test", "_foot_array": foot,
    }


def small_set(n: int = 32, seed: int = 7) -> list[dict]:
    rng = np.random.default_rng(seed)
    clips = []
    for i in range(n):
        e = int(rng.integers(3, 11))
        p = int(rng.integers(0, 9))
        clips.append(make_clip(f"T-{i:04d}", e, p, seed=1000 + i,
                               cls=f"C0{(i % 6) + 1}", student=i % 5,
                               weight=float(rng.uniform(0.5, 1.5))))
    return clips


def run_cfg(clips, B, W, seed: int = 42, **kwargs):
    cfg = PipelineConfig(run_id=f"test_B{B}_W{W}", clips=clips, microbatch=B,
                         accum_window=W, seed=seed,
                         scaler=LossScaler(init_scale=256.0, growth_interval=10**9,
                                            scale_max=256.0),
                         ledger_path=None, **kwargs)
    return run_pipeline(cfg)


def test_seed_validation_distinct_codes():
    validate_seed(0)
    validate_seed(2**31 - 1)
    for bad in (-1, 2**31, 10**12):
        with pytest.raises(BusinessError) as exc:
            validate_seed(bad)
        assert exc.value.code == BizCode.SEED_OUT_OF_RANGE
        assert exc.value.exit_code == 4
    with pytest.raises(BusinessError):
        validate_seed(True)  # bool is not an accepted seed


def test_scores_match_full_precision_and_are_config_invariant():
    clips = small_set(40)
    frozen = init_scorer(SCORER_SEED)
    truth = {c["clip_id"]: reference_score(frozen, c) for c in clips}
    base_scores = None
    for B, W in [(1, 2), (2, 2), (2, 4), (4, 2), (4, 4)]:
        result = run_cfg(clips, B, W, score_model=frozen)
        cert = result["scores_certified"]
        for cid, t in truth.items():
            assert abs(cert[cid] - t) < 1e-6
        assert result["grad_max_rel_dev"] <= GRAD_REL_TOL
        assert result["grad_violation_count"] == 0
        assert result["batched_mismatch_count"] == 0
        if base_scores is None:
            base_scores = cert
        else:
            for cid in truth:
                assert cert[cid] == base_scores[cid]


def test_gradient_matches_manual_item_accumulation():
    clips = small_set(24)
    result = run_cfg(clips, B=4, W=2)
    assert len(result["grad_dev_list"]) == result["window_count"]
    assert max(result["grad_dev_list"]) < 1e-5
    for rec in result["records"]:
        assert rec["grad_rel_dev"] <= GRAD_REL_TOL


def test_overflow_skip_accounting_and_recovery():
    clips = small_set(24)  # B4 W2 -> K8 -> 3 windows
    cfg = PipelineConfig(
        run_id="test_spike", clips=clips, microbatch=4, accum_window=2, seed=42,
        scaler=LossScaler(init_scale=16.0, growth_factor=2.0, backoff_factor=0.5,
                           growth_interval=1, scale_max=256.0),
        spike_plan=[SpikePlan(window_index=1)], ledger_path=None)
    result = run_pipeline(cfg)
    assert result["overflow_windows"] == [2]
    assert result["skip_windows"] == [2]
    assert result["update_count"] == 2
    rec2 = result["records"][1]
    assert rec2["overflow"] and rec2["update_count"] == 0
    assert rec2["overflow_reason"] == "FP16_SCALED_GRAD_OVERFLOW"
    rec3 = result["records"][2]
    assert rec3["updated"] and rec3["update_count"] == 1
    assert result["spike_events"][0]["achieved_clip_grad_coord"] == pytest.approx(60000.0, rel=1e-3)
    # The <=5% skip ratio is enforced on the 48-window injection scenario in
    # verify.R2; here we only assert per-window attribution correctness.
    assert result["skip_windows"] == result["overflow_windows"]
    assert result["grad_max_rel_dev"] <= GRAD_REL_TOL


def test_tail_counts_for_window_3_and_5():
    clips = small_set(17)
    for W, k in [(3, 3 * 2), (5, 5 * 2)]:  # B=2
        result = run_cfg(clips, B=2, W=W)
        last = result["records"][-1]
        assert last["tail"] is True
        assert last["clip_count"] == 17 % k
        assert last["declared_window_samples"] == last["clip_count"]
        for rec in result["records"]:
            assert rec["foot_steps"] + rec["pad_steps"] == rec["total_steps"]
            assert rec["foot_steps_processed"] == rec["foot_steps"]


def test_ownership_zero_for_shuffled_arrival_and_steps():
    clips = small_set(32)
    rng = np.random.default_rng(1)
    shuffled = [clips[i] for i in rng.permutation(len(clips))]
    result = run_cfg(shuffled, B=4, W=4, arrival_scheme="shuffled_arrival",
                     reduction_order="length_sorted", step_order="shuffled")
    assert result["ownership_mismatch_count"] == 0
    for rec in result["records"]:
        assert rec["ownership_mismatch_in_window"] == 0


def test_two_runs_identical_fields():
    clips = small_set(32)
    r1 = run_cfg(clips, 4, 4, seed=123)
    r2 = run_cfg(clips, 4, 4, seed=123)
    f1 = {"scores": [[r["clip_id"], r["score"]] for r in r1["scores"]],
          "grad_dev_list": r1["grad_dev_list"],
          "scale_sequence": r1["scale_sequence"],
          "skip_windows": r1["skip_windows"], "update_count": r1["update_count"]}
    f2 = {"scores": [[r["clip_id"], r["score"]] for r in r2["scores"]],
          "grad_dev_list": r2["grad_dev_list"],
          "scale_sequence": r2["scale_sequence"],
          "skip_windows": r2["skip_windows"], "update_count": r2["update_count"]}
    assert f1 == f2


def test_cli_business_codes(tmp_path: Path, capsys):
    from adjudicator.cli import main

    code = main(["scenario", "matrix", "--data", str(tmp_path / "missing"),
                 "--out", str(tmp_path / "o1")])
    assert code == 2
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "clips.jsonl").write_text(json.dumps({"clip_id": "X"}) + "\n", encoding="utf-8")
    code = main(["scenario", "matrix", "--data", str(bad), "--out", str(tmp_path / "o2")])
    assert code == 3
    code = main(["generate", "--data", str(tmp_path / "g"), "--seed", "99999999999"])
    assert code == 4
    code = main(["generate", "--data", str(tmp_path / "g2"), "--seed", "abc"])
    assert code == 4
