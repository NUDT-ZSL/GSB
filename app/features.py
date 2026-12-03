"""Appearance feature extraction and reference optical-flow motion fusion."""

from __future__ import annotations

from typing import Callable, Any

import numpy as np

from .config import CompletionParams
from .detect import DetectedSegment
from .imaging import (
    appearance_descriptor,
    connected_components,
    foreground_mask,
    temporal_median_background,
)
from .flow import aggregate_motion
from .imaging import angle_between_vectors
from .render import build_background as render_background

FlowFn = Callable[[np.ndarray, np.ndarray], np.ndarray]


def build_background(
    frames: np.ndarray, mask: np.ndarray, seed: int | None = None
) -> np.ndarray:
    """Static road background used by foreground masking.

    When the fixed deterministic seed is available (the workbench receives it
    as a parameter), the exact deterministic road texture is reconstructed via
    the shared renderer. This avoids temporal-median contamination when a large
    foreground block covers many frames. Without a seed, fall back to a median
    over intact (unmasked) frames.
    """
    frames = np.asarray(frames)
    if seed is not None:
        return render_background(int(seed), int(frames.shape[1]), int(frames.shape[2]))
    intact = frames[np.asarray(mask) == 0]
    if intact.shape[0] == 0:
        raise ValueError("没有完好帧可用于估计背景")
    return temporal_median_background(intact)


def _pair_motion(
    frame_a: np.ndarray,
    frame_b: np.ndarray,
    background: np.ndarray,
    params: CompletionParams,
    flow_fn: FlowFn,
) -> tuple[float, float, int]:
    flow = flow_fn(frame_a, frame_b)
    support = foreground_mask(frame_a, background, params.fg_color_dist)
    return aggregate_motion(flow, support)


def _bbox_velocity(
    frames: np.ndarray,
    frame_a: int,
    frame_b: int,
    background: np.ndarray,
    color_dist: float,
) -> tuple[float, float] | None:
    """Integer bounding-box displacement of the dominant block between frames."""
    params_a = extract_block_params(frames[frame_a], background, color_dist)
    params_b = extract_block_params(frames[frame_b], background, color_dist)
    if params_a is None or params_b is None:
        return None
    ax, ay = params_a["top_left"]
    bx, by = params_b["top_left"]
    return float(bx - ax), float(by - ay)


def _refine_side_velocity(
    flow_vector: tuple[float, float],
    bbox_vector: tuple[float, float] | None,
) -> tuple[float, float]:
    """Blend optical-flow velocity with robust component displacement."""
    if bbox_vector is None:
        return flow_vector
    return (
        0.6 * flow_vector[0] + 0.4 * bbox_vector[0],
        0.6 * flow_vector[1] + 0.4 * bbox_vector[1],
    )


def _cross_is_consistent(
    cross_velocity: tuple[float, float], side_velocity: tuple[float, float]
) -> bool:
    """Sanity gate for the long cross-gap estimate against side evidence."""
    cross_speed = float(np.hypot(*cross_velocity))
    side_speed = float(np.hypot(*side_velocity))
    if side_speed < 0.5:
        return cross_speed < 0.5
    if cross_speed < 0.35 * side_speed or cross_speed > 2.5 * side_speed:
        return False
    angle = angle_between_vectors(cross_velocity, side_velocity)
    return angle <= 25.0


