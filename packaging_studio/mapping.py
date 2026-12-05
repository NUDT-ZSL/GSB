from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any

import numpy as np

from .config import KernelConfig
from .geometry import GeometryResult, build_geometry, polygon_centroid


@dataclass
class FoldFrame:
    fold_id: str
    panel_id: str
    origin: np.ndarray
    axis: np.ndarray
    inward_normal: np.ndarray
    length_px: float
    depth_px: float
    edge_orientation_deg: float
    direction_compensation_rotation_deg: float
    fold_angle_deg: float

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["origin"] = [float(v) for v in self.origin]
        data["axis"] = [float(v) for v in self.axis]
        data["inward_normal"] = [float(v) for v in self.inward_normal]
        return data


def fold_frame_for_panel(panel: dict[str, Any], fold: dict[str, Any]) -> FoldFrame:
    points = fold["points"]
    origin = np.asarray(points[0], dtype=np.float64)
    end = np.asarray(points[-1], dtype=np.float64)
    delta = end - origin
    length = float(np.hypot(delta[0], delta[1]))
    if length < 1e-12:
        length = 1.0
    axis = delta / length

    panel_center = np.asarray(polygon_centroid(panel["polygon"]), dtype=np.float64)
    normal_candidates = [
        np.asarray([-axis[1], axis[0]], dtype=np.float64),
        np.asarray([axis[1], -axis[0]], dtype=np.float64),
    ]
    inward_normal = max(normal_candidates, key=lambda n: float(np.dot(panel_center - origin, n)))

    vertices = np.asarray(panel["polygon"], dtype=np.float64)
    depths = (vertices - origin) @ inward_normal
    depth = max(1.0, float(np.max(depths)))

    edge_angle = float(np.degrees(np.arctan2(axis[1], axis[0])) % 360.0)
    compensation = (-edge_angle) % 360.0
    return FoldFrame(
        fold_id=str(fold["id"]),
        panel_id=str(panel["id"]),
        origin=origin,
        axis=axis,
        inward_normal=inward_normal,
        length_px=length,
        depth_px=depth,
        edge_orientation_deg=round(edge_angle, 6),
        direction_compensation_rotation_deg=round(compensation, 6),
        fold_angle_deg=float(fold.get("angle_deg", 90.0)),
    )


def source_point_to_target(frame: FoldFrame, source_point: tuple[float, float],
                           target_width: int, target_height: int) -> tuple[np.ndarray, dict[str, float]]:
    point = np.asarray(source_point, dtype=np.float64)
    relative = point - frame.origin
    u = float(relative @ frame.axis)
    v = float(relative @ frame.inward_normal)
    target_x = u / frame.length_px * float(target_width)
    target_y = v / frame.depth_px * float(target_height)
    return np.asarray([target_x, target_y], dtype=np.float64), {"u_px": u, "v_px": v}


def target_grid_in_source(frame: FoldFrame, target_width: int,
                          target_height: int) -> tuple[np.ndarray, np.ndarray]:
    target_x_centers = (np.arange(target_width, dtype=np.float64) + 0.5) / target_width * frame.length_px
    target_y_centers = (np.arange(target_height, dtype=np.float64) + 0.5) / target_height * frame.depth_px
    u_grid, v_grid = np.meshgrid(target_x_centers, target_y_centers)
    source_x = frame.origin[0] + frame.axis[0] * u_grid + frame.inward_normal[0] * v_grid
    source_y = frame.origin[1] + frame.axis[1] * u_grid + frame.inward_normal[1] * v_grid
    return source_x, source_y


def sample_bilinear(image: np.ndarray, source_x_geom: np.ndarray,
                     source_y_geom: np.ndarray) -> np.ndarray:
    """Sample an array using continuous geometry coordinates.

    Geometry coordinate p is the center of pixel index p-0.5 in array-index
    convention; therefore geometry coordinates are shifted by 0.5 here.
    """
    x = source_x_geom - 0.5
    y = source_y_geom - 0.5
    height, width = image.shape[:2]
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    x1 = x0 + 1
    y1 = y0 + 1
    wx = (x - x0).astype(np.float64)
    wy = (y - y0).astype(np.float64)
    x0c = np.clip(x0, 0, width - 1)
    x1c = np.clip(x1, 0, width - 1)
    y0c = np.clip(y0, 0, height - 1)
    y1c = np.clip(y1, 0, height - 1)

    if image.ndim == 2:
        value = (
            image[y0c, x0c].astype(np.float64) * (1 - wx) * (1 - wy)
            + image[y0c, x1c].astype(np.float64) * wx * (1 - wy)
            + image[y1c, x0c].astype(np.float64) * (1 - wx) * wy
            + image[y1c, x1c].astype(np.float64) * wx * wy
        )
        return value

    channels = image.shape[2]
    weights = [
        ((1 - wx) * (1 - wy))[..., None],
        (wx * (1 - wy))[..., None],
        ((1 - wx) * wy)[..., None],
        (wx * wy)[..., None],
    ]
    samples = [
        image[y0c, x0c, :channels].astype(np.float64),
        image[y0c, x1c, :channels].astype(np.float64),
        image[y1c, x0c, :channels].astype(np.float64),
        image[y1c, x1c, :channels].astype(np.float64),
    ]
    return sum(sample * weight for sample, weight in zip(samples, weights))


