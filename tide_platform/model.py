"""Fixed-weight compact tide classifier implemented with NumPy."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import numpy as np

from .constants import CLASS_LABELS, Observation


@dataclass(frozen=True)
class ModelSpec:
    input_bins: int
    channels: tuple[int, ...]
    kernel_sizes: tuple[int, ...]
    class_labels: tuple[str, ...]
    epsilon: float = 1e-6
    probability_floor: float = 1e-6
    probability_decimals: int = 12

    @classmethod
    def load(cls, path: str | Path) -> "ModelSpec":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        labels = tuple(payload.get("class_labels") or CLASS_LABELS)
        channels = tuple(int(x) for x in payload.get("channels", (8, 8)))
        kernels = tuple(int(x) for x in payload.get("kernel_sizes", (7, 5)))
        if len(channels) != len(kernels):
            raise ValueError("model spec channels and kernel_sizes must have equal length")
        return cls(
            input_bins=int(payload.get("input_bins", 128)),
            channels=channels,
            kernel_sizes=kernels,
            class_labels=labels,
            epsilon=float(payload.get("epsilon", 1e-6)),
            probability_floor=float(payload.get("probability_floor", 1e-6)),
            probability_decimals=int(payload.get("probability_decimals", 12)),
        )


def _relu(x: np.ndarray) -> np.ndarray:
    return np.maximum(x, 0.0, out=x)


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / np.sum(exp, axis=-1, keepdims=True)


class TideModel:
    """Load a fixed parameter file and run equivalent batch/whole inference."""

    def __init__(self, spec_path: str | Path, weights_path: str | Path) -> None:
        self.spec = ModelSpec.load(spec_path)
        self.weights: list[tuple[np.ndarray, np.ndarray, int]] = []
        payload = np.load(Path(weights_path), allow_pickle=False)
        in_channels = 1
        for index, (out_channels, kernel_size) in enumerate(
            zip(self.spec.channels, self.spec.kernel_sizes)
        ):
            weight_name = f"conv{index}.weight"
            bias_name = f"conv{index}.bias"
            if weight_name not in payload or bias_name not in payload:
                raise ValueError(f"weight file is missing {weight_name!r} or {bias_name!r}")
            weight = np.asarray(payload[weight_name], dtype=np.float64)
            bias = np.asarray(payload[bias_name], dtype=np.float64)
            expected_weight = (out_channels, in_channels, kernel_size)
            expected_bias = (out_channels,)
            if weight.shape != expected_weight or bias.shape != expected_bias:
                raise ValueError(
                    f"conv{index} shapes are {weight.shape}/{bias.shape}, "
                    f"expected {expected_weight}/{expected_bias}"
                )
            self.weights.append((weight.copy(), bias.copy(), kernel_size // 2))
            in_channels = out_channels

        head_weight = np.asarray(payload["head.weight"], dtype=np.float64)
        head_bias = np.asarray(payload["head.bias"], dtype=np.float64)
        expected_head = (len(self.spec.class_labels), in_channels, 1)
        if head_weight.shape != expected_head or head_bias.shape != (expected_head[0],):
            raise ValueError(
                f"head shapes are {head_weight.shape}/{head_bias.shape}, "
                f"expected {expected_head}/{(expected_head[0],)}"
            )
        self.head_weight = head_weight.copy()
        self.head_bias = head_bias.copy()

    @property
    def class_labels(self) -> tuple[str, ...]:
        return self.spec.class_labels

    @staticmethod
    def _conv1d(
        values: np.ndarray, weight: np.ndarray, bias: np.ndarray, padding: int
    ) -> np.ndarray:
        padded = np.pad(values, ((0, 0), (0, 0), (padding, padding)))
        windows = np.lib.stride_tricks.sliding_window_view(
            padded, weight.shape[-1], axis=2
        )
        output = np.einsum("bclk,ock->bol", windows, weight, optimize=True)
        return output + bias[None, :, None]

    def _pool_bins(
        self, values: np.ndarray, valid: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        bins = self.spec.input_bins
        batch = values.shape[0]
        pooled_values = np.zeros((batch, bins), dtype=np.float64)
        pooled_count = np.zeros((batch, bins), dtype=np.float64)
        for row in range(batch):
            length = int(values.shape[1])
            if length == 0:
                continue
            row_valid = valid[row]
            row_values = values[row]
            valid_indices = np.flatnonzero(row_valid)
            if valid_indices.size == 0:
                continue
            bin_indices = (valid_indices * bins) // length
            pooled_count[row] = np.bincount(
                bin_indices, minlength=bins
            ).astype(np.float64)
            pooled_values[row] = np.bincount(
                bin_indices, weights=row_values[valid_indices], minlength=bins
            )
        populated = pooled_count > 0
        pooled_values[populated] /= pooled_count[populated]
        return pooled_values, pooled_count

    def _prepare_array(
        self, values: np.ndarray, valid: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        values = np.asarray(values, dtype=np.float64)
        valid = np.asarray(valid, dtype=np.float64)
        counts = np.maximum(valid.sum(axis=1, keepdims=True), 1.0)
        mean = (values * valid).sum(axis=1, keepdims=True) / counts
        centered = (values - mean) * valid
        variance = (centered * centered).sum(axis=1, keepdims=True) / counts
        normalized = centered / np.sqrt(variance + self.spec.epsilon)

        bin_values, bin_count = self._pool_bins(normalized, valid)
        return bin_values, bin_count

    def prepare_observations(
        self, observations: Sequence[Observation]
    ) -> tuple[np.ndarray, np.ndarray]:
        """Create per-record model inputs before any batch is formed.

        Pooling uses each record's own sequence length, never the longest
        record in a micro-batch or in the whole-corpus pass.
        """

        bins = self.spec.input_bins
        max_length = max(
            (int(observation.values.size) for observation in observations),
            default=0,
        )
        if max_length <= bins * 255:
            count_dtype = np.uint8
        elif max_length <= bins * 65535:
            count_dtype = np.uint16
        else:
            count_dtype = np.int32
        bin_values = np.zeros(
            (len(observations), bins), dtype=np.float32
        )
        bin_counts = np.zeros(
            (len(observations), bins), dtype=count_dtype
        )
        groups: dict[int, list[int]] = defaultdict(list)
        for index, observation in enumerate(observations):
            groups[int(observation.values.size)].append(index)

        block_size = 256
        for length, indices in groups.items():
            if length == 0:
                continue
            if length >= bins and length % bins == 0:
                step = length // bins
                for start in range(0, len(indices), block_size):
                    block_indices = indices[start : start + block_size]
                    values = np.stack(
                        [
                            np.asarray(observations[index].values, dtype=np.float64)
                            for index in block_indices
                        ]
                    )
                    valid = np.stack(
                        [
                            observations[index].valid_mask.astype(
                                np.float64, copy=False
                            )
                            for index in block_indices
                        ]
                    )
                    count = np.maximum(valid.sum(axis=1, keepdims=True), 1.0)
                    mean = (values * valid).sum(axis=1, keepdims=True) / count
                    centered = (values - mean) * valid
                    variance = (centered * centered).sum(
                        axis=1, keepdims=True
                    ) / count
                    normalized = centered / np.sqrt(
                        variance + self.spec.epsilon
                    )
                    grouped_values = normalized.reshape(-1, bins, step).sum(axis=2)
                    grouped_counts = valid.reshape(-1, bins, step).sum(axis=2)
                    populated = grouped_counts > 0
                    grouped_values[populated] /= grouped_counts[populated]
                    destination = np.asarray(block_indices, dtype=np.int64)
                    bin_values[destination] = grouped_values
                    bin_counts[destination] = grouped_counts.astype(count_dtype)
                continue

            for index in indices:
                observation = observations[index]
                values = np.asarray(observation.values, dtype=np.float64)[None, :]
                valid = observation.valid_mask.astype(np.float64, copy=False)[
                    None, :
                ]
                prepared_values, prepared_counts = self._prepare_array(
                    values, valid
                )
                bin_values[index] = prepared_values[0]
                bin_counts[index] = prepared_counts[0].astype(count_dtype)
        return bin_values, bin_counts

    def predict_prepared(
        self, bin_values: np.ndarray, bin_counts: np.ndarray
    ) -> np.ndarray:
        if len(bin_values) == 0:
            return np.zeros((0, len(self.class_labels)), dtype=np.float64)
        bin_values = np.asarray(bin_values, dtype=np.float64)
        bin_count = np.asarray(bin_counts, dtype=np.float64)
        hidden = bin_values[:, None, :]
        for weight, bias, padding in self.weights:
            hidden = _relu(self._conv1d(hidden, weight, bias, padding))

        logits = self._conv1d(
            hidden, self.head_weight, self.head_bias, 0
        ).transpose(0, 2, 1)
        empty = bin_count <= 0
        logits[empty] = -1.0e30
        bin_probabilities = _softmax(logits)

        weight_sum = np.maximum(bin_count.sum(axis=1, keepdims=True), 1e-300)
        record_probabilities = (
            bin_probabilities * bin_count[:, :, None]
        ).sum(axis=1) / weight_sum

        floor = self.spec.probability_floor
        record_probabilities = np.maximum(record_probabilities, floor)
        record_probabilities /= record_probabilities.sum(axis=1, keepdims=True)
        # Batch/whole reductions differ at the last few floating-point bits.
        # A deterministic output lattice makes identity, probability and weighted
        # summaries invariant when the corpus is reordered.
        scale = int(10**self.spec.probability_decimals)
        units = np.rint(record_probabilities * scale).astype(np.int64)
        minimum_unit = max(1, int(round(floor * scale)))
        units = np.maximum(units, minimum_unit)
        adjustment = scale - units.sum(axis=1)
        largest = np.argmax(units, axis=1)
        units[np.arange(units.shape[0]), largest] += adjustment
        record_probabilities = units.astype(np.float64) / float(scale)
        return record_probabilities

    def predict_probabilities(
        self, observations: Sequence[Observation]
    ) -> np.ndarray:
        if not observations:
            return np.zeros((0, len(self.class_labels)), dtype=np.float64)
        bin_values, bin_counts = self.prepare_observations(observations)
        return self.predict_prepared(bin_values, bin_counts)
