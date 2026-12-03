"""Rig tree, procedural skin weights, forward kinematics and linear skinning."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .errors import FacePipeError
from .util import read_json


def _rotation_matrix(euler_deg: np.ndarray | list[float]) -> np.ndarray:
    values = np.asarray(euler_deg, dtype=np.float64)
    if values.shape != (3,):
        raise ValueError("Euler rotation must contain x, y and z degrees")
    rx, ry, rz = np.deg2rad(values)
    cx, sx = np.cos(rx), np.sin(rx)
    cy, sy = np.cos(ry), np.sin(ry)
    cz, sz = np.cos(rz), np.sin(rz)
    mx = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]])
    my = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]])
    mz = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]])
    return mz @ my @ mx


def _transform(translation: np.ndarray, rotation: np.ndarray) -> np.ndarray:
    matrix = np.eye(4, dtype=np.float64)
    matrix[:3, :3] = rotation
    matrix[:3, 3] = translation
    return matrix


@dataclass(frozen=True)
class Joint:
    name: str
    parent: str | None
    position: np.ndarray
    influence_radius: float


@dataclass
class Rig:
    joints: list[Joint]
    vertex_weights: np.ndarray
    bind_matrices: dict[str, np.ndarray]
    world_matrices: dict[str, np.ndarray] | None

    @property
    def joint_names(self) -> list[str]:
        return [joint.name for joint in self.joints]

    @property
    def joint_indices(self) -> dict[str, int]:
        return {joint.name: index for index, joint in enumerate(self.joints)}

    def tree_json(self) -> dict[str, Any]:
        return {
            "joints": [
                {
                    "name": joint.name,
                    "parent": joint.parent,
                    "local_position": [round(float(v), 8) for v in joint.position],
                    "influence_radius": round(float(joint.influence_radius), 8),
                }
                for joint in self.joints
            ],
            "vertex_count": int(self.vertex_weights.shape[0]),
            "weight_columns": self.joint_names,
        }


def load_mesh_and_rig(mesh_path, rig_path) -> tuple[dict[str, Any], Rig]:
    try:
        mesh = read_json(mesh_path)
    except FileNotFoundError:
        raise FacePipeError(
            "E_INPUT", "missing mesh file", {"missing": [str(mesh_path)]}
        ) from None
    except (OSError, ValueError) as exc:
        raise FacePipeError(
            "E_INPUT", f"cannot parse mesh file: {exc}", {"entry": str(mesh_path)}
        ) from None

    try:
        rig_data = read_json(rig_path)
    except FileNotFoundError:
        raise FacePipeError(
            "E_INPUT", "missing rig file", {"missing": [str(rig_path)]}
        ) from None
    except (OSError, ValueError) as exc:
        raise FacePipeError(
            "E_INPUT", f"cannot parse rig file: {exc}", {"entry": str(rig_path)}
        ) from None

    try:
        vertices = np.asarray(mesh["vertices"], dtype=np.float64)
        triangles = np.asarray(mesh["triangles"], dtype=np.int64)
    except (KeyError, TypeError, ValueError) as exc:
        raise FacePipeError(
            "E_INPUT", f"invalid mesh vertices/triangles: {exc}", {"entry": str(mesh_path)}
        ) from None
    if vertices.ndim != 2 or vertices.shape[1] != 3:
        raise FacePipeError(
            "E_INPUT", "mesh vertices must be Nx3", {"entry": str(mesh_path)}
        )
    if triangles.ndim != 2 or triangles.shape[1] != 3:
        raise FacePipeError(
            "E_INPUT", "mesh triangles must be Mx3", {"entry": str(mesh_path)}
        )
    if triangles.size and (triangles.min() < 0 or triangles.max() >= len(vertices)):
        raise FacePipeError(
            "E_INPUT", "mesh triangle index out of range", {"entry": str(mesh_path)}
        )
    if not np.all(np.isfinite(vertices)):
        raise FacePipeError(
            "E_INPUT", "mesh vertices contain non-finite values", {"entry": str(mesh_path)}
        )

    raw_joints = rig_data.get("joints")
    if not isinstance(raw_joints, list) or not raw_joints:
        raise FacePipeError(
            "E_INPUT", "rig file requires a non-empty joints array", {"entry": str(rig_path)}
        )
    joints: list[Joint] = []
    names: set[str] = set()
    for index, item in enumerate(raw_joints):
        if not isinstance(item, dict) or "name" not in item:
            raise FacePipeError(
                "E_INPUT",
                f"rig joint[{index}] is missing a name",
                {"entry": f"{rig_path}:joints[{index}]"},
            )
        name = str(item["name"])
        if not name or name in names:
            raise FacePipeError(
                "E_INPUT",
                f"rig joint name is empty or duplicated: {name}",
                {"entry": f"{rig_path}:joints[{index}]"},
            )
        names.add(name)
        parent = None if item.get("parent") in (None, "") else str(item["parent"])
        try:
            position = np.asarray(item.get("position", [0.0, 0.0, 0.0]), dtype=np.float64)
            radius = float(item.get("influence_radius", 0.35))
        except (TypeError, ValueError):
            raise FacePipeError(
                "E_INPUT",
                f"rig joint has invalid position/radius: {name}",
                {"entry": f"{rig_path}:joints[{index}]"},
            ) from None
        if position.shape != (3,) or not np.all(np.isfinite(position)):
            raise FacePipeError(
                "E_INPUT",
                f"rig joint position must be finite XYZ: {name}",
                {"entry": f"{rig_path}:joints[{index}]"},
            )
        if not math.isfinite(radius) or radius <= 0.0:
            raise FacePipeError(
                "E_INPUT",
                f"rig joint influence radius must be positive: {name}",
                {"entry": f"{rig_path}:joints[{index}]"},
            )
        joints.append(Joint(name=name, parent=parent, position=position, influence_radius=radius))

    if joints[0].parent is not None:
        raise FacePipeError(
            "E_INPUT", "the first rig joint must be a root", {"entry": str(rig_path)}
        )
    by_name = {joint.name: joint for joint in joints}
    for joint in joints:
        if joint.parent is not None and joint.parent not in by_name:
            raise FacePipeError(
                "E_INPUT",
                f"rig joint parent is unknown: {joint.name} -> {joint.parent}",
                {"entry": str(rig_path)},
            )
        seen = {joint.name}
        cursor = joint
        while cursor.parent is not None:
            cursor = by_name[cursor.parent]
            if cursor.name in seen:
                raise FacePipeError(
                    "E_INPUT",
                    f"rig joint hierarchy contains a cycle at {joint.name}",
                    {"entry": str(rig_path)},
                )
            seen.add(cursor.name)

    vertex_regions = mesh.get("vertex_regions", ["face"] * len(vertices))
    if len(vertex_regions) != len(vertices):
        raise FacePipeError(
            "E_INPUT",
            "mesh vertex_regions length must match vertices",
            {"entry": str(mesh_path)},
        )
    weights = build_skin_weights(vertices, joints, [str(item) for item in vertex_regions])
    bind_matrices = _bind_world_matrices(joints)
    return mesh, Rig(joints=joints, vertex_weights=weights, bind_matrices=bind_matrices, world_matrices=None)


def _falloff(distance: float, radius: float) -> float:
    return math.exp(-(distance * distance) / (2.0 * radius * radius))


def build_skin_weights(
    vertices: np.ndarray,
    joints: list[Joint],
    vertex_regions: list[str],
) -> np.ndarray:
    """Construct deterministic, normalized top-four skin weights from rig influence spheres."""
    count = len(vertices)
    weights = np.zeros((count, len(joints)), dtype=np.float64)
    index = {joint.name: i for i, joint in enumerate(joints)}

    for vertex_id, (vertex, region) in enumerate(zip(vertices, vertex_regions, strict=True)):
        x, y, z = (float(value) for value in vertex)
        row: dict[str, float] = {}
        if region == "corner_L":
            row = {"corner_L": 0.74, "jaw": 0.14, "chin": 0.07, "head": 0.05}
        elif region == "corner_R":
            row = {"corner_R": 0.74, "jaw": 0.14, "chin": 0.07, "head": 0.05}
        elif region == "lower_lip":
            row = {"jaw": 0.53, "chin": 0.36, "head": 0.11}
        elif region in {"brow_L", "brow_R"}:
            row = {region: 0.72, "head": 0.22, "jaw": 0.06}
        else:
            row = {"head": 0.55}
            lower = float(np.clip(((-0.17 - y) / 0.55), 0.0, 1.0))
            if lower > 0.0:
                row["jaw"] = row.get("jaw", 0.0) + 0.60 * lower
                row["chin"] = row.get("chin", 0.0) + 0.20 * lower
                row["head"] -= 0.22 * lower
            if y > 0.30:
                brow_name = "brow_L" if x < -0.08 else ("brow_R" if x > 0.08 else "head")
                brow_amount = 0.34 * float(np.clip((y - 0.30) / 0.40, 0.0, 1.0))
                if brow_name != "head":
                    row[brow_name] = row.get(brow_name, 0.0) + brow_amount
                    row["head"] -= 0.15 * brow_amount
            for corner_name, corner_x in (("corner_L", -0.40), ("corner_R", 0.40)):
                distance = math.sqrt((x - corner_x) ** 2 + (y + 0.12) ** 2 + (z - 0.20) ** 2)
                amount = 0.28 * _falloff(distance, 0.23)
                if amount > 0.012 and (corner_name not in row or row[corner_name] < amount):
                    row[corner_name] = amount
                    row["head"] -= amount * 0.45
            if region in {"cheek_L", "cheek_R"}:
                target = region
                if target in index:
                    row[target] = row.get(target, 0.0) + 0.05
                    row["head"] -= 0.025

        candidates = [
            (index[name], max(0.0, amount))
            for name, amount in row.items()
            if name in index and amount > 0.0
        ]
        candidates.sort(key=lambda item: (-item[1], item[0]))
        candidates = candidates[:4]
        total = sum(amount for _, amount in candidates)
        if total <= 1e-15:
            candidates = [(0, 1.0)]
            total = 1.0
        for joint_id, amount in candidates:
            weights[vertex_id, joint_id] = amount / total

    return weights


def _bind_world_matrices(joints: list[Joint]) -> dict[str, np.ndarray]:
    by_name = {joint.name: joint for joint in joints}
    result: dict[str, np.ndarray] = {}
    for joint in joints:
        local = _transform(joint.position, np.eye(3, dtype=np.float64))
        if joint.parent is None:
            result[joint.name] = local
        else:
            result[joint.name] = result[joint.parent] @ local
    return result


def world_matrices(
    joints: list[Joint],
    rotations: np.ndarray,
    root_translation: np.ndarray,
) -> dict[str, np.ndarray]:
    index = {joint.name: i for i, joint in enumerate(joints)}
    result: dict[str, np.ndarray] = {}
    for joint in joints:
        rotation = _rotation_matrix(rotations[index[joint.name]])
        position = joint.position.copy()
        if joint.parent is None:
            translation = position + np.asarray(root_translation, dtype=np.float64)
            result[joint.name] = _transform(translation, rotation)
        else:
            local = _transform(position, rotation)
            result[joint.name] = result[joint.parent] @ local
    return result


def skin_frame(
    vertices: np.ndarray,
    rig: Rig,
    rotations: np.ndarray,
    root_translation: np.ndarray,
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    current = world_matrices(rig.joints, rotations, root_translation)
    deltas = {
        name: current[name] @ np.linalg.inv(rig.bind_matrices[name])
        for name in current
    }
    homogeneous = np.concatenate(
        [vertices, np.ones((len(vertices), 1), dtype=np.float64)], axis=1
    )
    result = np.zeros((len(vertices), 3), dtype=np.float64)
    for joint_index, joint in enumerate(rig.joints):
        weight = rig.vertex_weights[:, joint_index]
        if not np.any(weight):
            continue
        transformed = homogeneous @ deltas[joint.name].T
        result += weight[:, None] * transformed[:, :3]
    return result, current


def skin_sequence(
    vertices: np.ndarray,
    rig: Rig,
    curves: np.ndarray,
    root_translations: np.ndarray,
    *,
    frame_stride: int = 1,
) -> np.ndarray:
    frames = []
    for frame in range(0, len(curves), frame_stride):
        deformed, _ = skin_frame(
            vertices, rig, curves[frame], root_translations[frame]
        )
        frames.append(deformed)
    return np.asarray(frames, dtype=np.float64)
