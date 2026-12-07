"""Window-constrained forced alignment over paired template alternatives."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .features import FrameFeatures, analyze_frames


@dataclass
class AlignmentResult:
    status: str
    segment: dict[str, int]
    phones: list[dict[str, Any]]
    candidate_paths: int
    feasible_routes: int
    confidence: float
    review_threshold: float
    route_cost: float
    second_route_cost: float | None
    issues: list[dict[str, Any]]


def align_to_segment(
    samples: np.ndarray,
    sample_rate: int,
    segment: dict[str, int],
    target_sequence: list[dict[str, Any]],
    templates: dict[str, Any],
    *,
    review_threshold: float = 0.012,
    frame_length: int = 400,
    hop_length: int = 160,
) -> AlignmentResult:
    seg_start = int(segment["start_sample"])
    seg_end = int(segment["end_sample"])
    if seg_start < 0 or seg_end > samples.size or seg_end <= seg_start:
        raise ValueError("对齐有效段越界")
    if not target_sequence:
        return AlignmentResult(
            status="error",
            segment=dict(segment),
            phones=[],
            candidate_paths=0,
            feasible_routes=0,
            confidence=0.0,
            review_threshold=review_threshold,
            route_cost=math.inf,
            second_route_cost=None,
            issues=[
                {
                    "code": "EMPTY_TARGET_SEQUENCE",
                    "location": f"samples[{seg_start}:{seg_end}]",
                    "message": "目标音素序列为空",
                }
            ],
        )
    frames = analyze_frames(
        samples[seg_start:seg_end],
        sample_rate,
        frame_length=frame_length,
        hop_length=hop_length,
    )
    pair_lookup = {pair["pair_id"]: pair for pair in templates["pairs"]}
    phone_pairs: list[dict[str, Any]] = []
    for phone_number, target in enumerate(target_sequence):
        pair = pair_lookup.get(str(target.get("pair_id")))
        if pair is None:
            return _alignment_error(
                segment,
                "UNKNOWN_PAIR_ID",
                f"target_sequence[{phone_number}].pair_id",
                f"音素对不存在: {target.get('pair_id')!r}",
                review_threshold,
            )
        phone_pairs.append(pair)

    n_phones = len(phone_pairs)
    candidate_paths = 2**n_phones
    if candidate_paths > 1024:
        return _alignment_error(
            segment,
            "TOO_MANY_ALIGNMENT_ROUTES",
            "target_sequence",
            f"{n_phones} 个音素产生 {candidate_paths} 条候选路线，超过上限 1024",
            review_threshold,
        )
    total_frames = frames.frame_count
    if total_frames < n_phones * 2:
        return _alignment_error(
            segment,
            "SEGMENT_TOO_SHORT_FOR_ALIGNMENT",
            f"samples[{seg_start}:{seg_end}]",
            f"有效段仅 {total_frames} 帧，无法为 {n_phones} 个音素分配最小边界",
            review_threshold,
        )

    pair_mean_durations = []
    for pair in phone_pairs:
        pair_mean_durations.append(
            0.5
            * (
                float(pair["side_a"]["expected_duration_s"])
                + float(pair["side_b"]["expected_duration_s"])
            )
        )
    observed_duration = (seg_end - seg_start) / sample_rate
    scale = observed_duration / max(sum(pair_mean_durations), 1e-9)

    route_results: list[dict[str, Any]] = []
    for route_number, sides in enumerate(
        itertools.product(("A", "B"), repeat=n_phones)
    ):
        route = []
        expected_frames = []
        for phone_number, side_key in enumerate(sides):
            side = phone_pairs[phone_number][
                "side_a" if side_key == "A" else "side_b"
            ]
            route.append(side)
            expected_frames.append(
                max(
                    2.0,
                    float(side["expected_duration_s"]) * scale * sample_rate / hop_length,
                )
            )
        min_frames = [max(2, int(round(value * 0.52))) for value in expected_frames]
        max_frames = [max(3, int(round(value * 1.95))) for value in expected_frames]
        if sum(min_frames) > total_frames or sum(max_frames) < total_frames:
            continue
        path, cost = _best_path_for_route(
            frames,
            route,
            expected_frames,
            total_frames,
            templates,
            min_frames,
            max_frames,
        )
        if path is None or not np.isfinite(cost):
            continue
        route_results.append(
            {
                "route_number": route_number,
                "sides": sides,
                "boundaries": path,
                "cost": float(cost),
                "expected_frames": expected_frames,
            }
        )

    if not route_results:
        return _alignment_error(
            segment,
            "ALIGNMENT_NO_PATH",
            f"samples[{seg_start}:{seg_end}]",
            (
                "窗口约束下没有可行对齐路径；"
                f"总帧 {total_frames}，音素数 {n_phones}"
            ),
            review_threshold,
        )
    route_results.sort(key=lambda item: (item["cost"], item["route_number"]))
    best = route_results[0]
    second = route_results[1] if len(route_results) > 1 else None
    if second is None:
        confidence = 0.0
    else:
        best_cost = float(best["cost"])
        second_cost = float(second["cost"])
        confidence = (second_cost - best_cost) / max(
            abs(best_cost), abs(second_cost), 1e-9
        )
        confidence = float(max(0.0, min(1.0, confidence)))

    phone_results: list[dict[str, Any]] = []
    route_boundaries = [int(value) for value in best["boundaries"]]
    if any(
        route_boundaries[index] <= route_boundaries[index - 1]
        for index in range(1, len(route_boundaries))
    ):
        return _alignment_error(
            segment,
            "NON_MONOTONIC_ALIGNMENT_BOUNDARY",
            f"samples[{seg_start}:{seg_end}]",
            f"对齐边界未严格递增: {route_boundaries}",
            review_threshold,
        )

    for phone_number, (target, pair, side_key) in enumerate(
        zip(target_sequence, phone_pairs, best["sides"])
    ):
        side = pair["side_a" if side_key == "A" else "side_b"]
        start_frame = route_boundaries[phone_number]
        end_frame = route_boundaries[phone_number + 1]
        start_sample = _frame_to_sample(seg_start, seg_end, start_frame, total_frames)
        end_sample = _frame_to_sample(seg_start, seg_end, end_frame, total_frames)
        if end_sample <= start_sample:
            return _alignment_error(
                segment,
                "NON_MONOTONIC_SAMPLE_BOUNDARY",
                f"phones[{phone_number}]",
                f"对齐边界换算后非递增: [{start_sample}, {end_sample})",
                review_threshold,
            )
        alternative_side = pair["side_a" if side["id"] == "B" else "side_b"]
        alternative_costs = []
        for route in route_results:
            if (
                route["sides"][phone_number] == alternative_side["id"]
                and route["sides"][:phone_number] == best["sides"][:phone_number]
                and route["sides"][phone_number + 1 :]
                == best["sides"][phone_number + 1 :]
            ):
                alternative_costs.append(float(route["cost"]))
        if alternative_costs:
            phone_confidence = (
                min(alternative_costs) - float(best["cost"])
            ) / max(
                abs(min(alternative_costs)), abs(float(best["cost"])) , 1e-9
            )
            phone_confidence = float(max(0.0, min(1.0, phone_confidence)))
        else:
            phone_confidence = 0.0
        needs_review = phone_confidence < review_threshold
        phone_results.append(
            {
                "phone_index": int(target.get("phone_index", phone_number)),
                "pair_id": pair["pair_id"],
                "category_id": pair["category_id"],
                "category": pair["category"],
                "aligned_side": side["id"],
                "aligned_template_id": side["template_id"],
                "alternative_template_id": alternative_side["template_id"],
                "start_sample": int(start_sample),
                "end_sample": int(end_sample),
                "duration_samples": int(end_sample - start_sample),
                "start_frame": int(start_frame),
                "end_frame": int(end_frame),
                "candidate_paths": 2,
                "candidate_paths_scope": "per_phone_template_sides",
                "confidence": round(phone_confidence, 8),
                "needs_review": bool(needs_review),
                "review_reason": (
                    "phone_route_margin_below_threshold" if needs_review else None
                ),
            }
        )

    if _boundaries_outside_segment(phone_results, seg_start, seg_end):
        return _alignment_error(
            segment,
            "ALIGNMENT_OVERFLOW",
            f"samples[{seg_start}:{seg_end}]",
            "对齐边界溢出有效发声段",
            review_threshold,
        )
    global_review = confidence < review_threshold
    if global_review:
        for phone in phone_results:
            if not phone["needs_review"]:
                phone["needs_review"] = True
                phone["review_reason"] = "alignment_route_margin_below_threshold"
    return AlignmentResult(
        status="ok",
        segment=dict(segment),
        phones=phone_results,
        candidate_paths=int(candidate_paths),
        feasible_routes=len(route_results),
        confidence=round(confidence, 8),
        review_threshold=float(review_threshold),
        route_cost=round(float(best["cost"]), 8),
        second_route_cost=(
            round(float(second["cost"]), 8) if second is not None else None
        ),
        issues=[],
    )


def _best_path_for_route(
    frames: FrameFeatures,
    route: list[dict[str, Any]],
    expected_frames: list[float],
    total_frames: int,
    templates: dict[str, Any],
    min_frames: list[int],
    max_frames: list[int],
) -> tuple[list[int] | None, float]:
    n_phones = len(route)
    dp = np.full((n_phones, total_frames + 1), np.inf, dtype=np.float64)
    parent = np.full((n_phones, total_frames + 1), -1, dtype=np.int64)
    for end_frame in range(min_frames[0], min(max_frames[0], total_frames) + 1):
        cost = _segment_cost(frames, 0, end_frame, route[0], expected_frames[0], templates)
        dp[0, end_frame] = cost
        parent[0, end_frame] = 0
    for phone_number in range(1, n_phones):
        remaining_min = sum(min_frames[phone_number + 1 :])
        for end_frame in range(
            min_frames[phone_number], total_frames - remaining_min + 1
        ):
            start_low = max(
                min_frames[phone_number - 1],
                end_frame - max_frames[phone_number],
            )
            start_high = end_frame - min_frames[phone_number]
            if start_high < start_low:
                continue
            segment_costs = {
                start_frame: _segment_cost(
                    frames,
                    start_frame,
                    end_frame,
                    route[phone_number],
                    expected_frames[phone_number],
                    templates,
                )
                for start_frame in range(start_low, start_high + 1)
            }
            for start_frame, segment_cost in segment_costs.items():
                previous = dp[phone_number - 1, start_frame]
                if not np.isfinite(previous):
                    continue
                candidate = previous + segment_cost
                if candidate < dp[phone_number, end_frame]:
                    dp[phone_number, end_frame] = candidate
                    parent[phone_number, end_frame] = start_frame
    if not np.isfinite(dp[n_phones - 1, total_frames]):
        return None, math.inf
    boundaries = [total_frames]
    current_end = total_frames
    for phone_number in range(n_phones - 1, 0, -1):
        previous_end = int(parent[phone_number, current_end])
        if previous_end < 0:
            return None, math.inf
        boundaries.append(previous_end)
        current_end = previous_end
    boundaries.append(0)
    boundaries.reverse()
    return boundaries, float(dp[n_phones - 1, total_frames])


def _segment_cost(
    frames: FrameFeatures,
    start_frame: int,
    end_frame: int,
    side: dict[str, Any],
    expected_frames: float,
    templates: dict[str, Any],
) -> float:
    length = end_frame - start_frame
    if length <= 0:
        return math.inf
    observed_bands = frames.bands_db[start_frame:end_frame]
    template_bands = np.asarray(side["octave_bands_db"], dtype=np.float64)
    spectral_cost = float(np.mean(np.abs(observed_bands - template_bands))) / 8.0
    template_track = np.asarray(side["formants_hz"], dtype=np.float64)
    phases = np.linspace(0.0, 1.0, length, endpoint=True)
    expected_formants = np.empty((length, 3), dtype=np.float64)
    for formant_index in range(3):
        expected_formants[:, formant_index] = np.interp(
            phases,
            np.asarray((0.0, 0.5, 1.0)),
            template_track[:, formant_index],
        )
    observed_formants = frames.formants_hz[start_frame:end_frame]
    valid = np.isfinite(observed_formants)
    if np.any(valid):
        formant_cost = float(
            np.mean(
                np.abs(observed_formants[valid] - expected_formants[valid])
                / np.resize(np.asarray((600.0, 900.0, 1100.0)), observed_formants.shape)[valid]
            )
        )
    else:
        formant_cost = 1.0
    duration_ratio = length / max(expected_frames, 1e-9)
    duration_cost = abs(math.log(max(duration_ratio, 1e-6)))
    weights = {
        "spectral": 0.45,
        "formant": 0.40,
        "duration": 0.15,
    }
    return (
        weights["spectral"] * spectral_cost
        + weights["formant"] * formant_cost
        + weights["duration"] * duration_cost
    )


def _frame_to_sample(
    segment_start: int, segment_end: int, frame_index: int, total_frames: int
) -> int:
    fraction = frame_index / max(total_frames, 1)
    return int(round(segment_start + fraction * (segment_end - segment_start)))


def _boundaries_outside_segment(
    phones: list[dict[str, Any]], segment_start: int, segment_end: int
) -> bool:
    return any(
        phone["start_sample"] < segment_start
        or phone["end_sample"] > segment_end
        or phone["end_sample"] <= phone["start_sample"]
        for phone in phones
    )


def _alignment_error(
    segment: dict[str, int],
    code: str,
    field: str,
    message: str,
    review_threshold: float,
) -> AlignmentResult:
    return AlignmentResult(
        status="error",
        segment=dict(segment),
        phones=[],
        candidate_paths=0,
        feasible_routes=0,
        confidence=0.0,
        review_threshold=review_threshold,
        route_cost=math.inf,
        second_route_cost=None,
        issues=[
            {
                "code": code,
                "field": field,
                "location": (
                    f"samples[{segment['start_sample']}:{segment['end_sample']}]"
                ),
                "message": message,
            }
        ],
    )