def resample_to_target(image: np.ndarray, frame: FoldFrame,
                        target_width: int, target_height: int) -> np.ndarray:
    source_x, source_y = target_grid_in_source(frame, target_width, target_height)
    sampled = sample_bilinear(image, source_x, source_y)
    if np.issubdtype(image.dtype, np.integer):
        return np.clip(np.rint(sampled), 0, 255).astype(image.dtype)
    return sampled


def crop_to_fold_frame(image: np.ndarray, frame: FoldFrame) -> np.ndarray:
    """Crop/orient the panel into its fold-local canonical source frame."""
    crop_width = max(1, int(round(frame.length_px)))
    crop_height = max(1, int(round(frame.depth_px)))
    return resample_to_target(image, frame, crop_width, crop_height)


def mask_center_geometric(mask: np.ndarray) -> tuple[float, float] | None:
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        return None
    return float(xs.mean() + 0.5), float(ys.mean() + 0.5)


def find_fold(spec: dict[str, Any], fold_id: str) -> dict[str, Any]:
    for fold in spec["fold_lines"]:
        if str(fold["id"]) == str(fold_id):
            return fold
    raise KeyError(f"Unknown fold line: {fold_id}")


def build_analytic_baseline(spec: dict[str, Any],
                            geometry: GeometryResult | None = None) -> list[dict[str, Any]]:
    geometry = geometry or build_geometry(spec)
    baseline: list[dict[str, Any]] = []
    for panel in spec["panels"]:
        panel_id = str(panel["id"])
        fold_id = panel.get("reference_fold_id")
        if not fold_id:
            continue
        fold = find_fold(spec, str(fold_id))
        frame = fold_frame_for_panel(panel, fold)
        target_width = int(panel["target_width"])
        target_height = int(panel["target_height"])
        for zone in spec.get("protection_zones", []):
            zone_id = str(zone["id"])
            face_mask = geometry.protection_masks[zone_id] & geometry.panel_masks[panel_id]
            source_center = mask_center_geometric(face_mask)
            if source_center is None:
                continue
            expected, canonical = source_point_to_target(
                frame, source_center, target_width, target_height
            )
            baseline.append({
                "zone_id": zone_id,
                "zone_kind": zone.get("kind", "protection"),
                "panel_id": panel_id,
                "fold_id": str(fold_id),
                "source_face_center": [round(source_center[0], 6), round(source_center[1], 6)],
                "canonical_coordinates_px": {k: round(v, 6) for k, v in canonical.items()},
                "analytic_target_center": [round(float(expected[0]), 6),
                                           round(float(expected[1]), 6)],
                "target_size": [target_width, target_height],
                "frame": frame.to_dict(),
            })
    return baseline


def map_panel_with_protection(spec: dict[str, Any], geometry: GeometryResult,
                              pattern: np.ndarray, panel: dict[str, Any],
                              config: KernelConfig) -> dict[str, Any]:
    panel_id = str(panel["id"])
    fold_id = str(panel["reference_fold_id"])
    fold = find_fold(spec, fold_id)
    frame = fold_frame_for_panel(panel, fold)
    target_width = int(panel["target_width"])
    target_height = int(panel["target_height"])

    mapped_pattern = resample_to_target(pattern, frame, target_width, target_height)
    source_crop = crop_to_fold_frame(pattern, frame)
    center_records: list[dict[str, Any]] = []
    for zone in spec.get("protection_zones", []):
        zone_id = str(zone["id"])
        face_mask = geometry.protection_masks[zone_id] & geometry.panel_masks[panel_id]
        source_center = mask_center_geometric(face_mask)
        if source_center is None:
            continue
        expected, canonical = source_point_to_target(
            frame, source_center, target_width, target_height
        )
        warped_weight = resample_to_target(
            geometry.protection_masks[zone_id].astype(np.float64),
            frame, target_width, target_height,
        )
        measured_mask = warped_weight >= 0.5
        measured_center = mask_center_geometric(measured_mask)
        if measured_center is None:
            measured_vector = [None, None]
            error_vector = [None, None]
            error_norm = float("inf")
        else:
            measured = np.asarray(measured_center, dtype=np.float64)
            error = measured - expected
            error_vector = [round(float(error[0]), 6), round(float(error[1]), 6)]
            error_norm = float(np.linalg.norm(error))
            measured_vector = [round(measured_center[0], 6), round(measured_center[1], 6)]
        center_records.append({
            "zone_id": zone_id,
            "zone_label": zone.get("label", zone_id),
            "zone_kind": zone.get("kind", "protection"),
            "panel_id": panel_id,
            "fold_id": fold_id,
            "source_face_center": [round(source_center[0], 6), round(source_center[1], 6)],
            "canonical_coordinates_px": {k: round(v, 6) for k, v in canonical.items()},
            "analytic_target_center": [round(float(expected[0]), 6),
                                       round(float(expected[1]), 6)],
            "resampled_protection_center": measured_vector,
            "center_displacement_vector_px": error_vector,
            "center_displacement_norm_px": round(error_norm, 6),
            "tolerance_px": config.center_tolerance_px,
            "within_tolerance": bool(np.isfinite(error_norm) and error_norm <= config.center_tolerance_px),
        })

    return {
        "panel_id": panel_id,
        "role": panel.get("role", "face"),
        "target_width": target_width,
        "target_height": target_height,
        "frame": frame.to_dict(),
        "pattern": mapped_pattern,
        "source_crop": source_crop,
        "protection_centers": center_records,
    }
