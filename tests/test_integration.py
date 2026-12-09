from __future__ import annotations

from pathlib import Path

from diffraction_adjudicator.config import MASTER_SEED, CorpusSpec, RunConfig
from diffraction_adjudicator.corpus import (
    generate_dataset,
    load_dataset,
    load_model_for_dataset,
)
from diffraction_adjudicator.delivery import make_delivery_plan, resolve_delivery
from diffraction_adjudicator.io_utils import read_jsonl
from diffraction_adjudicator.runner import run_inference
from diffraction_adjudicator.scenarios import _readback_sample


SMALL_SPEC = CorpusSpec(
    name="test_small",
    seed=MASTER_SEED + 90,
    n_batches=4,
    fixed_batch_size=9,
    min_valid_length=1,
    max_valid_length=12,
    short_ratio=0.6,
    short_max_length=3,
    pad_width=32,
    duplicate_ratio=0.30,
)


def _dataset(tmp_path: Path):
    generate_dataset(SMALL_SPEC, tmp_path)
    dataset = load_dataset(tmp_path, SMALL_SPEC.name)
    model, _ = load_model_for_dataset(dataset)
    return dataset, model


def test_generation_is_reproducible(tmp_path: Path):
    first = generate_dataset(SMALL_SPEC, tmp_path / "first")
    second = generate_dataset(SMALL_SPEC, tmp_path / "second")
    for key in ("corpus", "reference", "batch_truth", "model"):
        assert first["manifest"]["sha256"][key] == second["manifest"]["sha256"][key]


def test_delivery_duplicates_are_ignored_once(tmp_path: Path):
    dataset, _ = _dataset(tmp_path)
    plan = make_delivery_plan(
        dataset["samples"],
        seed=MASTER_SEED + 90,
        duplicate_ratio=0.30,
        shuffle=True,
    )
    resolved = resolve_delivery(dataset["samples"], plan)
    assert len(resolved.accepted) == len(dataset["samples"])
    assert resolved.duplicate_count == plan["duplicate_count"]
    assert not resolved.missing_sample_ids
    accepted_ids = {item["sample_id"] for item in resolved.accepted}
    assert accepted_ids == {sample["sample_id"] for sample in dataset["samples"]}


def test_amp_is_exact_across_splits_and_cache_never_crosses_windows(tmp_path: Path):
    dataset, model = _dataset(tmp_path)
    reference = {
        record["sample_id"]: record["candidate_intensities"]
        for record in dataset["reference"]
    }
    scores_by_config = []
    for config in (
        RunConfig("B1_W1", 1, 1, SMALL_SPEC.seed),
        RunConfig("B2_W3", 2, 3, SMALL_SPEC.seed),
        RunConfig("B4_W4", 4, 4, SMALL_SPEC.seed),
    ):
        run_dir = tmp_path / config.name
        summary = run_inference(dataset, model, config, run_dir)
        assert summary["overall_pass"]
        assert summary["scores"]["max_abs_deviation"] <= 1e-4
        assert summary["scores"]["first_violation"] is None
        assert summary["cache"]["cross_window_misuse_count"] == 0
        sample_records = read_jsonl(run_dir / "sample_results.jsonl")
        scores = {
            record["sample_id"]: {
                item["reflection_id"]: item["amp_intensity"]
                for item in record["candidate_reflections"]
            }
            for record in sample_records
        }
        scores_by_config.append(scores)
        for sample_id, expected in reference.items():
            assert scores[sample_id] == expected
    assert scores_by_config[0] == scores_by_config[1] == scores_by_config[2]


def test_sample_readback_contains_location_cache_and_deviation(tmp_path: Path):
    dataset, model = _dataset(tmp_path)
    run_dir = tmp_path / "run"
    run_inference(
        dataset,
        model,
        RunConfig("readback", 2, 3, SMALL_SPEC.seed),
        run_dir,
    )
    sample_id = dataset["samples"][0]["sample_id"]
    result = _readback_sample(run_dir, sample_id)
    assert result["found"]
    assert result["sample"]["microbatch_id"]
    assert result["sample"]["window_id"]
    assert result["cache_reuse_and_drop_events"]
    assert result["batch_summary"]["processed_sample_count"] > 0


def test_empty_and_high_fill_short_inputs_complete(tmp_path: Path):
    empty_spec = CorpusSpec(
        name="test_empty",
        seed=MASTER_SEED + 91,
        n_batches=3,
        fixed_batch_size=0,
        pad_width=16,
    )
    short_spec = CorpusSpec(
        name="test_short",
        seed=MASTER_SEED + 92,
        n_batches=3,
        fixed_batch_size=7,
        all_short_max_length=2,
        min_valid_length=1,
        max_valid_length=2,
        pad_width=128,
    )
    for spec in (empty_spec, short_spec):
        generate_dataset(spec, tmp_path / spec.name)
        dataset = load_dataset(tmp_path / spec.name, spec.name)
        model, _ = load_model_for_dataset(dataset)
        run_dir = tmp_path / spec.name / "run"
        summary = run_inference(
            dataset, model, RunConfig(spec.name, 4, 4, spec.seed), run_dir
        )
        assert summary["overall_pass"]
        assert summary["scores"]["nan_count"] == 0
        assert summary["scores"]["inf_count"] == 0
        assert summary["attribution"]["missing_sample_count"] == 0
        assert summary["batches"]["nonempty_result_present"]
        if spec.name == "test_empty":
            assert summary["batches"]["empty_batch_count"] == spec.n_batches
        else:
            assert summary["attribution"]["processed_sample_count"] == len(
                dataset["samples"]
            )
