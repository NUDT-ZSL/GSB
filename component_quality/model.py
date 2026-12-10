from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any

import numpy as np


MODEL_DEFAULTS: dict[str, Any] = {
    "feature_dim": 4,
    "hidden": 8,
    "classes": 3,
    "dtype": "float64",
}

MODEL_TENSOR_NAMES = (
    "encoder.weight",
    "encoder.bias",
    "head.weight",
    "head.bias",
)


def _strip_prefix(name: str) -> str:
    for prefix in ("module.", "_orig_mod."):
        if name.startswith(prefix):
            return _strip_prefix(name[len(prefix) :])
    return name


def _to_numpy(value: Any) -> np.ndarray:
    if isinstance(value, np.ndarray):
        return np.asarray(value, dtype=np.float64)
    if hasattr(value, "detach"):
        return value.detach().cpu().numpy().astype(np.float64, copy=False)
    return np.asarray(value, dtype=np.float64)


def params_from_model_state(state: dict[str, Any]) -> dict[str, np.ndarray]:
    normalized: dict[str, np.ndarray] = {}
    for name, value in state.items():
        normalized[_strip_prefix(str(name))] = _to_numpy(value)
    missing = [name for name in MODEL_TENSOR_NAMES if name not in normalized]
    if missing:
        raise KeyError(f"model state missing tensors: {missing}")
    return {name: normalized[name] for name in MODEL_TENSOR_NAMES}


def default_model_state() -> dict[str, np.ndarray]:
    feature_dim = int(MODEL_DEFAULTS["feature_dim"])
    hidden = int(MODEL_DEFAULTS["hidden"])
    classes = int(MODEL_DEFAULTS["classes"])
    encoder_weight = np.array(
        [
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
            [0.05, 0.02, -0.01, 0.01],
            [-0.03, 0.04, 0.02, -0.02],
            [0.01, -0.02, 0.03, 0.01],
            [-0.02, 0.01, -0.01, 0.03],
        ],
        dtype=np.float64,
    )
    if encoder_weight.shape != (hidden, feature_dim):
        raise AssertionError("default encoder shape drift")
    head_weight = np.array(
        [
            [-12.0, -2.0, 0.0, 0.0, 0.02, -0.01, 0.01, -0.01],
            [0.0, -0.4, 0.0, 0.0, -0.02, 0.01, 0.01, 0.02],
            [12.0, 0.0, 0.0, 0.0, 0.01, 0.02, -0.01, 0.01],
        ],
        dtype=np.float64,
    )
    if head_weight.shape != (classes, hidden):
        raise AssertionError("default head shape drift")
    return {
        "encoder.weight": encoder_weight,
        "encoder.bias": np.zeros(hidden, dtype=np.float64),
        "head.weight": head_weight,
        "head.bias": np.array([5.4, 2.0, -5.6], dtype=np.float64),
    }


def default_optimizer_state(
    model_state: dict[str, np.ndarray],
    *,
    seed: int = 20261211,
) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    state: dict[str, Any] = {}
    for name in MODEL_TENSOR_NAMES:
        shape = model_state[name].shape
        state[name] = {
            "step": 12 + int(seed % 17),
            "exp_avg": rng.normal(0.0, 1e-7, size=shape).astype(np.float64),
            "exp_avg_sq": rng.uniform(1e-10, 1e-8, size=shape).astype(np.float64),
            "max_exp_avg_sq": rng.uniform(1e-10, 1e-8, size=shape).astype(np.float64),
        }
    return {
        "state": state,
        "param_groups": [
            {
                "lr": 1e-3,
                "betas": [0.9, 0.999],
                "eps": 1e-8,
                "weight_decay": 1e-4,
                "params": list(MODEL_TENSOR_NAMES),
            }
        ],
    }


def default_checkpoint(seed: int = 20261211) -> dict[str, Any]:
    state = default_model_state()
    return {
        "schema": "component-quality-monolithic/v1",
        "model_config": dict(MODEL_DEFAULTS),
        "model_state_dict": state,
        "optimizer_state_dict": default_optimizer_state(state, seed=seed),
        "training_metrics": {
            "loss": 0.0142,
            "step": 12 + int(seed % 17),
            "seed": seed,
        },
    }


def features_from_valid_positions(
    sequence: np.ndarray,
    mask: np.ndarray,
) -> np.ndarray:
    length = int(sequence.size)
    valid_indices = np.flatnonzero(mask)
    if valid_indices.size == 0:
        return np.zeros((0, 4), dtype=np.float64)
    values = np.asarray(sequence[valid_indices], dtype=np.float64)
    position_fraction = (valid_indices.astype(np.float64) + 0.5) / max(length, 1)
    centered = position_fraction - 0.5
    return np.column_stack(
        (
            values,
            np.abs(values),
            position_fraction,
            centered * centered,
        )
    )


