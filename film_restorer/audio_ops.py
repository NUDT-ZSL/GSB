"""Sample-accurate soundtrack analysis, matching, and anchored gap filling."""

from __future__ import annotations

from typing import Any, Iterable

import numpy as np


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    mask = np.asarray(mask, dtype=bool)
    if not mask.any():
        return []
    padded = np.concatenate(([False], mask, [False]))
    changes = np.diff(padded.astype(np.int8))
    starts = np.flatnonzero(changes == 1)
    ends = np.flatnonzero(changes == -1)
    return [(int(start), int(end)) for start, end in zip(starts, ends)]


def detect_gaps(pcm: np.ndarray, processing: dict[str, Any]) -> list[dict[str, Any]]:
    """Find contiguous near-zero runs at sample resolution."""

    threshold = int(processing["silence_abs_threshold_counts"])
    minimum = int(processing["min_silence_samples"])
    magnitude = np.abs(np.asarray(pcm, dtype=np.int32))
    low = magnitude <= threshold
    gaps: list[dict[str, Any]] = []
    for start, end in _runs(low):
        if end - start < minimum:
            continue
        gaps.append(
            {
                "detected_gap_id": f"D{len(gaps) + 1:02d}",
                "start_sample": int(start),
                "end_sample": int(end),
                "length_samples": int(end - start),
                "peak_abs_counts": int(np.max(magnitude[start:end])) if end > start else 0,
            }
        )
    return gaps


def detect_pops(pcm: np.ndarray, processing: dict[str, Any]) -> list[dict[str, Any]]:
    """Detect transient peaks and refine them to the peak sample."""

    threshold = int(processing["pop_threshold_counts"])
    merge_gap = int(processing["pop_merge_gap_samples"])
    minimum_separation = int(processing["pop_min_separation_samples"])
    magnitude = np.abs(np.asarray(pcm, dtype=np.int32))
    high = magnitude >= threshold
    raw_runs = _runs(high)
    merged: list[tuple[int, int]] = []
    for start, end in raw_runs:
        if merged and start - merged[-1][1] <= merge_gap:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))

    candidates: list[dict[str, Any]] = []
    for start, end in merged:
        local = magnitude[start:end]
        peak = int(start + int(np.argmax(local)))
        candidates.append(
            {
                "detected_pop_id": f"E{len(candidates) + 1:02d}",
                "sample": peak,
                "peak_abs_counts": int(magnitude[peak]),
                "run_start": int(start),
                "run_end": int(end),
                "run_length": int(end - start),
            }
        )

    filtered: list[dict[str, Any]] = []
    for candidate in candidates:
        if not filtered or candidate["sample"] - filtered[-1]["sample"] >= minimum_separation:
            filtered.append(candidate)
        elif candidate["peak_abs_counts"] > filtered[-1]["peak_abs_counts"]:
            filtered[-1] = candidate
    return filtered


def match_points(
    detected: Iterable[dict[str, Any]],
    truth: Iterable[dict[str, Any]],
    *,
    detected_key: str,
    truth_key: str,
    detected_id_key: str,
    truth_id_key: str,
    tolerance: int,
) -> dict[str, Any]:
    """Greedily match nearest one-dimensional truth points."""

    detected_list = sorted(list(detected), key=lambda item: int(item[detected_key]))
    truth_list = sorted(list(truth), key=lambda item: int(item[truth_key]))
    used: set[int] = set()
    matched: list[dict[str, Any]] = []
    weak: list[dict[str, Any]] = []
    for truth_item in truth_list:
        target = int(truth_item[truth_key])
        best_index: int | None = None
        best_distance: int | None = None
        for index, detected_item in enumerate(detected_list):
            if index in used:
                continue
            distance = abs(int(detected_item[detected_key]) - target)
            if best_distance is None or distance < best_distance:
                best_distance = distance
                best_index = index
        record = {
            "truth_id": str(truth_item[truth_id_key]),
            "truth_value": target,
            "tolerance": int(tolerance),
        }
        if best_index is None or best_distance is None or best_distance > tolerance:
            record.update(
                {
                    "status": "MISSING",
                    "detected_id": None,
                    "detected_value": None,
                    "error": None,
                }
            )
            weak.append(record)
            continue
        used.add(best_index)
        detected_item = detected_list[best_index]
        record.update(
            {
                "status": "PASS",
                "detected_id": str(detected_item[detected_id_key]),
                "detected_value": int(detected_item[detected_key]),
                "error": int(best_distance),
            }
        )
        matched.append(record)

    extra = [
        {
            "detected_id": str(item[detected_id_key]),
            "detected_value": int(item[detected_key]),
            "status": "EXTRA",
        }
        for index, item in enumerate(detected_list)
        if index not in used
    ]
    return {
        "matched": matched,
        "missing": weak,
        "extra": extra,
        "all_pass": bool(not weak and not extra),
        "truth_count": len(truth_list),
        "detected_count": len(detected_list),
        "max_error": int(max((item["error"] for item in matched), default=0)),
    }


