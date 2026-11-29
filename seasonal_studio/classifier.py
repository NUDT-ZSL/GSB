from __future__ import annotations

import math
from datetime import date
from typing import Any, Iterable

import numpy as np

from .constants import CLASSIFIER_VERSION, TIER_ORDER
from .models import AssetAnnotation, Classification
from .utils import round_number

MONTH_TIER = {
    3: "spring",
    4: "spring",
    5: "spring",
    6: "summer",
    7: "summer",
    8: "summer",
    9: "autumn",
    10: "autumn",
    11: "autumn",
    12: "winter",
    1: "winter",
    2: "winter",
}

TIME_OF_DAY = {
    "dawn": 0.15,
    "morning": 0.30,
    "noon": 0.50,
    "afternoon": 0.68,
    "dusk": 0.85,
    "night": 1.00,
}

FEATURE_WEIGHTS = {
    "rgb_mean_r_mean": 1.25,
    "rgb_mean_g_mean": 1.40,
    "rgb_mean_b_mean": 0.85,
    "rgb_std_r_mean": 0.70,
    "rgb_std_g_mean": 0.70,
    "rgb_std_b_mean": 0.55,
    "rgb_skew_r_mean": 0.35,
    "rgb_skew_g_mean": 0.35,
    "rgb_skew_b_mean": 0.30,
    "saturation_mean_mean": 1.25,
    "brightness_mean_mean": 0.80,
    "brightness_std_mean": 0.55,
    "gradient_mean_mean": 0.75,
    "gradient_energy_mean": 0.55,
    "edge_density_mean": 0.70,
    "luminance_entropy_mean": 0.50,
    "green_ratio_mean": 1.65,
    "warm_ratio_mean": 1.55,
    "yellow_ratio_mean": 1.10,
    "brown_ratio_mean": 1.25,
    "white_ratio_mean": 1.45,
    "cool_ratio_mean": 1.55,
    "contrast_mean": 0.55,
    "metadata_month_sin": 0.90,
    "metadata_month_cos": 0.90,
    "metadata_time_of_day": 0.20,
}


def _parse_capture_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _month_encoding(capture_date: str) -> tuple[float, float]:
    parsed = _parse_capture_date(capture_date)
    if parsed is None:
        return 0.0, 0.0
    angle = 2.0 * math.pi * (parsed.month - 1) / 12.0
    return round_number(math.sin(angle)), round_number(math.cos(angle))


def _time_encoding(time_slot: str) -> float:
    normalized = " ".join(str(time_slot).strip().lower().split())
    return TIME_OF_DAY.get(normalized, 0.5)


def augmented_features(
    summary: dict[str, float], annotation: AssetAnnotation
) -> dict[str, float]:
    result = dict(summary)
    month_sin, month_cos = _month_encoding(annotation.capture_date)
    result["metadata_month_sin"] = month_sin
    result["metadata_month_cos"] = month_cos
    result["metadata_time_of_day"] = _time_encoding(annotation.time_slot)
    parsed = _parse_capture_date(annotation.capture_date)
    result["metadata_day_of_year"] = (
        round_number(float(parsed.timetuple().tm_yday) / 366.0) if parsed else 0.0
    )
    return result


def _feature_vector(features: dict[str, float]) -> np.ndarray:
    return np.asarray(
        [float(features.get(name, 0.0)) for name in FEATURE_WEIGHTS],
        dtype=np.float64,
    )


def _rule_scores(features: dict[str, float]) -> dict[str, float]:
    green = float(features.get("green_ratio_mean", 0.0))
    warm = float(features.get("warm_ratio_mean", 0.0))
    yellow = float(features.get("yellow_ratio_mean", 0.0))
    brown = float(features.get("brown_ratio_mean", 0.0))
    white = float(features.get("white_ratio_mean", 0.0))
    cool = float(features.get("cool_ratio_mean", 0.0))
    saturation = float(features.get("saturation_mean_mean", 0.0))
    brightness = float(features.get("brightness_mean_mean", 0.0))
    contrast = float(features.get("contrast_mean", 0.0))
    texture = float(features.get("edge_density_mean", 0.0))
    spring = 1.30 * green + 0.75 * yellow + 0.25 * saturation + 0.15 * (1.0 - brown)
    summer = 1.15 * green + 0.55 * saturation + 0.20 * brightness + 0.20 * texture
    autumn = 1.45 * warm + 0.90 * brown + 0.35 * yellow + 0.20 * contrast - 0.25 * green
    winter = 1.30 * white + 1.10 * cool + 0.35 * (1.0 - saturation) + 0.20 * brightness
    return {
        "spring": round_number(spring),
        "summer": round_number(summer),
        "autumn": round_number(autumn),
        "winter": round_number(winter),
    }