def estimate_motion_condition(
    frames: np.ndarray,
    mask: np.ndarray,
    segment: DetectedSegment,
    params: CompletionParams,
    flow_fn: FlowFn,
    background: np.ndarray | None = None,
) -> dict[str, Any]:
    """Estimate before/after/cross-gap motion and a fused per-frame velocity.

    All velocities are pixels per original frame. The cross-gap flow is divided
    by the number of frame steps between ``start-1`` and ``end+1``.
    """
    frames = np.asarray(frames)
    mask_arr = np.asarray(mask)
    if background is None:
        background = build_background(frames, mask_arr)

    before_refs = segment.before_refs
    after_refs = segment.after_refs

    before_flow: tuple[float, float] = (0.0, 0.0)
    before_counts: list[int] = []
    before_bbox: tuple[float, float] | None = None
    if len(before_refs) >= 2:
        first, second = before_refs[-2], before_refs[-1]
        vector = _pair_motion(frames[first], frames[second], background, params, flow_fn)
        before_flow = (vector[0], vector[1])
        before_counts.append(vector[2])
        before_bbox = _bbox_velocity(
            frames, first, second, background, params.fg_color_dist
        )
    v_before = _refine_side_velocity(before_flow, before_bbox)

    after_flow: tuple[float, float] = (0.0, 0.0)
    after_counts: list[int] = []
    after_bbox: tuple[float, float] | None = None
    if len(after_refs) >= 2:
        first, second = after_refs[0], after_refs[1]
        vector = _pair_motion(frames[first], frames[second], background, params, flow_fn)
        after_flow = (vector[0], vector[1])
        after_counts.append(vector[2])
        after_bbox = _bbox_velocity(
            frames, first, second, background, params.fg_color_dist
        )
    v_after = _refine_side_velocity(after_flow, after_bbox)

    cross_steps = (segment.end + 1) - (segment.start - 1)
    cross_raw = _pair_motion(
        frames[segment.start - 1],
        frames[segment.end + 1],
        background,
        params,
        flow_fn,
    )
    v_cross = (cross_raw[0] / cross_steps, cross_raw[1] / cross_steps)

    side_consensus = (
        0.5 * v_before[0] + 0.5 * v_after[0],
        0.5 * v_before[1] + 0.5 * v_after[1],
    )
    cross_trusted = _cross_is_consistent(v_cross, side_consensus)

    # Whole-gap geometric anchor: dominant-block bbox displacement between the
    # two intact boundary frames, expressed per frame. This is independent of
    # large-displacement flow search range and is exact for integer motion.
    before_boundary_block = extract_block_params(
        frames[segment.start - 1], background, params.fg_color_dist
    )
    after_boundary_block = extract_block_params(
        frames[segment.end + 1], background, params.fg_color_dist
    )
    span_bbox: tuple[float, float] | None = None
    if before_boundary_block is not None and after_boundary_block is not None:
        bx0, by0 = before_boundary_block["top_left"]
        bx1, by1 = after_boundary_block["top_left"]
        span_bbox = (
            (float(bx1) - float(bx0)) / cross_steps,
            (float(by1) - float(by0)) / cross_steps,
        )
    span_trusted = (
        span_bbox is not None and _cross_is_consistent(span_bbox, side_consensus)
        if (before_counts or after_counts)
        else span_bbox is not None
    )

    # Trajectory condition is driven by the reliable flanking reference pairs.
    # The long cross-gap estimate is a diagnostic and only enters when no side
    # pair is available or when it passes the consistency gate.
    side_available = bool(before_counts or after_counts)
    if side_available:
        flow_consensus = side_consensus if (before_counts and after_counts) else (
            v_before if before_counts else v_after
        )
        if span_trusted and span_bbox is not None:
            v_fused = (
                0.65 * span_bbox[0] + 0.35 * flow_consensus[0],
                0.65 * span_bbox[1] + 0.35 * flow_consensus[1],
            )
        else:
            v_fused = flow_consensus
        if not cross_trusted:
            v_cross_report = {"dx": v_cross[0], "dy": v_cross[1], "trusted": False}
        else:
            v_cross_report = {"dx": v_cross[0], "dy": v_cross[1], "trusted": True}
    elif cross_raw[2] > 0:
        v_fused = v_cross
        cross_trusted = True
        v_cross_report = {"dx": v_cross[0], "dy": v_cross[1], "trusted": True}
    else:
        v_fused = (0.0, 0.0)
        cross_trusted = False
        v_cross_report = {"dx": v_cross[0], "dy": v_cross[1], "trusted": False}

    return {
        "v_before": {"dx": float(v_before[0]), "dy": float(v_before[1]), "support_pixels": int(sum(before_counts))},
        "v_after": {"dx": float(v_after[0]), "dy": float(v_after[1]), "support_pixels": int(sum(after_counts))},
        "v_cross": {
            "dx": float(v_cross_report["dx"]),
            "dy": float(v_cross_report["dy"]),
            "raw_dx": float(v_cross[0]),
            "raw_dy": float(v_cross[1]),
            "trusted": bool(cross_trusted),
            "support_pixels": int(cross_raw[2]),
            "cross_steps": int(cross_steps),
        },
        "v_fused": {"dx": v_fused[0], "dy": v_fused[1]},
        "bbox_velocity_before": None if before_bbox is None else {"dx": before_bbox[0], "dy": before_bbox[1]},
        "bbox_velocity_after": None if after_bbox is None else {"dx": after_bbox[0], "dy": after_bbox[1]},
        "v_span_bbox": None if span_bbox is None else {"dx": span_bbox[0], "dy": span_bbox[1], "trusted": bool(span_trusted)},
        "fusion_rule": "side flow+bbox pairs; trajectory = 0.65*gap-span bbox + 0.35*side flow consensus; cross gated",
    }


