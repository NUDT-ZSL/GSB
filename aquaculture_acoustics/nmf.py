from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class NMFResult:
    feed_mel: np.ndarray
    equipment_mel: np.ndarray
    feed_mask: np.ndarray
    equipment_ratio: np.ndarray
    feed_bases: np.ndarray
    equipment_bases: np.ndarray
    iterations: int


def _normalize_columns(matrix: np.ndarray, floor: float) -> np.ndarray:
    norms = np.sqrt(np.sum(matrix * matrix, axis=0, keepdims=True))
    return matrix / np.maximum(norms, floor)


def _multiplicative_nmf(
    observation: np.ndarray,
    rank: int,
    iterations: int,
    floor: float,
) -> tuple[np.ndarray, np.ndarray]:
    freq_bins, frames = observation.shape
    rank = max(1, min(rank, freq_bins, max(1, frames)))
    if frames == 0:
        return np.zeros((freq_bins, rank)), np.zeros((rank, 0))
    scale = max(float(observation.max()), 1e-18)
    matrix = observation / scale
    rng = np.random.default_rng(1729 + rank + freq_bins)
    bases = rng.random((freq_bins, rank)) + 0.1
    activations = rng.random((rank, frames)) + 0.1
    bases = _normalize_columns(bases, floor)
    eps = max(floor, scale * 1e-12)
    for _ in range(max(1, iterations)):
        activations *= (bases.T @ matrix) / (
            bases.T @ bases @ activations + eps
        )
        bases *= (matrix @ activations.T) / (
            bases @ activations @ activations.T + eps
        )
        bases = _normalize_columns(bases, floor)
    return bases, activations


def learn_bases(
    reference_mel: np.ndarray,
    rank: int,
    iterations: int,
    floor: float,
) -> np.ndarray:
    """Learn a nonnegative spectral basis from reference mel-power frames."""
    reference = np.asarray(reference_mel, dtype=np.float64)
    if reference.ndim != 2 or reference.shape[1] == 0:
        return np.zeros((reference.shape[0], 1), dtype=np.float64)
    reference = np.maximum(reference, 0.0)
    nonzero = reference.sum(axis=0) > 1e-20
    if not np.any(nonzero):
        return np.full((reference.shape[0], 1), 1.0 / np.sqrt(reference.shape[0]))
    bases, _ = _multiplicative_nmf(
        reference[:, nonzero],
        rank=rank,
        iterations=max(10, iterations // 2),
        floor=floor,
    )
    return _normalize_columns(bases, floor)


def build_equipment_bases(
    reference_sets: dict[str, list[np.ndarray]],
    rank_per_device: int,
    iterations: int,
    floor: float,
) -> tuple[np.ndarray, dict[str, int]]:
    columns: list[np.ndarray] = []
    counts: dict[str, int] = {}
    for device, references in reference_sets.items():
        valid = [ref for ref in references if ref.size and ref.shape[1] > 0]
        if not valid:
            continue
        combined = np.concatenate(valid, axis=1)
        bases = learn_bases(combined, rank_per_device, iterations, floor)
        columns.append(bases)
        counts[device] = int(bases.shape[1])
    if not columns:
        return np.zeros((0, 0), dtype=np.float64), counts
    return np.concatenate(columns, axis=1), counts


def _feeding_initialization(
    observation: np.ndarray,
    flatness: np.ndarray,
    rank: int,
    iterations: int,
    floor: float,
) -> np.ndarray:
    frames = observation.shape[1]
    if frames == 0:
        return np.zeros((observation.shape[0], rank))
    order = np.argsort(flatness)[::-1]
    take = max(rank, min(frames, max(8, frames // 5)))
    selected = observation[:, order[:take]]
    if selected.sum() <= 1e-20:
        selected = observation
    bases, _ = _multiplicative_nmf(
        selected, rank=rank, iterations=max(12, iterations // 3), floor=floor
    )
    return bases


def separate_equipment(
    observation_mel: np.ndarray,
    spectral_flatness: np.ndarray,
    equipment_bases: np.ndarray,
    feed_components: int,
    iterations: int,
    update_floor: float,
) -> NMFResult:
    """Semi-supervised NMF with fixed equipment bases and free feeding bases."""
    observation = np.maximum(np.asarray(observation_mel, dtype=np.float64), 0.0)
    freq_bins, frames = observation.shape
    scale = max(float(observation.max()), 1e-18)
    matrix = observation / scale
    eps = max(update_floor, scale * 1e-12)
    feed_rank = max(1, min(feed_components, freq_bins))

    if equipment_bases.size == 0:
        fixed = np.zeros((freq_bins, 0), dtype=np.float64)
    else:
        fixed = np.maximum(equipment_bases, 0.0)
        if fixed.shape[0] != freq_bins:
            raise ValueError("设备谱基的梅尔频点数与观测不一致")
        fixed = _normalize_columns(fixed, eps)
    free = _feeding_initialization(
        matrix, np.asarray(spectral_flatness), feed_rank, iterations, eps
    )
    free = _normalize_columns(free, eps)
    bases = np.concatenate([fixed, free], axis=1)
    rank = bases.shape[1]
    if rank == 0:
        feed_mel = np.zeros_like(observation)
        return NMFResult(
            feed_mel=feed_mel,
            equipment_mel=observation.copy(),
            feed_mask=np.zeros_like(observation),
            equipment_ratio=np.ones(frames),
            feed_bases=np.zeros((freq_bins, 0)),
            equipment_bases=fixed,
            iterations=0,
        )

    column_energy = np.sum(bases, axis=0, keepdims=True).T
    activations = np.maximum(
        (bases.T @ matrix) / np.maximum(column_energy, eps), eps
    )
    fixed_count = fixed.shape[1]
    for _ in range(max(1, iterations)):
        activations *= (bases.T @ matrix) / (
            bases.T @ bases @ activations + eps
        )
        if feed_rank:
            free_new = free * (
                matrix @ activations[fixed_count:].T
            ) / (
                (bases @ activations) @ activations[fixed_count:].T + eps
            )
            free = _normalize_columns(np.maximum(free_new, eps), eps)
            bases[:, fixed_count:] = free

    if fixed_count:
        equipment_mel = fixed @ activations[:fixed_count]
    else:
        equipment_mel = np.zeros_like(observation)
    feed_mel = free @ activations[fixed_count:]
    total = equipment_mel + feed_mel + eps
    feed_mask = feed_mel / total
    equipment_ratio = equipment_mel.sum(axis=0) / np.maximum(
        total.sum(axis=0), eps
    )
    return NMFResult(
        feed_mel=np.maximum(feed_mel, 0.0),
        equipment_mel=np.maximum(equipment_mel, 0.0),
        feed_mask=feed_mask,
        equipment_ratio=equipment_ratio,
        feed_bases=free,
        equipment_bases=fixed,
        iterations=int(iterations),
    )


def low_energy_reference(
    observation_mel: np.ndarray,
    frame_energy_db: np.ndarray,
    quantile: float = 0.2,
) -> np.ndarray:
    if observation_mel.shape[1] == 0:
        return observation_mel.copy()
    threshold = float(np.quantile(frame_energy_db, quantile))
    selected = observation_mel[:, frame_energy_db <= threshold]
    if selected.shape[1] == 0:
        selected = observation_mel
    return selected
