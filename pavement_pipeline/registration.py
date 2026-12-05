from __future__ import annotations

from typing import Any

import numpy as np

from .array_ops import box_filter, normalized_cross_correlation
from .config import PipelineConfig
from .sample import Sample


def _detail(patch: np.ndarray) -> np.ndarray:
    values = np.asarray(patch, dtype=np.float64)
    return values - box_filter(values, 5)


def _score_shift(
    left: np.ndarray,
    right: np.ndarray,
    dx: int,
    dy: int,
) -> float:
    height, width = left.shape
    ax0 = max(0, -dx)
    ax1 = width - max(0, dx)
    ay0 = max(0, -dy)
    ay1 = height - max(0, dy)
    if ax1 - ax0 < 8 or ay1 - ay0 < 8:
        return -1.0
    left_part = left[ay0:ay1, ax0:ax1]
    right_part = right[ay0 + dy : ay1 + dy, ax0 + dx : ax1 + dx]
    full_score = normalized_cross_correlation(left_part, right_part)
    detail_score = normalized_cross_correlation(_detail(left_part), _detail(right_part))
    return 0.55 * full_score + 0.45 * detail_score


def _estimate_pair_shift(
    lateral_a: np.ndarray,
    lateral_b: np.ndarray,
    radius: int,
) -> tuple[int, int, float]:
    candidates = []
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            order = (abs(dx) + abs(dy), abs(dy), abs(dx), dy, dx)
            candidates.append((order, dx, dy))
    best = ((-1.0, 0, 0, 0, 0, 0), 0, 0)
    for order, dx, dy in sorted(candidates):
        score = _score_shift(lateral_a, lateral_b, dx, dy)
        candidate = (score, -order[0], -order[1], -order[2], -order[3], -order[4])
        if candidate > best[0]:
            best = (candidate, dx, dy)
    return int(best[1]), int(best[2]), float(best[0][0])


def register_seams(
    corrected_blocks: list[np.ndarray],
    sample: Sample,
    config: PipelineConfig,
) -> tuple[list[dict[str, Any]], list[tuple[int, int]]]:
    overlap = sample.overlap
    rows: list[dict[str, Any]] = []
    cumulative: list[tuple[int, int]] = [(0, 0)]
    for seam in sample.seams:
        left_index = int(seam["left_block_id"])
        right_index = int(seam["right_block_id"])
        left_block = sample.blocks[left_index]
        left_width = int(left_block["width"])

        left_suffix = corrected_blocks[left_index][
            :, overlap + left_width : overlap + left_width + overlap
        ]
        right_valid_prefix = corrected_blocks[right_index][:, overlap : overlap + overlap]
        post_dx, post_dy, post_score = _estimate_pair_shift(
            left_suffix,
            right_valid_prefix,
            config.search_radius,
        )

        left_valid_tail = corrected_blocks[left_index][
            :, overlap + left_width - overlap : overlap + left_width
        ]
        right_prefix = corrected_blocks[right_index][:, :overlap]
        pre_dx, pre_dy, pre_score = _estimate_pair_shift(
            left_valid_tail,
            right_prefix,
            config.search_radius,
        )

        if pre_score >= post_score:
            dx, dy, score = pre_dx, pre_dy, pre_score
            evidence = "overlap_prefix"
        else:
            dx, dy, score = post_dx, post_dy, post_score
            evidence = "overlap_suffix"

        true_dx = int(seam["true_dx"])
        true_dy = int(seam["true_dy"])
        rows.append(
            {
                "seam_id": int(seam["seam_id"]),
                "position_x": int(seam["x"]),
                "left_block_id": left_index,
                "right_block_id": right_index,
                "left_segment": seam["left_segment"],
                "right_segment": seam["right_segment"],
                "segment_id": seam["segment_id"],
                "dx": int(dx),
                "dy": int(dy),
                "true_dx": true_dx,
                "true_dy": true_dy,
                "dx_error": int(dx - true_dx),
                "dy_error": int(dy - true_dy),
                "correlation_score": float(score),
                "evidence": evidence,
            }
        )
        cumulative.append(
            (
                int(cumulative[-1][0] + dx),
                int(cumulative[-1][1] + dy),
            )
        )
    return rows, cumulative
