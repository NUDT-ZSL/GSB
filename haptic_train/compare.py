from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .parameters import resolve_existing_path

GRADIENT_KEYS = {
    "embedding.weight": (
        "grad_embedding_weight",
        "grad_embedding",
        "embedding_weight_grad",
        "embedding.weight.grad",
        "gradient_embedding",
    ),
    "classifier.weight": (
        "grad_classifier_weight",
        "grad_classifier",
        "classifier_weight_grad",
        "classifier.weight.grad",
    ),
    "classifier.bias": (
        "grad_classifier_bias",
        "grad_classifier_bias",
        "classifier_bias_grad",
        "classifier.bias.grad",
    ),
}
UPDATED_KEYS = {
    "embedding.weight": (
        "updated_embedding_weight",
        "updated_embedding",
        "embedding.weight_updated",
        "updated_parameters.embedding.weight",
    ),
    "classifier.weight": (
        "updated_classifier_weight",
        "updated_classifier",
        "classifier.weight_updated",
    ),
    "classifier.bias": (
        "updated_classifier_bias",
        "updated_classifier_bias",
        "classifier.bias_updated",
    ),
}
MOMENTUM_KEYS = {
    "embedding.weight": ("momentum_embedding_weight", "exp_avg_embedding_weight", "momentum::embedding.weight"),
    "classifier.weight": ("momentum_classifier_weight", "exp_avg_classifier_weight", "momentum::classifier.weight"),
    "classifier.bias": ("momentum_classifier_bias", "exp_avg_classifier_bias", "momentum::classifier.bias"),
}
VARIANCE_KEYS = {
    "embedding.weight": ("variance_embedding_weight", "exp_avg_sq_embedding_weight", "variance::embedding.weight"),
    "classifier.weight": ("variance_classifier_weight", "exp_avg_sq_classifier_weight", "variance::classifier.weight"),
    "classifier.bias": ("variance_classifier_bias", "exp_avg_sq_classifier_bias", "variance::classifier.bias"),
}

REFERENCE_FILENAMES = (
    "reference_outputs.npz",
    "reference_results.npz",
    "reference_tensors.npz",
    "reference.pt",
    "reference_checkpoint.pt",
)


def load_reference(reference_path: str | Path) -> dict[str, np.ndarray]:
    source = resolve_existing_path(reference_path, filenames=REFERENCE_FILENAMES)
    if source.suffix == ".npz":
        archive = np.load(source, allow_pickle=False)
        return {name: np.asarray(archive[name]) for name in archive.files}

    import torch

    checkpoint = torch.load(source, map_location="cpu", weights_only=False)
    arrays: dict[str, np.ndarray] = {}

    def add_mapping(prefix: str, mapping: Any) -> None:
        if not isinstance(mapping, dict):
            return
        for key, value in mapping.items():
            if hasattr(value, "detach"):
                value = value.detach().cpu().numpy()
            if isinstance(value, np.ndarray):
                arrays[f"{prefix}{key}"] = value

    if isinstance(checkpoint, dict):
        for key, value in checkpoint.items():
            if hasattr(value, "detach"):
                arrays[str(key)] = value.detach().cpu().numpy()
            elif isinstance(value, np.ndarray):
                arrays[str(key)] = value
        add_mapping("", checkpoint.get("gradients", {}))
        add_mapping("", checkpoint.get("optimizer_state", {}))
        add_mapping("", checkpoint.get("updated_parameters", {}))
    return arrays


def _find_array(reference: dict[str, np.ndarray], candidates: tuple[str, ...]) -> np.ndarray | None:
    for key in candidates:
        if key in reference:
            return reference[key]
    lowered = {key.lower(): value for key, value in reference.items()}
    for key in candidates:
        if key.lower() in lowered:
            return lowered[key.lower()]
    return None


def compare_arrays(
    actual: np.ndarray,
    expected: np.ndarray,
    *,
    relative_tolerance: float = 1e-4,
    relative_floor: float = 1e-12,
) -> dict[str, Any]:
    actual_array = np.asarray(actual, dtype=np.float64)
    expected_array = np.asarray(expected, dtype=np.float64)
    if actual_array.shape != expected_array.shape:
        return {
            "shape_match": False,
            "actual_shape": list(actual_array.shape),
            "expected_shape": list(expected_array.shape),
            "passed": False,
        }
    absolute_error = np.abs(actual_array - expected_array)
    denominator = np.maximum(np.abs(expected_array), relative_floor)
    relative_error = absolute_error / denominator
    mismatch = absolute_error > relative_tolerance * denominator
    return {
        "shape_match": True,
        "element_count": int(actual_array.size),
        "max_abs_error": float(np.max(absolute_error)) if absolute_error.size else 0.0,
        "max_relative_error": float(np.max(relative_error)) if relative_error.size else 0.0,
        "mismatch_count": int(np.count_nonzero(mismatch)),
        "relative_tolerance": relative_tolerance,
        "passed": bool(np.count_nonzero(mismatch) == 0),
    }


def compare_training_result(result: Any, reference_path: str | Path) -> dict[str, Any]:
    reference = load_reference(reference_path)
    comparisons: dict[str, Any] = {}
    all_passed = True

    groups = [
        ("gradient", result.gradients, GRADIENT_KEYS, ""),
        ("updated_parameter", result.updated_parameters, UPDATED_KEYS, ""),
        ("momentum", result.optimizer_state_arrays, MOMENTUM_KEYS, "momentum::"),
        ("variance", result.optimizer_state_arrays, VARIANCE_KEYS, "variance::"),
    ]
    for group_name, actual_map, key_map, actual_prefix in groups:
        for canonical_name, candidates in key_map.items():
            expected = _find_array(reference, candidates)
            actual = actual_map.get(actual_prefix + canonical_name)
            if expected is None or actual is None:
                comparisons[f"{group_name}:{canonical_name}"] = {
                    "available": False,
                    "passed": False,
                    "reason": "参考文件或本次输出缺少对应张量",
                }
                all_passed = False
                continue
            metric = compare_arrays(actual, expected)
            metric["available"] = True
            comparisons[f"{group_name}:{canonical_name}"] = metric
            all_passed = all_passed and bool(metric.get("passed"))

    if "loss_sequence" in reference and hasattr(result, "record_losses"):
        loss_metric = compare_arrays(result.record_losses, reference["loss_sequence"])
        loss_metric["available"] = True
        comparisons["loss_sequence"] = loss_metric

    return {"passed": all_passed, "tensors": comparisons}


def write_comparison_report(path: str | Path, comparison: dict[str, Any]) -> None:
    Path(path).write_text(json.dumps(comparison, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
