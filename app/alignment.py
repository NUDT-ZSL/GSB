from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np

from .audio import EPS, FrameAnalysis
from .config import AlignmentConfig
from .features import cosine_distance
from .lexicon import ExpandedTarget, Lexicon, PronunciationVariant


INF = 1e30


@dataclass
class PathStep:
    kind: str
    phone_index: int | None
    start_position: int
    end_position: int
    mean_emission_distance: float | None = None
    duration_ratio: float | None = None
    cost: float = 0.0


@dataclass
class SinglePathAlignment:
    combination: tuple[PronunciationVariant, ...]
    target_phonemes: list[dict[str, Any]]
    steps: list[PathStep]
    phones: list[dict[str, Any]]
    insertions: list[dict[str, Any]]
    total_cost: float
    mean_target_emission_distance: float
    active_frame_indices: np.ndarray


def _candidate_phone_limits(
    expected_frames: float, config: AlignmentConfig
) -> tuple[int, int]:
    maximum = int(
        math.ceil(
            expected_frames * config.max_phone_multiplier
            + config.max_phone_extra_frames
        )
    )
    maximum = max(config.min_phone_frames + 1, maximum)
    maximum = min(maximum, config.max_phone_frames_cap)
    return config.min_phone_frames, maximum


def _duration_penalty(
    frames: int, expected_frames: float, config: AlignmentConfig
) -> float:
    ratio = max(frames, 1) / max(expected_frames, 1.0)
    return config.duration_penalty_weight * (math.log(ratio) ** 2)


def _alignment_confidence(
    emission_distance: float | None,
    duration_ratio: float | None,
    *,
    deleted: bool = False,
) -> float:
    if deleted:
        return 0.72
    if emission_distance is None or duration_ratio is None:
        return 0.05
    spectral_similarity = math.exp(-2.6 * emission_distance)
    duration_similarity = math.exp(-0.75 * math.log(max(duration_ratio, EPS)) ** 2)
    value = 0.68 * spectral_similarity + 0.32 * duration_similarity
    return float(np.clip(value, 0.01, 0.99))


def _stable_nearest_runs(
    nearest_indices: np.ndarray,
    frame_distances: np.ndarray,
    *,
    minimum_run_frames: int = 2,
) -> list[tuple[int, int, int]]:
    """Split an insertion interval into stable nearest-prototype runs."""

    if len(nearest_indices) == 0:
        return []
    changes = np.flatnonzero(np.diff(nearest_indices) != 0) + 1
    boundaries = [0] + [int(value) for value in changes] + [len(nearest_indices)]
    runs = [
        [boundaries[index], boundaries[index + 1], int(nearest_indices[boundaries[index]])]
        for index in range(len(boundaries) - 1)
    ]
    while len(runs) > 1:
        short = [
            index for index, run in enumerate(runs)
            if run[1] - run[0] < minimum_run_frames
        ]
        if not short:
            break
        shortest = min(short, key=lambda index: (runs[index][1] - runs[index][0], index))
        candidates = []
        if shortest > 0:
            left = runs[shortest - 1]
            candidates.append(
                (
                    float(np.mean(frame_distances[left[0] : left[1]])),
                    shortest - 1,
                    "left",
                )
            )
        if shortest + 1 < len(runs):
            right = runs[shortest + 1]
            candidates.append(
                (
                    float(np.mean(frame_distances[right[0] : right[1]])),
                    shortest + 1,
                    "right",
                )
            )
        _, neighbor, side = min(candidates, key=lambda item: (item[0], item[2]))
        if side == "left":
            runs[neighbor][1] = runs[shortest][1]
            del runs[shortest]
        else:
            runs[neighbor][0] = runs[shortest][0]
            del runs[shortest]
    return [(left, right, name) for left, right, name in runs]


