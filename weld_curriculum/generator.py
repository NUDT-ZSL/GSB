from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import CLASS_NAMES, FEATURE_NAMES


@dataclass(frozen=True)
class GeneratedSample:
    sample_id: str
    features: tuple[float, ...]
    label: str
    initial_loss: float
    confidence: float
    analytic_difficulty: float


_CENTROIDS = {
    "rust": np.array([0.74, 0.42, 0.12, 0.46, 0.22, 0.62], dtype=np.float64),
    "crack": np.array([0.18, 0.26, 0.78, 0.84, 0.18, 0.48], dtype=np.float64),
    "porosity": np.array([0.16, 0.74, 0.18, 0.34, 0.30, 0.82], dtype=np.float64),
    "no_defect": np.array([0.08, 0.08, 0.08, 0.18, 0.09, 0.18], dtype=np.float64),
}

_HARD_BLENDS = {
    # Each entry intentionally sits near a competing-class decision boundary.
    # The defect label remains the source class, so this creates the small
    # ambiguous cohort that human inspectors must review.
    "rust": np.array([0.45, 0.50, 0.12, 0.35, 0.25, 0.55], dtype=np.float64),
    "crack": np.array([0.18, 0.45, 0.55, 0.30, 0.50, 0.62], dtype=np.float64),
    "porosity": np.array([0.45, 0.55, 0.15, 0.35, 0.25, 0.60], dtype=np.float64),
    "no_defect": np.array([0.45, 0.35, 0.12, 0.35, 0.30, 0.55], dtype=np.float64),
}


def _minmax(values: np.ndarray) -> np.ndarray:
    lo = float(np.min(values))
    hi = float(np.max(values))
    if hi <= lo:
        return np.zeros_like(values, dtype=np.float64)
    return (values - lo) / (hi - lo)


def analytic_difficulty(raw_features: np.ndarray, labels: list[str]) -> np.ndarray:
    """Construct the analytic truth from class-margin, blur and contrast."""

    rows: list[float] = []
    for feature, label in zip(raw_features, labels):
        own_distance = float(np.linalg.norm(feature - _CENTROIDS[label]))
        other_distances = [
            float(np.linalg.norm(feature - centroid))
            for other_label, centroid in _CENTROIDS.items()
            if other_label != label
        ]
        nearest_other = min(other_distances)
        ambiguity = own_distance / (own_distance + nearest_other + 1e-12)
        blur = float(feature[FEATURE_NAMES.index("image_blur")])
        contrast_deficit = 1.0 - float(feature[FEATURE_NAMES.index("edge_contrast")])
        rows.append(0.55 * ambiguity + 0.25 * blur + 0.20 * contrast_deficit)
    return _minmax(np.asarray(rows, dtype=np.float64))


def generate_samples(
    seed: int = 20261201,
    sample_count: int = 240,
) -> list[GeneratedSample]:
    """Generate a deterministic, class-balanced weld sample feature table.

    Difficulty truth is an analytic function of distance to the declared class
    centroids, image blur and edge-contrast deficit.  The recorded initial loss
    and confidence are affine records of the same truth, so an independently
    recomputed weighted difficulty can be checked against it without using
    model probabilities from the training step.
    """

    if sample_count < len(CLASS_NAMES):
        raise ValueError("sample_count must cover every defect class")
    rng = np.random.default_rng(seed)
    per_class = sample_count // len(CLASS_NAMES)
    remainder = sample_count - per_class * len(CLASS_NAMES)
    features: list[np.ndarray] = []
    labels: list[str] = []
    for class_index, label in enumerate(CLASS_NAMES):
        count = per_class + (1 if class_index < remainder else 0)
        noise_scale = np.array([0.075, 0.060, 0.070, 0.070, 0.055, 0.060])
        values = _CENTROIDS[label] + rng.normal(0.0, noise_scale, size=(count, len(FEATURE_NAMES)))
        hard_count = max(1, int(round(count * 0.20)))
        hard_indices = rng.choice(count, size=hard_count, replace=False)
        blend = rng.uniform(0.74, 0.90, size=(hard_count, 1))
        values[hard_indices] = (
            (1.0 - blend) * values[hard_indices]
            + blend * _HARD_BLENDS[label]
            + rng.normal(0.0, 0.030, size=(hard_count, len(FEATURE_NAMES)))
        )
        values = np.clip(values, 0.0, 1.0)
        features.extend(values)
        labels.extend([label] * count)

    x = np.asarray(features, dtype=np.float64)
    truth = analytic_difficulty(x, labels)
    # Keep the truth in the closed interval while preserving a monotone mapping
    # to the recorded loss/confidence pair.
    initial_loss = 0.20 + 1.60 * truth
    confidence = 1.00 - truth

    samples: list[GeneratedSample] = []
    for index in range(sample_count):
        samples.append(
            GeneratedSample(
                sample_id=f"W{index + 1:04d}",
                features=tuple(float(value) for value in x[index]),
                label=labels[index],
                initial_loss=float(initial_loss[index]),
                confidence=float(confidence[index]),
                analytic_difficulty=float(truth[index]),
            )
        )
    return samples


def generator_provenance(seed: int, sample_count: int) -> dict[str, Any]:
    return {
        "generator": "builtin_weld_analytic_generator_v1",
        "seed": seed,
        "sample_count": sample_count,
        "feature_names": list(FEATURE_NAMES),
        "class_names": list(CLASS_NAMES),
        "centroids": {name: centroid.tolist() for name, centroid in _CENTROIDS.items()},
        "hard_blends": {name: value.tolist() for name, value in _HARD_BLENDS.items()},
        "analytic_formula": (
            "minmax(0.55*class_margin_ambiguity + 0.25*image_blur + "
            "0.20*(1-edge_contrast))"
        ),
        "loss_confidence_record_formula": {
            "initial_loss": "0.20 + 1.60*analytic_difficulty",
            "confidence": "1.00 - analytic_difficulty",
        },
        "note": (
            "The generator creates ambiguous feature blends for a deliberately "
            "small hard cohort; no image files or external labels are used."
        ),
    }
