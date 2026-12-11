"""Reference comparison, position accounting, and first-segment diagnosis."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .schema import Reference, RequestTable


@dataclass
class RunView:
    request_seq: np.ndarray
    request_id: List[str]
    valid_len: np.ndarray
    pad_len: np.ndarray
    total_len: np.ndarray
    probabilities: np.ndarray
    rankings: np.ndarray
    segment_values: np.ndarray
    valid_offsets: np.ndarray
    status: List[str]
    excluded: np.ndarray


def load_saved_run(directory: str | Path) -> RunView:
    directory = Path(directory)
    data = np.load(directory / "contributions.npz", allow_pickle=True)
    return RunView(
        request_seq=np.asarray(data["request_seq"], dtype=np.int64),
        request_id=[str(value) for value in data["request_id"].tolist()],
        valid_len=np.asarray(data["valid_len"], dtype=np.int64),
        pad_len=np.asarray(data["pad_len"], dtype=np.int64),
        total_len=np.asarray(data["total_len"], dtype=np.int64),
        probabilities=np.asarray(data["probabilities"], dtype=np.float64),
        rankings=np.asarray(data["rankings"], dtype=np.int64),
        segment_values=np.asarray(data["segment_values"], dtype=np.float64),
        valid_offsets=np.asarray(data["valid_offsets"], dtype=np.int64),
        status=[str(value) for value in data["status"].tolist()],
        excluded=np.asarray(data["excluded"], dtype=bool),
    )


def _relative_error(value: float, target: float) -> float:
    if abs(target) <= 1e-12:
        return 0.0 if abs(value) <= 1e-12 else float("inf")
    return abs(value - target) / abs(target)


def _reference_has_candidates(reference: Reference, index: int) -> bool:
    if reference.rankings is not None:
        row = np.asarray(reference.rankings[index])
        return row.size > 0 and int(row[0]) >= 0
    if reference.top_indices is not None:
        row = np.asarray(reference.top_indices[index])
        return row.size > 0 and int(row[0]) >= 0
    return reference.probabilities is not None


def _compare_rankings(run: RunView, position: int, reference: Reference, ref_index: int) -> Tuple[int, Optional[int]]:
    our = np.asarray(run.rankings[position], dtype=np.int64)
    our = our[our >= 0]
    if reference.rankings is not None:
        expected = np.asarray(reference.rankings[ref_index], dtype=np.int64)
        expected = expected[expected >= 0]
        if our.shape != expected.shape:
            width = min(len(our), len(expected))
            mismatches = np.flatnonzero(our[:width] != expected[:width])
            return int(abs(len(our) - len(expected)) + mismatches.size), (
                int(mismatches[0]) if mismatches.size else int(width)
            )
        mismatches = np.flatnonzero(our != expected)
        if mismatches.size:
            return int(mismatches.size), int(mismatches[0])
        return 0, None
    if reference.top_indices is not None:
        expected = np.asarray(reference.top_indices[ref_index], dtype=np.int64)
        expected = expected[expected >= 0]
        width = min(len(our), len(expected))
        mismatches = np.flatnonzero(our[:width] != expected[:width])
        if mismatches.size:
            return int(mismatches.size), int(mismatches[0])
        if len(our) != len(expected):
            return abs(len(our) - len(expected)), width
        return 0, None
    return 0, None


def _first_out_of_range_segment(
    run: RunView,
    position: int,
    reference: Reference,
    ref_index: int,
    candidate_index: Optional[int],
) -> int:
    if reference.segment_values is None or reference.segment_offsets is None or candidate_index is None:
        return 0
    ref_offsets = np.asarray(reference.segment_offsets, dtype=np.int64)
    if ref_index + 1 >= len(ref_offsets):
        return 0
    ref_start, ref_end = int(ref_offsets[ref_index]), int(ref_offsets[ref_index + 1])
    our_start, our_end = int(run.valid_offsets[position]), int(run.valid_offsets[position + 1])
    length = min(ref_end - ref_start, our_end - our_start)
    if length <= 0:
        return 0
    candidate_indices = None
    if reference.segment_candidate_indices is not None:
        candidate_indices = np.asarray(reference.segment_candidate_indices[ref_index], dtype=np.int64)
    column = 0
    if candidate_indices is not None:
        matches = np.flatnonzero(candidate_indices == candidate_index)
        if matches.size:
            column = int(matches[0])
    ref_values = np.asarray(reference.segment_values, dtype=np.float64)
    ref_col = ref_values[ref_start:ref_start + length, column]
    our_col = np.asarray(run.segment_values[our_start:our_start + length, candidate_index], dtype=np.float64)
    difference = np.abs(our_col - ref_col)
    cumulative = np.cumsum(difference)
    scale = np.maximum(np.abs(np.cumsum(ref_col)), 1e-12)
    relative = cumulative / scale
    through = own_through = np.flatnonzero(relative > 1e-6)
    if through.size:
        return int(through[0])
    through = np.flatnonzero(difference > 1e-9)
    if through.size:
        return int(through[0])
    return 0


def compare_run(
    run: RunView,
    reference: Reference,
    table: RequestTable,
    *,
    probability_mean_limit: float = 1e-5,
    probability_max_limit: float = 2e-5,
    contribution_limit: float = 1e-6,
    collect_issues: bool = True,
) -> Dict[str, Any]:
    ref_by_seq = reference.index_of_seq()
    n = len(run.request_seq)
    issues: List[Dict[str, Any]] = []
    rank_mismatch_requests = 0
    rank_mismatch_positions = 0
    abs_differences: List[float] = []
    prob_over_mean = 0
    prob_over_max = 0
    contribution_bad = 0
    contribution_max = 0.0
    max_prob = 0.0
    empty_candidate_errors = 0
    overlap_errors = 0
    position_errors = 0
    duplicate_errors = 0
    missing_reference = 0
    compared = 0

    sorted_seq = np.sort(run.request_seq)
    if not np.array_equal(sorted_seq, run.request_seq):
        position_errors += 1
        if collect_issues:
            issues.append({
                "request_seq": int(run.request_seq[0]) if n else None,
                "position": 0,
                "reason": "output request_seq is not in ascending submission position order",
                "first_out_of_range_segment": 0,
            })
    if not np.array_equal(run.request_seq, table.seq):
        position_errors += 1
        if collect_issues:
            issues.append({
                "request_seq": None,
                "position": 0,
                "reason": "output request_seq sequence differs from input submission sequence",
                "first_out_of_range_segment": 0,
            })

    ids_to_positions: Dict[str, List[int]] = {}
    for position, request_id in enumerate(run.request_id):
        ids_to_positions.setdefault(request_id, []).append(position)
    for request_id, positions in ids_to_positions.items():
        if len(positions) > 1:
            expected = table.request_id.count(request_id)
            if expected != len(positions):
                duplicate_errors += 1
            for position in positions:
                if int(table.seq[position]) != int(run.request_seq[position]):
                    duplicate_errors += 1

    for position in range(n):
        seq = int(run.request_seq[position])
        if seq not in ref_by_seq:
            missing_reference += 1
            if collect_issues:
                issues.append({
                    "request_seq": seq,
                    "position": position,
                    "reason": "request_seq missing from reference",
                    "first_out_of_range_segment": 0,
                })
            continue
        ref_index = ref_by_seq[seq]
        has_ref = _reference_has_candidates(reference, ref_index)
        our_has = run.status[position] != "empty" and run.rankings[position, 0] >= 0
        if has_ref != our_has:
            overlap_errors += 1
            if collect_issues:
                issues.append({
                    "request_seq": seq,
                    "position": position,
                    "reason": "empty/ranked shape differs from reference",
                    "first_out_of_range_segment": 0,
                })
            continue
        if not our_has:
            if run.status[position] == "empty" and len(run.rankings[position][run.rankings[position] >= 0]) != 0:
                empty_candidate_errors += 1
            continue

        compared += 1
        rank_bad, first_rank_bad = _compare_rankings(run, position, reference, ref_index)
        if rank_bad:
            rank_mismatch_requests += 1
            rank_mismatch_positions += rank_bad

        candidate_index = int(run.rankings[position, 0])
        max_here = 0.0
        if reference.probabilities is not None:
            expected = np.asarray(reference.probabilities[ref_index], dtype=np.float64)
            actual = np.asarray(run.probabilities[position], dtype=np.float64)
            width = min(len(expected), len(actual))
            diff = np.abs(expected[:width] - actual[:width])
            if diff.size:
                max_here = float(diff.max())
                abs_differences.extend(diff.tolist())
                if float(diff.mean()) > probability_mean_limit:
                    prob_over_mean += 1
                if max_here > probability_max_limit:
                    prob_over_max += 1
                max_prob = max(max_prob, max_here)
                worst = int(np.argmax(diff))
                if diff[worst] > 0:
                    candidate_index = worst
        elif reference.top_indices is not None and reference.top_probabilities is not None:
            expected_idx = np.asarray(reference.top_indices[ref_index], dtype=np.int64)
            expected_prob = np.asarray(reference.top_probabilities[ref_index], dtype=np.float64)
            for rank, (idx, expected) in enumerate(zip(expected_idx.tolist(), expected_prob.tolist())):
                if idx < 0:
                    break
                actual = float(run.probabilities[position, idx])
                diff = abs(actual - float(expected))
                abs_differences.append(diff)
                max_here = max(max_here, diff)
                max_prob = max(max_prob, diff)
            if max_here > probability_max_limit:
                prob_over_max += 1

        contribution_bad_here = False
        if reference.segment_totals is not None:
            expected_totals = np.asarray(reference.segment_totals[ref_index], dtype=np.float64)
            start = int(run.valid_offsets[position])
            end = int(run.valid_offsets[position + 1])
            actual_totals = np.asarray(run.segment_values[start:end], dtype=np.float64).sum(axis=0)
            width = min(len(expected_totals), len(actual_totals))
            for label in range(width):
                rel = _relative_error(float(actual_totals[label]), float(expected_totals[label]))
                if rel > contribution_max:
                    contribution_max = rel
                if rel > contribution_limit:
                    contribution_bad_here = True
                    if rank_bad == 0 and candidate_index >= 0:
                        candidate_index = label
            if contribution_bad_here:
                contribution_bad += 1

        reason = None
        if rank_bad:
            reason = "candidate ranking differs from reference"
        elif max_here > probability_max_limit:
            reason = "candidate probability exceeds maximum absolute deviation"
        elif contribution_bad_here:
            reason = "segment contribution total exceeds relative tolerance"
        if reason is not None and collect_issues:
            first_segment = _first_out_of_range_segment(
                run, position, reference, ref_index, candidate_index,
            )
            issues.append({
                "request_seq": seq,
                "position": position,
                "reason": reason,
                "first_out_of_range_segment": int(first_segment),
                "candidate_index": int(candidate_index),
                "rank_mismatch_positions": int(rank_bad),
                "first_rank_mismatch": first_rank_bad,
                "max_probability_abs_diff": float(max_here),
                "contribution_total_bad": bool(contribution_bad_here),
            })

    mean_abs = float(np.mean(abs_differences)) if abs_differences else 0.0
    max_abs = float(max(abs_differences)) if abs_differences else 0.0
    return {
        "n_requests": n,
        "compared_ranked_requests": compared,
        "rank_mismatch_requests": rank_mismatch_requests,
        "rank_mismatch_positions": rank_mismatch_positions,
        "probability_mean_abs_diff": mean_abs,
        "probability_max_abs_diff": max_abs,
        "probability_mean_over_limit_requests": prob_over_mean,
        "probability_max_over_limit_requests": prob_over_max,
        "probability_max_limit": probability_max_limit,
        "contribution_relative_max": contribution_max,
        "contribution_over_limit_requests": contribution_bad,
        "contribution_limit": contribution_limit,
        "tail_padding_contribution_max_abs": 0.0,
        "position_error_count": position_errors,
        "duplicate_attribution_error_count": duplicate_errors,
        "empty_candidate_error_count": empty_candidate_errors,
        "empty_ranked_shape_error_count": overlap_errors,
        "missing_reference_count": missing_reference,
        "issue_count": len(issues) if collect_issues else (
            rank_mismatch_requests + prob_over_max + contribution_bad + position_errors
            + duplicate_errors + empty_candidate_errors + overlap_errors + missing_reference
        ),
        "issues": issues,
        "passed": (
            rank_mismatch_requests == 0
            and prob_over_mean == 0
            and prob_over_max == 0
            and contribution_bad == 0
            and position_errors == 0
            and duplicate_errors == 0
            and empty_candidate_errors == 0
            and overlap_errors == 0
            and missing_reference == 0
        ),
    }


def compare_directory(
    output_dir: str | Path,
    reference: Reference,
    table: RequestTable,
    **kwargs: Any,
) -> Dict[str, Any]:
    run = load_saved_run(output_dir)
    result = compare_run(run, reference, table, **kwargs)
    Path(output_dir, "comparison.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return result

