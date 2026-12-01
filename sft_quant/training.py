"""Reference and compressed Adam-style training runs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import CompressionLevel, ExperimentConfig
from .model import ModelLayout, batch_arrays, loss_and_gradients
from .quantization import quantize_dequantize
from .samples import BatchPlan, Sample
from .utils import vector_norm


@dataclass(frozen=True)
class LayerStep:
    round: int
    epoch: int
    batch_index: int
    layer_id: int
    total_loss: float
    layer_loss: float
    gradient_norm: float
    update_norm: float
    parameter_norm: float
    momentum_norm: float
    variance_norm: float
    momentum_mean: float
    momentum_std: float
    momentum_abs_max: float
    variance_mean: float
    variance_std: float
    variance_abs_max: float
    momentum_quantization_error_norm: float
    variance_quantization_error_norm: float
    update: np.ndarray
    momentum_state: np.ndarray
    variance_state: np.ndarray

    def stats_dict(self, *, level_id: str | None, bits: dict[str, int] | None) -> dict[str, Any]:
        output = {
            "run": "reference" if level_id is None else "compressed",
            "level_id": level_id,
            "round": self.round,
            "epoch": self.epoch,
            "batch_index": self.batch_index,
            "layer_id": self.layer_id,
            "loss": self.total_loss,
            "layer_loss": self.layer_loss,
            "gradient_norm": self.gradient_norm,
            "update_norm": self.update_norm,
            "parameter_norm": self.parameter_norm,
            "momentum_norm": self.momentum_norm,
            "variance_norm": self.variance_norm,
            "momentum_mean": self.momentum_mean,
            "momentum_std": self.momentum_std,
            "momentum_abs_max": self.momentum_abs_max,
            "variance_mean": self.variance_mean,
            "variance_std": self.variance_std,
            "variance_abs_max": self.variance_abs_max,
            "momentum_quantization_error_norm": self.momentum_quantization_error_norm,
            "variance_quantization_error_norm": self.variance_quantization_error_norm,
        }
        if bits is not None:
            output["momentum_bits"] = bits["momentum"]
            output["variance_bits"] = bits["variance"]
        return output


@dataclass(frozen=True)
class CurvePoint:
    round: int
    epoch: int
    loss: float
    layer_losses: tuple[tuple[int, float], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "round": self.round,
            "epoch": self.epoch,
            "loss": self.loss,
            "layer_losses": [
                {"layer_id": layer_id, "loss": loss}
                for layer_id, loss in self.layer_losses
            ],
        }


@dataclass(frozen=True)
class TrainingRun:
    run_id: str
    level_id: str | None
    params: dict[str, np.ndarray]
    curve: tuple[CurvePoint, ...]
    layer_steps: tuple[LayerStep, ...]

    def reference_state_map(self) -> dict[tuple[int, int], tuple[np.ndarray, np.ndarray]]:
        return {
            (record.round, record.layer_id): (
                record.momentum_state.copy(),
                record.variance_state.copy(),
            )
            for record in self.layer_steps
        }

    def update_map(self) -> dict[tuple[int, int], np.ndarray]:
        return {
            (record.round, record.layer_id): record.update.copy()
            for record in self.layer_steps
        }


def _layer_vector(
    layout: ModelLayout,
    arrays: dict[str, np.ndarray],
    layer_index: int,
) -> np.ndarray:
    return np.concatenate(
        [
            np.asarray(arrays[name], dtype=np.float64).ravel()
            for name in layout.layer_parameter_names[layer_index]
        ]
    )


def _moment_stats(vector: np.ndarray) -> tuple[float, float, float]:
    return (
        float(np.mean(vector)),
        float(np.std(vector)),
        float(np.max(np.abs(vector))),
    )


def _validation_point(
    parameters: dict[str, np.ndarray],
    layout: ModelLayout,
    validation_features: np.ndarray,
    validation_labels: np.ndarray,
    *,
    round_number: int,
    epoch: int,
) -> CurvePoint:
    from .model import evaluate

    loss, layer_losses = evaluate(
        parameters, layout, validation_features, validation_labels
    )
    return CurvePoint(
        round=round_number,
        epoch=epoch,
        loss=loss,
        layer_losses=tuple(
            (index + 1, value) for index, value in enumerate(layer_losses)
        ),
    )


def train(
    *,
    config: ExperimentConfig,
    layout: ModelLayout,
    initial_parameters: dict[str, np.ndarray],
    samples: tuple[Sample, ...],
    batch_plan: BatchPlan,
    validation_features: np.ndarray,
    validation_labels: np.ndarray,
    level: CompressionLevel | None,
) -> TrainingRun:
    parameters = {
        name: value.copy() for name, value in initial_parameters.items()
    }
    momentum = {
        name: np.zeros_like(value) for name, value in initial_parameters.items()
    }
    variance = {
        name: np.zeros_like(value) for name, value in initial_parameters.items()
    }
    layer_steps: list[LayerStep] = []
    curve: list[CurvePoint] = []
    global_round = 0

    for batch in batch_plan.batches:
        global_round += 1
        features, labels = batch_arrays(samples, batch.zero_based_indices, layout.input_dim)
        loss, layer_losses, gradients = loss_and_gradients(
            parameters, layout, features, labels
        )
        gradient_norms = [
            vector_norm(_layer_vector(layout, gradients, layer_index))
            for layer_index in range(layout.num_layers)
        ]

        bias_correction1 = 1.0 - config.beta1**global_round
        bias_correction2 = 1.0 - config.beta2**global_round
        quant_error_m = {name: 0.0 for name in parameters}
        quant_error_v = {name: 0.0 for name in parameters}

        for name in parameters:
            gradient = gradients[name]
            momentum[name] = (
                config.beta1 * momentum[name] + (1.0 - config.beta1) * gradient
            )
            variance[name] = (
                config.beta2 * variance[name]
                + (1.0 - config.beta2) * gradient * gradient
            )

        if level is None:
            updates = {
                name: -config.learning_rate
                * (momentum[name] / bias_correction1)
                / (
                    np.sqrt(variance[name] / bias_correction2)
                    + config.epsilon
                )
                for name in parameters
            }
        else:
            updates = {}
            for name in parameters:
                momentum_reference = momentum[name].copy()
                variance_reference = variance[name].copy()
                momentum_quantized = quantize_dequantize(
                    momentum_reference,
                    bits=level.momentum_bits,
                    block_size=level.block_size,
                )
                variance_quantized = quantize_dequantize(
                    variance_reference,
                    bits=level.variance_bits,
                    block_size=level.block_size,
                    preserve_nonzero=True,
                )
                momentum[name] = momentum_quantized.values
                variance[name] = variance_quantized.values
                quant_error_m[name] = vector_norm(
                    momentum[name] - momentum_reference
                )
                quant_error_v[name] = vector_norm(
                    variance[name] - variance_reference
                )
                updates[name] = -config.learning_rate * (
                    momentum[name] / bias_correction1
                ) / (
                    np.sqrt(variance[name] / bias_correction2)
                    + config.epsilon
                )

        for name in parameters:
            parameters[name] = parameters[name] + updates[name]

        for layer_index, layer_loss in enumerate(layer_losses):
            layer_id = layer_index + 1
            names = layout.layer_parameter_names[layer_index]
            update_vector = _layer_vector(layout, updates, layer_index)
            momentum_vector = _layer_vector(layout, momentum, layer_index)
            variance_vector = _layer_vector(layout, variance, layer_index)
            parameter_vector = _layer_vector(layout, parameters, layer_index)
            momentum_mean, momentum_std, momentum_abs_max = _moment_stats(
                momentum_vector
            )
            variance_mean, variance_std, variance_abs_max = _moment_stats(
                variance_vector
            )
            layer_steps.append(
                LayerStep(
                    round=global_round,
                    epoch=batch.epoch,
                    batch_index=batch.batch_index,
                    layer_id=layer_id,
                    total_loss=loss,
                    layer_loss=layer_loss,
                    gradient_norm=gradient_norms[layer_index],
                    update_norm=vector_norm(update_vector),
                    parameter_norm=vector_norm(parameter_vector),
                    momentum_norm=vector_norm(momentum_vector),
                    variance_norm=vector_norm(variance_vector),
                    momentum_mean=momentum_mean,
                    momentum_std=momentum_std,
                    momentum_abs_max=momentum_abs_max,
                    variance_mean=variance_mean,
                    variance_std=variance_std,
                    variance_abs_max=variance_abs_max,
                    momentum_quantization_error_norm=float(
                        sum(quant_error_m[name] for name in names)
                    ),
                    variance_quantization_error_norm=float(
                        sum(quant_error_v[name] for name in names)
                    ),
                    update=update_vector,
                    momentum_state=momentum_vector,
                    variance_state=variance_vector,
                )
            )

        curve.append(
            _validation_point(
                parameters,
                layout,
                validation_features,
                validation_labels,
                round_number=global_round,
                epoch=batch.epoch,
            )
        )

    return TrainingRun(
        run_id="reference" if level is None else f"compressed:{level.level_id}",
        level_id=None if level is None else level.level_id,
        params=parameters,
        curve=tuple(curve),
        layer_steps=tuple(layer_steps),
    )
