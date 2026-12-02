from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np


_EPS = 1e-10


def _unit(vector: np.ndarray, fallback: np.ndarray | None = None) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm < _EPS:
        if fallback is None:
            raise ValueError("Cannot normalize a zero vector")
        return np.asarray(fallback, dtype=np.float64)
    return np.asarray(vector, dtype=np.float64) / norm


def normalize(vector: np.ndarray) -> np.ndarray:
    return _unit(vector)


def box_triangles(center: np.ndarray, size: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return eight box vertices and twelve outward-wound triangles."""
    center = np.asarray(center, dtype=np.float64)
    size = np.asarray(size, dtype=np.float64)
    half = size * 0.5
    low = center - half
    high = center + half
    vertices = np.array(
        [
            [low[0], low[1], low[2]],
            [high[0], low[1], low[2]],
            [high[0], high[1], low[2]],
            [low[0], high[1], low[2]],
            [low[0], low[1], high[2]],
            [high[0], low[1], high[2]],
            [high[0], high[1], high[2]],
            [low[0], high[1], high[2]],
        ],
        dtype=np.float64,
    )
    faces = np.array(
        [
            [0, 2, 1],
            [0, 3, 2],
            [4, 5, 6],
            [4, 6, 7],
            [0, 1, 5],
            [0, 5, 4],
            [3, 7, 6],
            [3, 6, 2],
            [0, 4, 7],
            [0, 7, 3],
            [1, 2, 6],
            [1, 6, 5],
        ],
        dtype=np.int32,
    )
    return vertices, faces


@dataclass
class MultiPartMesh:
    vertices: np.ndarray
    faces: np.ndarray
    face_part_ids: np.ndarray
    face_normals: np.ndarray
    part_bbox_min: np.ndarray
    part_bbox_max: np.ndarray
    part_names: np.ndarray
    part_orientation_labels: np.ndarray
    part_parent_ids: np.ndarray

    def __post_init__(self) -> None:
        self.vertices = np.asarray(self.vertices, dtype=np.float64)
        self.faces = np.asarray(self.faces, dtype=np.int32)
        self.face_part_ids = np.asarray(self.face_part_ids, dtype=np.int32)
        self.face_normals = np.asarray(self.face_normals, dtype=np.float64)
        self.part_bbox_min = np.asarray(self.part_bbox_min, dtype=np.float64)
        self.part_bbox_max = np.asarray(self.part_bbox_max, dtype=np.float64)
        self.part_names = np.asarray(self.part_names)
        self.part_orientation_labels = np.asarray(self.part_orientation_labels)
        self.part_parent_ids = np.asarray(self.part_parent_ids, dtype=np.int32)

    @property
    def part_count(self) -> int:
        return int(self.part_bbox_min.shape[0])

    @property
    def triangles(self) -> np.ndarray:
        return self.vertices[self.faces]

    @property
    def bbox_min(self) -> np.ndarray:
        return self.part_bbox_min.min(axis=0)

    @property
    def bbox_max(self) -> np.ndarray:
        return self.part_bbox_max.max(axis=0)

    @property
    def center(self) -> np.ndarray:
        return (self.bbox_min + self.bbox_max) * 0.5

    @property
    def extents(self) -> np.ndarray:
        return self.bbox_max - self.bbox_min

    def part_center(self, part_id: int) -> np.ndarray:
        return (self.part_bbox_min[part_id] + self.part_bbox_max[part_id]) * 0.5

    def part_extents(self, part_id: int) -> np.ndarray:
        return self.part_bbox_max[part_id] - self.part_bbox_min[part_id]

    def triangles_for_parts(self, part_ids: np.ndarray | list[int] | int) -> np.ndarray:
        ids = np.atleast_1d(np.asarray(part_ids, dtype=np.int32))
        mask = np.isin(self.face_part_ids, ids)
        return self.vertices[self.faces[mask]]

    def sample_surface(self, part_id: int, resolution: int) -> tuple[np.ndarray, np.ndarray]:
        mask = self.face_part_ids == part_id
        triangles = self.vertices[self.faces[mask]]
        normals = self.face_normals[mask]
        lattice = []
        for i in range(resolution + 1):
            for j in range(resolution + 1 - i):
                lattice.append((i / resolution, j / resolution))
        lattice = np.asarray(lattice, dtype=np.float64)
        bary = np.column_stack(
            [1.0 - lattice[:, 0] - lattice[:, 1], lattice[:, 0], lattice[:, 1]]
        )
        points = np.einsum("lk,fkd->fld", bary, triangles).reshape(-1, 3)
        sample_normals = np.repeat(normals, bary.shape[0], axis=0)
        return points, sample_normals


def _rotation_matrix_to_quaternion(matrix: np.ndarray) -> np.ndarray:
    """Convert a proper 3x3 rotation matrix to w, x, y, z."""
    m = np.asarray(matrix, dtype=np.float64)
    trace = float(np.trace(m))
    if trace > 0.0:
        s = np.sqrt(trace + 1.0) * 2.0
        quat = np.array(
            [0.25 * s, (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s]
        )
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = np.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        quat = np.array(
            [(m[2, 1] - m[1, 2]) / s, 0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s]
        )
    elif m[1, 1] > m[2, 2]:
        s = np.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        quat = np.array(
            [(m[0, 2] - m[2, 0]) / s, (m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s]
        )
    else:
        s = np.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        quat = np.array(
            [(m[1, 0] - m[0, 1]) / s, (m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s]
        )
    quat = quat / np.linalg.norm(quat)
    if quat[0] < 0.0:
        quat = -quat
    return quat


def quaternion_to_rotation(quat: np.ndarray) -> np.ndarray:
    w, x, y, z = np.asarray(quat, dtype=np.float64)
    return np.array(
        [
            [1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w)],
            [2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w)],
            [2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y)],
        ],
        dtype=np.float64,
    )


def slerp_quaternion(q0: np.ndarray, q1: np.ndarray, fraction: float) -> np.ndarray:
    a = np.asarray(q0, dtype=np.float64)
    b = np.asarray(q1, dtype=np.float64)
    dot = float(np.dot(a, b))
    if dot < 0.0:
        b = -b
        dot = -dot
    dot = float(np.clip(dot, -1.0, 1.0))
    if dot > 0.9995:
        out = a + fraction * (b - a)
        return out / np.linalg.norm(out)
    theta = np.arccos(dot)
    sin_theta = np.sin(theta)
    return (
        np.sin((1.0 - fraction) * theta) / sin_theta * a
        + np.sin(fraction * theta) / sin_theta * b
    )


def quaternion_angle_deg(q0: np.ndarray, q1: np.ndarray) -> float:
    dot = abs(float(np.dot(q0, q1)))
    return float(np.rad2deg(2.0 * np.arccos(np.clip(dot, -1.0, 1.0))))


@dataclass
class Pose:
    position: np.ndarray
    forward: np.ndarray
    up: np.ndarray
    right: np.ndarray
    quaternion: np.ndarray

    @classmethod
    def look_at(cls, position: np.ndarray, target: np.ndarray) -> "Pose":
        position = np.asarray(position, dtype=np.float64)
        target = np.asarray(target, dtype=np.float64)
        forward = _unit(target - position)
        up_hint = np.array([0.0, 0.0, 1.0])
        if abs(float(np.dot(forward, up_hint))) > 0.95:
            up_hint = np.array([0.0, 1.0, 0.0])
        right = _unit(np.cross(forward, up_hint))
        up = _unit(np.cross(right, forward))
        back = -forward
        rotation = np.column_stack((right, up, back))
        return cls(position, forward, up, right, _rotation_matrix_to_quaternion(rotation))

    @property
    def rotation(self) -> np.ndarray:
        return quaternion_to_rotation(self.quaternion)


def project_points(points: np.ndarray, pose: Pose, fov_deg: float, aspect: float) -> tuple[np.ndarray, np.ndarray]:
    points = np.asarray(points, dtype=np.float64)
    relative = points - pose.position
    z = relative @ pose.forward
    tan_half = np.tan(np.deg2rad(fov_deg) * 0.5)
    safe_z = np.maximum(z, 1e-9)
    x_ndc = (relative @ pose.right) / (safe_z * tan_half * aspect)
    y_ndc = (relative @ pose.up) / (safe_z * tan_half)
    valid = z > 1e-7
    return np.column_stack([x_ndc, y_ndc]), valid


def projected_bbox_fraction(
    points: np.ndarray,
    pose: Pose,
    fov_deg: float,
    aspect: float,
) -> float:
    ndc, valid = project_points(points, pose, fov_deg, aspect)
    if int(valid.sum()) < 2:
        return 0.0
    visible = ndc[valid]
    width = float(visible[:, 0].max() - visible[:, 0].min()) * 0.5
    height = float(visible[:, 1].max() - visible[:, 1].min()) * 0.5
    return max(0.0, width) * max(0.0, height)


def ray_triangle_t(
    origin: np.ndarray,
    directions: np.ndarray,
    triangles: np.ndarray,
) -> np.ndarray:
    """Return (ray, triangle) intersection distances, or inf when there is no hit."""
    origin = np.asarray(origin, dtype=np.float64)
    directions = np.asarray(directions, dtype=np.float64)
    triangles = np.asarray(triangles, dtype=np.float64)
    if triangles.size == 0:
        return np.full((directions.shape[0], 0), np.inf)
    v0 = triangles[:, 0]
    edge1 = triangles[:, 1] - v0
    edge2 = triangles[:, 2] - v0
    h = np.cross(directions[:, None, :], edge2[None, :, :])
    determinant = np.einsum("fk,mfk->mf", edge1, h)
    valid = np.abs(determinant) > 1e-12
    inv_det = np.zeros_like(determinant)
    inv_det[valid] = 1.0 / determinant[valid]
    s = origin[None, :] - v0
    u = np.einsum("fk,mfk->mf", s, h) * inv_det
    q = np.cross(s[None, :, :], edge1[None, :, :])
    v = np.einsum("mk,mfk->mf", directions, q) * inv_det
    t = np.einsum("fk,mfk->mf", edge2, q) * inv_det
    hit = valid & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1.0 + 1e-9) & (t > 1e-8)
    return np.where(hit, t, np.inf)


def point_in_triangle_mesh(point: np.ndarray, triangles: np.ndarray) -> bool:
    if triangles.size == 0:
        return False
    direction = _unit(np.array([0.57735026919, 0.57735026919, 0.57735026919]))
    hits = ray_triangle_t(np.asarray(point, dtype=np.float64), direction[None, :], triangles)[0]
    return bool(np.count_nonzero(np.isfinite(hits)) % 2 == 1)


def _frustum_corners(pose: Pose, fov_deg: float, aspect: float, near: float, far: float) -> np.ndarray:
    tan_half = np.tan(np.deg2rad(fov_deg) * 0.5)
    corners = []
    for depth in (near, far):
        half_h = depth * tan_half
        half_w = half_h * aspect
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            corners.append(
                pose.position
                + pose.right * (sx * half_w)
                + pose.up * (sy * half_h)
                + pose.forward * depth
            )
    return np.asarray(corners, dtype=np.float64)


def _segments_hit_triangles(
    starts: np.ndarray,
    ends: np.ndarray,
    triangles: np.ndarray,
) -> bool:
    if triangles.size == 0:
        return False
    vectors = ends - starts
    lengths = np.linalg.norm(vectors, axis=1)
    directions = vectors / np.maximum(lengths[:, None], 1e-12)
    for index in range(starts.shape[0]):
        hits = ray_triangle_t(starts[index], directions[index : index + 1], triangles)[0]
        if bool(np.any(hits <= lengths[index] + 1e-9)):
            return True
    return False


def _points_in_near_frustum(
    points: np.ndarray,
    pose: Pose,
    fov_deg: float,
    aspect: float,
    near: float,
    far: float,
) -> np.ndarray:
    relative = points - pose.position
    depth = relative @ pose.forward
    x = relative @ pose.right
    y = relative @ pose.up
    tan_half = np.tan(np.deg2rad(fov_deg) * 0.5)
    return (
        (depth >= near - 1e-9)
        & (depth <= far + 1e-9)
        & (np.abs(x) <= depth * tan_half * aspect + 1e-9)
        & (np.abs(y) <= depth * tan_half + 1e-9)
    )


def near_frustum_hits_mesh(
    mesh: MultiPartMesh,
    pose: Pose,
    fov_deg: float,
    aspect: float,
    near: float,
    collision_depth: float,
) -> bool:
    far = max(near + collision_depth, near + 0.08)
    corners = _frustum_corners(pose, fov_deg, aspect, near, far)
    triangles = mesh.triangles
    vertex_inside = _points_in_near_frustum(
        triangles.reshape(-1, 3), pose, fov_deg, aspect, near, far
    )
    if bool(np.any(vertex_inside)):
        return True
    edges = [
        (0, 1), (1, 2), (2, 3), (3, 0),
        (4, 5), (5, 6), (6, 7), (7, 4),
        (0, 4), (1, 5), (2, 6), (3, 7),
    ]
    starts = np.asarray([corners[a] for a, b in edges], dtype=np.float64)
    ends = np.asarray([corners[b] for a, b in edges], dtype=np.float64)
    return _segments_hit_triangles(starts, ends, triangles)


def camera_inside_apparatus_bbox(mesh: MultiPartMesh, position: np.ndarray, margin: float = 1e-6) -> bool:
    low = mesh.bbox_min + margin
    high = mesh.bbox_max - margin
    position = np.asarray(position, dtype=np.float64)
    return bool(np.all(position > low) and np.all(position < high))


def pose_has_collision(mesh: MultiPartMesh, pose: Pose, config) -> bool:
    if camera_inside_apparatus_bbox(mesh, pose.position):
        return True
    for part_id in range(mesh.part_count):
        triangles = mesh.triangles_for_parts(part_id)
        if point_in_triangle_mesh(pose.position, triangles):
            return True
    return near_frustum_hits_mesh(
        mesh,
        pose,
        config.fov_deg,
        config.aspect,
        config.near,
        config.collision_depth,
    )


def visible_surface_ratio(
    mesh: MultiPartMesh,
    part_id: int,
    samples: np.ndarray,
    sample_normals: np.ndarray,
    pose: Pose,
) -> tuple[float, int, int]:
    samples = np.asarray(samples, dtype=np.float64)
    sample_normals = np.asarray(sample_normals, dtype=np.float64)
    to_camera = pose.position[None, :] - samples
    facing = np.einsum("ij,ij->i", sample_normals, to_camera) > 1e-8
    samples = samples[facing]
    if samples.shape[0] == 0:
        return 0.0, 0, 0
    vectors = samples - pose.position
    distances = np.linalg.norm(vectors, axis=1)
    directions = vectors / np.maximum(distances[:, None], 1e-12)
    other_ids = np.setdiff1d(np.arange(mesh.part_count, dtype=np.int32), np.array([part_id]))
    occluders = mesh.triangles_for_parts(other_ids)
    hits = ray_triangle_t(pose.position, directions, occluders)
    visible = ~np.any(hits < distances[:, None] - 2e-6, axis=1)
    return float(np.mean(visible)), int(np.count_nonzero(visible)), int(samples.shape[0])


def save_mesh(path: str | Path, mesh: MultiPartMesh) -> None:
    part_bboxes = np.stack([mesh.part_bbox_min, mesh.part_bbox_max], axis=1)
    part_centers = (mesh.part_bbox_min + mesh.part_bbox_max) * 0.5
    np.savez_compressed(
        path,
        vertices=mesh.vertices,
        faces=mesh.faces,
        face_part_ids=mesh.face_part_ids,
        face_normals=mesh.face_normals,
        part_bbox_min=mesh.part_bbox_min,
        part_bbox_max=mesh.part_bbox_max,
        part_bboxes=part_bboxes,
        part_centers=part_centers,
        part_names=mesh.part_names,
        part_orientation_labels=mesh.part_orientation_labels,
        part_parent_ids=mesh.part_parent_ids,
    )


def load_mesh(path: str | Path) -> MultiPartMesh:
    with np.load(path, allow_pickle=False) as data:
        return MultiPartMesh(
            vertices=data["vertices"],
            faces=data["faces"],
            face_part_ids=data["face_part_ids"],
            face_normals=data["face_normals"],
            part_bbox_min=data["part_bbox_min"],
            part_bbox_max=data["part_bbox_max"],
            part_names=data["part_names"],
            part_orientation_labels=data["part_orientation_labels"],
            part_parent_ids=data["part_parent_ids"],
        )