def match_gap_intervals(
    detected: Iterable[dict[str, Any]],
    truth: Iterable[dict[str, Any]],
    tolerance: int,
) -> dict[str, Any]:
    detected_list = sorted(list(detected), key=lambda item: int(item["start_sample"]))
    truth_list = sorted(list(truth), key=lambda item: int(item["start_sample"]))
    used: set[int] = set()
    matched: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []

    for truth_gap in truth_list:
        best_index: int | None = None
        best_error: tuple[int, int] | None = None
        for index, detected_gap in enumerate(detected_list):
            if index in used:
                continue
            start_error = abs(int(detected_gap["start_sample"]) - int(truth_gap["start_sample"]))
            end_error = abs(int(detected_gap["end_sample"]) - int(truth_gap["end_sample"]))
            if start_error <= tolerance and end_error <= tolerance:
                candidate_error = (start_error, end_error)
                if best_error is None or candidate_error < best_error:
                    best_error = candidate_error
                    best_index = index
        if best_index is None or best_error is None:
            missing.append(
                {
                    "truth_id": str(truth_gap["gap_id"]),
                    "truth_start": int(truth_gap["start_sample"]),
                    "truth_end": int(truth_gap["end_sample"]),
                    "status": "MISSING",
                }
            )
            continue
        used.add(best_index)
        detected_gap = detected_list[best_index]
        matched.append(
            {
                "truth_id": str(truth_gap["gap_id"]),
                "truth_start": int(truth_gap["start_sample"]),
                "truth_end": int(truth_gap["end_sample"]),
                "detected_id": str(detected_gap["detected_gap_id"]),
                "detected_start": int(detected_gap["start_sample"]),
                "detected_end": int(detected_gap["end_sample"]),
                "start_error": int(best_error[0]),
                "end_error": int(best_error[1]),
                "status": "PASS",
            }
        )

    extra = [
        {
            "detected_id": str(item["detected_gap_id"]),
            "detected_start": int(item["start_sample"]),
            "detected_end": int(item["end_sample"]),
            "status": "EXTRA",
        }
        for index, item in enumerate(detected_list)
        if index not in used
    ]
    return {
        "matched": matched,
        "missing": missing,
        "extra": extra,
        "all_pass": bool(not missing and not extra),
        "truth_count": len(truth_list),
        "detected_count": len(detected_list),
        "max_start_error": int(max((item["start_error"] for item in matched), default=0)),
        "max_end_error": int(max((item["end_error"] for item in matched), default=0)),
    }


