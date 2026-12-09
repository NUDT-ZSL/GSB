"""Small deterministic PyTorch flight-segment discriminator."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterable

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from .features import build_feature_set
from .types import FeatureSet, InputError, SegmentRecord, canonical_float


class FlightSegmentClassifier(nn.Module):
    """Two-class sparse-position linear discriminator.

    The input row is the masked sparse-feature aggregate. The model is intentionally
    small (2 x feature_dim + 2 scalars); the important contract is exact sparse
    gradient accounting rather than model capacity.
    """

    def __init__(self, feature_dim: int, seed: int) -> None:
        super().__init__()
        if feature_dim <= 0:
            raise InputError("feature_dim must be positive")
        rng = np.random.default_rng(seed)
        initial_weight = rng.normal(0.0, 0.01, size=(2, feature_dim)).astype(np.float64)
        self.weight = nn.Parameter(torch.from_numpy(initial_weight))
        self.bias = nn.Parameter(torch.zeros(2, dtype=torch.float64))

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        return features @ self.weight.transpose(0, 1) + self.bias

    def state_arrays(self) -> dict[str, np.ndarray]:
        return {
            "weight": self.weight.detach().cpu().numpy().copy(),
            "bias": self.bias.detach().cpu().numpy().copy(),
        }


def initialize_model(feature_dim: int, seed: int) -> FlightSegmentClassifier:
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    return FlightSegmentClassifier(feature_dim, seed)


def model_digest(model: FlightSegmentClassifier) -> str:
    digest = hashlib.sha256()
    for name, array in model.state_arrays().items():
        digest.update(name.encode("ascii"))
        digest.update(array.astype("<f8", copy=False).tobytes())
    return digest.hexdigest()


def segment_logits_and_dz(
    model: FlightSegmentClassifier,
    feature_row: np.ndarray,
    label: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute one segment's logits and cross-entropy derivative.

    The per-segment forward keeps independent accounting bit-stable regardless
    of how segment rows are grouped into partitions.
    """

    row_tensor = torch.from_numpy(feature_row.reshape(1, -1))
    with torch.no_grad():
        logits_tensor = model(row_tensor)[0]
    logits = logits_tensor.cpu().numpy().copy()
    shifted = logits - np.max(logits)
    probabilities = np.exp(shifted)
    probabilities /= np.sum(probabilities)
    target = np.zeros(2, dtype=np.float64)
    target[label] = 1.0
    dz = probabilities - target
    return logits, dz


@dataclass
class GradientFragment:
    segment_id: str
    segment_index: int
    partition_id: int
    window_id: str
    feature_positions: np.ndarray
    class_positions: np.ndarray
    values: np.ndarray
    bias_value: np.ndarray
    checksum: str

    @property
    def sparse_entry_count(self) -> int:
        return int(self.feature_positions.size)

    def digest_payload(self) -> bytes:
        return b"".join(
            (
                self.segment_id.encode("utf-8"),
                self.feature_positions.astype("<i8", copy=False).tobytes(),
                self.class_positions.astype("<i1", copy=False).tobytes(),
                self.values.astype("<f8", copy=False).tobytes(),
                self.bias_value.astype("<f8", copy=False).tobytes(),
            )
        )


def make_gradient_fragment(
    model: FlightSegmentClassifier,
    features: FeatureSet,
    index: int,
    *,
    partition_id: int,
    window_id: str,
    total_segment_count: int,
) -> GradientFragment:
    if total_segment_count <= 0:
        raise InputError("total_segment_count must be positive")
    segment_id = features.segment_ids[index]
    row = features.matrix[index]
    label = int(features.labels[index])
    _logits, dz = segment_logits_and_dz(model, row, label)
    positions = np.flatnonzero(features.touched[index])
    feature_values = row[positions]
    values = np.outer(dz, feature_values) / float(total_segment_count)
    bias_value = dz / float(total_segment_count)
    class_positions = np.repeat(np.arange(2, dtype=np.int8), positions.size)
    canonical_values = values.reshape(-1).astype(np.float64, copy=False)
    digest = hashlib.sha256()
    digest.update(segment_id.encode("utf-8"))
    digest.update(positions.astype("<i8", copy=False).tobytes())
    digest.update(class_positions.astype("<i1", copy=False).tobytes())
    digest.update(canonical_values.astype("<f8", copy=False).tobytes())
    digest.update(bias_value.astype("<f8", copy=False).tobytes())
    return GradientFragment(
        segment_id=segment_id,
        segment_index=index,
        partition_id=partition_id,
        window_id=window_id,
        feature_positions=positions.astype(np.int64, copy=False),
        class_positions=class_positions,
        values=values,
        bias_value=bias_value,
        checksum=digest.hexdigest(),
    )


@dataclass
class MergedGradient:
    weight: np.ndarray
    bias: np.ndarray
    touched_features: np.ndarray
    nonzero_features: np.ndarray
    nonzero_class_positions: np.ndarray
    nonzero_values: np.ndarray
    fragment_count: int
    sparse_fragment_entries: int
    partition_digests: dict[str, str]
    partition_gradient_max_abs: np.ndarray

    def digest(self) -> str:
        digest = hashlib.sha256()
        digest.update(self.weight.astype("<f8", copy=False).tobytes())
        digest.update(self.bias.astype("<f8", copy=False).tobytes())
        return digest.hexdigest()


