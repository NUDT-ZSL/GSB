from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest
import torch

from aero_defect.audit import write_audit
from aero_defect.benchmark import run_time_benchmark
from aero_defect.config import RunConfig
from aero_defect.diagnostics import run_diagnosis
from aero_defect.generator import make_dataset, sanitize_tiles
from aero_defect.inference import compare_results, run_inference, run_padding_sweep
from aero_defect.model import make_model
from aero_defect.reference import ReferenceScorer
from aero_defect.weights import build_weights


TOL = 1e-4


@pytest.fixture(scope="module")
def base():
    cfg = RunConfig(n_parts=32, micro_batch_size=16)
    samples = make_dataset(cfg)
    weights = build_weights(cfg.weight_seed)
    return cfg, samples, weights


def test_reference_and_torch_single_path_agree(base):
    cfg, samples, weights = base
    model = make_model(weights)
    model.eval()
    reference = ReferenceScorer(weights)
    max_diff = 0.0
    for sample in samples[:8]:
        tiles = torch.from_numpy(sanitize_tiles(sample.tiles)[None])
        mask = torch.ones((1, sample.n_tiles), dtype=torch.bool)
        with torch.inference_mode():
            out = model(tiles, mask, pooling="masked")
        ref_score, ref_logits = reference.score_part(sample.tiles)
        max_diff = max(max_diff, abs(float(out.scores[0]) - ref_score))
        assert np.max(np.abs(out.tile_logits[0].numpy() - ref_logits)) < TOL
    assert max_diff < TOL


def test_micro_batch_invariance(base):
    cfg, samples, weights = base
    results = {}
    for micro_batch in (1, 4, 16):
        run_cfg = RunConfig(**{**cfg.to_dict(), "micro_batch_size": micro_batch})
        results[micro_batch] = run_inference(samples, run_cfg, weights=weights)
        assert results[micro_batch].summary["n_over_tolerance"] == 0

    for left, right in ((1, 4), (1, 16), (4, 16)):
        comparison = compare_results(results[left], results[right], TOL)
        assert comparison["within_tolerance"]
        assert comparison["max_abs_diff"] < TOL


def test_shuffle_invariance(base):
    cfg, samples, weights = base
    original = run_inference(samples, cfg, weights=weights)
    run_cfg = RunConfig(
        **{**cfg.to_dict(), "order": "shuffle", "shuffle_seed": 4242}
    )
    shuffled = run_inference(samples, run_cfg, weights=weights)
    comparison = compare_results(original, shuffled, TOL)
    assert comparison["within_tolerance"]
    assert comparison["max_abs_diff"] < TOL
    assert comparison["over_tolerance_fraction"] <= 0.001
    assert len(shuffled.records) == len(samples)


def test_padding_mask_and_valid_score(base):
    cfg, samples, weights = base
    pad_cfg = RunConfig(**{**cfg.to_dict(), "pad_fill": "extreme"})
    sample = min(samples, key=lambda item: (item.n_tiles, item.serial))
    sweep = run_padding_sweep(
        sample,
        pad_cfg,
        model=make_model(weights),
        reference=ReferenceScorer(weights),
        pad_lengths=range(0, pad_cfg.max_tiles - sample.n_tiles + 1),
    )
    assert sweep["pad_mask_accuracy"] >= 0.999
    assert sweep["max_valid_score_abs_diff"] < TOL
    assert all(row["pad_positions_marked"] and row["pad_positions_excluded"] for row in sweep["rows"])
    assert {row["pad_tiles"] for row in sweep["rows"]} == set(
        range(0, pad_cfg.max_tiles - sample.n_tiles + 1)
    )


