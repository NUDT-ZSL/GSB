"""Per-face stretch and angle distortion statistics."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from .mesh import Mesh, UnwrapConstraints
from .parametric import UnwrapResult


def _side_lengths(points_a: np.ndarray, points_b: np.ndarray, points_c: np.ndarray) -> np.ndarray:
    """Return the three side lengths opposite vertices 0, 1 and 2."""

    side_a = np.linalg.norm(points_b - points_c, axis=-1)
    side_b = np.linalg.norm(points_a - points_c, axis=-1)
    side_c = np.linalg.norm(points_a - points_b, axis=-1)
    return np.stack([side_a, side_b, side_c], axis=-1)


def _triangle_angles(sides: np.ndarray) -> np.ndarray:
    side_a, side_b, side_c = sides[..., 0], sides[..., 1], sides[..., 2]
    numerator_a = side_b * side_b + side_c * side_c - side_a * side_a
    numerator_b = side_a * side_a + side_c * side_c - side_b * side_b
    numerator_c = side_a * side_a + side_b * side_b - side_c * side_c
    denominator = np.stack(
        [
            2.0 * side_b * side_c,
            2.0 * side_a * side_c,
            2.0 * side_a * side_b,
        ],
        axis=-1,
    )
    cosine = np.divide(
        np.stack([numerator_a, numerator_b, numerator_c], axis=-1),
        denominator,
        out=np.ones_like(sides),
        where=denominator > 1e-30,
    )
    return np.arccos(np.clip(cosine, -1.0, 1.0))


@dataclass
class DistortionResult:
    per_face: np.ndarray
    per_face_components: np.ndarray
    weighted_angle_error: float
    weighted_mean_angle_error: float
    weighted_area_error: float
    weighted_signed_area_error: float
    weighted_rms_stretch: float
    exceeded_faces: tuple[dict, ...]
    orientation_components: tuple[dict, ...]

    @property
    def max_angle_error(self) -> float:
        return float(np.max(self.per_face[:, 2])) if len(self.per_face) else 0.0

    @property
    def max_area_error(self) -> float:
        return float(np.max(np.abs(self.per_face[:, 3]))) if len(self.per_face) else 0.0

    @property
    def exceeded_face_count(self) -> int:
        return len(self.exceeded_faces)

    @property
    def weighted_angle_error_degrees(self) -> float:
        return math.degrees(self.weighted_angle_error)

    def to_dict(self, *, include_faces: bool = True) -> dict:
        faces = []
        if include_faces:
            for row in self.per_face:
                face = int(row[0])
                faces.append(
                    {
                        "face": face,
                        "component": int(row[1]),
                        "area_3d": float(row[9]),
                        "uv_area": float(row[10]),
                        "area_ratio": float(row[4]),
                        "area_distortion_log": float(row[3]),
                        "area_ratio_final_uv": float(row[11]),
                        "area_distortion_log_final_uv": float(row[12]),
                        "angle_distortion_max": float(row[2]),
                        "angle_distortion_max_degrees": math.degrees(float(row[2])),
                        "angle_distortion_mean": float(row[7]),
                        "angle_distortion_mean_degrees": math.degrees(float(row[7])),
                        "uv_orientation": int(row[8]),
                    }
                )
        return {
            "per_face": faces,
            "face_count": len(self.per_face),
            "weighted_angle_error": float(self.weighted_angle_error),
            "weighted_angle_error_degrees": math.degrees(self.weighted_angle_error),
            "weighted_mean_angle_error": float(self.weighted_mean_angle_error),
            "weighted_area_error": float(self.weighted_area_error),
            "weighted_signed_area_error": float(self.weighted_signed_area_error),
            "weighted_rms_stretch": float(self.weighted_rms_stretch),
            "max_angle_error": self.max_angle_error,
            "max_angle_error_degrees": math.degrees(self.max_angle_error),
            "max_area_error": self.max_area_error,
            "exceeded_faces": list(self.exceeded_faces),
            "exceeded_face_count": len(self.exceeded_faces),
            "orientation_components": list(self.orientation_components),
        }


def compute_distortion(
    mesh: Mesh,
    unwrap: UnwrapResult,
    constraints: UnwrapConstraints | None = None,
) -> DistortionResult:
    constraints = constraints or unwrap.constraints
    components = {
        int(face): component
        for component in unwrap.components
        for face in component.face_indices
    }
    component_limits = {
        component.id: constraints.for_component(component.id)
        for component in unwrap.components
    }
    points = mesh.vertices[mesh.faces]
    uv_points = unwrap.face_uv
    sides_3d = _side_lengths(points[:, 0], points[:, 1], points[:, 2])
    sides_uv = _side_lengths(uv_points[:, 0], uv_points[:, 1], uv_points[:, 2])
    angle_3d = _triangle_angles(sides_3d)
    angle_uv = _triangle_angles(sides_uv)
    angle_difference = np.abs(angle_3d - angle_uv)

    area_3d = 0.5 * np.linalg.norm(
        np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]), axis=1
    )
    p0 = unwrap.face_uv[:, 0]
    p1 = unwrap.face_uv[:, 1]
    p2 = unwrap.face_uv[:, 2]
    signed_uv = 0.5 * (
        (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1])
        - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])
    )
    uv_area = np.abs(signed_uv)
    density_scale = max(float(unwrap.atlas_scale) ** 2, 1e-30)
    area_ratio = np.divide(
        uv_area,
        area_3d * density_scale,
        out=np.full_like(area_3d, 1.0),
        where=area_3d * density_scale > 1e-30,
    )
    area_log = np.log(np.maximum(area_ratio, 1e-30))
    angle_max = np.max(angle_difference, axis=1)
    angle_mean = np.mean(angle_difference, axis=1)
    orientation = np.sign(signed_uv)
    orientation[np.abs(signed_uv) <= 1e-15] = 0

    n_faces = mesh.n_faces
    per_face = np.empty((n_faces, 13), dtype=np.float64)
    per_face[:, 0] = np.arange(n_faces)
    per_face[:, 1] = [components[i].id for i in range(n_faces)]
    per_face[:, 2] = angle_max
    per_face[:, 3] = area_log
    per_face[:, 4] = area_ratio
    per_face[:, 5] = angle_difference[:, 0]
    per_face[:, 6] = angle_difference[:, 1]
    per_face[:, 7] = angle_mean
    per_face[:, 8] = orientation
    per_face[:, 9] = area_3d
    per_face[:, 10] = uv_area
    per_face[:, 11] = np.divide(
        uv_area,
        area_3d,
        out=np.ones_like(area_3d),
        where=area_3d > 1e-30,
    )
    per_face[:, 12] = np.log(np.maximum(per_face[:, 11], 1e-30))

    total_area = float(np.sum(area_3d))
    if total_area <= 1e-30:
        raise ValueError("mesh has zero total area")
    weighted_angle = float(np.sum(area_3d * angle_max) / total_area)
    weighted_mean_angle = float(np.sum(area_3d * angle_mean) / total_area)
    weighted_area = float(np.sum(area_3d * np.abs(area_log)) / total_area)
    weighted_signed_area = float(np.sum(area_3d * area_log) / total_area)
    weighted_rms_stretch = float(
        math.sqrt(np.sum(area_3d * np.square(area_ratio)) / total_area)
    )

    exceeded: list[dict] = []
    for face in range(n_faces):
        component_id = int(components[face].id)
        limits = component_limits[component_id]
        reasons: list[str] = []
        if angle_max[face] > limits.max_angle_distortion + 1e-12:
            reasons.append("angle_distortion")
        if abs(area_log[face]) > limits.max_area_distortion + 1e-12:
            reasons.append("area_distortion")
        if orientation[face] < 0:
            reasons.append("uv_orientation_flip")
        if reasons:
            exceeded.append(
                {
                    "face": int(face),
                    "component": component_id,
                    "centroid_3d": np.mean(points[face], axis=0).tolist(),
                    "reasons": reasons,
                    "max_angle_distortion": float(limits.max_angle_distortion),
                    "max_area_distortion": float(limits.max_area_distortion),
                    "area_3d": float(area_3d[face]),
                    "uv_area": float(uv_area[face]),
                    "area_ratio": float(area_ratio[face]),
                    "area_distortion_log": float(area_log[face]),
                    "area_ratio_final_uv": float(per_face[face, 11]),
                    "area_distortion_log_final_uv": float(per_face[face, 12]),
                    "angle_distortion_radians": float(angle_max[face]),
                    "angle_distortion_degrees": math.degrees(float(angle_max[face])),
                }
            )

    orientation_components = []
    for component in unwrap.components:
        positive = int(np.count_nonzero(orientation[np.asarray(component.face_indices)] > 0))
        negative = int(np.count_nonzero(orientation[np.asarray(component.face_indices)] < 0))
        orientation_components.append(
            {
                "component": component.id,
                "positive_faces": positive,
                "negative_faces": negative,
                "mixed": positive > 0 and negative > 0,
                "flipped": negative > 0 and positive == 0,
            }
        )
    return DistortionResult(
        per_face=per_face,
        per_face_components=per_face[:, 1].astype(np.int64),
        weighted_angle_error=weighted_angle,
        weighted_mean_angle_error=weighted_mean_angle,
        weighted_area_error=weighted_area,
        weighted_signed_area_error=weighted_signed_area,
        weighted_rms_stretch=weighted_rms_stretch,
        exceeded_faces=tuple(exceeded),
        orientation_components=tuple(orientation_components),
    )


def distortion_record(
    mesh: Mesh,
    unwrap: UnwrapResult,
    distortion: DistortionResult,
    *,
    include_faces: bool = True,
) -> dict:
    return {
        "mesh_fingerprint": mesh.fingerprint(),
        "atlas_scale": float(unwrap.atlas_scale),
        "distortion": distortion.to_dict(include_faces=include_faces),
    }
