"""Change-point detection on robust z residuals.

An exact dynamic program (PELT-style optimal partitioning without pruning,
which is cheap for monthly series of a few hundred points) segments the
residual series into pieces with piecewise-constant Gaussian mean and
variance.  The cost includes both mean and variance, so a variance-only
regime (mean nearly unchanged) is still detected.  Guards fold single
isolated outliers into neighbours and merge statistically identical adjacent
segments, preventing short spurious intervals.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import DetectConfig


@dataclass
class Segment:
    index: int
    start_idx: int
    end_idx: int
    start_month: int
    end_month: int
    length: int
    mean_z: float
    sd_z: float
    slope_z: float
    # Filled in by classification / caliber stages.
    category: str = "unclassified"
    anomaly_score: float = 0.0
    classification_evidence: dict = None
    caliber_matches: list = None

    def to_dict(self) -> dict:
        return {
            "segment_index": int(self.index),
            "start_month": int(self.start_month),
            "end_month": int(self.end_month),
            "length": int(self.length),
            "mean_z": round(self.mean_z, 4),
            "sd_z": round(self.sd_z, 4),
            "slope_z": round(self.slope_z, 4),
            "category": self.category,
            "anomaly_score": round(self.anomaly_score, 4),
            "classification_evidence": self.classification_evidence or {},
            "caliber_matches": self.caliber_matches or [],
        }


def _gaussian_cost(sums: np.ndarray, sums_sq: np.ndarray,
                   start: int, end: int) -> float:
    """Negative log-likelihood cost of a constant Gaussian segment."""
    length = end - start
    if length <= 0:
        return 0.0
    total = sums[end] - sums[start]
    total_sq = sums_sq[end] - sums_sq[start]
    mean = total / length
    var = total_sq / length - mean * mean
    # Floor variance to keep the log finite on constant segments.
    var = max(var, 1e-6)
    return length * (np.log(2.0 * np.pi * var) + 1.0) * 0.5


def pelt(z: np.ndarray, config: DetectConfig) -> list[int]:
    """Return zero-based start indices of every optimal segment."""
    n = len(z)
    if n < 2 * config.min_segment:
        return [0]
    sums = np.concatenate(([0.0], np.cumsum(z)))
    sums_sq = np.concatenate(([0.0], np.cumsum(z * z)))
    penalty = config.penalty_scale * np.log(max(n, 2))

    cost = np.full(n + 1, np.inf)
    cost[0] = 0.0
    prev = np.full(n + 1, -1, dtype=int)

    for end in range(config.min_segment, n + 1):
        best_cost = np.inf
        best_start = -1
        for start in range(0, end - config.min_segment + 1):
            trial = cost[start] + _gaussian_cost(
                sums, sums_sq, start, end) + penalty
            if trial < best_cost:
                best_cost = trial
                best_start = start
        cost[end] = best_cost
        prev[end] = best_start

    if prev[n] < 0:
        return [0]
    ends = []
    cursor = n
    while cursor > 0:
        ends.append(cursor)
        cursor = prev[cursor]
    if len(ends) <= 1:
        return [0]
    starts = [0] + ends[-2::-1]
    return sorted(starts)


def _segment_stats(z: np.ndarray, start: int, end: int) -> tuple:
    piece = z[start:end]
    if len(piece) == 0:
        return 0.0, 0.0, 0.0
    mean_z = float(np.mean(piece))
    sd_z = float(np.std(piece))
    if len(piece) >= 2:
        slope = float(np.polyfit(np.arange(len(piece)), piece, 1)[0])
    else:
        slope = 0.0
    return mean_z, sd_z, slope


def _fold_short_segments(boundaries: list[int], z: np.ndarray,
                         config: DetectConfig) -> list[int]:
    """Remove segments shorter than the outlier guard.

    A tiny high-z segment between two ordinary segments is a single isolated
    outlier rather than a regime change, so its boundary is dropped and the
    samples are reabsorbed into a neighbouring segment.
    """
    guard = config.outlier_guard_len
    changed = True
    while changed and len(boundaries) > 1:
        changed = False
        rebuilt = [boundaries[0]]
        for i in range(1, len(boundaries)):
            start = boundaries[i]
            next_end = (boundaries[i + 1] if i + 1 < len(boundaries)
                        else len(z))
            length = next_end - start
            is_outlier = (length < guard
                          and np.max(np.abs(z[start:next_end]))
                          >= config.outlier_guard_z)
            if is_outlier or length < config.min_segment:
                # Drop this boundary: merge the short segment into the
                # previous one.
                changed = True
                continue
            rebuilt.append(start)
        boundaries = rebuilt
    return boundaries


def _merge_similar(boundaries: list[int], z: np.ndarray,
                   config: DetectConfig) -> list[int]:
    changed = True
    while changed and len(boundaries) > 1:
        changed = False
        rebuilt = [boundaries[0]]
        for i in range(len(boundaries) - 1):
            a0 = rebuilt[-1]
            a1 = boundaries[i + 1]
            b1 = boundaries[i + 2] if i + 2 < len(boundaries) else len(z)
            mean_a, sd_a, _ = _segment_stats(z, a0, a1)
            mean_b, sd_b, _ = _segment_stats(z, a1, b1)
            sd_ratio = max(sd_a, sd_b) / max(min(sd_a, sd_b), 1e-6)
            if (abs(mean_a - mean_b) < config.merge_mean_z
                    and sd_ratio < config.merge_sd_ratio):
                changed = True
                continue
            rebuilt.append(a1)
        boundaries = rebuilt
    return boundaries


def detect_segments(z: np.ndarray, months: list[int],
                    config: DetectConfig) -> list[Segment]:
    boundaries = pelt(z, config)
    deduped = []
    for boundary in boundaries:
        if 0 <= boundary < len(z) and (not deduped or boundary > deduped[-1]):
            deduped.append(boundary)
    boundaries = deduped or [0]
    boundaries = _fold_short_segments(boundaries, z, config)
    boundaries = _merge_similar(boundaries, z, config)
    if boundaries[0] != 0:
        boundaries = [0] + boundaries

    segments = []
    for i, start in enumerate(boundaries):
        end = boundaries[i + 1] if i + 1 < len(boundaries) else len(z)
        mean_z, sd_z, slope = _segment_stats(z, start, end)
        segments.append(Segment(
            index=i,
            start_idx=start,
            end_idx=end,
            start_month=months[start],
            end_month=months[end - 1],
            length=end - start,
            mean_z=mean_z,
            sd_z=sd_z,
            slope_z=slope,
            classification_evidence={},
            caliber_matches=[],
        ))
    return segments