def test_duplicate_serials_and_extreme_pixels():
    cfg = RunConfig(
        n_parts=24,
        scenario="duplicate_extreme",
        micro_batch_size=16,
        order="shuffle",
        shuffle_seed=88,
        pad_fill="extreme",
    )
    samples = make_dataset(cfg)
    weights = build_weights(cfg.weight_seed)
    result = run_inference(samples, cfg, weights=weights)

    assert len(result.records) == len(samples)
    assert result.summary["batch_errors"] == []
    assert result.summary["n_over_tolerance"] == 0
    assert all(np.isfinite(rec.score) for rec in result.records)

    groups = {}
    for rec in result.records:
        groups.setdefault(rec.serial, []).append(rec)
    repeated = {serial: recs for serial, recs in groups.items() if len(recs) > 1}
    assert repeated
    for recs in repeated.values():
        assert len({rec.fingerprint for rec in recs}) == 1
        assert max(rec.score for rec in recs) - min(rec.score for rec in recs) <= TOL

    extreme_records = [
        rec for rec in result.records if rec.extremes not in {"", "duplicate_copy"}
    ]
    assert extreme_records
    assert all(rec.within_tolerance for rec in extreme_records)


def test_fallback_is_marked_and_aligned():
    cfg = RunConfig(
        n_parts=24,
        micro_batch_size=16,
        order="shuffle",
        shuffle_seed=17,
        tolerance=1e-10,
        fallback="surgical",
    )
    samples = make_dataset(cfg)
    weights = build_weights(cfg.weight_seed)
    result = run_inference(samples, cfg, weights=weights)
    assert result.summary["fallback_round"] is True
    assert result.summary["fallback_count"] > 0
    assert result.summary["n_over_tolerance"] == 0
    assert result.summary["max_abs_diff"] <= cfg.tolerance
    assert any(rec.fallback for rec in result.records)
    assert all(rec.fallback_stage for rec in result.records if rec.fallback)


def test_audit_trace_is_complete(base, tmp_path):
    cfg, samples, weights = base
    result = run_inference(samples, cfg, weights=weights)
    audit = write_audit(result, tmp_path / "audit", samples=samples)
    assert Path(audit["run_json"]).exists()
    assert Path(audit["scores_by_serial_json"]).exists()
    assert Path(audit["per_part_scores_csv"]).exists()
    assert Path(audit["tile_masks_csv"]).exists()
    assert Path(audit["batches_jsonl"]).exists()

    payload = json.loads(Path(audit["run_json"]).read_text(encoding="utf-8"))
    assert payload["config"]["micro_batch_size"] == cfg.micro_batch_size
    assert payload["config"]["order"] == cfg.order
    assert payload["batches"][0]["pad_tiles"]
    assert payload["summary"]["pad_mask_accuracy"] >= 0.999

    serial_payload = json.loads(
        Path(audit["scores_by_serial_json"]).read_text(encoding="utf-8")
    )
    assert payload["samples"][0]["serial"] in serial_payload
    assert serial_payload[payload["samples"][0]["serial"]][0]["score"] is not None

    with Path(audit["per_part_scores_csv"]).open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        row = next(reader)
    assert row["micro_batch_size"] == str(cfg.micro_batch_size)
    assert "padding_tiles" in row
    assert "abs_diff" in row

    with Path(audit["tile_masks_csv"]).open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        pad_rows = [row for row in reader if row["is_padding"] == "True"]
    assert pad_rows
    assert all(row["included_in_score"] == "False" for row in pad_rows)


def test_performance_bounds_short_run():
    cfg = RunConfig(
        n_parts=256,
        micro_batch_size=16,
        order="shuffle",
        shuffle_seed=31,
    )
    result = run_time_benchmark(cfg, rounds=3, warmup=1)
    assert result["alignment_pass"]
    assert result["time_pass"]
    assert result["ratio_of_medians"] <= 0.45


def test_diagnosis_attributes_stage_effects():
    report = run_diagnosis(RunConfig(n_parts=24, micro_batch_size=16))
    attribution = report["attribution"]
    assert attribution["reference_path_corrected_max_abs_diff"] < TOL
    assert attribution["normalization_stage_max_abs_diff"] > TOL
    assert attribution["padding_pooling_stage_max_abs_diff"] > TOL
    assert report["conclusion"]["same_part_independent_of_arrangement"]
