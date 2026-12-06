from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .data import Sample
from .model import PRUNABLE_LAYERS, TinyLM, pad_token_sequences

ACTIVATION_LAYER_NAMES = ("attn.qkv", *PRUNABLE_LAYERS, "classifier")


@dataclass
class LayerImportance:
    layer_name: str
    channel_count: int
    sample_ids: list[str]
    sample_channel_means: np.ndarray
    mean_importance: np.ndarray
    ranking: np.ndarray
    rank_of_channel: np.ndarray
    contributing_sample_count: np.ndarray

    def channel_rows(self) -> list[dict[str, Any]]:
        return [
            {
                "layer_name": self.layer_name,
                "channel_index": int(channel),
                "mean_abs_activation": float(self.mean_importance[channel]),
                "rank": int(self.rank_of_channel[channel] + 1),
                "contributing_sample_count": int(self.contributing_sample_count[channel]),
            }
            for channel in range(self.channel_count)
        ]


def _sample_channel_means(activation: np.ndarray, valid_mask: np.ndarray) -> np.ndarray:
    if activation.ndim == 3:
        absolute = np.abs(activation)
        token_counts = np.maximum(valid_mask.sum(axis=1), 1)
        summed = (absolute * valid_mask[:, :, None]).sum(axis=1)
        return summed / token_counts[:, None]
    return np.abs(activation)


def collect_importance(
    model: TinyLM, samples: list[Sample], batch_size: int = 16
) -> dict[str, LayerImportance]:
    if not samples:
        raise ValueError("at least one calibration sample is required")
    accumulated: dict[str, list[np.ndarray]] = {layer: [] for layer in ACTIVATION_LAYER_NAMES}
    sample_ids: list[str] = []

    for start in range(0, len(samples), batch_size):
        batch_samples = samples[start : start + batch_size]
        token_batch = pad_token_sequences([sample.token_ids for sample in batch_samples])
        _, activations = model.forward(token_batch, return_activations=True)
        valid_mask = token_batch != 0
        sample_ids.extend(sample.sample_id for sample in batch_samples)
        for layer_name, activation in activations.items():
            accumulated[layer_name].append(_sample_channel_means(activation, valid_mask))

    importance: dict[str, LayerImportance] = {}
    for layer_name, chunks in accumulated.items():
        sample_means = np.concatenate(chunks, axis=0)
        mean_importance = sample_means.mean(axis=0)
        ranking = np.argsort(-mean_importance, kind="stable").astype(np.int64)
        rank_of_channel = np.empty(mean_importance.shape[0], dtype=np.int64)
        rank_of_channel[ranking] = np.arange(mean_importance.shape[0], dtype=np.int64)
        contributing = np.full(mean_importance.shape[0], sample_means.shape[0], dtype=np.int64)
        importance[layer_name] = LayerImportance(
            layer_name=layer_name,
            channel_count=int(mean_importance.shape[0]),
            sample_ids=sample_ids,
            sample_channel_means=sample_means,
            mean_importance=mean_importance,
            ranking=ranking,
            rank_of_channel=rank_of_channel,
            contributing_sample_count=contributing,
        )
    return importance


def sample_contribution_records(
    importance_by_layer: dict[str, LayerImportance], samples: list[Sample]
) -> list[dict[str, Any]]:
    sample_by_id = {sample.sample_id: sample for sample in samples}
    records: list[dict[str, Any]] = []
    for layer_name in PRUNABLE_LAYERS:
        layer = importance_by_layer[layer_name]
        threshold = float(np.quantile(layer.mean_importance, 0.75))
        for row_index, sample_id in enumerate(layer.sample_ids):
            sample = sample_by_id[sample_id]
            channel_means = layer.sample_channel_means[row_index]
            valid_tokens = len(sample.token_ids) - 2
            records.append(
                {
                    "run_id": None,
                    "sample_id": sample_id,
                    "split": sample.split,
                    "label_id": sample.label_id,
                    "dependency_type": sample.dependency_type,
                    "layer_name": layer_name,
                    "channel_count": int(layer.channel_count),
                    "activation_observations": int(max(valid_tokens, 1) * layer.channel_count),
                    "nonzero_channel_means": int(np.count_nonzero(channel_means > 1.0e-12)),
                    "dominant_channel_hits": int(np.count_nonzero(channel_means >= threshold)),
                    "contribution_score": float(channel_means.sum() / max(layer.mean_importance.sum(), 1.0e-12)),
                }
            )
    return records


def activation_sparsity(model: TinyLM, samples: list[Sample], batch_size: int = 32) -> dict[str, float]:
    sparsity: dict[str, float] = {}
    for start in range(0, len(samples), batch_size):
        batch_samples = samples[start : start + batch_size]
        token_batch = pad_token_sequences([sample.token_ids for sample in batch_samples])
        _, activations = model.forward(token_batch, return_activations=True)
        valid_mask = token_batch != 0
        for layer_name, activation in activations.items():
            if activation.ndim != 3:
                continue
            valid_values = activation[valid_mask]
            zero_fraction = float(np.mean(np.abs(valid_values) <= 1.0e-12))
            if layer_name in sparsity:
                previous_count = sparsity[f"_count_{layer_name}"]
                previous_zero = sparsity[f"_zero_{layer_name}"]
                total = previous_count + valid_values.size
                zero_total = previous_zero + int(np.count_nonzero(np.abs(valid_values) <= 1.0e-12))
                sparsity[layer_name] = zero_total / max(total, 1)
                sparsity[f"_count_{layer_name}"] = total
                sparsity[f"_zero_{layer_name}"] = zero_total
            else:
                sparsity[layer_name] = zero_fraction
                sparsity[f"_count_{layer_name}"] = int(valid_values.size)
                sparsity[f"_zero_{layer_name}"] = int(np.count_nonzero(np.abs(valid_values) <= 1.0e-12))
    overall_zero = sum(value for key, value in sparsity.items() if key.startswith("_zero_"))
    overall_count = sum(value for key, value in sparsity.items() if key.startswith("_count_"))
    result = {key: value for key, value in sparsity.items() if not key.startswith("_")}
    result["overall"] = overall_zero / max(overall_count, 1)
    return result


def uniform_retained_mass(
    importance_by_layer: dict[str, LayerImportance],
    calibration_samples: list[Sample],
    retained_channels: dict[str, list[int]],
) -> dict[str, float]:
    uniform_ids = {
        sample.sample_id for sample in calibration_samples if sample.dependency_type == "uniform"
    }
    result: dict[str, float] = {}
    for layer_name in PRUNABLE_LAYERS:
        layer = importance_by_layer[layer_name]
        rows = [index for index, sample_id in enumerate(layer.sample_ids) if sample_id in uniform_ids]
        if not rows:
            result[layer_name] = 1.0
            continue
        uniform_mean = layer.sample_channel_means[rows].mean(axis=0)
        retained = np.asarray(retained_channels[layer_name], dtype=np.int64)
        total_mass = float(uniform_mean.sum())
        retained_mass = float(uniform_mean[retained].sum()) if retained.size else 0.0
        result[layer_name] = retained_mass / max(total_mass, 1.0e-12)
    return result
