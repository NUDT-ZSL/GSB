"""Absolute scale estimation from stage motion and a background reference marker."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

@dataclass
class ScaleObservation:
    source: str
    frame_pair: tuple[int, int]
    physical_quantity_mm: float
    reconstructed_quantity: float
    scale: float
    residual_mm: float
    detail: dict = field(default_factory=dict)


@dataclass
class ScaleEstimate:
    scale: float
    source: str
    observations: list
    conflict: bool
    conflict_detail: str
    stage_scale: float | None
    marker_scale: float | None


def stage_scale_observations(pose_results: dict, known_translation_mm: np.ndarray) -> list[ScaleObservation]:
    known = np.asarray(known_translation_mm, dtype=np.float64)
    known_norm = float(np.linalg.norm(known))
    observations = []
    for (f0, f1), result in pose_results.items():
        if not result.reliable or result.t is None:
            continue
        t_hat = np.asarray(result.t, dtype=np.float64).ravel()
        # Signed scale: aligns orientation and magnitude simultaneously.
        signed = float(np.dot(known, t_hat))
        scale = signed / float(np.dot(t_hat, t_hat))
        residual = abs(abs(scale) * np.linalg.norm(t_hat) - known_norm)
        observations.append(
            ScaleObservation(
                source="stage",
                frame_pair=(f0, f1),
                physical_quantity_mm=known_norm,
                reconstructed_quantity=float(np.linalg.norm(t_hat)),
                scale=scale,
                residual_mm=residual,
                detail={"known_vector_mm": known.tolist(), "estimated_unit_t": t_hat.tolist()},
            )
        )
    return observations


def marker_scale_observations(marker_projections: dict, frame_matches: dict,
                              side_mm: float) -> list[ScaleObservation]:
    """Scale from the marker's projected side length in each frame."""
    observations = []
    for fid, payload in marker_projections.items():
        corners = np.asarray(payload["corner_uv"], dtype=np.float64)
        depths = np.asarray(payload["depth_mm"], dtype=np.float64)
        if np.any(depths <= 0.05):
            continue
        side_px = float(np.mean([
            np.linalg.norm(corners[0] - corners[1]),
            np.linalg.norm(corners[1] - corners[2]),
            np.linalg.norm(corners[2] - corners[3]),
            np.linalg.norm(corners[3] - corners[0]),
        ]))
        # side_px = f * side_mm / depth  =>  scale anchor via known side.
        mean_depth = float(np.mean(depths))
        # In reconstruction units the same relation gives depth_recon; ratio is scale.
        observations.append(
            ScaleObservation(
                source="marker",
                frame_pair=(fid, fid),
                physical_quantity_mm=side_mm,
                reconstructed_quantity=side_px,
                scale=np.nan,  # resolved after reconstruction; placeholder
                residual_mm=np.nan,
                detail={"side_px": side_px, "mean_depth_mm_gt": mean_depth},
            )
        )
    return observations


def resolve_marker_scale(marker_observations: list, reconstructed_marker_points: np.ndarray,
                         side_mm: float) -> tuple[float, list[ScaleObservation]]:
    """Recompute marker scale once reconstructed marker corner points exist."""
    pts = np.asarray(reconstructed_marker_points, dtype=np.float64)
    if pts.shape[0] < 4:
        return float("nan"), marker_observations
    side_recon = float(np.mean([
        np.linalg.norm(pts[0] - pts[1]),
        np.linalg.norm(pts[1] - pts[2]),
        np.linalg.norm(pts[2] - pts[3]),
        np.linalg.norm(pts[3] - pts[0]),
    ]))
    scale = side_mm / max(side_recon, 1e-12)
    resolved = []
    for obs in marker_observations:
        residual = abs(scale * side_recon - side_mm)
        resolved.append(
            ScaleObservation(
                source="marker",
                frame_pair=obs.frame_pair,
                physical_quantity_mm=side_mm,
                reconstructed_quantity=side_recon,
                scale=scale,
                residual_mm=residual,
                detail=obs.detail,
            )
        )
    return scale, resolved


def estimate_scale(pose_results: dict, known_translation_mm: np.ndarray,
                   marker_observations: list, marker_recon_corners: np.ndarray | None,
                   side_mm: float, tolerance: float, preferred: str) -> ScaleEstimate:
    stage_obs = stage_scale_observations(pose_results, known_translation_mm)
    stage_scale = float(np.median([o.scale for o in stage_obs])) if stage_obs else None
    marker_scale = float("nan")
    resolved_marker = marker_observations
    if marker_recon_corners is not None:
        marker_scale, resolved_marker = resolve_marker_scale(
            marker_observations, marker_recon_corners, side_mm
        )

    conflict = False
    detail = ""
    if stage_scale is not None and not np.isnan(marker_scale):
        relative_gap = abs(stage_scale - marker_scale) / max(abs(stage_scale), 1e-12)
        if relative_gap > tolerance:
            conflict = True
            detail = (
                f"scale_conflict: stage {stage_scale:.5f} vs marker {marker_scale:.5f}, "
                f"relative gap {relative_gap:.3%} > tolerance {tolerance:.3%}"
            )

    if stage_scale is not None and (preferred == "stage" or np.isnan(marker_scale)):
        chosen, source = stage_scale, "stage"
    elif not np.isnan(marker_scale):
        chosen, source = marker_scale, "marker"
    elif stage_obs:
        chosen, source = stage_scale, "stage"
    else:
        # All poses unreliable: degrade gracefully with unit scale so the
        # pipeline still emits a fully structured, explicitly flagged report.
        chosen, source = 1.0, "unavailable"
        conflict = True
        detail = (
            "scale_unavailable: every frame pose was unreliable, so neither stage "
            "motion nor the reference marker could anchor an absolute scale"
        )

    return ScaleEstimate(
        scale=chosen,
        source=source,
        observations=stage_obs + resolved_marker,
        conflict=conflict,
        conflict_detail=detail,
        stage_scale=stage_scale,
        marker_scale=None if np.isnan(marker_scale) else marker_scale,
    )
