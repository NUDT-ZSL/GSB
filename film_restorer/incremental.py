"""Local gap-parameter recomputation and exact full-recompute comparison."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .audio_ops import fill_all_gaps, fill_gap
from .io_utils import ensure_dir, write_json, write_npy, write_wav
from .mapping import build_frame_map, frame_end_sample, frame_start_sample


def _owning_gap(sample: int, gaps: Iterable[dict[str, Any]]) -> str | None:
    gap_list = list(gaps)
    for gap in gap_list:
        if int(gap["start_sample"]) <= sample < int(gap["end_sample"]):
            return str(gap["gap_id"])
    if not gap_list:
        return None
    nearest = min(
        gap_list,
        key=lambda gap: min(
            abs(int(gap["start_sample"]) - sample),
            abs(int(gap["end_sample"]) - sample),
        ),
    )
    return str(nearest["gap_id"])


def _first_divergence(local: np.ndarray, full: np.ndarray) -> int | None:
    if local.size != full.size:
        return int(min(local.size, full.size))
    differences = np.flatnonzero(local != full)
    if differences.size == 0:
        return None
    return int(differences[0])


def run_incremental(
    run_result: dict[str, Any],
    output_dir: Path | str,
    *,
    gap_id: str,
    gain: float = 1.0,
    anchor_offset_samples: int = 0,
) -> dict[str, Any]:
    """Recompute one gap (plus adjacent frames) and compare against full rerun."""

    output_dir = ensure_dir(output_dir)
    config = run_result["config"]
    truth = run_result["truth"]
    processing = config["processing"]
    tolerances = config["tolerances"]
    base_audio = np.asarray(run_result["pcm_float"], dtype=np.float64)
    baseline_audio = np.asarray(run_result["filled_audio"], dtype=np.float64).copy()
    gaps = list(run_result["detected_gaps"])
    pops = list(run_result["detected_pops"])
    frame_map_baseline = list(run_result["frame_map"])
    sample_rate = int(truth["sample_rate"])
    fps = float(truth["fps"])
    spf = float(truth["samples_per_frame"])
    frame_count = int(truth["frame_count"])

    target = next(
        (gap for gap in gaps if str(gap["gap_id"]) == str(gap_id)),
        None,
    )
    if target is None:
        raise ValueError(f"unknown gap id {gap_id!r}; available: {[g['gap_id'] for g in gaps]}")

    first_frame = int(np.floor(int(target["start_sample"]) / spf))
    last_frame = int(np.floor((int(target["end_sample"]) - 1) / spf))
    affected_first_frame = max(0, first_frame - 1)
    affected_last_frame = min(frame_count - 1, last_frame + 1)
    affected_start = frame_start_sample(affected_first_frame, sample_rate, fps)
    affected_end = frame_end_sample(affected_last_frame, sample_rate, fps)

    local_audio = baseline_audio.copy()
    changed_params = {
        "gain": float(gain),
        "anchor_offset_samples": int(anchor_offset_samples),
    }
    target_result = fill_gap(
        base_audio,
        target,
        pops,
        gaps,
        processing,
        gain=float(gain),
        anchor_offset_samples=int(anchor_offset_samples),
    )
    if target_result["status"] == "filled":
        local_audio[target_result["start_sample"] : target_result["end_sample"]] = target_result[
            "replacement"
        ]

    full_params = {
        str(gap["gap_id"]): {"gain": 1.0, "anchor_offset_samples": 0}
        for gap in gaps
    }
    full_params[str(gap_id)] = changed_params
    full_audio, full_results = fill_all_gaps(
        base_audio,
        gaps,
        pops,
        processing,
        full_params,
    )

    local_window = local_audio[affected_start:affected_end]
    full_window = full_audio[affected_start:affected_end]
    divergence_offset = _first_divergence(local_window, full_window)
    first_divergence_sample = (
        None if divergence_offset is None else int(affected_start + divergence_offset)
    )
    first_divergence_gap = (
        None
        if first_divergence_sample is None
        else _owning_gap(first_divergence_sample, gaps)
    )
    window_diff = np.abs(local_window - full_window)
    outside_mask = np.ones(local_audio.size, dtype=bool)
    outside_mask[affected_start:affected_end] = False
    untouched_baseline_diff = np.abs(local_audio[outside_mask] - baseline_audio[outside_mask])
    full_outside_diff = np.abs(full_audio[outside_mask] - baseline_audio[outside_mask])
    max_window_abs = float(np.max(window_diff)) if window_diff.size else 0.0
    max_untouched_abs = (
        float(np.max(untouched_baseline_diff)) if untouched_baseline_diff.size else 0.0
    )
    max_full_outside_abs = (
        float(np.max(full_outside_diff)) if full_outside_diff.size else 0.0
    )

    full_map = build_frame_map(
        frame_count,
        sample_rate,
        fps,
        gaps,
        pops,
    )
    local_map = [dict(row) for row in frame_map_baseline]
    for frame in range(affected_first_frame, affected_last_frame + 1):
        local_map[frame] = full_map[frame]
    mapping_mismatches = [
        frame
        for frame in range(affected_first_frame, affected_last_frame + 1)
        if local_map[frame] != full_map[frame]
    ]
    outside_mapping_mismatches = [
        frame
        for frame in range(frame_count)
        if frame < affected_first_frame or frame > affected_last_frame
        if local_map[frame] != frame_map_baseline[frame]
    ]

    local_pcm = np.clip(np.rint(local_audio * 32767.0), -32768, 32767).astype("<i2")
    full_pcm = np.clip(np.rint(full_audio * 32767.0), -32768, 32767).astype("<i2")
    baseline_pcm = np.clip(np.rint(baseline_audio * 32767.0), -32768, 32767).astype("<i2")
    pcm_divergence = _first_divergence(
        local_pcm[affected_start:affected_end],
        full_pcm[affected_start:affected_end],
    )
    untouched_pcm_diff = np.abs(
        local_pcm[outside_mask].astype(np.int32) - baseline_pcm[outside_mask].astype(np.int32)
    )
    max_untouched_pcm = (
        int(np.max(untouched_pcm_diff)) if untouched_pcm_diff.size else 0
    )

    write_npy(output_dir / "incremental_affected_local.npy", local_window)
    write_npy(output_dir / "incremental_affected_full.npy", full_window)
    write_npy(output_dir / "incremental_affected_diff.npy", window_diff)
    write_wav(output_dir / "soundtrack_incremental.wav", local_pcm, sample_rate)
    write_json(
        output_dir / "incremental_target_result.json",
        {
            key: value for key, value in target_result.items() if key != "replacement"
        },
    )

    parameter_changed = bool(abs(float(gain) - 1.0) > 1e-15 or int(anchor_offset_samples) != 0)
    passed = bool(
        first_divergence_sample is None
        and pcm_divergence is None
        and max_untouched_abs <= float(tolerances["incremental_abs"])
        and max_full_outside_abs <= float(tolerances["incremental_abs"])
        and max_untouched_pcm == 0
        and not mapping_mismatches
        and not outside_mapping_mismatches
    )
    report = {
        "status": "PASS" if passed else "FAIL",
        "adjusted_gap_id": str(gap_id),
        "changed_params": changed_params,
        "parameter_changed": parameter_changed,
        "target_result": {
            key: value for key, value in target_result.items() if key != "replacement"
        },
        "affected_frames": {
            "first": int(affected_first_frame),
            "last": int(affected_last_frame),
            "count": int(affected_last_frame - affected_first_frame + 1),
        },
        "affected_samples": {
            "start": int(affected_start),
            "end": int(affected_end),
            "count": int(affected_end - affected_start),
        },
        "sample_comparison": {
            "first_divergence_sample": first_divergence_sample,
            "first_divergence_gap_id": first_divergence_gap,
            "first_pcm_divergence_offset_in_window": (
                None if pcm_divergence is None else int(pcm_divergence)
            ),
            "affected_max_abs_difference": max_window_abs,
            "affected_pcm_exact": bool(pcm_divergence is None),
            "untouched_vs_baseline_max_abs_difference": max_untouched_abs,
            "untouched_abs_diff_greater_than_zero": int(
                np.count_nonzero(untouched_baseline_diff > 0.0)
            ),
            "untouched_pcm_max_abs_difference": max_untouched_pcm,
            "full_recompute_outside_affected_max_abs_difference": max_full_outside_abs,
        },
        "mapping_comparison": {
            "affected_frame_mismatches": mapping_mismatches,
            "outside_affected_unchanged": bool(not outside_mapping_mismatches),
            "outside_affected_mismatches": outside_mapping_mismatches,
        },
        "full_recompute": {
            "gap_count": len(full_results),
            "unfillable_gap_ids": [
                str(item["gap_id"])
                for item in full_results
                if item["status"] == "unfillable"
            ],
        },
        "artifacts": {
            "affected_local_npy": "incremental_affected_local.npy",
            "affected_full_npy": "incremental_affected_full.npy",
            "affected_diff_npy": "incremental_affected_diff.npy",
            "incremental_wav": "soundtrack_incremental.wav",
            "target_result_json": "incremental_target_result.json",
        },
    }
    write_json(output_dir / "incremental_report.json", report)
    return report