def _normalized_correlation(template: np.ndarray, search: np.ndarray) -> np.ndarray:
    """Normalized cross-correlation for all valid template placements."""

    template = np.asarray(template, dtype=np.float64).reshape(-1)
    search = np.asarray(search, dtype=np.float64).reshape(-1)
    length = template.size
    if search.size < length or length < 2:
        return np.empty(0, dtype=np.float64)

    nfft = 1
    wanted = search.size + length - 1
    while nfft < wanted:
        nfft <<= 1
    corr = np.fft.irfft(
        np.fft.rfft(search, n=nfft) * np.conj(np.fft.rfft(template, n=nfft)),
        n=nfft,
    )[: search.size - length + 1]

    cumulative = np.concatenate(([0.0], np.cumsum(search)))
    cumulative_sq = np.concatenate(([0.0], np.cumsum(search * search)))
    window_sum = cumulative[length:] - cumulative[:-length]
    window_sq = cumulative_sq[length:] - cumulative_sq[:-length]
    template_sum = float(np.sum(template))
    template_sq = float(np.sum(template * template))
    numerator = corr - template_sum * window_sum / float(length)
    template_var = max(template_sq - template_sum * template_sum / float(length), 0.0)
    window_var = np.maximum(window_sq - window_sum * window_sum / float(length), 0.0)
    denominator = np.sqrt(template_var * window_var)
    scores = np.zeros_like(numerator)
    valid = denominator > 1e-12
    scores[valid] = numerator[valid] / denominator[valid]
    return np.clip(scores, -1.0, 1.0)


def _candidate_context_overlaps_gap(
    context_start: int,
    context_end: int,
    gaps: Iterable[dict[str, Any]],
) -> bool:
    for gap in gaps:
        if context_start < int(gap["end_sample"]) and context_end > int(gap["start_sample"]):
            return True
    return False


def fill_gap(
    audio: np.ndarray,
    gap: dict[str, Any],
    pops: Iterable[dict[str, Any]],
    all_gaps: Iterable[dict[str, Any]],
    processing: dict[str, Any],
    *,
    gain: float = 1.0,
    anchor_offset_samples: int = 0,
) -> dict[str, Any]:
    """Build one anchored replacement candidate and report its residual span."""

    audio = np.asarray(audio, dtype=np.float64)
    gaps = list(all_gaps)
    pop_list = list(pops)
    start = int(gap["start_sample"])
    end = int(gap["end_sample"])
    length = end - start
    base_result = {
        "gap_id": str(gap["gap_id"]),
        "start_sample": start,
        "end_sample": end,
        "length_samples": length,
        "gain": float(gain),
        "anchor_offset_samples": int(anchor_offset_samples),
    }
    maximum = int(processing["max_fill_samples"])
    if length > maximum:
        base_result.update(
            {
                "status": "unfillable",
                "reason": "gap_exceeds_max_reconstructable_span",
                "anchor_sample": None,
                "anchor_pop_id": None,
                "correlation_left": None,
                "correlation_right": None,
                "correlation_score": None,
                "donor_start_sample": None,
                "residual_spans": [{"start_sample": start, "end_sample": end}],
                "replacement": np.zeros(length, dtype=np.float64),
            }
        )
        return base_result

    context = min(
        int(processing["fill_context_samples"]),
        start,
        audio.size - end,
    )
    if context < 32:
        base_result.update(
            {
                "status": "unfillable",
                "reason": "insufficient_gap_boundary_context",
                "anchor_sample": None,
                "anchor_pop_id": None,
                "correlation_left": None,
                "correlation_right": None,
                "correlation_score": None,
                "donor_start_sample": None,
                "residual_spans": [{"start_sample": start, "end_sample": end}],
                "replacement": np.zeros(length, dtype=np.float64),
            }
        )
        return base_result

    left = audio[start - context : start]
    right = audio[end : end + context]
    if float(np.sqrt(np.mean(left * left))) < 1e-9 or float(np.sqrt(np.mean(right * right))) < 1e-9:
        base_result.update(
            {
                "status": "unfillable",
                "reason": "silent_boundary_context",
                "anchor_sample": None,
                "anchor_pop_id": None,
                "correlation_left": None,
                "correlation_right": None,
                "correlation_score": None,
                "donor_start_sample": None,
                "residual_spans": [{"start_sample": start, "end_sample": end}],
                "replacement": np.zeros(length, dtype=np.float64),
            }
        )
        return base_result

    radius = int(processing["anchor_search_radius_samples"])
    minimum_score = float(processing["fill_min_correlation"])
    candidates: list[dict[str, Any]] = []
    for pop in pop_list:
        anchor = int(pop["sample"])
        window_start = max(0, anchor - radius)
        window_end = min(audio.size, anchor + radius + length + 2 * context)
        if window_end - window_start < context + 2:
            continue
        region = audio[window_start:window_end]
        scores = _normalized_correlation(left, region)
        if scores.size == 0:
            continue
        best_index = int(np.argmax(scores))
        if float(scores[best_index]) < minimum_score:
            continue
        source_start = window_start + best_index + context + int(anchor_offset_samples)
        source_end = source_start + length
        if source_start < 0 or source_end > audio.size:
            continue
        context_start = source_start - context
        context_end = source_end + context
        if context_start < 0 or context_end > audio.size:
            continue
        if _candidate_context_overlaps_gap(context_start, context_end, gaps):
            continue
        if any(source_start <= int(other["sample"]) < source_end for other in pop_list):
            continue
        right_scores = _normalized_correlation(right, audio[source_end : source_end + context])
        if right_scores.size == 0:
            continue
        right_score = float(right_scores[0])
        if right_score < minimum_score:
            continue
        score = float((scores[best_index] + right_score) / 2.0)
        candidates.append(
            {
                "anchor_sample": anchor,
                "anchor_pop_id": str(pop.get("pop_id", pop["detected_pop_id"])),
                "score": score,
                "left_score": float(scores[best_index]),
                "right_score": right_score,
                "donor_start_sample": int(source_start),
                "donor_end_sample": int(source_end),
                "replacement": audio[source_start:source_end].copy(),
            }
        )

    if not candidates:
        base_result.update(
            {
                "status": "unfillable",
                "reason": "no_correlated_transient_anchor",
                "anchor_sample": None,
                "anchor_pop_id": None,
                "correlation_left": None,
                "correlation_right": None,
                "correlation_score": None,
                "donor_start_sample": None,
                "residual_spans": [{"start_sample": start, "end_sample": end}],
                "replacement": np.zeros(length, dtype=np.float64),
            }
        )
        return base_result

    candidates.sort(
        key=lambda item: (
            -round(float(item["score"]), 12),
            abs(int(item["anchor_sample"]) - int(item["donor_start_sample"])),
            int(item["anchor_sample"]),
            int(item["donor_start_sample"]),
        )
    )
    best = candidates[0]
    replacement = np.asarray(best["replacement"], dtype=np.float64) * float(gain)
    base_result.update(
        {
            "status": "filled",
            "reason": None,
            "anchor_sample": int(best["anchor_sample"]),
            "anchor_pop_id": str(best["anchor_pop_id"]),
            "correlation_left": float(best["left_score"]),
            "correlation_right": float(best["right_score"]),
            "correlation_score": float(best["score"]),
            "donor_start_sample": int(best["donor_start_sample"]),
            "donor_end_sample": int(best["donor_end_sample"]),
            "residual_spans": [],
            "replacement": replacement,
        }
    )
    return base_result


