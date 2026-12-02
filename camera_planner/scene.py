from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .geometry import MultiPartMesh, box_triangles, normalize


@dataclass
class AssemblySteps:
    step_ids: np.ndarray
    focus_part_ids: np.ndarray
    ratio_min: np.ndarray
    ratio_max: np.ndarray
    orientation_labels: np.ndarray
    operation_normals: np.ndarray

    def __post_init__(self) -> None:
        self.step_ids = np.asarray(self.step_ids, dtype=np.int32)
        self.focus_part_ids = np.asarray(self.focus_part_ids, dtype=np.int32)
        self.ratio_min = np.asarray(self.ratio_min, dtype=np.float64)
        self.ratio_max = np.asarray(self.ratio_max, dtype=np.float64)
        self.orientation_labels = np.asarray(self.orientation_labels)
        self.operation_normals = np.asarray(self.operation_normals, dtype=np.float64)

    def __len__(self) -> int:
        return int(self.step_ids.shape[0])

    def copy(self) -> "AssemblySteps":
        return AssemblySteps(
            self.step_ids.copy(),
            self.focus_part_ids.copy(),
            self.ratio_min.copy(),
            self.ratio_max.copy(),
            self.orientation_labels.copy(),
            self.operation_normals.copy(),
        )

    def with_change(
        self,
        step_index: int,
        focus_part_id: int | None = None,
        ratio_min: float | None = None,
        ratio_max: float | None = None,
        orientation_label: str | None = None,
        operation_normal: np.ndarray | None = None,
    ) -> "AssemblySteps":
        changed = self.copy()
        if focus_part_id is not None:
            changed.focus_part_ids[step_index] = int(focus_part_id)
        if ratio_min is not None:
            changed.ratio_min[step_index] = float(ratio_min)
        if ratio_max is not None:
            changed.ratio_max[step_index] = float(ratio_max)
        if changed.ratio_min[step_index] > changed.ratio_max[step_index]:
            raise ValueError("ratio_min cannot exceed ratio_max")
        if orientation_label is not None:
            changed.orientation_labels[step_index] = orientation_label
        if operation_normal is not None:
            changed.operation_normals[step_index] = normalize(operation_normal)
        return changed


@dataclass
class DemoScene:
    mesh: MultiPartMesh
    steps: AssemblySteps
    seed: int


_PART_TEMPLATES = (
    {
        "name": "base_plate",
        "center": (0.0, 0.0, -0.31),
        "size": (1.32, 0.82, 0.08),
        "orientation": "top_surface",
        "parent": -1,
        "body": True,
    },
    {
        "name": "left_wall",
        "center": (-0.63, 0.0, -0.02),
        "size": (0.06, 0.78, 0.54),
        "orientation": "right_surface",
        "parent": 0,
        "body": True,
    },
    {
        "name": "right_wall",
        "center": (0.63, 0.0, -0.02),
        "size": (0.06, 0.78, 0.54),
        "orientation": "left_surface",
        "parent": 0,
        "body": True,
    },
    {
        "name": "rear_wall",
        "center": (0.0, 0.37, -0.02),
        "size": (1.24, 0.06, 0.54),
        "orientation": "front_surface",
        "parent": 0,
        "body": True,
    },
    {
        "name": "top_cover",
        "center": (0.0, 0.30, 0.275),
        "size": (1.22, 0.20, 0.05),
        "orientation": "bottom_surface",
        "parent": 0,
        "body": True,
    },
    {
        "name": "gear_housing",
        "center": (-0.36, 0.0, -0.04),
        "size": (0.30, 0.30, 0.28),
        "orientation": "front_surface",
        "parent": 0,
        "body": False,
    },
    {
        "name": "drive_shaft",
        "center": (0.04, 0.02, 0.04),
        "size": (0.40, 0.08, 0.08),
        "orientation": "axis_x",
        "parent": 5,
        "body": False,
    },
    {
        "name": "bearing_block",
        "center": (0.32, 0.02, 0.04),
        "size": (0.12, 0.22, 0.22),
        "orientation": "front_surface",
        "parent": 5,
        "body": False,
    },
    {
        "name": "support_bracket",
        "center": (0.46, 0.15, 0.08),
        "size": (0.06, 0.06, 0.25),
        "orientation": "front_surface",
        "parent": 0,
        "body": False,
    },
    {
        "name": "clamp_bolt",
        "center": (0.46, 0.16, 0.23),
        "size": (0.055, 0.055, 0.08),
        "orientation": "top_surface",
        "parent": 8,
        "body": False,
    },
    {
        "name": "inspection_plate",
        "center": (0.04, -0.20, 0.08),
        "size": (0.18, 0.13, 0.025),
        "orientation": "top_surface",
        "parent": 0,
        "body": False,
    },
    {
        "name": "cable_bracket",
        "center": (0.12, 0.20, 0.12),
        "size": (0.11, 0.07, 0.17),
        "orientation": "front_surface",
        "parent": 0,
        "body": False,
    },
    {
        "name": "cable_clamp",
        "center": (0.02, 0.20, 0.20),
        "size": (0.08, 0.05, 0.05),
        "orientation": "front_surface",
        "parent": 11,
        "body": False,
    },
)


