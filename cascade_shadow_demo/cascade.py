"""Camera-depth cascade splitting and overlap transition geometry."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import CascadeConfig, RenderConfig
from .math3d import project_perspective
from .scene import CameraFrame, Scene


@dataclass
class CascadeRow:
    cascade_id: int
    near_depth: float
    far_depth: float
    depth_span: float
    sample_count: int
    weight_mass: float
    median_sample_depth: float
    active: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "cascade_id": self.cascade_id,
            "near_depth": self.near_depth,
            "far_depth": self.far_depth,
            "depth_span": self.depth_span,
            "sample_count": self.sample_count,
            "triangle_samples": self.sample_count,
            "weight_mass": self.weight_mass,
            "median_sample_depth": self.median_sample_depth,
            "active": self.active,
        }


@dataclass
class TransitionBand:
    boundary_index: int
    boundary_depth: float
    near_cascade_id: int
    far_cascade_id: int
    requested_width: float
    effective_width: float
    overlap_near: float
    overlap_far: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "boundary_index": self.boundary_index,
            "boundary_depth": self.boundary_depth,
            "near_cascade_id": self.near_cascade_id,
            "far_cascade_id": self.far_cascade_id,
            "requested_width": self.requested_width,
            "effective_width": self.effective_width,
            "overlap_near": self.overlap_near,
            "overlap_far": self.overlap_far,
        }


@dataclass
class SplitPlan:
    frame_index: int
    frame_phase: str
    boundaries: np.ndarray
    rows: list[CascadeRow]
    bands: list[TransitionBand]
    depth_min: float
    depth_max: float
    distribution_count: int
    split_mode: str
    requested_count: int
    active_count: int
    sample_source: str = "triangle_centroids"
    notes: list[str] = field(default_factory=list)

    def table_rows(self) -> list[dict[str, Any]]:
        rows = []
        for row in self.rows:
            item = row.to_dict()
            item.update(
                {
                    "frame_index": self.frame_index,
                    "frame_phase": self.frame_phase,
                    "split_mode": self.split_mode,
                    "boundary_before": float(self.boundaries[row.cascade_id]),
                    "boundary_after": float(self.boundaries[row.cascade_id + 1]),
                }
            )
            rows.append(item)
        return rows

    def band_rows(self) -> list[dict[str, Any]]:
        return [band.to_dict() for band in self.bands]


def weighted_quantile(values: np.ndarray, weights: np.ndarray, quantile: float) -> float:
    values_array = np.asarray(values, dtype=np.float64)
    weights_array = np.asarray(weights, dtype=np.float64)
    order = np.argsort(values_array, kind="stable")
    sorted_values = values_array[order]
    sorted_weights = weights_array[order]
    cumulative = np.cumsum(sorted_weights)
    total = float(cumulative[-1])
    if total <= 0:
        return float(np.quantile(values_array, quantile))
    normalized = cumulative / total
    return float(np.interp(quantile, normalized, sorted_values))


def collect_camera_depth_distribution(
    scene: Scene, frame: CameraFrame, render_config: RenderConfig
) -> tuple[np.ndarray, np.ndarray]:
    basis = frame.basis()
    depths: list[np.ndarray] = []
    weights: list[np.ndarray] = []
    for mesh in scene.meshes:
        coords = basis.coordinates(mesh.vertices)
        projected = project_perspective(
            coords, render_config.width, render_config.height, frame.fov_y_deg
        )
        face_coords = coords[mesh.faces]
        face_proj = projected[mesh.faces]
        face_depth = face_coords[:, :, 2].mean(axis=1)
        front = np.any(face_coords[:, :, 2] > frame.near, axis=1)
        x_min = np.min(face_proj[..., 0], axis=1)
        x_max = np.max(face_proj[..., 0], axis=1)
        y_min = np.min(face_proj[..., 1], axis=1)
        y_max = np.max(face_proj[..., 1], axis=1)
        overlaps_screen = (
            (x_max > -8.0)
            & (x_min < render_config.width + 8.0)
            & (y_max > -8.0)
            & (y_min < render_config.height + 8.0)
        )
        mask = front & overlaps_screen & np.isfinite(face_depth) & (face_depth > 0)
        if np.any(mask):
            depths.append(face_depth[mask])
            weights.append(np.ones(int(np.count_nonzero(mask)), dtype=np.float64))
    if not depths:
        raise RuntimeError("No visible triangle depth samples found for cascade splitting")
    return np.concatenate(depths), np.concatenate(weights)


def collect_depth_buffer_distribution(depth_buffer: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    values = np.asarray(depth_buffer, dtype=np.float64).ravel()
    values = values[np.isfinite(values) & (values > 0.0) & (values < 1e6)]
    if values.size == 0:
        raise RuntimeError("Camera depth buffer contains no valid samples for cascade splitting")
    weights = np.ones(values.shape, dtype=np.float64)
    return values, weights


def build_split_distribution(
    scene: Scene,
    frame: CameraFrame,
    depth_buffer: np.ndarray,
    tea_source_mass: float = 4.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Combine visible raster depths with deterministic tea-center samples.

    The depth buffer represents screen-area coverage of the generated grids.
    Tea centers are retained as high-density semantic samples so density-adaptive
    boundaries can separate the dense rolling pile from sparse baking trays.
    """
    buffer_values, _ = collect_depth_buffer_distribution(depth_buffer)
    buffer_weights = np.full(buffer_values.shape, 1.0 / max(1, buffer_values.size), dtype=np.float64)
    tea_centers = np.asarray([record["center"] for record in scene.tea_distribution], dtype=np.float64)
    tea_depths = frame.basis().coordinates(tea_centers)[:, 2]
    finite_tea = np.isfinite(tea_depths) & (tea_depths > 0.0)
    tea_depths = tea_depths[finite_tea]
    tea_weights = np.full(
        tea_depths.shape,
        float(tea_source_mass) / max(1, tea_depths.size),
        dtype=np.float64,
    )
    values = np.concatenate([buffer_values, tea_depths])
    weights = np.concatenate([buffer_weights, tea_weights])
    return values, weights


