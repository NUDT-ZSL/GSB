"""A small deterministic MLP with per-layer omission classifiers."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import ModelConfig
from .samples import Sample
from .utils import arrays_sha256


_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9]+|[\u3400-\u9fff]")


@dataclass(frozen=True)
class ForwardResult:
    loss: float
    layer_losses: tuple[float, ...]
    logits: np.ndarray
    layer_logits: tuple[np.ndarray, ...]
    caches: tuple[dict[str, np.ndarray], ...]


@dataclass(frozen=True)
class ModelLayout:
    input_dim: int
    hidden_dim: int
    num_layers: int
    parameter_shapes: tuple[tuple[str, tuple[int, ...]], ...]
    layer_parameter_names: tuple[tuple[str, ...], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "input_dim": self.input_dim,
            "hidden_dim": self.hidden_dim,
            "num_layers": self.num_layers,
            "parameter_shapes": {
                name: list(shape) for name, shape in self.parameter_shapes
            },
            "layer_parameter_names": [
                list(names) for names in self.layer_parameter_names
            ],
        }


def _token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def featurize_step(
    *,
    text: str,
    step_id: int,
    position: int,
    sample_length: int,
    input_dim: int,
) -> np.ndarray:
    """Build a stable feature vector without learned vocabulary state."""

    features = np.zeros(input_dim, dtype=np.float64)
    denominator = max(1, sample_length - 1)
    features[0] = position / denominator
    features[1] = min(step_id / 16.0, 1.0)
    features[2] = min(sample_length / 16.0, 1.0)
    tokens = _TOKEN_PATTERN.findall(text.lower())
    bag_size = input_dim - 3
    if tokens:
        for token in tokens:
            digest = _token_hash(token)
            bucket = 3 + int.from_bytes(digest[:4], "big") % bag_size
            sign = 1.0 if digest[4] & 1 else -1.0
            features[bucket] += sign
        bag = features[3:]
        norm = float(np.linalg.norm(bag))
        if norm > 0:
            features[3:] = bag / norm
    meta = _token_hash(f"step:{step_id}:pos:{position}")
    meta_bucket = 3 + int.from_bytes(meta[:4], "big") % bag_size
    features[meta_bucket] += 0.05 if meta[4] & 1 else -0.05
    return features


def sample_arrays(
    sample: Sample, input_dim: int
) -> tuple[np.ndarray, np.ndarray]:
    features: list[np.ndarray] = []
    labels: list[float] = []
    length = sample.length
    for step in sample.steps:
        features.append(
            featurize_step(
                text=step.text,
                step_id=step.step_id,
                position=step.source_position,
                sample_length=length,
                input_dim=input_dim,
            )
        )
        labels.append(float(step.omission_label))
    return np.vstack(features), np.asarray(labels, dtype=np.float64)


def batch_arrays(
    samples: list[Sample] | tuple[Sample, ...],
    indices: tuple[int, ...],
    input_dim: int,
) -> tuple[np.ndarray, np.ndarray]:
    feature_blocks: list[np.ndarray] = []
    label_blocks: list[np.ndarray] = []
    for index in indices:
        features, labels = sample_arrays(samples[index], input_dim)
        feature_blocks.append(features)
        label_blocks.append(labels)
    return np.vstack(feature_blocks), np.concatenate(label_blocks)


def model_layout(config: ModelConfig) -> ModelLayout:
    parameter_shapes: list[tuple[str, tuple[int, ...]]] = []
    layer_parameter_names: list[tuple[str, ...]] = []
    for layer_index in range(config.num_layers):
        width = config.hidden_dim
        fan_in = config.input_dim if layer_index == 0 else width
        names = (
            f"layer_{layer_index + 1:02d}.weight",
            f"layer_{layer_index + 1:02d}.bias",
            f"layer_{layer_index + 1:02d}.head_weight",
            f"layer_{layer_index + 1:02d}.head_bias",
        )
        parameter_shapes.extend(
            (
                (names[0], (width, fan_in)),
                (names[1], (width,)),
                (names[2], (width,)),
                (names[3], ()),
            )
        )
        layer_parameter_names.append(names)
    return ModelLayout(
        input_dim=config.input_dim,
        hidden_dim=config.hidden_dim,
        num_layers=config.num_layers,
        parameter_shapes=tuple(parameter_shapes),
        layer_parameter_names=tuple(layer_parameter_names),
    )


def initialize_parameters(
    config: ModelConfig, seed: int
) -> tuple[dict[str, np.ndarray], ModelLayout, str]:
    layout = model_layout(config)
    rng = np.random.default_rng(seed)
    parameters: dict[str, np.ndarray] = {}
    for layer_index in range(config.num_layers):
        width = config.hidden_dim
        fan_in = config.input_dim if layer_index == 0 else width
        names = layout.layer_parameter_names[layer_index]
        weight_scale = config.init_scale * math.sqrt(2.0 / (fan_in + width))
        head_scale = config.init_scale * math.sqrt(1.0 / width)
        parameters[names[0]] = rng.normal(
            0.0, weight_scale, size=(width, fan_in)
        ).astype(np.float64)
        parameters[names[1]] = np.zeros(width, dtype=np.float64)
        parameters[names[2]] = rng.normal(
            0.0, head_scale, size=(width,)
        ).astype(np.float64)
        parameters[names[3]] = np.zeros((), dtype=np.float64)
    initial_hash = arrays_sha256(parameters[name] for name, _ in layout.parameter_shapes)
    return parameters, layout, initial_hash


def copy_parameters(parameters: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    return {name: value.copy() for name, value in parameters.items()}


def zero_like_parameters(
    parameters: dict[str, np.ndarray],
) -> dict[str, np.ndarray]:
    return {name: np.zeros_like(value) for name, value in parameters.items()}


def total_parameter_count(parameters: dict[str, np.ndarray]) -> int:
    return sum(int(value.size) for value in parameters.values())


def _sigmoid(values: np.ndarray) -> np.ndarray:
    result = np.empty_like(values)
    positive = values >= 0
    result[positive] = 1.0 / (1.0 + np.exp(-values[positive]))
    exp_values = np.exp(values[~positive])
    result[~positive] = exp_values / (1.0 + exp_values)
    return result


def binary_cross_entropy(logits: np.ndarray, labels: np.ndarray) -> float:
    values = np.maximum(logits, 0.0) - logits * labels
    values += np.log1p(np.exp(-np.abs(logits)))
    return float(np.mean(values))


def forward(
    parameters: dict[str, np.ndarray],
    layout: ModelLayout,
    features: np.ndarray,
    labels: np.ndarray,
) -> ForwardResult:
    hidden = features
    layer_logits: list[np.ndarray] = []
    caches: list[dict[str, np.ndarray]] = []
    for layer_index, names in enumerate(layout.layer_parameter_names):
        weight = parameters[names[0]]
        bias = parameters[names[1]]
        head_weight = parameters[names[2]]
        head_bias = parameters[names[3]]
        pre_activation = hidden @ weight.T + bias
        next_hidden = np.tanh(pre_activation)
        logits = next_hidden @ head_weight + head_bias
        caches.append(
            {
                "input": hidden,
                "pre_activation": pre_activation,
                "hidden": next_hidden,
            }
        )
        layer_logits.append(logits)
        hidden = next_hidden

    stacked_logits = np.stack(layer_logits, axis=1)
    mean_logits = np.mean(stacked_logits, axis=1)
    loss = binary_cross_entropy(mean_logits, labels)
    layer_losses = tuple(
        binary_cross_entropy(logits, labels) for logits in layer_logits
    )
    return ForwardResult(
        loss=loss,
        layer_losses=layer_losses,
        logits=mean_logits,
        layer_logits=tuple(layer_logits),
        caches=tuple(caches),
    )


def loss_and_gradients(
    parameters: dict[str, np.ndarray],
    layout: ModelLayout,
    features: np.ndarray,
    labels: np.ndarray,
) -> tuple[float, tuple[float, ...], dict[str, np.ndarray]]:
    result = forward(parameters, layout, features, labels)
    sample_count = max(1, labels.size)
    d_mean = (_sigmoid(result.logits) - labels) / sample_count
    d_logits = [d_mean / layout.num_layers for _ in result.layer_logits]

    gradients: dict[str, np.ndarray] = {}
    d_hidden_next: np.ndarray | None = None
    for layer_index in range(layout.num_layers - 1, -1, -1):
        names = layout.layer_parameter_names[layer_index]
        cache = result.caches[layer_index]
        head_weight = parameters[names[2]]
        d_layer_logit = d_logits[layer_index]
        hidden_value = cache["hidden"]
        gradients[names[2]] = hidden_value.T @ d_layer_logit
        gradients[names[3]] = np.asarray(
            np.sum(d_layer_logit, dtype=np.float64)
        )
        d_hidden = d_layer_logit[:, None] * head_weight[None, :]
        if d_hidden_next is not None:
            d_hidden = d_hidden + d_hidden_next
        d_pre = d_hidden * (1.0 - hidden_value * hidden_value)
        gradients[names[0]] = d_pre.T @ cache["input"]
        gradients[names[1]] = np.sum(d_pre, axis=0)
        d_hidden_next = d_pre @ parameters[names[0]]

    return result.loss, result.layer_losses, gradients


def evaluate(
    parameters: dict[str, np.ndarray],
    layout: ModelLayout,
    features: np.ndarray,
    labels: np.ndarray,
) -> tuple[float, tuple[float, ...]]:
    loss, layer_losses, _ = loss_and_gradients(
        parameters, layout, features, labels
    )
    return loss, layer_losses
