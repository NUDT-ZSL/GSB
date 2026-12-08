from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import DatasetSpec, SequenceProfile


@dataclass
class ElevatorDataset:
    profile: SequenceProfile
    spec: DatasetSpec
    sample_ids: np.ndarray
    device_ids: np.ndarray
    site_ids: np.ndarray
    alert_levels: np.ndarray
    lengths: np.ndarray
    pad_lengths: np.ndarray
    tokens: np.ndarray
    labels: np.ndarray
    conv_filters: np.ndarray
    device_index: dict[str, int]
    site_index: dict[str, int]

    @property
    def sample_count(self) -> int:
        return int(self.sample_ids.shape[0])

    @property
    def max_length(self) -> int:
        return int(self.tokens.shape[1])

    @property
    def feature_dim(self) -> int:
        return 10 + 2 * int(self.conv_filters.shape[0])

    def metadata_fingerprint(self) -> str:
        digest = hashlib.sha256()
        for array in (
            self.sample_ids,
            self.device_ids,
            self.site_ids,
            self.alert_levels,
            self.lengths,
            self.pad_lengths,
            self.tokens,
            self.labels,
            self.conv_filters,
        ):
            contiguous = np.ascontiguousarray(array)
            digest.update(str(contiguous.shape).encode("ascii"))
            if contiguous.dtype == object:
                digest.update(str(contiguous.dtype).encode("ascii"))
                digest.update(
                    "\x1f".join(str(value) for value in contiguous.reshape(-1).tolist()).encode(
                        "utf-8"
                    )
                )
            else:
                digest.update(str(contiguous.dtype).encode("ascii"))
                digest.update(contiguous.tobytes())
        return digest.hexdigest()

    def summary(self) -> dict[str, Any]:
        actual_padding_ratio = float(np.mean(self.pad_lengths / self.max_length))
        unique_devices = len(set(self.device_ids.tolist()))
        unique_sites = len(set(self.site_ids.tolist()))
        return {
            "profile": self.profile.as_dict(),
            "spec": self.spec.as_dict(),
            "sample_count": self.sample_count,
            "device_count": unique_devices,
            "site_count": unique_sites,
            "max_length": self.max_length,
            "min_observed_length": int(self.lengths.min()),
            "max_observed_length": int(self.lengths.max()),
            "observed_length_ratio": f"1:{int(round(self.max_length / int(self.lengths.min())))}",
            "configured_length_ratio": f"1:{self.profile.max_to_min_ratio}",
            "configured_padding_ratio": self.profile.padding_ratio,
            "actual_padding_ratio": round(actual_padding_ratio, 12),
            "positive_label_count": int(self.labels.sum()),
            "feature_dim": self.feature_dim,
            "metadata_sha256": self.metadata_fingerprint(),
        }

    def rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for i in range(self.sample_count):
            used = int(self.lengths[i])
            token_values = self.tokens[i, :used]
            alert_counts = {
                str(level): int(np.count_nonzero(token_values == level))
                for level in range(1, 5)
            }
            rows.append(
                {
                    "sample_id": str(self.sample_ids[i]),
                    "device_id": str(self.device_ids[i]),
                    "site_id": str(self.site_ids[i]),
                    "sequence_length": used,
                    "padding_length": int(self.pad_lengths[i]),
                    "padding_segment_range": (
                        f"[{used}, {self.max_length})"
                        if int(self.pad_lengths[i])
                        else "[]"
                    ),
                    "padding_value": 0,
                    "alert_level_counts": alert_counts,
                    "alert_level": int(self.alert_levels[i]),
                    "training_label": int(self.labels[i]),
                    "canonical_index": i,
                }
            )
        return rows


def _length_vector(
    rng: np.random.Generator,
    count: int,
    minimum: int,
    maximum: int,
    padding_ratio: float,
) -> np.ndarray:
    target_sum = int(round(count * maximum * (1.0 - padding_ratio)))
    base = np.full(count, minimum, dtype=np.int16)
    room = maximum - minimum
    if count >= 2 and target_sum >= int(base.sum()) + room:
        base[0] = maximum
    remaining = target_sum - int(base.sum())
    if remaining < 0:
        raise ValueError("padding ratio is too high for the configured minimum length")

    weights = 0.15 + rng.random(count)
    allocations = np.zeros(count, dtype=np.int64)
    pending = remaining
    capacity = np.full(count, room, dtype=np.int64)
    if base[0] == maximum:
        capacity[0] = 0
        if count >= 3 and pending <= int(capacity[2:].sum()):
            # Keep one endpoint at the configured minimum so the observed
            # short:long ratio equals the declared ratio.
            capacity[1] = 0
    while pending > 0:
        active = capacity > 0
        if not active.any():
            raise ValueError("padding ratio is too low for the configured maximum length")
        probabilities = np.where(active, weights, 0.0)
        probabilities = probabilities / probabilities.sum()
        draw = rng.multinomial(pending, probabilities)
        draw = np.minimum(draw, capacity)
        allocations += draw
        capacity -= draw
        pending -= int(draw.sum())
        if pending <= 0:
            break
    base += allocations.astype(np.int16)
    return base


