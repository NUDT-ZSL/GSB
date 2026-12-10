from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .engine import InferenceConfig, infer_components
from .ledger import PreparedLedger
from .model import features_from_valid_positions, params_from_model_state
from .shards import ReconstructedArchive, ReconstructedGroup


def infer_one_stepwise(
    sequence: np.ndarray,
    mask: np.ndarray,
    params: dict[str, np.ndarray],
) -> dict[str, Any]:
    """Position-by-position reference reduction for small audit batches."""

    sequence = np.asarray(sequence, dtype=np.float64).reshape(-1)
    mask = np.asarray(mask, dtype=bool).reshape(-1)
    if sequence.size != mask.size:
        raise ValueError("sequence and mask must have equal length")
    total = int(sequence.size)
    valid_indices = np.flatnonzero(mask)
    valid_count = int(valid_indices.size)
    logits = np.zeros(params["head.bias"].size, dtype=np.float64)
    measurement_sum = 0.0
    for index in valid_indices:
        value = float(sequence[index])
        position_fraction = (float(index) + 0.5) / max(total, 1)
        centered = position_fraction - 0.5
        features = np.array(
            [value, abs(value), position_fraction, centered * centered],
            dtype=np.float64,
        )
        hidden = np.tanh(params["encoder.weight"] @ features + params["encoder.bias"])
        logits += params["head.weight"] @ hidden + params["head.bias"]
        measurement_sum += value
    if valid_count:
        weighted_score = logits / float(valid_count)
        weighted_measurement = measurement_sum / float(valid_count)
        grade = int(np.argmax(weighted_score))
    else:
        weighted_score = np.zeros_like(logits)
        weighted_measurement = 0.0
        grade = 0
    if not np.all(np.isfinite(weighted_score)) or not math.isfinite(weighted_measurement):
        raise FloatingPointError("non-finite stepwise reference result")
    return {
        "valid_position_count": valid_count,
        "total_position_count": total,
        "padding_position_count": total - valid_count,
        "valid_ratio": (float(valid_count) / float(total)) if total else 0.0,
        "padding_ratio": (float(total - valid_count) / float(total)) if total else 0.0,
        "weighted_measurement": float(weighted_measurement),
        "weighted_score": [float(value) for value in weighted_score],
        "weighted_contribution_sum": [float(value) for value in logits],
        "weighted_score_sum": float(np.sum(weighted_score)),
        "grade": int(grade),
    }


def _reference_archive(
    ledger: PreparedLedger,
    checkpoint: dict[str, Any],
) -> ReconstructedArchive:
    model_state = {
        name: np.asarray(value, dtype=np.float64)
        for name, value in checkpoint["model_state_dict"].items()
    }
    components = ledger.order
    batch = {
        "batch_id": "reference-whole-batch",
        "component_start": 0,
        "component_end": len(components),
        "component_ids": list(components),
    }
    group = ReconstructedGroup(
        group_id="reference",
        batch_ids=["reference-whole-batch"],
        component_ids=list(components),
        component_start=0,
        component_end=len(components),
        model_state=model_state,
        optimizer_state=checkpoint.get("optimizer_state_dict"),
        required_shards=[],
        trusted=True,
    )
    return ReconstructedArchive(
        manifest_path=Path("<reference>"),
        groups=[group],
        component_batches=[batch],
        issues=[],
        shard_ids=[],
        duplicate_shard_ids=[],
        missing_shard_ids=[],
    )


def reference_inference(
    ledger: PreparedLedger,
    checkpoint: dict[str, Any] | str | Path,
) -> dict[str, Any]:
    if not isinstance(checkpoint, dict):
        from .model import load_monolithic_checkpoint

        checkpoint = load_monolithic_checkpoint(checkpoint)
    archive = _reference_archive(ledger, checkpoint)
    config = InferenceConfig(
        processes=1,
        micro_batch=max(ledger.unique_count, 1),
        accum_window=max(
            sum(
                int(ledger.canonical[component_id].length)
                for component_id in ledger.order
                if ledger.canonical.get(component_id) is not None
            ),
            1,
        ),
        parallel_backend="serial",
    )
    result = infer_components(ledger, archive, config)
    result["reference"] = {
        "kind": "serial_whole_batch",
        "checkpoint_model_tensors": list(checkpoint["model_state_dict"]),
        "checkpoint_optimizer_parameters": list(
            checkpoint.get("optimizer_state_dict", {}).get("state", {})
        ),
        "position_stepwise_reducer_available": True,
    }
    return result


def stepwise_spot_check(
    ledger: PreparedLedger,
    checkpoint: dict[str, Any],
    *,
    sample_size: int = 12,
) -> dict[str, Any]:
    params = params_from_model_state(checkpoint["model_state_dict"])
    ids = ledger.order
    if len(ids) > sample_size:
        indices = np.linspace(0, len(ids) - 1, sample_size, dtype=int)
        selected = [ids[int(index)] for index in indices]
    else:
        selected = list(ids)
    maximum = 0.0
    rows: list[dict[str, Any]] = []
    for component_id in selected:
        record = ledger.canonical.get(component_id)
        if record is None:
            continue
        from .ledger import sanitize_record

        sequence, mask, _, _ = sanitize_record(record)
        stepwise = infer_one_stepwise(sequence, mask, params)
        features = features_from_valid_positions(sequence, mask)
        if features.size:
            hidden = np.tanh(features @ params["encoder.weight"].T + params["encoder.bias"])
            per_position = hidden @ params["head.weight"].T + params["head.bias"]
            vectorized = per_position.sum(axis=0) / max(int(mask.sum()), 1)
            weighted_measurement = float(sequence[mask].mean(dtype=np.float64))
        else:
            vectorized = np.zeros(params["head.bias"].size)
            weighted_measurement = 0.0
        difference = float(
            max(
                np.max(np.abs(vectorized - np.asarray(stepwise["weighted_score"]))),
                abs(weighted_measurement - stepwise["weighted_measurement"]),
            )
        )
        maximum = max(maximum, difference)
        rows.append(
            {
                "component_id": component_id,
                "max_abs_difference": difference,
                "stepwise_grade": stepwise["grade"],
            }
        )
    return {
        "sample_size": len(rows),
        "max_abs_difference": maximum,
        "within_1e_5": maximum <= 1e-5,
        "rows": rows,
    }


__all__ = [
    "infer_one_stepwise",
    "reference_inference",
    "stepwise_spot_check",
]
