from __future__ import annotations

from dataclasses import dataclass, field
import math
from statistics import NormalDist
from typing import Iterable, Sequence

import numpy as np

from .config import VerificationConfig


@dataclass
class RegistrationItem:
    segment_id: str
    channel: str
    embedding: np.ndarray
    effective_seconds: float = 0.0


@dataclass
class PairwiseEvidence:
    registration_segment_id: str
    registration_channel: str
    raw_similarity: float
    normalized_similarity: float
    channel_match: bool


@dataclass
class ProbeEvidence:
    segment_id: str
    channel: str
    effective_seconds: float
    raw_similarity: float | None
    normalized_score: float | None
    normalization_mean: float | None
    normalization_std: float | None
    normalization_source: str
    pairwise: list[PairwiseEvidence] = field(default_factory=list)
    decision: str = "excluded"
    confidence: float | None = None
    accept_probability: float | None = None
    consistent_with_overall: bool | None = None
    manual_review_required: bool = False


@dataclass
class CalibrationResult:
    threshold: float
    target_far: float
    method: str
    source: str
    impostor_count: int
    target_count: int
    estimated_far: float | None
    score_mean: float | None
    score_std: float | None
    confidence_scale: float


@dataclass
class FusionResult:
    score: float | None
    decision: str
    confidence: float | None
    total_effective_seconds: float
    weighted_margin: float | None


def cosine_similarity(left: np.ndarray, right: np.ndarray) -> float:
    left = np.asarray(left, dtype=np.float64)
    right = np.asarray(right, dtype=np.float64)
    denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
    if denominator <= 1e-12:
        return 0.0
    value = float(np.dot(left, right) / denominator)
    return max(-1.0, min(1.0, value))


def score_probe(
    probe: RegistrationItem,
    registration: Sequence[RegistrationItem],
    config: VerificationConfig | None = None,
) -> ProbeEvidence:
    config = config or VerificationConfig()
    if not registration:
        raise ValueError("registration set is empty")

    raw_pairs: list[PairwiseEvidence] = []
    same_channel_pairs: list[PairwiseEvidence] = []
    for item in registration:
        raw = cosine_similarity(probe.embedding, item.embedding)
        pair = PairwiseEvidence(
            registration_segment_id=item.segment_id,
            registration_channel=item.channel,
            raw_similarity=raw,
            normalized_similarity=raw,
            channel_match=item.channel == probe.channel,
        )
        raw_pairs.append(pair)
        if pair.channel_match:
            same_channel_pairs.append(pair)

    preferred = same_channel_pairs or raw_pairs
    best_pair = max(preferred, key=lambda pair: pair.raw_similarity)
    raw_similarity = best_pair.raw_similarity

    same_channel_registration = [
        item for item in registration if item.channel == probe.channel
    ]
    same_channel_pairs = _registration_pair_scores(same_channel_registration)
    if len(same_channel_pairs) >= 1:
        normalize_scores = same_channel_pairs
        source = "same_channel_registration_pairs"
    else:
        # A single enrollment sample has no within-channel variance. Use the
        # complete registration cohort so every probe in that channel still
        # receives the same centering transform.
        normalize_scores = _registration_pair_scores(registration)
        source = "global_registration_pairs"
    mean = float(np.mean(normalize_scores)) if normalize_scores else None
    std = float(np.std(normalize_scores)) if normalize_scores else None

    if normalize_scores:
        std = max(std or 0.0, config.score_std_floor)
    else:
        # There is no cohort distribution at all. Keep the raw cosine in its
        # native scale and make the fallback explicit.
        mean = 0.0
        std = 1.0
        source = "single_registration_uncentered"

    assert mean is not None and std is not None
    normalized = (raw_similarity - mean) / max(std, 1e-12)
    for pair in raw_pairs:
        pair.normalized_similarity = (pair.raw_similarity - mean) / max(std, 1e-12)

    return ProbeEvidence(
        segment_id=probe.segment_id,
        channel=probe.channel,
        effective_seconds=float(probe.effective_seconds),
        raw_similarity=raw_similarity,
        normalized_score=normalized,
        normalization_mean=mean,
        normalization_std=std,
        normalization_source=source,
        pairwise=raw_pairs,
    )


