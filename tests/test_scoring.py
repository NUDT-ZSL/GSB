from __future__ import annotations

import numpy as np

from voice_forensics.config import VerificationConfig
from voice_forensics.scoring import (
    RegistrationItem,
    calibrate_threshold,
    cosine_similarity,
    score_probe,
)


def test_calibration_caps_evidence_far() -> None:
    impostor_scores = [-9.0 + index * 0.01 for index in range(100)]
    result = calibrate_threshold(
        0.01,
        impostor_scores=impostor_scores,
        target_scores=[-1.0, -0.8, -1.2],
    )
    accepted = sum(score >= result.threshold for score in impostor_scores)
    assert accepted / len(impostor_scores) <= 0.01 + 1e-12
    assert result.estimated_far is not None
    assert result.estimated_far <= 0.01 + 1e-12
    assert result.method == "empirical_non_target_quantile"


def test_small_calibration_with_no_room_for_one_impostor() -> None:
    result = calibrate_threshold(0.01, impostor_scores=[-1, -2, -3])
    assert result.estimated_far == 0.0
    assert result.threshold > -1


def test_score_probe_uses_fixed_same_channel_cohort() -> None:
    config = VerificationConfig()
    embeddings = [
        np.asarray([1.0, 0.0, 0.0]),
        np.asarray([0.98, 0.2, 0.0]),
        np.asarray([0.95, 0.31, 0.0]),
    ]
    enrollment = [
        RegistrationItem(f"r{i}", "mobile", value)
        for i, value in enumerate(embeddings)
    ]
    same = score_probe(
        RegistrationItem("same", "mobile", np.asarray([1.0, 0.03, 0.0])),
        enrollment,
        config,
    )
    different = score_probe(
        RegistrationItem(
            "different", "mobile", np.asarray([0.0, 1.0, 0.0])
        ),
        enrollment,
        config,
    )
    assert same.normalization_source == "same_channel_registration_pairs"
    assert same.raw_similarity > different.raw_similarity
    assert same.normalized_score > different.normalized_score
    assert cosine_similarity(embeddings[0], embeddings[0]) == 1.0
