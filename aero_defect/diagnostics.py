from __future__ import annotations

import numpy as np

from .config import RunConfig
from .generator import make_dataset
from .inference import InferenceResult, compare_results, run_inference
from .weights import build_weights


def _max_diff_by_serial(left: InferenceResult, right: InferenceResult) -> float:
    """Max per-serial difference; duplicates are collapsed by canonical score."""

    left_map = left.by_serial()
    right_map = right.by_serial()
    common = set(left_map) & set(right_map)
    if not common:
        return 0.0
    return max(abs(left_map[key].score - right_map[key].score) for key in common)


def _run_variant(base: RunConfig, **changes) -> InferenceResult:
    params = {**base.to_dict(), **changes}
    # Diagnosis must expose the native failure mode, not hide it behind the
    # production fallback.
    params["fallback"] = changes.get("fallback", "none")
    cfg = RunConfig(**params)
    samples = make_dataset(cfg)
    weights = build_weights(cfg.weight_seed)
    return run_inference(samples, cfg, weights=weights, compare_reference=True)


def run_diagnosis(config: RunConfig | None = None) -> dict:
    """Reproduce and attribute batch-dependent score drift.

    All variants use the same samples and weights. Only the normalization
    statistic source or the pooling rule changes, so the measured deltas can
    be attributed to a specific stage.
    """

    base = config or RunConfig(n_parts=64, micro_batch_size=16, tolerance=1e-4)

    corrected = _run_variant(base, norm_mode="eval", pooling="masked", order="original")
    corrected_shuffle = _run_variant(
        base, norm_mode="eval", pooling="masked", order="shuffle", shuffle_seed=12345
    )
    batch_stats = _run_variant(base, norm_mode="batch", pooling="masked", order="original")
    batch_stats_shuffle = _run_variant(
        base, norm_mode="batch", pooling="masked", order="shuffle", shuffle_seed=12345
    )
    padding_mean = _run_variant(base, norm_mode="eval", pooling="mean", order="original")
    both = _run_variant(base, norm_mode="batch", pooling="mean", order="original")

    normalization_effect = _max_diff_by_serial(batch_stats, corrected)
    padding_effect = _max_diff_by_serial(padding_mean, corrected)
    combined_effect = _max_diff_by_serial(both, corrected)
    batch_stats_order_sensitivity = _max_diff_by_serial(batch_stats, batch_stats_shuffle)
    corrected_order_sensitivity = _max_diff_by_serial(corrected, corrected_shuffle)

    return {
        "config": base.to_dict(),
        "variants": {
            "corrected": corrected.summary,
            "corrected_shuffle": corrected_shuffle.summary,
            "batch_statistics": batch_stats.summary,
            "batch_statistics_shuffle": batch_stats_shuffle.summary,
            "padding_in_mean": padding_mean.summary,
            "both_failures": both.summary,
        },
        "attribution": {
            "reference_path_corrected_max_abs_diff": corrected.summary["max_abs_diff"],
            "normalization_stage_max_abs_diff": normalization_effect,
            "padding_pooling_stage_max_abs_diff": padding_effect,
            "combined_max_abs_diff": combined_effect,
            "batch_statistics_order_sensitivity_max_abs_diff": batch_stats_order_sensitivity,
            "batch_statistics_order_sensitivity_over_tolerance": compare_results(
                batch_stats, batch_stats_shuffle, base.tolerance
            )["n_over_tolerance"],
            "corrected_order_sensitivity_max_abs_diff": corrected_order_sensitivity,
            "explanation": (
                "Batch-statistics BatchNorm makes each sample's normalization "
                "depend on the other samples and on padded positions in the "
                "batch. Unmasked mean pooling additionally lets padded tiles "
                "enter the defect score. The corrected path uses fixed "
                "eval-mode statistics and masked pooling; neither stage can "
                "observe batch composition."
            ),
        },
        "conclusion": {
            "same_part_independent_of_arrangement": (
                corrected.summary["max_abs_diff"] <= base.tolerance
                and corrected_order_sensitivity <= base.tolerance
            ),
            "normalization_is_a_sufficient_cause": normalization_effect > base.tolerance,
            "padding_pooling_is_a_sufficient_cause": padding_effect > base.tolerance,
        },
    }

