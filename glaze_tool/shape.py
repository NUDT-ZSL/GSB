"""Triangle-mesh shape constraints and continuous-variation bookkeeping."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import (
    BusinessError,
    E_MESH_DEGENERATE_FACE,
    E_MESH_EMPTY,
    E_MESH_INVALID_INDEX,
    E_SHAPE_PARAM_LENGTH,
    E_SHAPE_PARAM_NONFINITE,
)
from .io_utils import load_json, write_json


@dataclass
class Mesh:
    vertices: np.ndarray
    faces: np.ndarray
    edges: np.ndarray
    edge_lengths: np.ndarray
    adjacency: tuple[tuple[int, ...], ...]
    vertex_normals: np.ndarray
    face_areas: np.ndarray

    @property
    def vertex_count(self) -> int:
        return int(self.vertices.shape[0])

    @property
    def face_count(self) -> int:
        return int(self.faces.shape[0])


def _mesh_arrays(payload: Any) -> tuple[np.ndarray, np.ndarray]:
    if not isinstance(payload, dict):
        raise BusinessError(E_MESH_EMPTY, "Mesh file must be a JSON object")
    raw_vertices = payload.get("vertices", payload.get("positions"))
    raw_faces = payload.get("faces", payload.get("triangles"))
    if not raw_vertices:
        raise BusinessError(E_MESH_EMPTY, "Mesh has no vertices")
    if not raw_faces:
        raise BusinessError(E_MESH_EMPTY, "Mesh has no triangular faces")

    vertices: list[list[float]] = []
    for index, vertex in enumerate(raw_vertices):
        if isinstance(vertex, dict):
            vertex = [vertex.get("x"), vertex.get("y"), vertex.get("z")]
        if not isinstance(vertex, (list, tuple)) or len(vertex) != 3:
            raise BusinessError(
                E_MESH_EMPTY, "Each vertex must be a three-coordinate array", {"vertex": index}
            )
        try:
            row = [float(vertex[0]), float(vertex[1]), float(vertex[2])]
        except (TypeError, ValueError):
            raise BusinessError(
                E_MESH_EMPTY, "Vertex coordinates must be numeric", {"vertex": index}
            )
        if not np.all(np.isfinite(row)):
            raise BusinessError(
                E_MESH_EMPTY, "Vertex coordinates must be finite", {"vertex": index}
            )
        vertices.append(row)

    faces: list[list[int]] = []
    for index, face in enumerate(raw_faces):
        if isinstance(face, dict):
            face = face.get("vertices", face.get("indices"))
        if not isinstance(face, (list, tuple)) or len(face) != 3:
            raise BusinessError(
                E_MESH_EMPTY, "Each face must have exactly three indices", {"face": index}
            )
        try:
            row = [int(face[0]), int(face[1]), int(face[2])]
        except (TypeError, ValueError):
            raise BusinessError(
                E_MESH_INVALID_INDEX, "Face indices must be integers", {"face": index}
            )
        for vertex_index in row:
            if vertex_index < 0 or vertex_index >= len(vertices):
                raise BusinessError(
                    E_MESH_INVALID_INDEX,
                    "Face index is outside the vertex array",
                    {"face": index, "index": vertex_index, "vertex_count": len(vertices)},
                )
        if len(set(row)) != 3:
            raise BusinessError(
                E_MESH_DEGENERATE_FACE,
                "Face reuses a vertex index",
                {"face": index, "indices": row},
            )
        faces.append(row)

    return (
        np.asarray(vertices, dtype=np.float64),
        np.asarray(faces, dtype=np.int64),
    )


def build_mesh(payload: Any) -> Mesh:
    vertices, faces = _mesh_arrays(payload)
    vertex_count = int(vertices.shape[0])
    area_normals = np.zeros((vertex_count, 3), dtype=np.float64)
    face_areas = np.zeros(int(faces.shape[0]), dtype=np.float64)

    for face_index, (a, b, c) in enumerate(faces):
        va, vb, vc = vertices[a], vertices[b], vertices[c]
        cross = np.cross(vb - va, vc - va)
        area = float(np.linalg.norm(cross) * 0.5)
        if area <= 1e-14:
            raise BusinessError(
                E_MESH_DEGENERATE_FACE,
                "Face has zero area",
                {"face": face_index, "indices": [int(a), int(b), int(c)]},
            )
        face_areas[face_index] = area
        area_normals[a] += cross
        area_normals[b] += cross
        area_normals[c] += cross

    lengths = np.linalg.norm(area_normals, axis=1)
    normals = np.zeros_like(area_normals)
    valid = lengths > 1e-14
    normals[valid] = area_normals[valid] / lengths[valid, None]
    if np.any(~valid):
        normals[~valid] = np.array([0.0, 0.0, 1.0], dtype=np.float64)

    edge_set: dict[tuple[int, int], None] = {}
    neighbor_sets: list[set[int]] = [set() for _ in range(vertex_count)]
    for a, b, c in faces:
        for left, right in ((a, b), (b, c), (c, a)):
            edge = (int(min(left, right)), int(max(left, right)))
            edge_set[edge] = None
            neighbor_sets[edge[0]].add(edge[1])
            neighbor_sets[edge[1]].add(edge[0])
    edges = np.asarray(sorted(edge_set), dtype=np.int64)
    edge_lengths = np.linalg.norm(vertices[edges[:, 0]] - vertices[edges[:, 1]], axis=1)
    adjacency = tuple(tuple(sorted(items)) for items in neighbor_sets)
    return Mesh(
        vertices=vertices,
        faces=faces,
        edges=edges,
        edge_lengths=edge_lengths,
        adjacency=adjacency,
        vertex_normals=normals,
        face_areas=face_areas,
    )


def load_mesh(path: str | Path) -> Mesh:
    return build_mesh(load_json(path))


def _per_vertex_array(
    params: Any,
    key: str,
    vertex_count: int,
) -> np.ndarray | None:
    source = params.get(key)
    if source is None and isinstance(params.get("per_vertex"), dict):
        source = params["per_vertex"].get(key)
    if source is None:
        return None
    if not isinstance(source, list) or len(source) != vertex_count:
        raise BusinessError(
            E_SHAPE_PARAM_LENGTH,
            f"Shape parameter {key} must have one value per vertex",
            {"parameter": key, "expected": vertex_count, "actual": len(source) if isinstance(source, list) else None},
        )
    try:
        values = np.asarray([float(value) for value in source], dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            E_SHAPE_PARAM_NONFINITE,
            f"Shape parameter {key} contains a non-numeric value",
            {"parameter": key},
        ) from exc
    if not np.all(np.isfinite(values)):
        raise BusinessError(
            E_SHAPE_PARAM_NONFINITE,
            f"Shape parameter {key} contains a non-finite value",
            {"parameter": key},
        )
    return values


def load_shape_params(payload: Any, vertex_count: int) -> dict[str, Any]:
    if isinstance(payload, list):
        if len(payload) != vertex_count or not all(isinstance(item, dict) for item in payload):
            raise BusinessError(
                E_SHAPE_PARAM_LENGTH,
                "Per-vertex shape parameter list must have one object per vertex",
                {"expected": vertex_count, "actual": len(payload)},
            )
        payload = {
            "name": "per_vertex_list",
            "curvature": [item.get("curvature") for item in payload],
            "thickness": [item.get("thickness") for item in payload],
            "limits": {},
        }
    if not isinstance(payload, dict):
        raise BusinessError(E_SHAPE_PARAM_LENGTH, "Shape parameters must be a JSON object")
    curvature = _per_vertex_array(payload, "curvature", vertex_count)
    thickness = _per_vertex_array(payload, "thickness", vertex_count)
    if curvature is None:
        raise BusinessError(
            E_SHAPE_PARAM_LENGTH, "Shape parameters must provide per-vertex curvature"
        )
    if thickness is None:
        raise BusinessError(
            E_SHAPE_PARAM_LENGTH, "Shape parameters must provide per-vertex thickness"
        )

    limits = payload.get("limits", {})
    if not isinstance(limits, dict):
        limits = {}
    return {
        "curvature": curvature,
        "thickness": thickness,
        "limits": limits,
        "source": payload,
    }


def _default_rate_limit(rates: np.ndarray) -> float:
    median = float(np.median(rates))
    mad = float(np.median(np.abs(rates - median)))
    robust_sigma = 1.4826 * mad
    return median + 4.0 * max(robust_sigma, 1e-9)


def build_shape_constraint_field(
    mesh: Mesh,
    params_payload: Any,
) -> dict[str, Any]:
    params = load_shape_params(params_payload, mesh.vertex_count)
    curvature = params["curvature"]
    thickness = params["thickness"]
    limits = params["limits"]

    rate_limit = limits.get("curvature_rate_limit")
    if rate_limit is None:
        rate_limit = _default_rate_limit(
            np.array(
                [
                    abs(curvature[int(a)] - curvature[int(b)]) / max(float(length), 1e-12)
                    for (a, b), length in zip(mesh.edges, mesh.edge_lengths)
                ],
                dtype=np.float64,
            )
        )
    rate_limit = float(rate_limit)

    thickness_min = float(limits.get("thickness_min", 0.01))
    thickness_max = float(limits.get("thickness_max", 1000.0))
    curvature_min = limits.get("curvature_min")
    curvature_max = limits.get("curvature_max")
    allowed_value_max = float(limits.get("constraint_value_max", 4.0))

    curvature_rate = np.zeros(mesh.vertex_count, dtype=np.float64)
    rate_vectors = np.zeros((mesh.vertex_count, 3), dtype=np.float64)
    for (a_i, b_i), length in zip(mesh.edges, mesh.edge_lengths):
        a, b = int(a_i), int(b_i)
        rate = abs(curvature[a] - curvature[b]) / max(float(length), 1e-12)
        curvature_rate[a] = max(curvature_rate[a], rate)
        curvature_rate[b] = max(curvature_rate[b], rate)
        if rate > 0.0:
            direction = mesh.vertices[b] - mesh.vertices[a]
            tangent = direction - mesh.vertex_normals[a] * np.dot(direction, mesh.vertex_normals[a])
            tangent_norm = float(np.linalg.norm(tangent))
            if tangent_norm > 1e-12:
                signed = math.copysign(rate, curvature[b] - curvature[a])
                rate_vectors[a] += signed * tangent / tangent_norm
                tangent_b = direction - mesh.vertex_normals[b] * np.dot(direction, mesh.vertex_normals[b])
                tangent_b_norm = float(np.linalg.norm(tangent_b))
                if tangent_b_norm > 1e-12:
                    rate_vectors[b] += signed * tangent_b / tangent_b_norm
    vertices: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    flagged_indices: set[int] = set()
    tensor_traces: list[float] = []
    for index in range(mesh.vertex_count):
        normal = mesh.vertex_normals[index]
        normal_outer = np.outer(normal, normal)
        tangent_outer = np.eye(3, dtype=np.float64) - normal_outer
        tensor = (
            float(curvature[index]) * normal_outer
            + float(curvature_rate[index]) * tangent_outer
        )
        tensor_frobenius = float(np.linalg.norm(tensor, ord="fro"))
        thickness_penalty = 0.05 / max(float(thickness[index]), 1e-6)
        constraint_value = tensor_frobenius + thickness_penalty
        tensor_trace = float(np.trace(tensor))
        tensor_traces.append(tensor_trace)

        reasons: list[str] = []
        if float(thickness[index]) <= 0.0:
            reasons.append("zero_thickness")
        elif float(thickness[index]) < thickness_min:
            reasons.append("thickness_below_minimum")
        if float(thickness[index]) > thickness_max:
            reasons.append("thickness_above_maximum")
        if float(curvature_rate[index]) > rate_limit:
            reasons.append("curvature_jump")
        if curvature_min is not None and float(curvature[index]) < float(curvature_min):
            reasons.append("curvature_below_minimum")
        if curvature_max is not None and float(curvature[index]) > float(curvature_max):
            reasons.append("curvature_above_maximum")
        if constraint_value > allowed_value_max:
            reasons.append("constraint_value_out_of_interval")

        allowed_interval = [0.0, allowed_value_max]
        violating = bool(reasons)
        if violating:
            flagged_indices.add(index)
            violations.append(
                {
                    "vertex": index,
                    "reasons": reasons,
                    "curvature": float(curvature[index]),
                    "curvature_rate": float(curvature_rate[index]),
                    "thickness": float(thickness[index]),
                    "constraint_value": constraint_value,
                    "allowed_interval": allowed_interval,
                }
            )

        vertices.append(
            {
                "vertex": index,
                "normal": mesh.vertex_normals[index].tolist(),
                "curvature": float(curvature[index]),
                "curvature_rate": float(curvature_rate[index]),
                "curvature_rate_vector": rate_vectors[index].tolist(),
                "thickness": float(thickness[index]),
                "constraint_tensor": tensor.tolist(),
                "constraint_value": constraint_value,
                "allowed_interval": allowed_interval,
                "violating": violating,
                "reasons": reasons,
            }
        )

    summary = {
        "vertex_count": mesh.vertex_count,
        "face_count": mesh.face_count,
        "edge_count": int(mesh.edges.shape[0]),
        "violating_vertex_count": len(flagged_indices),
        "violating_vertex_indices": sorted(flagged_indices),
        "out_of_bounds_vertex_indices": sorted(flagged_indices),
        "violation_reason_counts": _reason_counts(violations),
        "curvature_rate_limit": rate_limit,
        "allowed_interval": [0.0, allowed_value_max],
        "tensor_trace_mean": float(np.mean(tensor_traces)),
        "tensor_trace_std": float(np.std(tensor_traces)),
    }
    result = {
        "schema": "glaze-shape-constraint/v1",
        "mesh_name": (params["source"].get("name") if isinstance(params["source"], dict) else None),
        "vertices": vertices,
        "violations": violations,
        "out_of_bounds_vertex_indices": sorted(flagged_indices),
        "summary": summary,
        "limits": {
            "curvature_rate_limit": rate_limit,
            "thickness_min": thickness_min,
            "thickness_max": thickness_max,
            "curvature_min": curvature_min,
            "curvature_max": curvature_max,
            "constraint_value_max": allowed_value_max,
        },
    }
    return result


def _reason_counts(violations: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for violation in violations:
        for reason in violation["reasons"]:
            counts[reason] = counts.get(reason, 0) + 1
    return dict(sorted(counts.items()))


def write_shape_constraint_field(
    mesh_path: str | Path,
    params_path: str | Path,
    out_path: str | Path,
) -> dict[str, Any]:
    mesh = load_mesh(mesh_path)
    params_payload = load_json(params_path)
    field = build_shape_constraint_field(mesh, params_payload)
    write_json(out_path, field)
    return field