def _valley_adjust_boundaries(
    boundaries: np.ndarray, depths: np.ndarray, weights: np.ndarray, config: CascadeConfig
) -> list[str]:
    notes: list[str] = []
    bins = 128
    histogram, edges = np.histogram(depths, bins=bins, weights=weights)
    centers = (edges[:-1] + edges[1:]) / 2.0
    interval = (boundaries[-1] - boundaries[0]) / max(1, len(boundaries) - 1)
    window = config.valley_window_fraction * interval
    for index in range(1, len(boundaries) - 1):
        raw = float(boundaries[index])
        candidates = np.where(np.abs(centers - raw) <= window)[0]
        if candidates.size == 0:
            continue
        densities = histogram[candidates]
        minimum_density = float(np.min(densities))
        best = candidates[np.where(densities == minimum_density)[0]]
        chosen = int(best[np.argmin(np.abs(centers[best] - raw))])
        adjusted = float(centers[chosen])
        if abs(adjusted - raw) > 1e-6:
            notes.append(
                f"boundary_{index}: valley-adjusted {raw:.4f}m -> {adjusted:.4f}m "
                f"(histogram density {minimum_density:.1f})"
            )
        boundaries[index] = adjusted
    return notes


def compute_split_plan(
    scene: Scene,
    frame: CameraFrame,
    render_config: RenderConfig,
    cascade_config: CascadeConfig,
    distribution: tuple[np.ndarray, np.ndarray] | None = None,
    sample_source: str = "triangle_centroids",
) -> SplitPlan:
    if distribution is None:
        depths, weights = collect_camera_depth_distribution(scene, frame, render_config)
        sample_source = "triangle_centroids"
    else:
        depths, weights = distribution
    raw_min = float(np.min(depths))
    raw_max = float(np.max(depths))
    raw_span = max(raw_max - raw_min, 1e-6)
    depth_min = max(float(frame.near), float(cascade_config.near), raw_min - 0.015 * raw_span)
    depth_max = min(float(frame.far), float(cascade_config.far), raw_max + 0.015 * raw_span)
    if depth_max <= depth_min:
        raise ValueError("Camera depth range is empty after applying near/far constraints")

    requested_count = max(1, int(cascade_config.count))
    k = requested_count
    t = np.linspace(0.0, 1.0, k + 1)
    log_boundaries = depth_min * np.power(depth_max / depth_min, t)

    if cascade_config.split_mode == "uniform":
        boundaries = depth_min + (depth_max - depth_min) * t
        notes = ["uniform depth partition"]
    elif cascade_config.split_mode == "logarithmic":
        boundaries = log_boundaries.copy()
        notes = ["logarithmic depth partition"]
    else:
        quantile_boundaries = np.empty(k + 1, dtype=np.float64)
        quantile_boundaries[0] = depth_min
        quantile_boundaries[-1] = depth_max
        for index in range(1, k):
            quantile_boundaries[index] = weighted_quantile(depths, weights, index / k)
        log_weight = float(np.clip(cascade_config.split_log_weight, 0.0, 1.0))
        boundaries = np.empty(k + 1, dtype=np.float64)
        boundaries[0] = depth_min
        boundaries[-1] = depth_max
        for index in range(1, k):
            q = max(quantile_boundaries[index], depth_min + 1e-6)
            log_b = max(log_boundaries[index], depth_min + 1e-6)
            boundaries[index] = float(np.exp((1.0 - log_weight) * np.log(q) + log_weight * np.log(log_b)))
        notes = [
            "density-adaptive boundaries blend weighted depth quantiles with logarithmic CSM spacing",
            f"log_weight={log_weight:.2f}",
        ]
        notes.extend(_valley_adjust_boundaries(boundaries, depths, weights, cascade_config))

    min_gap = 0.025 * (depth_max - depth_min) / max(1, k)
    for index in range(1, k):
        boundaries[index] = max(float(boundaries[index]), boundaries[index - 1] + min_gap)
    for index in range(k - 1, 0, -1):
        boundaries[index] = min(float(boundaries[index]), boundaries[index + 1] - min_gap)
    boundaries[0] = depth_min
    boundaries[-1] = depth_max
    boundaries = np.maximum.accumulate(boundaries)

    rows: list[CascadeRow] = []
    for index in range(k):
        near = float(boundaries[index])
        far = float(boundaries[index + 1])
        if index == k - 1:
            mask = (depths >= near - 1e-9) & (depths <= far + 1e-9)
        else:
            mask = (depths >= near - 1e-9) & (depths < far + 1e-9)
        count = int(np.count_nonzero(mask))
        mass = float(np.sum(weights[mask]))
        median_depth = float(np.median(depths[mask])) if count else float((near + far) / 2.0)
        rows.append(
            CascadeRow(
                cascade_id=index,
                near_depth=near,
                far_depth=far,
                depth_span=far - near,
                sample_count=count,
                weight_mass=mass,
                median_sample_depth=median_depth,
                active=(far - near > 1e-5 and count > 0),
            )
        )

    bands: list[TransitionBand] = []
    requested_width = float(cascade_config.transition_width)
    for boundary_index in range(1, k):
        left_span = float(boundaries[boundary_index] - boundaries[boundary_index - 1])
        right_span = float(boundaries[boundary_index + 1] - boundaries[boundary_index])
        half = min(requested_width / 2.0, 0.45 * min(left_span, right_span))
        effective_width = 2.0 * half
        boundary_depth = float(boundaries[boundary_index])
        bands.append(
            TransitionBand(
                boundary_index=boundary_index,
                boundary_depth=boundary_depth,
                near_cascade_id=boundary_index - 1,
                far_cascade_id=boundary_index,
                requested_width=requested_width,
                effective_width=effective_width,
                overlap_near=boundary_depth - half,
                overlap_far=boundary_depth + half,
            )
        )

    active_count = sum(1 for row in rows if row.active)
    notes.append(f"distribution samples={depths.size}; active cascades={active_count}/{k}")
    return SplitPlan(
        frame_index=frame.index,
        frame_phase=frame.phase,
        boundaries=boundaries,
        rows=rows,
        bands=bands,
        depth_min=depth_min,
        depth_max=depth_max,
        distribution_count=int(depths.size),
        split_mode=cascade_config.split_mode,
        requested_count=k,
        active_count=active_count,
        sample_source=sample_source,
        notes=notes,
    )