_STEP_TEMPLATES = (
    {
        "focus": 5,
        "orientation": "front_surface",
        "normal": (0.0, -1.0, 0.0),
        "ratio": (0.035, 0.140),
        "instruction": "安装齿轮箱前盖并确认止口贴合",
    },
    {
        "focus": 6,
        "orientation": "axis_x",
        "normal": (0.0, -1.0, 0.0),
        "ratio": (0.012, 0.070),
        "instruction": "插入传动轴并检查轴向间隙",
    },
    {
        "focus": 7,
        "orientation": "front_surface",
        "normal": (0.0, -1.0, 0.0),
        "ratio": (0.020, 0.095),
        "instruction": "压装轴承座并复核同轴度",
    },
    {
        "focus": 8,
        "orientation": "front_surface",
        "normal": (0.0, -1.0, 0.0),
        "ratio": (0.009, 0.050),
        "instruction": "固定支撑支架并预紧连接螺钉",
    },
    {
        "focus": 9,
        "orientation": "top_surface",
        "normal": (0.0, 0.0, 1.0),
        "ratio": (0.006, 0.040),
        "instruction": "按对角顺序拧紧夹紧螺栓",
    },
    {
        "focus": 10,
        "orientation": "top_surface",
        "normal": (0.0, 0.0, 1.0),
        "ratio": (0.020, 0.100),
        "instruction": "装回检查盖板并确认密封面",
    },
    {
        "focus": 11,
        "orientation": "front_surface",
        "normal": (0.0, -1.0, 0.0),
        "ratio": (0.008, 0.045),
        "instruction": "整理线缆并锁紧线缆支架",
    },
)


