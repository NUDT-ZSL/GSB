from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import PruneConfig
from .errors import E_PARA, E_INDEX, BusinessError
from .model import PRUNABLE_LAYERS, TinyLM
from .stats import LayerImportance, collect_importance


@dataclass
class LayerPlan:
    layer_name: str
    layer_order: int
    channel_count: int
    group_width: int
    group_count: int
    requested_ratio: float
    prune_group_count: int
    retained_groups: list[int]
    pruned_groups: list[int]
    retained_channels: np.ndarray
    pruned_channels: np.ndarray
    group_scores: np.ndarray
    group_ranking: list[int]

    @property
    def actual_ratio(self) -> float:
        return float(self.pruned_channels.size / self.channel_count)

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer_name": self.layer_name,
            "layer_order": self.layer_order,
            "channel_count": self.channel_count,
            "group_width": self.group_width,
            "group_count": self.group_count,
            "requested_ratio": self.requested_ratio,
            "prune_group_count": self.prune_group_count,
            "retained_groups": self.retained_groups,
            "pruned_groups": self.pruned_groups,
            "retained_channels": [int(x) for x in self.retained_channels],
            "pruned_channels": [int(x) for x in self.pruned_channels],
            "actual_pruning_ratio": self.actual_ratio,
            "layer_sparsity": self.actual_ratio,
            "group_scores": [float(x) for x in self.group_scores],
            "group_ranking": self.group_ranking,
        }


@dataclass
class PruningPlan:
    config: PruneConfig
    layers: dict[str, LayerPlan] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pruning_ratio": self.config.pruning_ratio,
            "group_width": self.config.group_width,
            "prunable_layers": list(PRUNABLE_LAYERS),
            "stat_only_layers": {
                "attn.qkv": "fused Q/K/V projection; output channels are split into attention heads",
                "classifier": "label output head; one channel per required label must remain",
            },
            "layers": {name: plan.to_dict() for name, plan in self.layers.items()},
        }

    def validate_indexes(self) -> None:
        for layer_name, plan in self.layers.items():
            for index in (*plan.retained_channels, *plan.pruned_channels):
                if not 0 <= int(index) < plan.channel_count:
                    raise BusinessError(
                        E_INDEX,
                        "pruning channel index is outside layer channel range",
                        {"layer_name": layer_name, "channel_index": int(index), "channel_count": plan.channel_count},
                    )


def build_pruning_plan(
    config: PruneConfig, importance_by_layer: dict[str, LayerImportance]
) -> PruningPlan:
    config.validate()
    plan = PruningPlan(config=config)
    requested_ratio = float(config.pruning_ratio)

    for layer_order, layer_name in enumerate(PRUNABLE_LAYERS):
        if layer_name not in importance_by_layer:
            raise BusinessError(E_PARA, f"missing importance statistics for layer {layer_name}")
        importance = importance_by_layer[layer_name]
        channel_count = importance.channel_count
        group_width = int(config.group_width)
        if channel_count % group_width != 0:
            raise BusinessError(
                E_PARA,
                "group width must divide the channel count; grouped pruning cannot silently truncate channels",
                {
                    "layer_name": layer_name,
                    "channel_count": channel_count,
                    "group_width": group_width,
                    "remainder": channel_count % group_width,
                },
            )
        group_count = channel_count // group_width
        prune_group_count = int(np.rint(group_count * requested_ratio))
        prune_group_count = max(0, min(prune_group_count, group_count))
        if prune_group_count >= group_count:
            raise BusinessError(
                E_PARA,
                "pruning ratio removes every channel group; at least one group must be retained",
                {
                    "layer_name": layer_name,
                    "group_count": group_count,
                    "requested_ratio": requested_ratio,
                    "prune_group_count": prune_group_count,
                },
            )

        channel_means = importance.mean_importance
        group_scores = channel_means.reshape(group_count, group_width).mean(axis=1)
        group_ranking = sorted(range(group_count), key=lambda group_id: (-float(group_scores[group_id]), group_id))
        retained_group_ids = sorted(group_ranking[: group_count - prune_group_count])
        pruned_group_ids = sorted(group_ranking[group_count - prune_group_count :])

        def channels_for_groups(group_ids: list[int]) -> np.ndarray:
            if not group_ids:
                return np.empty(0, dtype=np.int64)
            return np.sort(
                np.concatenate([np.arange(group_id * group_width, (group_id + 1) * group_width, dtype=np.int64)
                                for group_id in group_ids])
            )

        retained_channels = channels_for_groups(retained_group_ids)
        pruned_channels = channels_for_groups(pruned_group_ids)
        if retained_channels.size + pruned_channels.size != channel_count:
            raise BusinessError(E_PARA, "channel partition does not cover the layer", {"layer_name": layer_name})
        if np.intersect1d(retained_channels, pruned_channels).size:
            raise BusinessError(E_PARA, "retained and pruned channel indexes overlap", {"layer_name": layer_name})

        plan.layers[layer_name] = LayerPlan(
            layer_name=layer_name,
            layer_order=layer_order,
            channel_count=channel_count,
            group_width=group_width,
            group_count=group_count,
            requested_ratio=requested_ratio,
            prune_group_count=prune_group_count,
            retained_groups=retained_group_ids,
            pruned_groups=pruned_group_ids,
            retained_channels=retained_channels,
            pruned_channels=pruned_channels,
            group_scores=group_scores,
            group_ranking=group_ranking,
        )

    plan.validate_indexes()
    return plan