def calibrate_threshold(
    target_far: float,
    impostor_scores: Iterable[float] | None = None,
    target_scores: Iterable[float] | None = None,
    config: VerificationConfig | None = None,
) -> CalibrationResult:
    config = config or VerificationConfig()
    if not _valid_target_far(target_far):
        raise ValueError("target FAR must be strictly between 0 and 1")

    impostor = _finite_scores(impostor_scores, "impostor scores")
    target = _finite_scores(target_scores, "target scores")

    if impostor:
        sorted_scores = np.sort(np.asarray(impostor, dtype=np.float64))
        # Conservative empirical quantile. If target_far * n < 1, no observed
        # impostor may enter the acceptance region, so use the value just above
        # the maximum observed score.
        allowed = int(math.floor(target_far * sorted_scores.size + 1e-12))
        if allowed < 1:
            threshold = float(np.nextafter(sorted_scores[-1], np.inf))
        else:
            threshold = float(sorted_scores[sorted_scores.size - allowed])
            while float(np.mean(sorted_scores >= threshold)) > allowed:
                threshold = float(np.nextafter(threshold, np.inf))
        estimated_far = float(np.mean(sorted_scores >= threshold))
        method = "empirical_non_target_quantile"
        source = "request"
        mean = float(np.mean(sorted_scores))
        scale = max(config.score_std_floor, float(np.std(sorted_scores)))
    else:
        # After fixed-cohort centering, target trials usually sit near or below
        # the enrollment-pair mean because they are independent recordings. Use
        # the left-tail Gaussian quantile as a conservative scale-only fallback;
        # it is explicitly labelled and should be replaced by real non-target
        # calibration scores.
        threshold = float(-NormalDist().inv_cdf(1.0 - target_far))
        estimated_far = target_far
        method = "gaussian_left_tail_fallback"
        source = "builtin_left_tail"
        mean = 0.0
        scale = config.default_score_scale

    if target:
        target_mean = float(np.mean(target))
        target_std = float(np.std(target))
        scale = max(config.score_std_floor, 0.5 * (scale + max(target_std, 1e-12)))
        # Keep a small bias toward the target distribution in confidence only;
        # the decision threshold remains the FAR-derived threshold.
        _ = target_mean

    return CalibrationResult(
        threshold=threshold,
        target_far=float(target_far),
        method=method,
        source=source,
        impostor_count=len(impostor),
        target_count=len(target),
        estimated_far=estimated_far,
        score_mean=mean,
        score_std=scale,
        confidence_scale=max(config.score_std_floor, scale),
    )


def apply_decisions(
    evidence: Sequence[ProbeEvidence],
    calibration: CalibrationResult,
) -> None:
    for item in evidence:
        if item.normalized_score is None:
            item.decision = "excluded"
            item.confidence = None
            item.accept_probability = None
            continue
        accept_probability = _logistic(
            (item.normalized_score - calibration.threshold)
            / calibration.confidence_scale
        )
        item.accept_probability = accept_probability
        if item.normalized_score >= calibration.threshold:
            item.decision = "accept"
            item.confidence = accept_probability
        else:
            item.decision = "reject"
            item.confidence = 1.0 - accept_probability


def fuse_evidence(
    evidence: Sequence[ProbeEvidence],
    calibration: CalibrationResult,
) -> FusionResult:
    valid = [
        item
        for item in evidence
        if item.normalized_score is not None
        and item.effective_seconds > 0
        and item.decision in {"accept", "reject"}
    ]
    if not valid:
        return FusionResult(None, "reject", None, 0.0, None)

    weights = np.asarray([item.effective_seconds for item in valid], dtype=np.float64)
    scores = np.asarray([item.normalized_score for item in valid], dtype=np.float64)
    total = float(np.sum(weights))
    fused_score = float(np.sum(weights * scores) / total)
    decision = "accept" if fused_score >= calibration.threshold else "reject"
    weighted_margin = fused_score - calibration.threshold
    probabilities = np.asarray(
        [
            item.accept_probability
            if item.accept_probability is not None
            else 0.5
            for item in valid
        ],
        dtype=np.float64,
    )
    accepted = decision == "accept"
    probability = float(np.sum(weights * probabilities) / total)
    confidence = probability if accepted else 1.0 - probability
    if confidence < 0.5:
        confidence = 0.5

    for item in evidence:
        if item.decision == "excluded":
            item.consistent_with_overall = None
            item.manual_review_required = False
        else:
            item.consistent_with_overall = item.decision == decision
            item.manual_review_required = not item.consistent_with_overall

    return FusionResult(
        score=fused_score,
        decision=decision,
        confidence=confidence,
        total_effective_seconds=total,
        weighted_margin=weighted_margin,
    )


def key_evidence(
    evidence: Sequence[ProbeEvidence],
    overall_decision: str,
    limit: int,
) -> list[ProbeEvidence]:
    valid = [item for item in evidence if item.normalized_score is not None]

    def rank(item: ProbeEvidence) -> tuple[float, float]:
        alignment = 1.0 if item.decision == overall_decision else 0.0
        strength = abs(item.normalized_score or 0.0)
        return (alignment * item.effective_seconds, strength * item.effective_seconds)

    return sorted(valid, key=rank, reverse=True)[: max(1, limit)]


def _registration_pair_scores(registration: Sequence[RegistrationItem]) -> list[float]:
    scores: list[float] = []
    for index, left in enumerate(registration):
        for right in registration[index + 1 :]:
            scores.append(cosine_similarity(left.embedding, right.embedding))
    return scores


def _valid_target_far(value: float) -> bool:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(number) and 0.0 < number < 1.0


def _finite_scores(
    values: Iterable[float] | None, field_name: str
) -> list[float]:
    if values is None:
        return []
    try:
        raw_values = list(values)
    except TypeError as exc:
        raise ValueError(f"{field_name} must be an iterable of numbers") from exc
    result: list[float] = []
    for value in raw_values:
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field_name} must all be finite numbers") from exc
        if not math.isfinite(number):
            raise ValueError(f"{field_name} must all be finite numbers")
        result.append(number)
    return result


def _logistic(value: float) -> float:
    if value >= 0:
        exp_value = math.exp(-min(value, 700.0))
        return 1.0 / (1.0 + exp_value)
    exp_value = math.exp(max(value, -700.0))
    return exp_value / (1.0 + exp_value)