def _make_part_mesh(
    template: dict,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    center = np.asarray(template["center"], dtype=np.float64)
    size = np.asarray(template["size"], dtype=np.float64)
    if not template["body"]:
        center = center + rng.uniform(-0.006, 0.006, size=3)
        size = size * (1.0 + rng.uniform(-0.025, 0.025, size=3))
    vertices, faces = box_triangles(center, size)
    triangles = vertices[faces]
    normals = np.cross(
        triangles[:, 1] - triangles[:, 0],
        triangles[:, 2] - triangles[:, 0],
    )
    normals = normals / np.maximum(np.linalg.norm(normals, axis=1)[:, None], 1e-12)
    face_centers = triangles.mean(axis=1)
    outward = np.einsum("ij,ij->i", normals, face_centers - center)
    flip = outward < 0.0
    if bool(np.any(flip)):
        faces[flip] = faces[flip][:, [0, 2, 1]]
        triangles = vertices[faces]
        normals = np.cross(
            triangles[:, 1] - triangles[:, 0],
            triangles[:, 2] - triangles[:, 0],
        )
        normals = normals / np.maximum(np.linalg.norm(normals, axis=1)[:, None], 1e-12)
    return vertices, faces, normals, np.array([center.min(), center.max()])


def generate_apparatus(seed: int) -> MultiPartMesh:
    rng = np.random.default_rng(int(seed))
    all_vertices: list[np.ndarray] = []
    all_faces: list[np.ndarray] = []
    all_normals: list[np.ndarray] = []
    all_face_part_ids: list[np.ndarray] = []
    bbox_min: list[np.ndarray] = []
    bbox_max: list[np.ndarray] = []
    names: list[str] = []
    orientations: list[str] = []
    parents: list[int] = []
    vertex_offset = 0

    for part_id, template in enumerate(_PART_TEMPLATES):
        vertices, faces, normals, _ = _make_part_mesh(template, rng)
        all_vertices.append(vertices)
        all_faces.append(faces + vertex_offset)
        all_normals.append(normals)
        all_face_part_ids.append(np.full(faces.shape[0], part_id, dtype=np.int32))
        bbox_min.append(vertices.min(axis=0))
        bbox_max.append(vertices.max(axis=0))
        names.append(template["name"])
        orientations.append(template["orientation"])
        parents.append(template["parent"])
        vertex_offset += vertices.shape[0]

    mesh = MultiPartMesh(
        vertices=np.concatenate(all_vertices, axis=0),
        faces=np.concatenate(all_faces, axis=0),
        face_part_ids=np.concatenate(all_face_part_ids, axis=0),
        face_normals=np.concatenate(all_normals, axis=0),
        part_bbox_min=np.asarray(bbox_min),
        part_bbox_max=np.asarray(bbox_max),
        part_names=np.asarray(names),
        part_orientation_labels=np.asarray(orientations),
        part_parent_ids=np.asarray(parents, dtype=np.int32),
    )
    low, high = mesh.bbox_min, mesh.bbox_max
    if not (
        np.all(mesh.part_bbox_min >= low - 1e-12)
        and np.all(mesh.part_bbox_max <= high + 1e-12)
    ):
        raise RuntimeError("A generated part escaped the apparatus bounding box")
    return mesh


def generate_steps(seed: int) -> AssemblySteps:
    rng = np.random.default_rng(int(seed) + 7919)
    ratio_min = []
    ratio_max = []
    focus_ids = []
    labels = []
    normals = []
    step_ids = []
    for index, template in enumerate(_STEP_TEMPLATES, start=1):
        low, high = template["ratio"]
        scale = 1.0 + float(rng.uniform(-0.018, 0.018))
        step_ids.append(index)
        focus_ids.append(template["focus"])
        ratio_min.append(low * scale)
        ratio_max.append(high * scale)
        labels.append(template["orientation"])
        normals.append(template["normal"])
    return AssemblySteps(
        step_ids=np.asarray(step_ids, dtype=np.int32),
        focus_part_ids=np.asarray(focus_ids, dtype=np.int32),
        ratio_min=np.asarray(ratio_min, dtype=np.float64),
        ratio_max=np.asarray(ratio_max, dtype=np.float64),
        orientation_labels=np.asarray(labels),
        operation_normals=np.asarray(normals, dtype=np.float64),
    )


def make_demo_scene(seed: int) -> DemoScene:
    return DemoScene(generate_apparatus(seed), generate_steps(seed), int(seed))


def save_steps(path: str | Path, steps: AssemblySteps, instructions: list[str] | None = None) -> None:
    payload = {
        "step_ids": steps.step_ids,
        "focus_part_ids": steps.focus_part_ids,
        "ratio_min": steps.ratio_min,
        "ratio_max": steps.ratio_max,
        "orientation_labels": steps.orientation_labels,
        "operation_normals": steps.operation_normals,
        "required_visibility": np.full(len(steps), 0.85, dtype=np.float64),
    }
    if instructions is not None:
        payload["instructions"] = np.asarray(instructions)
    np.savez_compressed(path, **payload)


def load_steps(path: str | Path) -> AssemblySteps:
    with np.load(path, allow_pickle=False) as data:
        return AssemblySteps(
            step_ids=data["step_ids"],
            focus_part_ids=data["focus_part_ids"],
            ratio_min=data["ratio_min"],
            ratio_max=data["ratio_max"],
            orientation_labels=data["orientation_labels"],
            operation_normals=data["operation_normals"],
        )


def step_instructions() -> list[str]:
    return [template["instruction"] for template in _STEP_TEMPLATES]