def align_phoneme_sequence(
    analysis: FrameAnalysis,
    active_frame_indices: np.ndarray,
    target_phonemes: list[dict[str, Any]],
    lexicon: Lexicon,
    config: AlignmentConfig,
) -> SinglePathAlignment:
    """Constrained sequence DP with explicit match, delete and insert moves.

    The DP is deterministic. It intentionally knows nothing about diagnosis
    thresholds, which guarantees that threshold changes cannot move boundaries.
    """

    active = np.asarray(active_frame_indices, dtype=np.int64)
    frame_count = int(active.size)
    phone_count = len(target_phonemes)
    if phone_count == 0:
        return SinglePathAlignment(
            combination=tuple(),
            target_phonemes=[],
            steps=[],
            phones=[],
            insertions=[],
            total_cost=0.0,
            mean_target_emission_distance=0.0,
            active_frame_indices=active,
        )
    if frame_count == 0:
        phones = []
        for phone in target_phonemes:
            phones.append(
                {
                    **phone,
                    "status": "deletion",
                    "start_position": 0,
                    "end_position": 0,
                    "start_frame": None,
                    "end_frame": None,
                    "start_sample": None,
                    "end_sample": None,
                    "duration_ms": 0.0,
                    "duration_ratio": 0.0,
                    "alignment_confidence": 0.72,
                    "alignment_cost": float(config.delete_cost),
                    "emission_distance": None,
                }
            )
        return SinglePathAlignment(
            combination=tuple(),
            target_phonemes=target_phonemes,
            steps=[],
            phones=phones,
            insertions=[],
            total_cost=float(config.delete_cost * phone_count),
            mean_target_emission_distance=0.0,
            active_frame_indices=active,
        )

    observed = analysis.normalized_mel[active]
    references = np.stack(
        [lexicon.phonemes[phone["phoneme"]].reference for phone in target_phonemes],
        axis=0,
    )
    # (phone, frame) cosine distance, evaluated in vectorized form.
    dots = references @ observed.T
    emissions = np.clip(1.0 - dots, 0.0, 2.0)
    emission_cumulative = np.concatenate(
        [np.zeros((phone_count, 1)), np.cumsum(emissions, axis=1)], axis=1
    )

    all_references = np.stack(
        [reference.reference for reference in lexicon.phonemes.values()], axis=0
    )
    all_names = list(lexicon.phonemes.keys())
    all_dots = all_references @ observed.T
    all_distances = np.clip(1.0 - all_dots, 0.0, 2.0)
    insertion_frame_cost = np.min(all_distances, axis=0)
    insertion_nearest_index = np.argmin(all_distances, axis=0)
    insertion_cumulative = np.concatenate(
        [[0.0], np.cumsum(insertion_frame_cost)]
    )

    dp = np.full((phone_count + 1, frame_count + 1), INF, dtype=np.float64)
    back: list[list[tuple[str, int, int, float, float | None] | None]] = [
        [None] * (frame_count + 1) for _ in range(phone_count + 1)
    ]
    dp[0, 0] = 0.0
    hop_ms = analysis.frame_hop_ms

    for position in range(frame_count + 1):
        for phone_index in range(phone_count + 1):
            base_cost = float(dp[phone_index, position])
            if not math.isfinite(base_cost) or base_cost >= INF / 2:
                continue

            if phone_index < phone_count:
                delete_cost = base_cost + config.delete_cost
                if delete_cost < dp[phone_index + 1, position]:
                    dp[phone_index + 1, position] = delete_cost
                    back[phone_index + 1][position] = (
                        "delete",
                        phone_index,
                        position,
                        config.delete_cost,
                        None,
                    )

                phone_name = target_phonemes[phone_index]["phoneme"]
                reference = lexicon.phonemes[phone_name]
                expected_frames = max(
                    1.0, reference.expected_duration_ms / hop_ms
                )
                min_frames, max_frames = _candidate_phone_limits(
                    expected_frames, config
                )
                max_frames = min(max_frames, frame_count - position)
                cumulative = emission_cumulative[phone_index]
                for length in range(min_frames, max_frames + 1):
                    end_position = position + length
                    emission_sum = (
                        cumulative[end_position] - cumulative[position]
                    )
                    mean_emission = float(emission_sum / length)
                    duration_ratio = length / expected_frames
                    duration_penalty = _duration_penalty(
                        length, expected_frames, config
                    )
                    transition = (
                        mean_emission
                        + config.match_transition_cost
                        + duration_penalty
                    )
                    candidate_cost = base_cost + transition
                    if candidate_cost < dp[phone_index + 1, end_position]:
                        dp[phone_index + 1, end_position] = candidate_cost
                        back[phone_index + 1][end_position] = (
                            "match",
                            phone_index,
                            position,
                            transition,
                            duration_ratio,
                        )

            max_insert = min(
                config.max_insert_frames, frame_count - position
            )
            for length in range(config.min_insert_frames, max_insert + 1):
                end_position = position + length
                insertion_sum = (
                    insertion_cumulative[end_position]
                    - insertion_cumulative[position]
                )
                mean_insertion_distance = float(insertion_sum / length)
                transition = (
                    config.insertion_base_cost
                    + config.insertion_per_frame_cost * length
                    + config.insertion_emission_weight * mean_insertion_distance
                )
                candidate_cost = base_cost + transition
                if candidate_cost < dp[phone_index, end_position]:
                    dp[phone_index, end_position] = candidate_cost
                    back[phone_index][end_position] = (
                        "insert",
                        phone_index,
                        position,
                        transition,
                        None,
                    )

    if not math.isfinite(dp[phone_count, frame_count]):
        raise RuntimeError("alignment DP failed to cover the speech frames")

    steps: list[PathStep] = []
    current_phone = phone_count
    current_position = frame_count
    while current_phone != 0 or current_position != 0:
        pointer = back[current_phone][current_position]
        if pointer is None:
            raise RuntimeError("broken alignment backpointer")
        kind, previous_phone, previous_position, transition, ratio = pointer
        if previous_phone > current_phone or previous_position > current_position:
            raise RuntimeError("non-monotonic alignment backpointer")
        if kind in {"match", "delete"}:
            if previous_phone + 1 != current_phone:
                raise RuntimeError("invalid phone backpointer")
            phone_index = previous_phone
        else:
            if previous_phone != current_phone:
                raise RuntimeError("invalid insertion backpointer")
            phone_index = None

        if kind == "match":
            emission_sum = (
                emission_cumulative[phone_index, current_position]
                - emission_cumulative[phone_index, previous_position]
            )
            mean_emission = float(
                emission_sum / max(current_position - previous_position, 1)
            )
        elif kind == "delete":
            mean_emission = None
        else:
            insertion_sum = (
                insertion_cumulative[current_position]
                - insertion_cumulative[previous_position]
            )
            mean_emission = float(
                insertion_sum / max(current_position - previous_position, 1)
            )

        steps.append(
            PathStep(
                kind=kind,
                phone_index=phone_index,
                start_position=previous_position,
                end_position=current_position,
                mean_emission_distance=mean_emission,
                duration_ratio=ratio,
                cost=transition,
            )
        )
        current_phone = previous_phone
        current_position = previous_position

    steps.reverse()

    phones: list[dict[str, Any]] = []
    insertions: list[dict[str, Any]] = []
    matched_emissions: list[float] = []
    for step in steps:
        if step.kind == "match":
            phone = target_phonemes[step.phone_index]
            positions = active[step.start_position : step.end_position]
            start_sample = int(analysis.frame_start_samples[positions[0]])
            if int(positions[-1]) == int(active[-1]):
                end_sample = int(analysis.frame_end_samples[positions[-1]])
            else:
                end_sample = int(
                    analysis.frame_start_samples[positions[-1]]
                    + analysis.frame_hop
                )
            duration_ms = (
                end_sample - start_sample
            ) / analysis.sample_rate * 1000.0
            ratio = duration_ms / max(
                lexicon.phonemes[phone["phoneme"]].expected_duration_ms, 1.0
            )
            confidence = _alignment_confidence(
                step.mean_emission_distance, ratio
            )
            if step.mean_emission_distance is not None:
                matched_emissions.append(step.mean_emission_distance)
            phones.append(
                {
                    **phone,
                    "status": "matched",
                    "start_position": step.start_position,
                    "end_position": step.end_position,
                    "start_frame": int(positions[0]),
                    "end_frame": int(positions[-1] + 1),
                    "frame_indices": [int(item) for item in positions],
                    "start_sample": start_sample,
                    "end_sample": end_sample,
                    "duration_ms": round(duration_ms, 3),
                    "duration_ratio": round(float(ratio), 6),
                    "alignment_confidence": round(confidence, 6),
                    "alignment_cost": round(float(step.cost), 6),
                    "emission_distance": round(
                        float(step.mean_emission_distance), 6
                    ),
                }
            )
        elif step.kind == "delete":
            phone = target_phonemes[step.phone_index]
            phones.append(
                {
                    **phone,
                    "status": "deletion",
                    "start_position": step.start_position,
                    "end_position": step.end_position,
                    "start_frame": None,
                    "end_frame": None,
                    "frame_indices": [],
                    "start_sample": None,
                    "end_sample": None,
                    "duration_ms": 0.0,
                    "duration_ratio": 0.0,
                    "alignment_confidence": 0.72,
                    "alignment_cost": round(float(step.cost), 6),
                    "emission_distance": None,
                }
            )
        else:
            positions = active[step.start_position : step.end_position]
            nearest_indices = insertion_nearest_index[
                step.start_position : step.end_position
            ]
            local_distances = insertion_frame_cost[
                step.start_position : step.end_position
            ]
            for run_start, run_end, nearest_index in _stable_nearest_runs(
                nearest_indices, local_distances
            ):
                run_positions = positions[run_start:run_end]
                run_distances = local_distances[run_start:run_end]
                nearest_name = all_names[nearest_index]
                insertion_distance = float(np.mean(run_distances))
                confidence = float(
                    np.clip(math.exp(-1.8 * insertion_distance), 0.01, 0.99)
                )
                start_sample = int(
                    analysis.frame_start_samples[run_positions[0]]
                )
                if int(run_positions[-1]) == int(active[-1]):
                    end_sample = int(
                        analysis.frame_end_samples[run_positions[-1]]
                    )
                else:
                    end_sample = int(
                        analysis.frame_start_samples[run_positions[-1]]
                        + analysis.frame_hop
                    )
                run_length = run_end - run_start
                insertions.append(
                    {
                        "start_position": step.start_position + run_start,
                        "end_position": step.start_position + run_end,
                        "start_frame": int(run_positions[0]),
                        "end_frame": int(run_positions[-1] + 1),
                        "frame_indices": [
                            int(item) for item in run_positions
                        ],
                        "start_sample": start_sample,
                        "end_sample": end_sample,
                        "duration_ms": round(
                            (end_sample - start_sample)
                            / analysis.sample_rate
                            * 1000.0,
                            3,
                        ),
                        "nearest_phoneme": nearest_name,
                        "nearest_phoneme_distance": round(
                            insertion_distance, 6
                        ),
                        "alignment_confidence": round(confidence, 6),
                        "alignment_cost": round(
                            float(step.cost) * run_length
                            / max(step.end_position - step.start_position, 1),
                            6,
                        ),
                        "insertion_run_frames": run_length,
                    }
                )

    speech_start = int(analysis.frame_start_samples[active[0]])
    speech_end = int(analysis.frame_end_samples[active[-1]])
    cursor = speech_start
    for phone in phones:
        if phone["status"] == "deletion":
            phone["start_sample"] = cursor
            phone["end_sample"] = cursor
        else:
            cursor = max(cursor, int(phone["end_sample"]))
    # Deletions preceding the first matched phone use the first matched start.
    first_matched = next(
        (
            phone
            for phone in phones
            if phone["status"] == "matched" and phone["start_sample"] is not None
        ),
        None,
    )
    for phone in phones:
        if phone["status"] == "deletion" and phone["start_sample"] == speech_start:
            if first_matched is not None and phone is not first_matched:
                phone["start_sample"] = int(first_matched["start_sample"])
                phone["end_sample"] = int(first_matched["start_sample"])

    mean_target_emission = (
        float(np.mean(matched_emissions)) if matched_emissions else 0.0
    )
    return SinglePathAlignment(
        combination=tuple(),
        target_phonemes=target_phonemes,
        steps=steps,
        phones=phones,
        insertions=insertions,
        total_cost=float(dp[phone_count, frame_count]),
        mean_target_emission_distance=mean_target_emission,
        active_frame_indices=active,
    )