def cascade_weights(depth: np.ndarray, plan: SplitPlan) -> np.ndarray:
    """Return linear depth-proportional blend weights with shape (K, H, W)."""
    k = len(plan.rows)
    weights = np.zeros((k, *depth.shape), dtype=np.float32)
    valid = np.isfinite(depth)
    if not np.any(valid):
        return weights
    boundary = plan.boundaries
    hard = np.digitize(depth, boundary[1:-1])
    hard = np.clip(hard, 0, k - 1)
    for cascade_id in range(k):
        weights[cascade_id] = np.where(valid & (hard == cascade_id), 1.0, 0.0).astype(np.float32)
    for band in plan.bands:
        mask = valid & (depth >= band.overlap_near) & (depth <= band.overlap_far)
        if not np.any(mask):
            continue
        t = (depth[mask] - band.overlap_near) / max(band.effective_width, 1e-9)
        t = np.clip(t, 0.0, 1.0)
        near_id = band.near_cascade_id
        far_id = band.far_cascade_id
        weights[near_id][mask] = (1.0 - t).astype(np.float32)
        weights[far_id][mask] = t.astype(np.float32)
    total = np.sum(weights, axis=0, keepdims=True)
    weights = np.divide(weights, np.maximum(total, 1e-8), out=np.zeros_like(weights))
    return weights


def trajectory_split_table(scene: Scene, config: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for frame in scene.track.frames:
        plan = compute_split_plan(scene, frame, config.render, config.cascades)
        for row in plan.table_rows():
            rows.append(
                {
                    "frame_index": frame.index,
                    "frame_phase": frame.phase,
                    "cascade_id": row["cascade_id"],
                    "near_depth": round(row["near_depth"], 6),
                    "far_depth": round(row["far_depth"], 6),
                    "depth_span": round(row["depth_span"], 6),
                    "triangle_samples": row["triangle_samples"],
                    "active": row["active"],
                    "boundary": round(float(plan.boundaries[row["cascade_id"] + 1]), 6),
                }
            )
    return rows
