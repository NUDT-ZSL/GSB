"""Audio-sample to picture-frame mapping and time-base checks."""

from __future__ import annotations

from typing import Any, Iterable


def frame_start_sample(frame: int, sample_rate: int, fps: float) -> int:
    return int(round(int(frame) * float(sample_rate) / float(fps)))


def frame_end_sample(frame: int, sample_rate: int, fps: float) -> int:
    return int(round((int(frame) + 1) * float(sample_rate) / float(fps)))


def frame_interval(frame: int, sample_rate: int, fps: float) -> tuple[int, int]:
    start = frame_start_sample(frame, sample_rate, fps)
    end = frame_end_sample(frame, sample_rate, fps)
    return start, end


def _interval_intersects(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and a_end > b_start


def build_frame_map(
    frame_count: int,
    sample_rate: int,
    fps: float,
    gaps: Iterable[dict[str, Any]],
    pops: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build half-open per-frame sample ranges and overlap annotations."""

    gap_list = list(gaps)
    pop_list = list(pops)
    result: list[dict[str, Any]] = []
    for frame in range(int(frame_count)):
        start = frame_start_sample(frame, sample_rate, fps)
        end = frame_end_sample(frame, sample_rate, fps)
        active_gaps = [
            str(gap["gap_id"])
            for gap in gap_list
            if _interval_intersects(start, end, int(gap["start_sample"]), int(gap["end_sample"]))
        ]
        active_pops = [
            {
                "pop_id": str(pop["pop_id"]),
                "sample": int(pop["sample"]),
                "offset_in_frame": int(pop["sample"]) - start,
            }
            for pop in pop_list
            if start <= int(pop["sample"]) < end
        ]
        result.append(
            {
                "frame": frame,
                "start_sample": start,
                "end_sample": end,
                "last_sample": end - 1,
                "gap_ids": active_gaps,
                "pops": active_pops,
            }
        )
    return result


def derive_truth_views(
    frame_map: list[dict[str, Any]],
    gaps: Iterable[dict[str, Any]],
) -> tuple[dict[str, list[int]], dict[str, int]]:
    gap_frames: dict[str, list[int]] = {
        str(gap["gap_id"]): [] for gap in gaps
    }
    pop_frames: dict[str, int] = {}
    for row in frame_map:
        for gap_id in row["gap_ids"]:
            gap_frames.setdefault(gap_id, []).append(int(row["frame"]))
        for pop in row["pops"]:
            pop_frames[str(pop["pop_id"])] = int(row["frame"])
    return gap_frames, pop_frames


def av_clock_report(
    frame_map: list[dict[str, Any]],
    sample_rate: int,
    fps: float,
    pcm_length: int,
) -> dict[str, Any]:
    spf = float(sample_rate) / float(fps)
    boundary_errors: list[float] = []
    for row in frame_map:
        expected_start = int(row["frame"]) * spf
        expected_end = (int(row["frame"]) + 1) * spf
        boundary_errors.append(abs(float(row["start_sample"]) - expected_start))
        boundary_errors.append(abs(float(row["end_sample"]) - expected_end))
    max_error = max(boundary_errors) if boundary_errors else 0.0
    last_end = int(frame_map[-1]["end_sample"]) if frame_map else 0
    return {
        "sample_rate": int(sample_rate),
        "fps": float(fps),
        "samples_per_frame": spf,
        "samples_per_frame_integer": bool(abs(spf - round(spf)) < 1e-12),
        "max_frame_boundary_error_samples": float(max_error),
        "audio_end_vs_picture_end_error_samples": int(pcm_length - last_end),
        "same_time_base": bool(max_error <= 1e-9 and int(pcm_length) == last_end),
        "rational_clock": f"{int(sample_rate)}/{float(fps)} samples per frame",
    }