def extract_block_params(
    frame: np.ndarray, background: np.ndarray, color_dist: float
) -> dict[str, Any] | None:
    """Recover the dominant foreground block's render parameters."""
    mask = foreground_mask(frame, background, color_dist)
    components = connected_components(mask, min_area=24)
    if not components:
        return None
    component = components[0]
    y0, x0, y1, x1 = component["bbox"]
    height = int(y1 - y0)
    width = int(x1 - x0)
    inset_y = max(2, height // 6)
    inset_x = max(2, width // 6)
    interior = frame[y0 + inset_y:y1 - inset_y, x0 + inset_x:x1 - inset_x]
    pixels = interior.reshape(-1, 3).astype(np.float64)
    color = np.median(pixels, axis=0) if pixels.size else np.asarray(frame[y0:y1, x0:x1].reshape(-1, 3).mean(axis=0))
    return {
        "color": [int(round(float(c))) for c in color],
        "width": width,
        "height": height,
        "top_left": [int(x0), int(y0)],
        "area": int(component["area"]),
        "bbox": [int(y0), int(x0), int(y1), int(x1)],
    }


def extract_appearance_condition(
    frames: np.ndarray,
    segment: DetectedSegment,
    background: np.ndarray,
    params: CompletionParams,
) -> dict[str, Any]:
    """Compute aggregated appearance descriptor and structured render params."""
    ref_indices = segment.before_refs + segment.after_refs
    descriptors = [appearance_descriptor(frames[index]) for index in ref_indices]
    descriptor_matrix = np.stack(descriptors, axis=0)
    condition_descriptor = np.mean(descriptor_matrix, axis=0)

    before_boundary = extract_block_params(
        frames[segment.start - 1], background, params.fg_color_dist
    )
    after_boundary = extract_block_params(
        frames[segment.end + 1], background, params.fg_color_dist
    )

    all_ref_pixels = np.concatenate(
        [frames[index].reshape(-1, 3).astype(np.float64) for index in ref_indices], axis=0
    )
    road_color = np.median(all_ref_pixels, axis=0)

    descriptor_norms = [float(np.linalg.norm(d)) for d in descriptors]
    return {
        "descriptor_dim": int(condition_descriptor.shape[0]),
        "condition_descriptor": condition_descriptor,
        "descriptor_norm": float(np.linalg.norm(condition_descriptor)),
        "per_ref_descriptor_norms": descriptor_norms,
        "road_color": [int(round(float(c))) for c in road_color],
        "block_at_before": before_boundary,
        "block_at_after": after_boundary,
        "reference_indices": list(ref_indices),
    }
