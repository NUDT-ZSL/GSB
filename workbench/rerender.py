from __future__ import annotations

from typing import Any

import numpy as np

from .config import interval_frames
from .io_utils import contiguous_ranges
from .render import plan_sequence, render_sequence


def segment_reuse_report(
    config: dict[str, Any],
    timestamps: np.ndarray,
    affected_frames: set[int],
) -> list[dict[str, Any]]:
    report = []
    for segment in config["segments"]:
        indices = interval_frames(
            timestamps, float(segment["start"]), float(segment["end"])
        )
        rendered = [index for index in indices if index in affected_frames]
        reused = [index for index in indices if index not in affected_frames]
        report.append(
            {
                "segment_id": int(segment["id"]),
                "frame_range": [indices[0], indices[-1]] if indices else None,
                "frame_count": len(indices),
                "rendered_frame_count": len(rendered),
                "reused_frame_count": len(reused),
                "fully_reused": len(rendered) == 0,
                "rendered_frame_ranges": contiguous_ranges(rendered),
                "reused_frame_ranges": contiguous_ranges(reused),
            }
        )
    return report


def local_rerender(
    previous_frames: np.ndarray,
    previous_config: dict[str, Any],
    current_config: dict[str, Any],
    main_frames: np.ndarray,
    alpha: np.ndarray,
    foreground: np.ndarray,
    timestamps: np.ndarray,
    closure: dict[str, Any],
) -> tuple[np.ndarray, dict[str, Any]]:
    affected = [int(index) for index in closure["affected_frames"]]
    frames = np.asarray(previous_frames, dtype=np.uint8).copy()
    if affected:
        rendered, _ = render_sequence(
            current_config,
            main_frames,
            alpha,
            foreground,
            timestamps,
            frame_indices=affected,
        )
        frames[np.asarray(affected, dtype=np.int32)] = rendered
    decisions = plan_sequence(current_config, timestamps)
    unaffected = [
        index for index in range(len(timestamps)) if index not in set(affected)
    ]
    untouched_equal = bool(
        np.array_equal(
            frames[np.asarray(unaffected, dtype=np.int32)],
            np.asarray(previous_frames)[np.asarray(unaffected, dtype=np.int32)],
        )
    )
    set_affected = set(affected)
    reuse_segments = segment_reuse_report(current_config, timestamps, set_affected)
    metadata = {
        "kind": "local_rerender",
        "base_version": None,
        "changes": closure["changes"],
        "affected_frames": affected,
        "affected_ranges": closure["affected_ranges"],
        "rendered_frame_count": len(affected),
        "reused_frame_count": len(unaffected),
        "reused_ranges": contiguous_ranges(unaffected),
        "unaffected_pixels_equal_previous": untouched_equal,
        "segment_reuse": reuse_segments,
    }
    _ = previous_config
    return frames, {"metadata": metadata, "decisions": decisions}


def compare_sequences(
    local_frames: np.ndarray,
    full_frames: np.ndarray,
    affected_frames: list[int],
) -> dict[str, Any]:
    if local_frames.shape != full_frames.shape:
        return {
            "consistent": False,
            "reason": "shape_mismatch",
            "local_shape": list(local_frames.shape),
            "reference_shape": list(full_frames.shape),
        }
    different_pixels = np.any(local_frames != full_frames, axis=-1)
    per_frame_count = different_pixels.reshape(len(local_frames), -1).sum(axis=1)
    differing_frames = [int(index) for index in np.nonzero(per_frame_count)[0]]
    affected = set(int(index) for index in affected_frames)
    unaffected = [index for index in range(len(local_frames)) if index not in affected]
    outside_mismatch = int(per_frame_count[np.asarray(unaffected, dtype=np.int32)].sum()) if unaffected else 0
    inside_mismatch = int(per_frame_count[np.asarray(sorted(affected), dtype=np.int32)].sum()) if affected else 0
    report = {
        "consistent": len(differing_frames) == 0,
        "first_divergence_frame": differing_frames[0] if differing_frames else None,
        "differing_frame_count": len(differing_frames),
        "differing_frame_ranges": contiguous_ranges(differing_frames),
        "pixel_mismatch_count": int(per_frame_count.sum()),
        "inside_affected_pixel_mismatch_count": inside_mismatch,
        "outside_affected_pixel_mismatch_count": outside_mismatch,
        "outside_affected_pixels_equal": outside_mismatch == 0,
        "max_absolute_channel_difference": int(
            np.max(
                np.abs(
                    local_frames.astype(np.int16) - full_frames.astype(np.int16)
                )
            )
        ),
        "reference": "full_rerender",
    }
    return report
