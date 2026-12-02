"""Deterministic construction of the tea-processing demonstration scene."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .io_utils import ensure_dir, load_npz, save_npz, write_json
from .math3d import Basis, face_normals, look_at, normalize, project_perspective

GENERATOR_VERSION = "tea-csm-scene-1"


@dataclass
class Mesh:
    name: str
    equipment: str
    group: str
    vertices: np.ndarray
    faces: np.ndarray
    face_colors: np.ndarray
    face_normals: np.ndarray
    cast_shadow: bool = True


@dataclass
class CameraFrame:
    index: int
    phase: str
    eye: tuple[float, float, float]
    target: tuple[float, float, float]
    fov_y_deg: float = 52.0
    near: float = 0.08
    far: float = 20.0

    def basis(self) -> Basis:
        return look_at(self.eye, self.target, label=f"camera-{self.index}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "phase": self.phase,
            "eye": list(self.eye),
            "target": list(self.target),
            "up": [0.0, 1.0, 0.0],
            "fov_y_deg": self.fov_y_deg,
            "near": self.near,
            "far": self.far,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CameraFrame":
        return cls(
            index=int(data["index"]),
            phase=str(data.get("phase", "frame")),
            eye=tuple(float(v) for v in data["eye"]),  # type: ignore[arg-type]
            target=tuple(float(v) for v in data["target"]),  # type: ignore[arg-type]
            fov_y_deg=float(data.get("fov_y_deg", 52.0)),
            near=float(data.get("near", 0.08)),
            far=float(data.get("far", 20.0)),
        )


@dataclass
class CameraTrack:
    frames: list[CameraFrame]

    def get(self, index: int | str) -> CameraFrame:
        if isinstance(index, str) and index == "key":
            return self.frames[0]
        return self.frames[int(index)]

    def to_dict(self) -> dict[str, Any]:
        return {"frame_count": len(self.frames), "frames": [frame.to_dict() for frame in self.frames]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CameraTrack":
        return cls([CameraFrame.from_dict(item) for item in data["frames"]])


@dataclass
class Scene:
    seed: int
    meshes: list[Mesh]
    equipment_bounds: dict[str, dict[str, list[float]]]
    tea_distribution: list[dict[str, Any]]
    track: CameraTrack
    depth_samples: dict[str, Any]
    key_frame_index: int = 5
    generator_version: str = GENERATOR_VERSION

    def save(self, directory: str | Path) -> Path:
        target = ensure_dir(directory)
        manifest = {
            "seed": self.seed,
            "generator_version": self.generator_version,
            "key_frame_index": self.key_frame_index,
            "equipment_bounds": self.equipment_bounds,
            "tea_distribution": self.tea_distribution,
            "depth_samples": self.depth_samples,
            "track": self.track.to_dict(),
            "mesh_count": len(self.meshes),
        }
        write_json(target / "scene_manifest.json", manifest)
        for index, mesh in enumerate(self.meshes):
            save_npz(
                target / f"mesh_{index:02d}.npz",
                vertices=mesh.vertices,
                faces=mesh.faces,
                face_colors=mesh.face_colors,
                face_normals=mesh.face_normals,
            )
        return target

    @classmethod
    def load(cls, directory: str | Path) -> "Scene":
        target = Path(directory)
        manifest_path = target / "scene_manifest.json"
        with manifest_path.open("r", encoding="utf-8") as handle:
            manifest = json.load(handle)
        meshes: list[Mesh] = []
        for index in range(int(manifest["mesh_count"])):
            arrays = load_npz(target / f"mesh_{index:02d}.npz")
            meshes.append(
                Mesh(
                    name=f"mesh_{index:02d}",
                    equipment="",
                    group="",
                    vertices=arrays["vertices"],
                    faces=arrays["faces"],
                    face_colors=arrays["face_colors"],
                    face_normals=arrays["face_normals"],
                )
            )
        return cls(
            seed=int(manifest["seed"]),
            meshes=meshes,
            equipment_bounds=manifest["equipment_bounds"],
            tea_distribution=manifest["tea_distribution"],
            track=CameraTrack.from_dict(manifest["track"]),
            depth_samples=manifest["depth_samples"],
            key_frame_index=int(manifest.get("key_frame_index", 0)),
            generator_version=str(manifest.get("generator_version", GENERATOR_VERSION)),
        )


def _rotation_matrix(angles: tuple[float, float, float]) -> np.ndarray:
    rx, ry, rz = angles
    cx, sx = np.cos(rx), np.sin(rx)
    cy, sy = np.cos(ry), np.sin(ry)
    cz, sz = np.cos(rz), np.sin(rz)
    rot_x = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    rot_y = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rot_z = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return rot_z @ rot_y @ rot_x


class MeshBuilder:
    def __init__(self, name: str, equipment: str, group: str):
        self.name = name
        self.equipment = equipment
        self.group = group
        self.vertices: list[np.ndarray] = []
        self.faces: list[np.ndarray] = []
        self.colors: list[np.ndarray] = []

    def _append(self, vertices: np.ndarray, faces: np.ndarray, color: tuple[float, float, float] | np.ndarray) -> None:
        vertices_array = np.asarray(vertices, dtype=np.float64)
        faces_array = np.asarray(faces, dtype=np.int64)
        offset = sum(block.shape[0] for block in self.vertices)
        self.vertices.append(vertices_array)
        self.faces.append(faces_array + offset)
        if isinstance(color, np.ndarray) and color.ndim == 2:
            colors = np.asarray(color, dtype=np.float64)
        else:
            colors = np.tile(np.asarray(color, dtype=np.float64), (len(faces_array), 1))
        self.colors.append(colors)

    def add_box(self, center: np.ndarray | tuple[float, float, float],
                size: np.ndarray | tuple[float, float, float],
                color: tuple[float, float, float],
                rotation: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> None:
        center_array = np.asarray(center, dtype=np.float64)
        half = np.asarray(size, dtype=np.float64) / 2.0
        local = np.array(
            [
                [-half[0], -half[1], -half[2]],
                [half[0], -half[1], -half[2]],
                [half[0], half[1], -half[2]],
                [-half[0], half[1], -half[2]],
                [-half[0], -half[1], half[2]],
                [half[0], -half[1], half[2]],
                [half[0], half[1], half[2]],
                [-half[0], half[1], half[2]],
            ]
        )
        vertices = local @ _rotation_matrix(rotation).T + center_array
        faces = np.array(
            [
                (0, 3, 2), (0, 2, 1),
                (4, 5, 6), (4, 6, 7),
                (0, 1, 5), (0, 5, 4),
                (3, 7, 6), (3, 6, 2),
                (0, 7, 3), (0, 4, 7),
                (1, 2, 6), (1, 6, 5),
            ],
            dtype=np.int64,
        )
        self._append(vertices, faces, color)

    def add_cylinder(self, center: np.ndarray | tuple[float, float, float],
                     radius: float, height: float, color: tuple[float, float, float],
                     segments: int = 24, radius_top: float | None = None) -> None:
        center_array = np.asarray(center, dtype=np.float64)
        top_radius = radius if radius_top is None else radius_top
        angles = np.linspace(0.0, 2.0 * np.pi, segments, endpoint=False)
        bottom = np.stack(
            [radius * np.cos(angles), np.full(segments, -height / 2.0), radius * np.sin(angles)], axis=1
        )
        top = np.stack(
            [top_radius * np.cos(angles), np.full(segments, height / 2.0), top_radius * np.sin(angles)], axis=1
        )
        bottom_center = np.array([[0.0, -height / 2.0, 0.0]])
        top_center = np.array([[0.0, height / 2.0, 0.0]])
        vertices = np.vstack([bottom, top, bottom_center, top_center]) + center_array
        bottom_center_index = 2 * segments
        top_center_index = 2 * segments + 1
        faces: list[tuple[int, int, int]] = []
        for j in range(segments):
            nxt = (j + 1) % segments
            b0, b1 = j, nxt
            t0, t1 = segments + j, segments + nxt
            faces.extend([(b0, t1, b1), (b0, t0, t1)])
            faces.append((bottom_center_index, b0, b1))
            faces.append((top_center_index, t1, t0))
        self._append(vertices, np.asarray(faces, dtype=np.int64), color)

    def add_ellipsoid(self, center: np.ndarray | tuple[float, float, float],
                      radii: tuple[float, float, float], color: tuple[float, float, float],
                      segments: int = 12, rings: int = 8,
                      rotation: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> None:
        center_array = np.asarray(center, dtype=np.float64)
        rx, ry, rz = radii
        phi = np.linspace(0.0, 2.0 * np.pi, segments, endpoint=False)
        theta = np.linspace(0.0, np.pi, rings + 1)[1:-1]
        ring_points = []
        for theta_value in theta:
            ring_points.append(
                np.stack(
                    [
                        rx * np.sin(theta_value) * np.cos(phi),
                        ry * np.cos(theta_value),
                        rz * np.sin(theta_value) * np.sin(phi),
                    ],
                    axis=1,
                )
            )
        local = np.vstack(
            [
                np.array([[0.0, ry, 0.0]]),
                *ring_points,
                np.array([[0.0, -ry, 0.0]]),
            ]
        )
        vertices = local @ _rotation_matrix(rotation).T + center_array
        top_index = 0
        bottom_index = len(vertices) - 1
        faces: list[tuple[int, int, int]] = []
        first_ring = 1
        for j in range(segments):
            nxt = (j + 1) % segments
            faces.append((top_index, first_ring + j, first_ring + nxt))
        for ring in range(len(theta) - 1):
            start0 = 1 + ring * segments
            start1 = start0 + segments
            for j in range(segments):
                nxt = (j + 1) % segments
                faces.append((start0 + j, start1 + j, start1 + nxt))
                faces.append((start0 + j, start1 + nxt, start0 + nxt))
        last_ring = 1 + (len(theta) - 1) * segments
        for j in range(segments):
            nxt = (j + 1) % segments
            faces.append((bottom_index, last_ring + nxt, last_ring + j))
        self._append(vertices, np.asarray(faces, dtype=np.int64), color)

    def add_leaf(self, center: np.ndarray | tuple[float, float, float],
                 length: float, width: float, thickness: float,
                 color: tuple[float, float, float],
                 rotation: tuple[float, float, float]) -> None:
        local = np.array(
            [
                [length / 2.0, 0.0, 0.0],
                [-length / 2.0, 0.0, 0.0],
                [0.0, 0.0, width / 2.0],
                [0.0, 0.0, -width / 2.0],
                [0.0, thickness / 2.0, 0.0],
                [0.0, -thickness / 2.0, 0.0],
            ]
        )
        vertices = local @ _rotation_matrix(rotation).T + np.asarray(center, dtype=np.float64)
        faces = np.array(
            [
                (4, 0, 2), (4, 2, 1), (4, 1, 3), (4, 3, 0),
                (5, 2, 0), (5, 1, 2), (5, 3, 1), (5, 0, 3),
            ],
            dtype=np.int64,
        )
        self._append(vertices, faces, color)

    def build(self) -> Mesh:
        vertices = np.vstack(self.vertices).astype(np.float64)
        faces = np.vstack(self.faces).astype(np.int64)
        colors = np.vstack(self.colors).astype(np.float64)
        normals = face_normals(vertices, faces)
        return Mesh(
            name=self.name,
            equipment=self.equipment,
            group=self.group,
            vertices=vertices,
            faces=faces,
            face_colors=np.clip(colors, 0.0, 1.0),
            face_normals=normals,
        )


def _build_track(seed: int) -> CameraTrack:
    rolling_eye = np.array([-1.05, 1.35, 2.55])
    rolling_target = np.array([-1.85, 0.80, 0.25])
    baking_eye = np.array([1.55, 1.45, 2.25])
    baking_target = np.array([2.25, 0.95, -0.70])
    frames: list[CameraFrame] = []
    outbound_u = np.linspace(0.0, 1.0, 16)
    return_u = np.linspace(1.0, 0.0, 17)[1:]
    for leg_name, values in (("rolling_to_baking", outbound_u), ("baking_to_rolling", return_u)):
        for u_value in values:
            u = float(u_value)
            ease = u * u * (3.0 - 2.0 * u)
            eye = rolling_eye * (1.0 - ease) + baking_eye * ease
            target = rolling_target * (1.0 - ease) + baking_target * ease
            arc = float(np.sin(np.pi * u))
            eye = eye + np.array([0.0, 0.82 * arc, 1.85 * arc])
            index = len(frames)
            phase = f"{leg_name}:u={u:.3f}"
            frames.append(
                CameraFrame(
                    index=index,
                    phase=phase,
                    eye=tuple(float(v) for v in eye),  # type: ignore[arg-type]
                    target=tuple(float(v) for v in target),  # type: ignore[arg-type]
                )
            )
    return CameraTrack(frames)


def _depth_stats(depths: np.ndarray) -> dict[str, float]:
    values = np.asarray(depths, dtype=np.float64)
    if values.size == 0:
        return {"count": 0}
    return {
        "count": int(values.size),
        "min": float(np.min(values)),
        "p25": float(np.percentile(values, 25)),
        "median": float(np.median(values)),
        "p75": float(np.percentile(values, 75)),
        "max": float(np.max(values)),
        "mean": float(np.mean(values)),
        "std": float(np.std(values)),
        "iqr": float(np.percentile(values, 75) - np.percentile(values, 25)),
        "sample_depths": [float(v) for v in values],
    }


def choose_key_frame(scene_seed: int, tea_records: list[dict[str, Any]], track: CameraTrack,
                    width: int = 640, height: int = 480) -> int:
    best_index = 0
    best_score = -np.inf
    for frame in track.frames:
        basis = frame.basis()
        centers = np.array([record["center"] for record in tea_records], dtype=np.float64)
        coords = basis.coordinates(centers)
        projected = project_perspective(coords, width, height, frame.fov_y_deg)
        inside = (
            (projected[:, 0] >= 0)
            & (projected[:, 0] < width)
            & (projected[:, 1] >= 0)
            & (projected[:, 1] < height)
            & (coords[:, 2] > frame.near)
        )
        near_mask = np.array([record["region"] == "rolling_tea" for record in tea_records])
        far_mask = np.array([record["region"] == "baking_tea" for record in tea_records])
        near_inside = int(np.count_nonzero(inside & near_mask))
        far_inside = int(np.count_nonzero(inside & far_mask))
        if near_inside and far_inside:
            near_depth = float(np.median(coords[inside & near_mask, 2]))
            far_depth = float(np.median(coords[inside & far_mask, 2]))
            score = min(near_inside, far_inside) * 10.0 + max(0.0, far_depth - near_depth) * 100.0
        else:
            score = near_inside + far_inside
        if score > best_score:
            best_score = score
            best_index = frame.index
    return best_index


def build_scene(seed: int = 20261203) -> Scene:
    rng = np.random.default_rng(seed)
    track = _build_track(seed)
    rolling_origin = np.array([-1.85, 0.0, 0.25])
    baking_origin = np.array([2.25, 0.0, -0.72])

    rolling = MeshBuilder("rouxing_machine", "rouxing_machine", "equipment")
    rolling.add_box(rolling_origin + (0, 0.22, 0), (1.30, 0.44, 1.10), (0.16, 0.29, 0.25))
    for sx in (-1.0, 1.0):
        for sz in (-1.0, 1.0):
            rolling.add_box(
                rolling_origin + (0.52 * sx, 0.08, 0.42 * sz),
                (0.18, 0.16, 0.18),
                (0.10, 0.12, 0.11),
            )
    rolling.add_cylinder(rolling_origin + (0, 0.52, 0), 0.42, 0.28, (0.34, 0.39, 0.36), 28)
    rolling.add_cylinder(rolling_origin + (0, 0.72, 0), 0.74, 0.34, (0.45, 0.50, 0.47), 36)
    rolling.add_cylinder(rolling_origin + (0, 0.91, 0), 0.79, 0.08, (0.63, 0.66, 0.62), 36)
    rolling.add_cylinder(rolling_origin + (0, 0.885, 0), 0.64, 0.05, (0.24, 0.27, 0.25), 36)
    for rib_index in range(12):
        angle = 2.0 * np.pi * rib_index / 12.0
        position = rolling_origin + (0.52 * np.cos(angle), 0.935, 0.52 * np.sin(angle))
        rolling.add_box(position, (0.075, 0.055, 0.24), (0.20, 0.23, 0.21), (0.0, -angle, 0.0))
    rolling.add_cylinder(rolling_origin + (0, 1.18, 0), 0.56, 0.09, (0.55, 0.58, 0.55), 32)
    rolling.add_cylinder(rolling_origin + (0, 1.285, 0), 0.09, 0.12, (0.38, 0.40, 0.38), 18)
    rolling.add_cylinder(rolling_origin + (0, 1.52, 0), 0.035, 0.55, (0.68, 0.70, 0.68), 16)
    for sx in (-1.0, 1.0):
        rolling.add_box(rolling_origin + (0.72 * sx, 1.25, -0.45), (0.10, 1.25, 0.10), (0.20, 0.24, 0.22))
    rolling.add_box(rolling_origin + (0, 1.82, -0.25), (1.55, 0.13, 0.72), (0.18, 0.23, 0.21))
    rolling.add_cylinder(rolling_origin + (0, 1.91, 0), 0.22, 0.045, (0.46, 0.12, 0.08), 28)
    rolling.add_cylinder(rolling_origin + (0.18, 1.98, 0), 0.035, 0.12, (0.12, 0.10, 0.09), 12)
    rolling.add_box(rolling_origin + (-0.72, 0.48, 0.18), (0.38, 0.34, 0.42), (0.22, 0.25, 0.24))
    rolling.add_box(rolling_origin + (0.72, 0.82, 0.56), (0.30, 0.38, 0.12), (0.10, 0.15, 0.17))
    rolling.add_box(rolling_origin + (0.66, 0.88, 0.625), (0.055, 0.055, 0.025), (0.85, 0.12, 0.08))
    rolling.add_box(rolling_origin + (0.78, 0.88, 0.625), (0.055, 0.055, 0.025), (0.12, 0.72, 0.28))

    baking = MeshBuilder("baking_box", "baking_box", "equipment")
    baking.add_box(baking_origin + (0, 0.98, -0.56), (1.50, 1.86, 0.08), (0.43, 0.39, 0.33))
    baking.add_box(baking_origin + (-0.71, 0.98, 0.0), (0.08, 1.86, 1.20), (0.48, 0.43, 0.36))
    baking.add_box(baking_origin + (0.71, 0.98, 0.0), (0.08, 1.86, 1.20), (0.48, 0.43, 0.36))
    baking.add_box(baking_origin + (0, 0.08, 0.0), (1.50, 0.16, 1.20), (0.36, 0.33, 0.28))
    baking.add_box(baking_origin + (0, 1.90, 0.0), (1.50, 0.12, 1.20), (0.50, 0.45, 0.38))
    baking.add_box(baking_origin + (0, 1.78, 0.62), (1.50, 0.22, 0.10), (0.40, 0.36, 0.31))
    baking.add_box(baking_origin + (0, 0.22, 0.62), (1.50, 0.28, 0.10), (0.40, 0.36, 0.31))
    baking.add_box(baking_origin + (-0.68, 0.98, 0.62), (0.14, 1.42, 0.10), (0.40, 0.36, 0.31))
    baking.add_box(baking_origin + (0.68, 0.98, 0.62), (0.14, 1.42, 0.10), (0.40, 0.36, 0.31))
    baking.add_box(np.array([3.58, 0.98, -0.05]), (0.08, 1.55, 1.34), (0.42, 0.38, 0.32), (0.0, -0.72, 0.0))
    baking.add_box(np.array([3.18, 1.02, 0.34]), (0.06, 0.34, 0.06), (0.12, 0.11, 0.10))
    tray_heights = (0.58, 1.08, 1.58)
    for tray_y in tray_heights:
        baking.add_box(baking_origin + (0, tray_y, 0.06), (1.22, 0.045, 0.92), (0.64, 0.62, 0.56))
        baking.add_box(baking_origin + (0, tray_y + 0.035, 0.52), (1.22, 0.07, 0.04), (0.50, 0.48, 0.43))
    baking.add_cylinder(baking_origin + (0.37, 2.22, -0.26), 0.10, 0.62, (0.29, 0.28, 0.26), 16)
    baking.add_cylinder(baking_origin + (0.37, 2.55, -0.26), 0.14, 0.06, (0.22, 0.21, 0.20), 16)
    baking.add_box(baking_origin + (0.37, 1.78, 0.685), (0.34, 0.16, 0.04), (0.08, 0.10, 0.11))
    baking.add_box(baking_origin + (0.30, 1.78, 0.712), (0.05, 0.05, 0.025), (0.90, 0.20, 0.08))
    baking.add_box(baking_origin + (0.44, 1.78, 0.712), (0.05, 0.05, 0.025), (0.18, 0.65, 0.25))
    for sx in (-1.0, 1.0):
        for sz in (-1.0, 1.0):
            baking.add_box(
                baking_origin + (0.60 * sx, 0.08, 0.42 * sz),
                (0.12, 0.16, 0.12),
                (0.13, 0.12, 0.11),
            )

    environment = MeshBuilder("workshop_environment", "environment", "environment")
    environment.add_box((0.20, -0.06, 0.20), (14.0, 0.12, 12.0), (0.38, 0.35, 0.29))
    environment.add_box((0.20, 1.70, -3.35), (11.0, 3.40, 0.12), (0.58, 0.55, 0.49))
    environment.add_box((-0.2, 0.012, 1.25), (5.2, 0.024, 0.08), (0.25, 0.22, 0.18))

    tea_near = MeshBuilder("dense_rolling_tea", "tea_rouxing", "tea")
    tea_far = MeshBuilder("sparse_baking_tea", "tea_baking", "tea")
    tea_records: list[dict[str, Any]] = []
    green_palette = [
        (0.20, 0.34, 0.12),
        (0.28, 0.42, 0.16),
        (0.36, 0.48, 0.20),
        (0.45, 0.42, 0.18),
        (0.24, 0.30, 0.10),
    ]
    near_center = rolling_origin + (0.0, 0.96, 0.0)
    for leaf_id in range(168):
        rho = float(np.sqrt(rng.beta(2.2, 4.5))) * 0.56
        angle = float(rng.uniform(0.0, 2.0 * np.pi))
        x = near_center[0] + rho * np.cos(angle)
        z = near_center[2] + rho * np.sin(angle)
        mound_height = 0.20 * np.sqrt(max(0.0, 1.0 - (rho / 0.58) ** 2))
        y = near_center[1] + mound_height * float(rng.uniform(0.45, 1.05)) + float(rng.uniform(-0.018, 0.025))
        scale = float(rng.uniform(0.78, 1.28))
        color = green_palette[int(rng.integers(0, len(green_palette)))]
        rotation = (
            float(rng.uniform(-0.7, 0.7)),
            float(rng.uniform(0.0, 2.0 * np.pi)),
            float(rng.uniform(-0.8, 0.8)),
        )
        tea_near.add_leaf((x, y, z), 0.105 * scale, 0.050 * scale, 0.018 * scale, color, rotation)
        tea_records.append(
            {
                "id": f"near_leaf_{leaf_id:03d}",
                "region": "rolling_tea",
                "center": [x, y, z],
                "scale": scale,
                "color": list(color),
            }
        )

    far_leaf_id = 0
    for tray_y in tray_heights:
        for _ in range(24):
            x = float(rng.uniform(baking_origin[0] - 0.53, baking_origin[0] + 0.53))
            z = float(rng.uniform(baking_origin[2] - 0.34, baking_origin[2] + 0.42))
            y = baking_origin[1] + tray_y + 0.055 + float(rng.uniform(0.0, 0.018))
            scale = float(rng.uniform(0.62, 1.05))
            color = green_palette[int(rng.integers(0, len(green_palette)))]
            rotation = (
                float(rng.uniform(-0.35, 0.35)),
                float(rng.uniform(0.0, 2.0 * np.pi)),
                float(rng.uniform(-0.45, 0.45)),
            )
            tea_far.add_leaf((x, y, z), 0.095 * scale, 0.044 * scale, 0.016 * scale, color, rotation)
            tea_records.append(
                {
                    "id": f"far_leaf_{far_leaf_id:03d}",
                    "region": "baking_tea",
                    "center": [x, y, z],
                    "scale": scale,
                    "color": list(color),
                }
            )
            far_leaf_id += 1

    meshes = [
        rolling.build(),
        baking.build(),
        environment.build(),
        tea_near.build(),
        tea_far.build(),
    ]

    bounds: dict[str, dict[str, list[float]]] = {}
    for equipment_id in ("rouxing_machine", "baking_box", "tea_rouxing", "tea_baking", "environment"):
        vertices = np.vstack([mesh.vertices for mesh in meshes if mesh.equipment == equipment_id])
        minimum = vertices.min(axis=0)
        maximum = vertices.max(axis=0)
        bounds[equipment_id] = {
            "min": [float(v) for v in minimum],
            "max": [float(v) for v in maximum],
            "center": [float(v) for v in (minimum + maximum) / 2.0],
            "size": [float(v) for v in maximum - minimum],
            "vertex_count": int(vertices.shape[0]),
        }

    key_frame_index = choose_key_frame(seed, tea_records, track)
    key_frame = track.frames[key_frame_index]
    key_basis = key_frame.basis()
    centers = np.array([record["center"] for record in tea_records], dtype=np.float64)
    depths = key_basis.coordinates(centers)[:, 2]
    near_mask = np.array([record["region"] == "rolling_tea" for record in tea_records])
    far_mask = ~near_mask
    depth_samples = {
        "key_frame_index": key_frame_index,
        "key_frame_phase": key_frame.phase,
        "near_dense_rolling": _depth_stats(depths[near_mask]),
        "far_sparse_baking": _depth_stats(depths[far_mask]),
        "all_tea": _depth_stats(depths),
    }

    return Scene(
        seed=seed,
        meshes=meshes,
        equipment_bounds=bounds,
        tea_distribution=tea_records,
        track=track,
        depth_samples=depth_samples,
        key_frame_index=key_frame_index,
    )


def write_scene_summary(scene: Scene, directory: str | Path) -> Path:
    target = ensure_dir(directory)
    return write_json(
        target / "scene_summary.json",
        {
            "seed": scene.seed,
            "generator_version": scene.generator_version,
            "key_frame_index": scene.key_frame_index,
            "equipment_bounds": scene.equipment_bounds,
            "tea_distribution_count": len(scene.tea_distribution),
            "depth_samples": scene.depth_samples,
            "frame_count": len(scene.track.frames),
        },
    )
