"""Missing-segment localization from the device mask plus image scores.

The device mask supplies candidate missing runs. The frame-to-frame absolute
difference mean and Laplacian variance sharpness profiles confirm and snap the
boundaries (black placeholder slots have near-zero sharpness and spike the
adjacent-frame difference at both junctions).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import CompletionParams
from .imaging import laplacian_variance, mean_abs_frame_diff
from .masking import intervals_from_mask, validate_mask_array

SHORT_BRANCH = "short"
LONG_BRANCH = "long"


@dataclass
class DetectedSegment:
    index: int
    start: int
    end: int
    length: int
    before_refs: list[int] = field(default_factory=list)
    after_refs: list[int] = field(default_factory=list)
    branch: str = SHORT_BRANCH
    step: float | None = 1.0
    score_confirmed: bool = False
    evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def segment_id_suffix(self) -> str:
        return f"s{self.start:03d}_e{self.end:03d}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "start_frame": self.start,
            "end_frame": self.end,
            "length": self.length,
            "before_refs": self.before_refs,
            "after_refs": self.after_refs,
            "branch": self.branch,
            "step": self.step,
            "score_confirmed": self.score_confirmed,
            "evidence": self.evidence,
        }


def compute_score_profiles(frames: np.ndarray) -> dict[str, list[float]]:
    """Per-frame Laplacian sharpness and per-edge mean absolute difference."""
    n_frames = len(frames)
    sharpness = [laplacian_variance(frame) for frame in frames]
    frame_diff_edges: list[dict[str, float | int]] = []
    for index in range(n_frames - 1):
        value = mean_abs_frame_diff(frames[index], frames[index + 1])
        frame_diff_edges.append(
            {
                "edge_index": index,
                "left_frame": index,
                "right_frame": index + 1,
                "mean_abs_diff": value,
            }
        )
    return {"sharpness": sharpness, "frame_diff_edges": frame_diff_edges}


def _degraded_runs(degraded: np.ndarray) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for index, flag in enumerate(degraded):
        if bool(flag) and start is None:
            start = index
        elif not bool(flag) and start is not None:
            runs.append((start, index - 1))
            start = None
    if start is not None:
        runs.append((start, len(degraded) - 1))
    return runs


def detect_gaps(
    frames: np.ndarray,
    mask: np.ndarray,
    params: CompletionParams,
) -> tuple[list[DetectedSegment], dict[str, Any]]:
    """Locate missing segments and assign short/long branches."""
    frames = np.asarray(frames)
    mask_arr = np.asarray(mask)
    n_frames = int(frames.shape[0])
    validate_mask_array(mask_arr, n_frames)

    profiles = compute_score_profiles(frames)
    sharpness = np.asarray(profiles["sharpness"], dtype=np.float64)
    diff_by_edge = np.zeros(max(0, n_frames - 1), dtype=np.float64)
    for edge in profiles["frame_diff_edges"]:
        diff_by_edge[int(edge["edge_index"])] = float(edge["mean_abs_diff"])

    intact_sharp = sharpness[mask_arr == 0]
    median_sharp = float(np.median(intact_sharp)) if intact_sharp.size else float(np.median(sharpness))
    sharp_floor = max(1.0, params.sharp_low_ratio * median_sharp)
    degraded = sharpness < sharp_floor
    score_runs = _degraded_runs(degraded)

    mask_runs = intervals_from_mask(mask_arr)
    segments: list[DetectedSegment] = []
    for segment_index, (mask_start, mask_end) in enumerate(mask_runs):
        matched_run: tuple[int, int] | None = None
        best_overlap = 0
        for run_start, run_end in score_runs:
            overlap = max(0, min(mask_end, run_end) - max(mask_start, run_start) + 1)
            if overlap > best_overlap:
                best_overlap = overlap
                matched_run = (run_start, run_end)

        if matched_run is not None and best_overlap > 0:
            start, end = matched_run
            confirmed = True
            boundary_source = "mask+laplacian_scores"
        else:
            start, end = mask_start, mask_end
            confirmed = False
            boundary_source = "mask_only"

        length = end - start + 1
        before_refs = list(range(start - params.ref_before, start))
        after_refs = list(range(end + 1, end + 1 + params.ref_after))
        branch = SHORT_BRANCH if length <= params.short_gap_max else LONG_BRANCH
        step = params.short_step if branch == SHORT_BRANCH else params.long_step

        left_edge_diff = (
            float(diff_by_edge[start - 1]) if start - 1 >= 0 else None
        )
        right_edge_diff = (
            float(diff_by_edge[end]) if end < n_frames - 1 else None
        )
        left_sharp = float(sharpness[start])
        right_sharp = float(sharpness[end])
        edge_confirmed = (
            (left_edge_diff is None or left_edge_diff >= params.frame_diff_threshold)
            and (right_edge_diff is None or right_edge_diff >= params.frame_diff_threshold)
        )

        evidence = {
            "boundary_source": boundary_source,
            "mask_run": [mask_start, mask_end],
            "score_run": [matched_run[0], matched_run[1]] if matched_run else None,
            "median_intact_sharpness": median_sharp,
            "sharpness_floor": sharp_floor,
            "sharpness_at_start": left_sharp,
            "sharpness_at_end": right_sharp,
            "left_junction_diff": left_edge_diff,
            "right_junction_diff": right_edge_diff,
            "frame_diff_threshold": params.frame_diff_threshold,
            "edge_diff_confirmed": bool(edge_confirmed),
            "refs_in_range": all(0 <= i < n_frames for i in before_refs + after_refs),
            "refs_not_masked": all(
                int(mask_arr[i]) == 0 for i in before_refs + after_refs if 0 <= i < n_frames
            ),
        }
        segments.append(
            DetectedSegment(
                index=segment_index,
                start=start,
                end=end,
                length=length,
                before_refs=before_refs,
                after_refs=after_refs,
                branch=branch,
                step=step,
                score_confirmed=confirmed and edge_confirmed,
                evidence=evidence,
            )
        )

    report = {
        "n_frames": n_frames,
        "sharpness": [float(value) for value in sharpness],
        "frame_diff_edges": profiles["frame_diff_edges"],
        "sharpness_floor": sharp_floor,
        "median_intact_sharpness": median_sharp,
        "mask_runs": [list(run) for run in mask_runs],
        "score_runs": [list(run) for run in score_runs],
    }
    return segments, report


def validate_reference_frames(segment: DetectedSegment, n_frames: int, mask: np.ndarray) -> None:
    """Raise REF_FRAMES_INSUFFICIENT when configured references are unavailable."""
    missing: dict[str, Any] = {}
    before = segment.before_refs
    after = segment.after_refs
    bad_before = [i for i in before if i < 0 or i >= n_frames or int(mask[i]) != 0]
    bad_after = [i for i in after if i < 0 or i >= n_frames or int(mask[i]) != 0]
    if bad_before:
        missing["before_refs"] = {
            "required": before,
            "invalid": bad_before,
            "segment_start": segment.start,
        }
    if bad_after:
        missing["after_refs"] = {
            "required": after,
            "invalid": bad_after,
            "segment_end": segment.end,
        }
    if missing:
        from .errors import E_REF_INSUFFICIENT, BusinessError

        raise BusinessError(
            E_REF_INSUFFICIENT,
            f"缺帧段 [{segment.start}, {segment.end}] 前后完好参考帧不足",
            details=missing,
        )


def validate_branch_params(segment: DetectedSegment, params: CompletionParams) -> float:
    """Return the active step or raise when the branch config is missing."""
    if segment.branch == SHORT_BRANCH:
        if params.short_step is None or float(params.short_step) <= 0:
            from .errors import E_SHORT_PARAMS_MISSING, BusinessError

            raise BusinessError(
                E_SHORT_PARAMS_MISSING,
                f"短缺帧段 [{segment.start}, {segment.end}] 缺少有效的 short_step 配置",
                details={"branch": segment.branch, "short_step": params.short_step},
            )
        return float(params.short_step)
    if params.long_step is None or float(params.long_step) <= 0:
        from .errors import E_LONG_PARAMS_MISSING, BusinessError

        raise BusinessError(
            E_LONG_PARAMS_MISSING,
            f"长缺帧段 [{segment.start}, {segment.end}] 缺少独立的 long_step 分支参数",
            details={
                "branch": segment.branch,
                "length": segment.length,
                "short_gap_max": params.short_gap_max,
                "long_step": params.long_step,
            },
        )
    return float(params.long_step)