def align_best_variant(
    analysis: FrameAnalysis,
    active_frame_indices: Iterable[int],
    target: ExpandedTarget,
    lexicon: Lexicon,
    config: AlignmentConfig,
    *,
    max_candidates: int = 64,
) -> dict[str, Any]:
    active = np.asarray(list(active_frame_indices), dtype=np.int64)
    combinations = target.candidate_phoneme_sequences(
        max_candidates=max_candidates
    )
    if not combinations:
        return {
            "status": "empty_target",
            "chosen_variant_ids": [],
            "target_phonemes": [],
            "phones": [],
            "insertions": [],
            "variant_selection": [],
        }

    attempts: list[dict[str, Any]] = []
    best: SinglePathAlignment | None = None
    best_materialized: list[dict[str, Any]] | None = None
    best_combination: tuple[PronunciationVariant, ...] | None = None
    best_key: tuple[Any, ...] | None = None
    for combination in combinations:
        materialized = target.materialize(combination)
        result = align_phoneme_sequence(
            analysis, active, materialized, lexicon, config
        )
        key = (
            round(result.total_cost, 12),
            tuple(
                variant.variant_id
                for variant in combination
            ),
        )
        attempts.append(
            {
                "variant_ids": [variant.variant_id for variant in combination],
                "total_cost": round(result.total_cost, 6),
                "mean_target_emission_distance": round(
                    result.mean_target_emission_distance, 6
                ),
            }
        )
        if best_key is None or key < best_key:
            best_key = key
            best = result
            best_materialized = materialized
            best_combination = combination

    assert best is not None and best_materialized is not None
    assert best_combination is not None

    selection = []
    for word_index, variant in enumerate(best_combination):
        word = target.words[word_index]
        alternatives = [
            {
                "variant_id": candidate.variant_id,
                "phonemes": list(candidate.phonemes),
            }
            for candidate in target.variants[word_index]
        ]
        selection.append(
            {
                "word_index": word_index,
                "word": word["text"],
                "chosen_variant_id": variant.variant_id,
                "chosen_phonemes": list(variant.phonemes),
                "alternatives": alternatives,
                "selection_method": "lowest constrained-alignment cost",
            }
        )

    return {
        "status": "aligned" if active.size else "no_speech",
        "chosen_variant_ids": [
            variant.variant_id for variant in best_combination
        ],
        "target_phonemes": best_materialized,
        "phones": best.phones,
        "insertions": best.insertions,
        "variant_selection": selection,
        "variant_attempts": attempts,
        "total_cost": round(best.total_cost, 6),
        "mean_target_emission_distance": round(
            best.mean_target_emission_distance, 6
        ),
        "active_frame_indices": [int(index) for index in active],
        "search_truncated": len(combinations) < _combination_count(target),
    }


def _combination_count(target: ExpandedTarget) -> int:
    count = 1
    for variants in target.variants:
        count *= max(1, len(variants))
    return count

