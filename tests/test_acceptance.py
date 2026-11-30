from __future__ import annotations

from pathlib import Path

import numpy as np

from voice_forensics.config import VerificationConfig
from voice_forensics.db import Database
from voice_forensics.schemas import RegistrationRequest, SegmentInput, VerificationRequest
from voice_forensics.service import VerificationService

from .conftest import (
    SAMPLE_RATE,
    SPEAKER_A,
    SPEAKER_B,
    speech_signal,
)


def _independent_band_embedding(signal: np.ndarray) -> np.ndarray:
    """A deliberately separate spectral implementation used as a baseline."""

    frame_length = int(0.025 * SAMPLE_RATE)
    frame_shift = int(0.010 * SAMPLE_RATE)
    frame_count = 1 + (signal.size - frame_length) // frame_shift
    indices = np.arange(frame_length)[None, :] + (
        np.arange(frame_count)[:, None] * frame_shift
    )
    frames = signal[indices]
    rms = np.sqrt(np.mean(np.square(frames), axis=1))
    active = rms > max(float(np.max(rms)) - 0.15, 0.01)
    frames = frames[active] * np.hanning(frame_length)
    spectrum = np.square(np.abs(np.fft.rfft(frames, axis=1)))
    edges = np.unique(
        np.geomspace(2, spectrum.shape[1] - 1, 26).astype(int)
    )
    bands = np.stack(
        [
            np.mean(spectrum[:, edges[index] : edges[index + 1]], axis=1)
            for index in range(edges.size - 1)
        ],
        axis=1,
    )
    bands = np.log(bands + 1e-9)
    bands -= np.mean(bands, axis=0)
    pooled = np.concatenate((np.mean(bands, axis=0), np.std(bands, axis=0)))
    return pooled / max(1e-12, float(np.linalg.norm(pooled)))


def _segment(
    segment_id: str,
    *,
    speaker: str,
    channel: str,
    seed: int,
) -> SegmentInput:
    formants = SPEAKER_A if speaker == "A" else SPEAKER_B
    f0 = 110.0 if speaker == "A" else 190.0
    signal = speech_signal(
        f0=f0,
        formants=formants,
        seed=seed,
        channel=channel,
    )
    return SegmentInput(
        segment_id=segment_id,
        channel=channel,
        channels=1,
        sample_rate=SAMPLE_RATE,
        samples=signal.tolist(),
    )


def test_truth_labelled_cross_channel_acceptance_and_far(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "acceptance.sqlite3"
    service = VerificationService(
        Database(database_path),
        verification_config=VerificationConfig(db_path=database_path),
    )
    enrollment = [
        _segment(
            f"reg-{index}",
            speaker="A",
            channel=channel,
            seed=index,
        )
        for index, channel in enumerate(
            ["clean", "clean", "mobile", "mobile"], start=1
        )
    ]
    service.register(
        RegistrationRequest(speaker_id="speaker-A", segments=enrollment)
    )

    baseline_centroid = np.mean(
        [
            _independent_band_embedding(
                speech_signal(
                    f0=110,
                    formants=SPEAKER_A,
                    seed=index,
                    channel=channel,
                )
            )
            for index, channel in enumerate(
                ["clean", "clean", "mobile", "mobile"], start=1
            )
        ],
        axis=0,
    )
    baseline_centroid /= np.linalg.norm(baseline_centroid)

    target_truth: list[bool] = []
    service_decisions: list[str] = []
    baseline_decisions: list[str] = []
    target_channels = ["mobile", "clean", "video", "mobile"]
    for index, channel in enumerate(target_channels):
        segment = _segment(
            f"target-{index}",
            speaker="A",
            channel=channel,
            seed=20 + index,
        )
        response, _ = service.verify(
            VerificationRequest(
                speaker_id="speaker-A",
                recording_id=f"target-{index}",
                target_far=0.01,
                segments=[segment],
            )
        )
        target_truth.append(True)
        service_decisions.append(response["report"]["overall"]["decision"])
        baseline = _independent_band_embedding(
            speech_signal(
                f0=110,
                formants=SPEAKER_A,
                seed=20 + index,
                channel=channel,
            )
        )
        baseline_decisions.append(
            "accept"
            if float(np.dot(baseline, baseline_centroid)) >= 0.985
            else "reject"
        )

    impostor_truth: list[bool] = []
    for index, channel in enumerate(target_channels):
        segment = _segment(
            f"impostor-{index}",
            speaker="B",
            channel=channel,
            seed=40 + index,
        )
        response, _ = service.verify(
            VerificationRequest(
                speaker_id="speaker-A",
                recording_id=f"impostor-{index}",
                target_far=0.01,
                segments=[segment],
            )
        )
        impostor_truth.append(False)
        service_decisions.append(response["report"]["overall"]["decision"])
        baseline = _independent_band_embedding(
            speech_signal(
                f0=190,
                formants=SPEAKER_B,
                seed=40 + index,
                channel=channel,
            )
        )
        baseline_decisions.append(
            "accept"
            if float(np.dot(baseline, baseline_centroid)) >= 0.985
            else "reject"
        )

    truth = target_truth + impostor_truth
    service_accepts = [decision == "accept" for decision in service_decisions]
    baseline_accepts = [
        decision == "accept" for decision in baseline_decisions
    ]
    false_accepts = sum(
        accepted and not label
        for accepted, label in zip(service_accepts, truth)
    )
    false_accept_rate = false_accepts / sum(not label for label in truth)
    true_accept_rate = sum(
        accepted and label
        for accepted, label in zip(service_accepts, truth)
    ) / sum(truth)
    baseline_agreement = sum(
        left == right
        for left, right in zip(service_accepts, baseline_accepts)
    ) / len(truth)

    assert true_accept_rate >= 0.95
    assert false_accept_rate <= 0.01
    assert baseline_agreement >= 0.95
