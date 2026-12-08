from __future__ import annotations

import numpy as np

from elevator_align import DatasetSpec, generate_dataset, get_profile
from elevator_align.checkpoints import resume_from_checkpoints, run_checkpoint_phase
from elevator_align.data import ElevatorDataset
from elevator_align.features import extract_features
from elevator_align.model import quantile_thresholds
from elevator_align.parallel import run_data_parallel, run_single_process_reference
from elevator_align.stats import (
    attribution_errors,
    build_batch_records,
    build_score_records,
    compare_batch_records,
    compare_score_vectors,
    compare_threshold_lists,
    device_threshold_lists,
)


def _small_dataset(profile_name: str = "stress") -> ElevatorDataset:
    spec = DatasetSpec(
        seed=17,
        device_count=64,
        samples_per_device=3,
        conv_channels=8,
        conv_kernel=5,
        feature_chunk_size=37,
    )
    return generate_dataset(get_profile(profile_name), spec)


def test_dataset_contract_is_fixed_and_unique() -> None:
    first = _small_dataset("stress")
    second = _small_dataset("stress")
    assert first.sample_ids.tolist() == second.sample_ids.tolist()
    assert first.device_ids.tolist() == second.device_ids.tolist()
    assert first.site_ids.tolist() == second.site_ids.tolist()
    assert first.metadata_fingerprint() == second.metadata_fingerprint()
    assert len(set(first.sample_ids.tolist())) == first.sample_count
    assert first.summary()["configured_padding_ratio"] == 0.40
    assert first.summary()["observed_length_ratio"] == "1:20"
    assert first.summary()["actual_padding_ratio"] == 0.40
    assert first.tokens.shape == (192, 160)
    assert np.array_equal(first.pad_lengths, first.max_length - first.lengths)
    for device_id in set(first.device_ids.tolist()):
        sites = {
            first.site_ids[index]
            for index in np.flatnonzero(first.device_ids == device_id).tolist()
        }
        assert len(sites) == 1


def test_integer_features_do_not_depend_on_internal_order_or_chunk_size() -> None:
    dataset = _small_dataset("stress")
    indices = np.arange(dataset.sample_count, dtype=np.int64)
    direct = extract_features(dataset, indices, chunk_size=192)
    reversed_order = extract_features(dataset, indices[::-1], chunk_size=19)
    restored = np.empty_like(reversed_order)
    restored[indices[::-1]] = reversed_order
    assert np.array_equal(direct, restored)


def test_parallel_scores_batches_and_attribution_match_reference() -> None:
    dataset = _small_dataset("stress")
    reference = run_single_process_reference(dataset)
    threshold = quantile_thresholds(reference.scores, [0.90])[0]
    reference_batches = build_batch_records(dataset, reference.scores, threshold, 8)
    thresholds = quantile_thresholds(reference.scores, [0.5, 0.7, 0.85, 0.95])
    reference_lists = device_threshold_lists(dataset, reference.scores, thresholds)

    for world_size, order in ((2, "asc"), (4, "desc"), (8, "asc")):
        result = run_data_parallel(dataset, world_size, order)
        score_comparison = compare_score_vectors(
            dataset, reference.scores, result.scores
        )
        assert score_comparison["matching_sample_ratio"] >= 0.995
        assert score_comparison["max_relative_deviation"] <= 1e-5

        candidate_batches = build_batch_records(dataset, result.scores, threshold, 8)
        audit_records, batch_comparison = compare_batch_records(
            reference_batches,
            candidate_batches,
            dataset,
            reference.scores,
            result.scores,
        )
        assert batch_comparison["out_of_tolerance_batch_count"] == 0
        assert all(record["reference_deviation"]["within_tolerance"] for record in audit_records)

        score_records = build_score_records(dataset, result.scores, 8)
        attribution = attribution_errors(dataset, score_records)
        assert attribution["misassigned_sample_count"] == 0
        assert attribution["duplicate_sample_count"] == 0
        assert attribution["missing_sample_count"] == 0

        candidate_lists = device_threshold_lists(dataset, result.scores, thresholds)
        threshold_comparison = compare_threshold_lists(
            reference_lists, candidate_lists, thresholds
        )
        assert threshold_comparison["max_list_difference_device_count"] <= 2


def test_first_batch_over_tolerance_has_actionable_locator() -> None:
    dataset = _small_dataset("baseline")
    reference = run_single_process_reference(dataset)
    threshold = quantile_thresholds(reference.scores, [0.90])[0]
    reference_batches = build_batch_records(dataset, reference.scores, threshold, 8)

    candidate_scores = reference.scores.copy()
    candidate_scores[17] += 0.002
    candidate_batches = build_batch_records(dataset, candidate_scores, threshold, 8)
    _, comparison = compare_batch_records(
        reference_batches,
        candidate_batches,
        dataset,
        reference.scores,
        candidate_scores,
    )
    locator = comparison["first_over_tolerance"]
    assert comparison["out_of_tolerance_batch_count"] >= 1
    assert locator is not None
    assert locator["batch_index"] == 2
    assert locator["device_id"] == str(dataset.device_ids[17])
    assert locator["sample_id"] == str(dataset.sample_ids[17])
    assert locator["site_id"] == str(dataset.site_ids[17])


def test_interrupted_rank_resumes_without_duplicate_batches(tmp_path) -> None:
    dataset = _small_dataset("stress")
    reference = run_single_process_reference(dataset)
    threshold = quantile_thresholds(reference.scores, [0.90])[0]
    reference_batches = build_batch_records(dataset, reference.scores, threshold, 8)
    checkpoint_dir = str(tmp_path / "checkpoints")

    interrupted = run_checkpoint_phase(
        dataset,
        checkpoint_dir,
        8,
        4,
        "asc",
        kill_rank=1,
        kill_after_commits=2,
    )
    assert interrupted["any_worker_terminated"]
    assert interrupted["batch_count_committed_after"] < interrupted["batch_count_target"]

    resumed = resume_from_checkpoints(
        dataset,
        checkpoint_dir,
        8,
        4,
        "desc",
    )
    assert resumed.resume_report["completed_batches_accounted_once"]
    assert resumed.resume_report["duplicate_batch_count"] == 0
    score_comparison = compare_score_vectors(dataset, reference.scores, resumed.scores)
    assert score_comparison["matching_sample_ratio"] >= 0.995

    candidate_batches = build_batch_records(dataset, resumed.scores, threshold, 8)
    _, batch_comparison = compare_batch_records(
        reference_batches,
        candidate_batches,
        dataset,
        reference.scores,
        resumed.scores,
    )
    assert batch_comparison["out_of_tolerance_batch_count"] == 0
    score_records = build_score_records(dataset, resumed.scores, 8)
    assert attribution_errors(dataset, score_records)["misassigned_sample_count"] == 0