def merge_gradient_fragments(
    fragments: Iterable[GradientFragment],
    *,
    feature_dim: int,
    canonical_segment_order: list[str],
) -> MergedGradient:
    """Merge normalized per-segment fragments in stable segment-key order."""

    fragments = list(fragments)
    expected = set(canonical_segment_order)
    seen_segments = [fragment.segment_id for fragment in fragments]
    if len(seen_segments) != len(set(seen_segments)):
        raise InputError("a segment contributed more than once to the gradient merge")
    if set(seen_segments) != expected:
        missing = sorted(expected - set(seen_segments))
        extra = sorted(set(seen_segments) - expected)
        raise InputError(f"gradient merge segment-set mismatch: missing={missing[:4]} extra={extra[:4]}")

    order = {segment_id: index for index, segment_id in enumerate(canonical_segment_order)}
    fragments.sort(key=lambda fragment: order[fragment.segment_id])
    weight = np.zeros((2, feature_dim), dtype=np.float64)
    bias = np.zeros(2, dtype=np.float64)
    touched_features = np.zeros(feature_dim, dtype=bool)
    partition_totals: dict[int, np.ndarray] = {}
    partition_digests: dict[str, str] = {}
    partition_counts: dict[int, int] = {}

    for fragment in fragments:
        expected_digest = hashlib.sha256(fragment.digest_payload()).hexdigest()
        if expected_digest != fragment.checksum:
            raise InputError(f"gradient fragment checksum mismatch for segment {fragment.segment_id}")
        positions = fragment.feature_positions
        if positions.size:
            weight[:, positions] += fragment.values
            touched_features[positions] = True
        bias += fragment.bias_value

        partition_id = fragment.partition_id
        if partition_id not in partition_totals:
            partition_totals[partition_id] = np.zeros(2 * feature_dim + 2, dtype=np.float64)
            partition_counts[partition_id] = 0
        local = partition_totals[partition_id]
        if positions.size:
            local_positions = np.concatenate(
                (positions, positions + feature_dim)
            )
            local_values = np.concatenate(
                (fragment.values[0], fragment.values[1])
            )
            local[local_positions] += local_values
        local[2 * feature_dim :] += fragment.bias_value
        partition_counts[partition_id] += 1

    for partition_id in sorted(partition_totals):
        digest = hashlib.sha256()
        digest.update(partition_totals[partition_id].astype("<f8", copy=False).tobytes())
        partition_digests[str(partition_id)] = digest.hexdigest()

    nonzero_class_positions: list[int] = []
    nonzero_features: list[int] = []
    nonzero_values: list[float] = []
    for class_id in range(2):
        finite_positions = np.flatnonzero(touched_features)
        for feature in finite_positions.tolist():
            value = weight[class_id, feature]
            if value != 0.0:
                nonzero_class_positions.append(class_id)
                nonzero_features.append(feature)
                nonzero_values.append(canonical_float(value))
    partition_max_abs = np.asarray(
        [float(np.max(np.abs(partition_totals[key]), initial=0.0)) for key in sorted(partition_totals)],
        dtype=np.float64,
    )
    return MergedGradient(
        weight=weight,
        bias=bias,
        touched_features=np.flatnonzero(touched_features),
        nonzero_features=np.asarray(nonzero_features, dtype=np.int64),
        nonzero_class_positions=np.asarray(nonzero_class_positions, dtype=np.int8),
        nonzero_values=np.asarray(nonzero_values, dtype=np.float64),
        fragment_count=len(fragments),
        sparse_fragment_entries=sum(fragment.sparse_entry_count for fragment in fragments),
        partition_digests=partition_digests,
        partition_gradient_max_abs=partition_max_abs,
    )


def apply_gradient_step(
    model: FlightSegmentClassifier,
    gradient: MergedGradient,
    learning_rate: float,
) -> dict[str, np.ndarray]:
    for parameter in model.parameters():
        parameter.grad = None
    model.weight.grad = torch.from_numpy(gradient.weight.copy())
    model.bias.grad = torch.from_numpy(gradient.bias.copy())
    optimizer = torch.optim.SGD(model.parameters(), lr=learning_rate)
    before_weight = model.weight.detach().cpu().numpy().copy()
    before_bias = model.bias.detach().cpu().numpy().copy()
    optimizer.step()
    after = model.state_arrays()
    return {
        "weight": after["weight"] - before_weight,
        "bias": after["bias"] - before_bias,
    }


def predict_feature_set(model: FlightSegmentClassifier, features: FeatureSet) -> dict[str, np.ndarray]:
    features_tensor = torch.from_numpy(features.matrix)
    with torch.no_grad():
        logits_tensor = model(features_tensor)
        probabilities_tensor = torch.softmax(logits_tensor, dim=1)
    logits = logits_tensor.cpu().numpy().copy()
    probabilities = probabilities_tensor.cpu().numpy().copy()
    decisions = np.argmax(probabilities, axis=1).astype(np.int64)
    losses = -np.log(np.maximum(probabilities[np.arange(len(probabilities)), features.labels], 1e-300))
    return {
        "logits": logits,
        "probabilities": probabilities,
        "decisions": decisions,
        "losses": losses,
    }


def autograd_reference_gradient(
    model: FlightSegmentClassifier,
    features: FeatureSet,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Autograd cross-check for the independent sparse-position merge."""

    model.zero_grad(set_to_none=True)
    x = torch.from_numpy(features.matrix)
    y = torch.from_numpy(features.labels)
    logits = model(x)
    loss = F.cross_entropy(logits, y, reduction="mean")
    loss.backward()
    weight = model.weight.grad.detach().cpu().numpy().copy()  # type: ignore[union-attr]
    bias = model.bias.grad.detach().cpu().numpy().copy()  # type: ignore[union-attr]
    return weight, bias, float(loss.detach().cpu().item())


def build_features(records: list[SegmentRecord], feature_dim: int) -> FeatureSet:
    return build_feature_set(records, feature_dim)