def _tokenize(
    rng: np.random.Generator,
    lengths: np.ndarray,
    device_risk: np.ndarray,
    max_length: int,
) -> np.ndarray:
    count = lengths.shape[0]
    tokens = np.zeros((count, max_length), dtype=np.uint8)
    for i in range(count):
        used = int(lengths[i])
        activity = float(np.clip(0.08 + 0.62 * device_risk[i] + rng.normal(0.0, 0.07), 0.03, 0.92))
        positions = rng.random(used) < activity
        if not positions.any():
            positions[int(rng.integers(0, used))] = True
        draw = rng.random(used)
        risk = float(device_risk[i])
        p1 = max(0.22, 0.56 - 0.26 * risk)
        p2 = max(0.18, 0.27 - 0.03 * risk)
        p3 = 0.11 + 0.17 * risk
        p4 = max(0.02, 0.06 + 0.12 * risk)
        total = p1 + p2 + p3 + p4
        p1, p2, p3, p4 = (v / total for v in (p1, p2, p3, p4))
        levels = np.ones(used, dtype=np.uint8)
        levels[draw >= p1] = 2
        levels[draw >= p1 + p2] = 3
        levels[draw >= p1 + p2 + p3] = 4
        tokens[i, :used] = np.where(positions, levels, 0)
    return tokens


def _labels(
    rng: np.random.Generator,
    tokens: np.ndarray,
    lengths: np.ndarray,
    device_risk: np.ndarray,
) -> np.ndarray:
    weighted = tokens.astype(np.float64).sum(axis=1)
    active_rate = np.zeros_like(weighted)
    for i, used in enumerate(lengths):
        active_rate[i] = np.count_nonzero(tokens[i, : int(used)]) / float(used)
    logits = -1.10 + 3.10 * device_risk + 1.25 * active_rate + 0.22 * weighted / lengths
    probabilities = 1.0 / (1.0 + np.exp(-logits))
    labels = (rng.random(tokens.shape[0]) < probabilities).astype(np.int8)
    if labels.sum() < 8 or labels.sum() > labels.shape[0] - 8:
        cutoff = np.quantile(probabilities, 0.55)
        labels = (probabilities >= cutoff).astype(np.int8)
    return labels


def generate_dataset(
    profile: SequenceProfile,
    spec: DatasetSpec | None = None,
) -> ElevatorDataset:
    spec = spec or DatasetSpec()
    if spec.device_count <= 0 or spec.samples_per_device <= 0:
        raise ValueError("device_count and samples_per_device must be positive")

    profile_seed = spec.seed + (17 if profile.name == "baseline" else 73)
    rng = np.random.default_rng(profile_seed)
    device_ordinals = np.repeat(np.arange(spec.device_count), spec.samples_per_device)
    sample_ordinals = np.tile(np.arange(spec.samples_per_device), spec.device_count)
    count = device_ordinals.shape[0]

    device_ids = np.array(
        [f"ELV-{profile.name[:1].upper()}{d + 1:05d}" for d in device_ordinals],
        dtype=object,
    )
    sample_ids = np.array(
        [
            f"SMP-{profile.name[:1].upper()}{d + 1:05d}-{s + 1:02d}"
            for d, s in zip(device_ordinals, sample_ordinals)
        ],
        dtype=object,
    )
    order = np.argsort(sample_ids.astype(str))
    (
        sample_ids,
        device_ids,
        device_ordinals,
        sample_ordinals,
    ) = (
        sample_ids[order],
        device_ids[order],
        device_ordinals[order],
        sample_ordinals[order],
    )

    site_count = 16
    site_map = np.array([f"SITE-{i + 1:02d}" for i in range(site_count)], dtype=object)
    device_sites = rng.integers(0, site_count, size=spec.device_count)
    site_ids = site_map[device_sites[device_ordinals]]
    device_risk_per_device = rng.beta(1.6, 2.4, size=spec.device_count)
    device_risk = device_risk_per_device[device_ordinals]

    lengths = _length_vector(
        rng,
        count,
        profile.min_length,
        profile.max_length,
        profile.padding_ratio,
    )
    tokens = _tokenize(rng, lengths, device_risk, profile.max_length)
    pad_lengths = (profile.max_length - lengths).astype(np.int16)
    alert_levels = np.maximum(tokens.max(axis=1), 1).astype(np.int8)
    labels = _labels(rng, tokens, lengths, device_risk)

    filter_rng = np.random.default_rng(profile_seed + 991)
    conv_filters = filter_rng.integers(
        -2,
        3,
        size=(spec.conv_channels, 1, spec.conv_kernel),
        dtype=np.int16,
    )
    # Avoid an all-zero filter, which would make the workload degenerate.
    conv_filters[0, 0, 0] = 1

    unique_devices = sorted(set(device_ids.tolist()))
    device_index = {device_id: i for i, device_id in enumerate(unique_devices)}
    unique_sites = sorted(set(site_ids.tolist()))
    site_index = {site_id: i for i, site_id in enumerate(unique_sites)}

    return ElevatorDataset(
        profile=profile,
        spec=spec,
        sample_ids=sample_ids,
        device_ids=device_ids,
        site_ids=site_ids,
        alert_levels=alert_levels,
        lengths=lengths,
        pad_lengths=pad_lengths,
        tokens=tokens,
        labels=labels,
        conv_filters=conv_filters,
        device_index=device_index,
        site_index=site_index,
    )


def write_dataset_artifacts(dataset: ElevatorDataset, directory: str) -> dict[str, Any]:
    import os

    os.makedirs(directory, exist_ok=True)
    summary = dataset.summary()
    with open(os.path.join(directory, "dataset_summary.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")

    with open(os.path.join(directory, "dataset_rows.jsonl"), "w", encoding="utf-8") as handle:
        for row in dataset.rows():
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")

    np.savez_compressed(
        os.path.join(directory, "dataset.npz"),
        sample_ids=dataset.sample_ids.astype(str),
        device_ids=dataset.device_ids.astype(str),
        site_ids=dataset.site_ids.astype(str),
        alert_levels=dataset.alert_levels,
        lengths=dataset.lengths,
        pad_lengths=dataset.pad_lengths,
        tokens=dataset.tokens,
        labels=dataset.labels,
        conv_filters=dataset.conv_filters,
    )
    return summary
