"""End-to-end per-layer analysis used by the demo entry point."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .classifier import classification_probabilities, compare_classification
from .config import FusionConfig
from .fused import FusedResult, UnfusedResult, fused_norm_activation, unfused_norm_activation
from .metrics import error_metrics
from .performance import measure_runs, memory_comparison
from .reference import reference_norm_activation
from .scheduler import ChunkSchedule


TOLERANCES: dict[str, dict[str, float]] = {
    "fp16": {
        "max_abs_error": 0.05,
        "p99_abs_error": 0.01,
        "min_top1_agreement": 0.99,
        "max_probability_deviation": 0.02,
    },
    "bf16": {
        "max_abs_error": 0.35,
        "p99_abs_error": 0.08,
        "min_top1_agreement": 0.99,
        "max_probability_deviation": 0.05,
    },
}


@dataclass
class LayerAnalysis:
    entry: dict[str, Any]
    arrays: dict[str, np.ndarray]
    config: FusionConfig
    schedule: ChunkSchedule
    fused: FusedResult
    unfused: UnfusedResult
    reference: np.ndarray
    errors: dict[str, Any]
    classification: dict[str, Any]
    memory: dict[str, Any]
    timings: dict[str, Any]

    @property
    def precision(self) -> str:
        return self.config.precision

    @property
    def norm_type(self) -> str:
        return self.config.norm_type

    @property
    def activation(self) -> str:
        return self.config.activation

    def report_dict(self) -> dict[str, Any]:
        return {
            "activation": self.activation,
            "classification": self.classification,
            "config": self.config.to_dict(),
            "error": self.errors,
            "input_sha256": self.entry["input_sha256"],
            "layer": self.entry["name"],
            "memory": self.memory,
            "norm_type": self.norm_type,
            "precision": self.precision,
            "protection": {
                "activation_exp_floor_hits": self.fused.activation_exp_floor_hits,
                "affine_clamp_hits": self.fused.clamp_hits,
                "storage_saturation_count": self.fused.storage_saturation_count,
            },
            "schedule": self.schedule.to_dict(),
            "stats": self.fused.stats.summary(),
            "tensor_shape": list(self.arrays["x"].shape),
        }


def _accepted(
    precision: str,
    errors: dict[str, Any],
    classification: dict[str, Any],
) -> dict[str, Any]:
    limits = TOLERANCES[precision]
    reference_vs_fused = classification["reference_vs_fused"]
    max_abs_ok = errors["max_abs_error"] <= limits["max_abs_error"]
    p99_ok = (
        errors["abs_error_quantiles"]["p99"] <= limits["p99_abs_error"]
    )
    agreement_ok = (
        reference_vs_fused["agreement_rate"] >= limits["min_top1_agreement"]
    )
    probability_ok = (
        reference_vs_fused["max_probability_deviation"]
        <= limits["max_probability_deviation"]
    )
    return {
        "limits": limits,
        "max_abs_error_ok": bool(max_abs_ok),
        "p99_abs_error_ok": bool(p99_ok),
        "top1_agreement_ok": bool(agreement_ok),
        "max_probability_deviation_ok": bool(probability_ok),
        "passed": bool(max_abs_ok and p99_ok and agreement_ok and probability_ok),
    }


def analyze_layer(
    entry: dict[str, Any],
    arrays: dict[str, np.ndarray],
    precision: str,
    *,
    warmup_runs: int,
    repeat_runs: int,
) -> LayerAnalysis:
    shape = tuple(int(value) for value in entry["shape"])
    config = FusionConfig(
        norm_type=str(entry["norm_type"]),
        activation=str(entry["activation"]),
        precision=precision,
        axis=-1,
        chunk_size=int(entry["chunk_size"]),
        eps=float(entry["eps"]),
        rms_divisor_floor=float(entry["rms_divisor_floor"]),
        near_zero_variance=float(entry["near_zero_variance"]),
        anomaly_policy="lenient",
    )
    channels = shape[-1]
    schedule = ChunkSchedule(
        chunk_size=config.chunk_size,
        expected_channels=channels,
        chunk_count=math.ceil(channels / config.chunk_size),
        expected_shape=shape,
    )

    x = arrays["x"]
    gamma = arrays["gamma"]
    beta = arrays["beta"]
    fused = fused_norm_activation(x, gamma, beta, config, schedule)
    unfused = unfused_norm_activation(x, gamma, beta, config, schedule)
    reference = reference_norm_activation(x, gamma, beta, config)
    tolerance = TOLERANCES[precision]["max_abs_error"]
    errors = error_metrics(fused.values_fp32, reference, abs_tolerance=tolerance)

    labels = arrays["labels"]
    head_weight = arrays["head_weight"]
    head_bias = arrays["head_bias"]
    fused_probabilities = classification_probabilities(
        fused.output, head_weight, head_bias
    )
    unfused_probabilities = classification_probabilities(
        unfused.output, head_weight, head_bias
    )
    reference_probabilities = classification_probabilities(
        reference, head_weight, head_bias
    )
    classification = {
        "reference_vs_fused": compare_classification(
            reference_probabilities, fused_probabilities, labels
        ),
        "unfused_vs_fused": compare_classification(
            unfused_probabilities, fused_probabilities, labels
        ),
        "fused_label_accuracy": float(
            np.mean(np.argmax(fused_probabilities, axis=1) == labels)
        ),
        "reference_label_accuracy": float(
            np.mean(np.argmax(reference_probabilities, axis=1) == labels)
        ),
    }
    classification["acceptance"] = _accepted(precision, errors, classification)

    fused_timing = measure_runs(
        lambda: fused_norm_activation(x, gamma, beta, config, schedule),
        warmup_runs=warmup_runs,
        repeat_runs=repeat_runs,
    )
    unfused_timing = measure_runs(
        lambda: unfused_norm_activation(x, gamma, beta, config, schedule),
        warmup_runs=warmup_runs,
        repeat_runs=repeat_runs,
    )
    speedup = (
        float(unfused_timing["median_ns"]) / float(fused_timing["median_ns"])
        if fused_timing["median_ns"] > 0
        else 0.0
    )
    timings = {
        "fused": fused_timing,
        "unfused": unfused_timing,
        "median_speedup_unfused_over_fused": speedup,
        "same_schedule": True,
    }
    return LayerAnalysis(
        entry=entry,
        arrays=arrays,
        config=config,
        schedule=schedule,
        fused=fused,
        unfused=unfused,
        reference=reference,
        errors=errors,
        classification=classification,
        memory=memory_comparison(fused, unfused),
        timings=timings,
    )


def aggregate_classification(
    analyses: list[LayerAnalysis],
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for precision in sorted({item.precision for item in analyses}):
        selected = [item for item in analyses if item.precision == precision]
        per_layer = [
            {
                "layer": item.entry["name"],
                "reference_vs_fused": item.classification["reference_vs_fused"],
                "unfused_vs_fused": item.classification["unfused_vs_fused"],
                "acceptance": item.classification["acceptance"],
            }
            for item in selected
        ]
        total_samples = sum(
            item.classification["reference_vs_fused"]["sample_count"]
            for item in selected
        )
        fused_matches = sum(
            item.classification["reference_vs_fused"]["matched_samples"]
            for item in selected
        )
        unfused_matches = sum(
            item.classification["unfused_vs_fused"]["matched_samples"]
            for item in selected
        )
        fused_max_probability = max(
            item.classification["reference_vs_fused"]["max_probability_deviation"]
            for item in selected
        )
        unfused_max_probability = max(
            item.classification["unfused_vs_fused"]["max_probability_deviation"]
            for item in selected
        )
        limits = TOLERANCES[precision]
        passed = all(
            item.classification["acceptance"]["passed"] for item in selected
        )
        result[precision] = {
            "layer_count": len(selected),
            "sample_count": int(total_samples),
            "reference_vs_fused": {
                "agreement_rate": (fused_matches / total_samples)
                if total_samples
                else 1.0,
                "matched_samples": int(fused_matches),
                "max_probability_deviation": float(fused_max_probability),
            },
            "unfused_vs_fused": {
                "agreement_rate": (unfused_matches / total_samples)
                if total_samples
                else 1.0,
                "matched_samples": int(unfused_matches),
                "max_probability_deviation": float(unfused_max_probability),
            },
            "limits": limits,
            "releasable": bool(passed),
            "per_layer": per_layer,
        }
    return result