class SeasonalClassifier:
    def __init__(
        self,
        training: Iterable[tuple[AssetAnnotation, dict[str, float]]],
        tier_order: tuple[str, ...] = TIER_ORDER,
    ) -> None:
        self.training = sorted(
            [
                (annotation, augmented_features(features, annotation))
                for annotation, features in training
            ],
            key=lambda item: item[0].asset_id,
        )
        labels = {annotation.annotated_tier for annotation, _ in self.training}
        extras = sorted(labels.difference(tier_order))
        self.tier_order = (
            tuple(tier for tier in tier_order if tier in labels or not labels)
            + tuple(extras)
        )
        self.class_vectors: dict[str, list[np.ndarray]] = {tier: [] for tier in self.tier_order}
        for annotation, features in self.training:
            if annotation.annotated_tier in self.class_vectors:
                self.class_vectors[annotation.annotated_tier].append(_feature_vector(features))

        vector_matrix = np.asarray([_feature_vector(features) for _, features in self.training])
        if len(vector_matrix):
            global_scale = vector_matrix.std(axis=0)
        else:
            global_scale = np.ones(len(FEATURE_WEIGHTS), dtype=np.float64)
        self.scale = np.maximum(global_scale, 0.035)

        self.centroids: dict[str, np.ndarray] = {}
        for tier in self.tier_order:
            vectors = self.class_vectors.get(tier, [])
            if vectors:
                self.centroids[tier] = np.mean(np.vstack(vectors), axis=0)
        self.training_digest = sorted(
            (
                annotation.asset_id,
                annotation.annotated_tier,
                round_number(annotation.quality),
            )
            for annotation, _ in self.training
        )

    def _class_score(
        self,
        tier: str,
        features: dict[str, float],
        exclude_asset_id: str | None = None,
    ) -> float:
        vector = _feature_vector(features)
        vectors = [
            _feature_vector(candidate_features)
            for annotation, candidate_features in self.training
            if annotation.annotated_tier == tier and annotation.asset_id != exclude_asset_id
        ]
        centroid_similarity = 0.0
        if vectors:
            centroid = np.mean(np.vstack(vectors), axis=0)
            distance = float(np.mean(((vector - centroid) / self.scale) ** 2))
            centroid_similarity = math.exp(-0.5 * distance)

        month_sin = float(features.get("metadata_month_sin", 0.0))
        month_cos = float(features.get("metadata_month_cos", 0.0))
        date_score = 0.0
        if month_sin != 0.0 or month_cos != 0.0:
            month = int(round((math.atan2(month_sin, month_cos) / (2.0 * math.pi)) * 12.0 + 1.0))
            month = ((month - 1) % 12) + 1
            date_score = 1.0 if MONTH_TIER.get(month) == tier else 0.0
        rule = _rule_scores(features).get(tier, 0.0)
        return round_number(1.55 * centroid_similarity + 0.85 * date_score + 0.34 * rule)

    def _scores(
        self, features: dict[str, float], exclude_asset_id: str | None = None
    ) -> dict[str, float]:
        return {
            tier: self._class_score(tier, features, exclude_asset_id=exclude_asset_id)
            for tier in self.tier_order
        }

    @staticmethod
    def _confidence(scores: dict[str, float]) -> float:
        values = np.asarray([scores[tier] for tier in sorted(scores)], dtype=np.float64)
        values = values / 0.42
        values = values - values.max()
        probabilities = np.exp(values)
        probabilities = probabilities / probabilities.sum()
        return round_number(float(probabilities.max()))

    def predict(
        self, annotation: AssetAnnotation, feature_summary: dict[str, float]
    ) -> Classification:
        features = augmented_features(feature_summary, annotation)
        scores = self._scores(features)
        predicted_tier = max(
            self.tier_order,
            key=lambda tier: (scores[tier], -self.tier_order.index(tier)),
        )
        confidence = self._confidence(scores)
        return Classification(
            asset_id=annotation.asset_id,
            predicted_tier=predicted_tier,
            confidence=confidence,
            scores=scores,
            features=features,
            annotated_tier=annotation.annotated_tier,
            label_match=predicted_tier == annotation.annotated_tier,
            classifier_version=CLASSIFIER_VERSION,
        )

    def leave_one_out_accuracy(self) -> dict[str, float | int]:
        matches = 0
        total = 0
        for annotation, features in self.training:
            if annotation.annotated_tier not in self.tier_order:
                continue
            scores = self._scores(features, exclude_asset_id=annotation.asset_id)
            predicted = max(
                self.tier_order,
                key=lambda tier: (scores[tier], -self.tier_order.index(tier)),
            )
            matches += int(predicted == annotation.annotated_tier)
            total += 1
        return {
            "correct": matches,
            "total": total,
            "accuracy": round_number(matches / total if total else 0.0),
        }

    def model_summary(self) -> dict[str, Any]:
        centroids = {}
        for tier in self.tier_order:
            centroid = self.centroids.get(tier)
            if centroid is None:
                continue
            centroids[tier] = {
                name: round_number(float(value))
                for name, value in zip(FEATURE_WEIGHTS, centroid)
            }
        return {
            "classifier_version": CLASSIFIER_VERSION,
            "tier_order": list(self.tier_order),
            "feature_weights": FEATURE_WEIGHTS,
            "class_centroids": centroids,
            "training_assets": self.training_digest,
            "leave_one_out": self.leave_one_out_accuracy(),
            "deterministic": True,
        }


def classify_assets(
    annotations: Iterable[AssetAnnotation],
    features_by_asset: dict[str, dict[str, float]],
    tier_order: tuple[str, ...] = TIER_ORDER,
) -> tuple[dict[str, Classification], dict[str, Any]]:
    ordered = sorted(annotations, key=lambda item: item.asset_id)
    training = [
        (annotation, features_by_asset[annotation.asset_id])
        for annotation in ordered
        if annotation.asset_id in features_by_asset
    ]
    classifier = SeasonalClassifier(training, tier_order=tier_order)
    results: dict[str, Classification] = {}
    for annotation, features in training:
        results[annotation.asset_id] = classifier.predict(annotation, features)
    return results, classifier.model_summary()