def fill_all_gaps(
    audio: np.ndarray,
    gaps: Iterable[dict[str, Any]],
    pops: Iterable[dict[str, Any]],
    processing: dict[str, Any],
    params: dict[str, dict[str, Any]] | None = None,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Fill all gaps independently from the same source track."""

    audio = np.asarray(audio, dtype=np.float64)
    gap_list = list(gaps)
    params = params or {}
    filled = audio.copy()
    results: list[dict[str, Any]] = []
    for gap in sorted(gap_list, key=lambda item: int(item["start_sample"])):
        gap_params = params.get(str(gap["gap_id"]), {})
        result = fill_gap(
            audio,
            gap,
            pops,
            gap_list,
            processing,
            gain=float(gap_params.get("gain", 1.0)),
            anchor_offset_samples=int(gap_params.get("anchor_offset_samples", 0)),
        )
        results.append(result)
        if result["status"] == "filled":
            filled[result["start_sample"] : result["end_sample"]] = result["replacement"]
    return filled, results


def residual_gap_list(results: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    residuals: list[dict[str, Any]] = []
    for result in results:
        for span in result["residual_spans"]:
            residuals.append(
                {
                    "gap_id": str(result["gap_id"]),
                    "start_sample": int(span["start_sample"]),
                    "end_sample": int(span["end_sample"]),
                    "reason": str(result["reason"]),
                }
            )
    return residuals