def build_pruned_model(base_model: TinyLM, plan: PruningPlan) -> TinyLM:
    plan.validate_indexes()
    base_weights = base_model.weights
    weights: dict[str, np.ndarray] = dict(base_weights)
    scales: dict[str, np.ndarray] = {}

    attn_plan = plan.layers["attn.out"]
    attn_retained = attn_plan.retained_channels
    weights["attn.out.weight"] = base_weights["attn.out.weight"][attn_retained, :].copy()
    weights["attn.out.bias"] = base_weights["attn.out.bias"][attn_retained].copy()
    scales["attn.out"] = np.ones(attn_retained.size, dtype=np.float64)

    fc1_plan = plan.layers["ffn.fc1"]
    fc1_retained = fc1_plan.retained_channels
    weights["ffn.fc1.weight"] = base_weights["ffn.fc1.weight"][np.ix_(fc1_retained, attn_retained)].copy()
    weights["ffn.fc1.bias"] = base_weights["ffn.fc1.bias"][fc1_retained].copy()
    scales["ffn.fc1"] = np.ones(fc1_retained.size, dtype=np.float64)

    fc2_plan = plan.layers["ffn.fc2"]
    fc2_retained = fc2_plan.retained_channels
    weights["ffn.fc2.weight"] = base_weights["ffn.fc2.weight"][np.ix_(fc2_retained, fc1_retained)].copy()
    weights["ffn.fc2.bias"] = base_weights["ffn.fc2.bias"][fc2_retained].copy()
    scales["ffn.fc2"] = np.ones(fc2_retained.size, dtype=np.float64)

    weights["classifier.weight"] = base_weights["classifier.weight"][:, fc2_retained].copy()
    weights["classifier.bias"] = base_weights["classifier.bias"].copy()

    return TinyLM(config=base_model.config, vocab=base_model.vocab, weights=weights, scales=scales)


def calibrate_scales(
    pruned_model: TinyLM,
    calibration_samples: list[Any],
    importance_by_layer: dict[str, LayerImportance],
    plan: PruningPlan,
    batch_size: int = 16,
) -> dict[str, dict[str, Any]]:
    calibration_info: dict[str, dict[str, Any]] = {}
    if pruned_model.scales is None:
        pruned_model.scales = {}

    for layer_name in PRUNABLE_LAYERS:
        layer_plan = plan.layers[layer_name]
        retained = layer_plan.retained_channels
        reference = importance_by_layer[layer_name].mean_importance[retained]
        current_stats = collect_importance(pruned_model, calibration_samples, batch_size=batch_size)
        current_mean = current_stats[layer_name].mean_importance

        safe_current = np.where(current_mean > 1.0e-8, current_mean, 1.0e-8)
        scales = reference / safe_current
        scales = np.clip(scales, 0.1, 10.0)
        scales = np.where(np.isfinite(scales), scales, 1.0)
        pruned_model.scales[layer_name] = scales.astype(np.float64)

        calibrated_mean = current_mean * scales
        deviation_before = np.abs(current_mean - reference) / np.maximum(reference, 1.0e-12)
        deviation_after = np.abs(calibrated_mean - reference) / np.maximum(reference, 1.0e-12)
        calibration_info[layer_name] = {
            "retained_channels": [int(index) for index in retained],
            "reference_mean": [float(value) for value in reference],
            "pruned_mean_before_scale": [float(value) for value in current_mean],
            "scale": [float(value) for value in scales],
            "calibrated_mean": [float(value) for value in calibrated_mean],
            "relative_deviation_before": [float(value) for value in deviation_before],
            "relative_deviation_after": [float(value) for value in deviation_after],
            "max_relative_deviation_before": float(np.max(deviation_before)),
            "max_relative_deviation_after": float(np.max(deviation_after)),
            "mean_relative_deviation_before": float(np.mean(deviation_before)),
            "mean_relative_deviation_after": float(np.mean(deviation_after)),
        }

    return calibration_info


def scales_as_rows(calibration_info: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for layer_name, info in calibration_info.items():
        for position, original_channel in enumerate(info["retained_channels"]):
            rows.append(
                {
                    "layer_name": layer_name,
                    "retained_position": position,
                    "original_channel": int(original_channel),
                    "scale": info["scale"][position],
                    "reference_mean": info["reference_mean"][position],
                    "pruned_raw_mean": info["pruned_mean_before_scale"][position],
                    "calibrated_mean": info["calibrated_mean"][position],
                    "deviation_before": info["relative_deviation_before"][position],
                    "deviation_after": info["relative_deviation_after"][position],
                }
            )
    return rows