def infer_one(
    sequence: np.ndarray,
    mask: np.ndarray,
    params: dict[str, np.ndarray],
) -> dict[str, Any]:
    """Masked weighted inference for one component.

    Only valid positions contribute.  The reduction order is fixed so the
    result does not depend on microbatch flushing or worker scheduling.
    """

    sequence = np.asarray(sequence, dtype=np.float64).reshape(-1)
    mask = np.asarray(mask, dtype=bool).reshape(-1)
    if sequence.size != mask.size:
        raise ValueError("sequence and effective mask must have equal length")
    valid_count = int(np.count_nonzero(mask))
    total_count = int(sequence.size)
    padding_count = total_count - valid_count
    valid_ratio = (float(valid_count) / float(total_count)) if total_count else 0.0

    encoder_weight = params["encoder.weight"]
    encoder_bias = params["encoder.bias"]
    head_weight = params["head.weight"]
    head_bias = params["head.bias"]
    zero_logits = np.zeros(head_weight.shape[0], dtype=np.float64)

    if valid_count:
        features = features_from_valid_positions(sequence, mask)
        hidden = np.tanh(features @ encoder_weight.T + encoder_bias)
        per_position_score = hidden @ head_weight.T + head_bias
        contribution_sum = per_position_score.sum(axis=0, dtype=np.float64)
        weighted_score = contribution_sum / float(valid_count)
        valid_values = sequence[mask]
        weighted_measurement = valid_values.mean(dtype=np.float64)
        weighted_abs_measurement = np.abs(valid_values).mean(dtype=np.float64)
        weighted_score_sum = float(np.sum(weighted_score, dtype=np.float64))
        grade = int(np.argmax(weighted_score))
    else:
        contribution_sum = zero_logits.copy()
        weighted_score = zero_logits.copy()
        weighted_measurement = 0.0
        weighted_abs_measurement = 0.0
        weighted_score_sum = 0.0
        grade = 0

    if not (
        np.all(np.isfinite(contribution_sum))
        and np.all(np.isfinite(weighted_score))
        and math.isfinite(float(weighted_measurement))
        and math.isfinite(float(weighted_abs_measurement))
    ):
        raise FloatingPointError("non-finite inference result")

    return {
        "valid_position_count": valid_count,
        "total_position_count": total_count,
        "padding_position_count": padding_count,
        "valid_ratio": valid_ratio,
        "padding_ratio": (float(padding_count) / float(total_count)) if total_count else 0.0,
        "weighted_measurement": float(weighted_measurement),
        "weighted_abs_measurement": float(weighted_abs_measurement),
        "weighted_score": [float(value) for value in weighted_score],
        "weighted_contribution_sum": [float(value) for value in contribution_sum],
        "weighted_score_sum": float(weighted_score_sum),
        "grade": int(grade),
    }


def grade_margin(result: dict[str, Any]) -> float:
    scores = np.asarray(result["weighted_score"], dtype=np.float64)
    if scores.size < 2:
        return 0.0
    ordered = np.sort(scores)
    return float(ordered[-1] - ordered[-2])


def save_monolithic_checkpoint(
    checkpoint: dict[str, Any],
    path: str | Path,
) -> None:
    import torch

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    torch_state = {
        "schema": checkpoint.get("schema", "component-quality-monolithic/v1"),
        "model_config": dict(checkpoint.get("model_config", MODEL_DEFAULTS)),
        "model_state_dict": {
            name: torch.from_numpy(np.asarray(value, dtype=np.float64))
            for name, value in checkpoint["model_state_dict"].items()
        },
        "optimizer_state_dict": {
            "state": {
                param: {
                    key: (
                        torch.from_numpy(np.asarray(value, dtype=np.float64))
                        if isinstance(value, np.ndarray)
                        else value
                    )
                    for key, value in state.items()
                }
                for param, state in checkpoint["optimizer_state_dict"]["state"].items()
            },
            "param_groups": copy.deepcopy(
                checkpoint["optimizer_state_dict"].get("param_groups", [])
            ),
        },
        "training_metrics": copy.deepcopy(checkpoint.get("training_metrics", {})),
    }
    torch.save(torch_state, destination)


def _torch_to_plain(value: Any) -> Any:
    if hasattr(value, "detach"):
        return value.detach().cpu().numpy().astype(np.float64, copy=False)
    if isinstance(value, dict):
        return {key: _torch_to_plain(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_torch_to_plain(child) for child in value]
    return value


def load_monolithic_checkpoint(path: str | Path) -> dict[str, Any]:
    import torch

    loaded = torch.load(Path(path), map_location="cpu", weights_only=False)
    payload = _torch_to_plain(loaded)
    if "model_state_dict" not in payload:
        raise KeyError("checkpoint has no model_state_dict")
    payload["model_state_dict"] = {
        _strip_prefix(str(name)): np.asarray(value, dtype=np.float64)
        for name, value in payload["model_state_dict"].items()
    }
    optimizer = payload.get("optimizer_state_dict", {"state": {}, "param_groups": []})
    converted_state: dict[str, Any] = {}
    for param, state in optimizer.get("state", {}).items():
        converted_state[_strip_prefix(str(param))] = {
            key: (
                np.asarray(value, dtype=np.float64)
                if isinstance(value, np.ndarray)
                else value
            )
            for key, value in state.items()
        }
    payload["optimizer_state_dict"] = {
        "state": converted_state,
        "param_groups": copy.deepcopy(optimizer.get("param_groups", [])),
    }
    payload.setdefault("model_config", dict(MODEL_DEFAULTS))
    return payload


def numpy_checkpoint_from_torch_mapping(state: dict[str, Any]) -> dict[str, np.ndarray]:
    return {
        _strip_prefix(str(name)): _to_numpy(value)
        for name, value in state.items()
    }


__all__ = [
    "MODEL_DEFAULTS",
    "MODEL_TENSOR_NAMES",
    "default_checkpoint",
    "default_model_state",
    "default_optimizer_state",
    "features_from_valid_positions",
    "grade_margin",
    "infer_one",
    "load_monolithic_checkpoint",
    "params_from_model_state",
    "save_monolithic_checkpoint",
]
