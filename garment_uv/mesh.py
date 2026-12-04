"""Mesh loading, validation and deterministic fingerprints."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence
import hashlib
import json
import math

import numpy as np

from .errors import (
    ConstraintError,
    GarmentUVError,
    SeamError,
    degenerate_error,
    index_error,
    manifold_error,
)


Edge = tuple[int, int]


def canonical_edge(a: int, b: int) -> Edge:
    return (a, b) if a <= b else (b, a)


def edge_length(vertices: np.ndarray, edge: Edge | Sequence[int]) -> float:
    a, b = int(edge[0]), int(edge[1])
    return float(np.linalg.norm(vertices[a] - vertices[b]))


@dataclass
class UnwrapConstraints:
    """Per-run unwrap, distortion and seam-optimization constraints."""

    boundary_strategy: str = "two_farthest"
    fixed_vertices_per_component: dict[int, tuple[int, int]] = field(default_factory=dict)
    max_area_distortion: float = 0.45
    max_angle_distortion: float = math.radians(8.0)
    angle_weight: float = 1.0
    seam_weight: float = 0.12
    optimization_iterations: int = 12
    texture_difference_threshold: float = 28.0
    texture_samples_per_seam: int = 11
    texture_wrap: str = "clamp"
    texture_zigzag: float = 0.10
    per_component: dict[int, dict[str, Any]] = field(default_factory=dict)

    def for_component(self, component_id: int) -> "UnwrapConstraints":
        overrides = self.per_component.get(component_id, {})
        values = {
            "boundary_strategy": self.boundary_strategy,
            "fixed_vertices_per_component": self.fixed_vertices_per_component,
            "max_area_distortion": self.max_area_distortion,
            "max_angle_distortion": self.max_angle_distortion,
            "angle_weight": self.angle_weight,
            "seam_weight": self.seam_weight,
            "optimization_iterations": self.optimization_iterations,
            "texture_difference_threshold": self.texture_difference_threshold,
            "texture_samples_per_seam": self.texture_samples_per_seam,
            "texture_wrap": self.texture_wrap,
            "texture_zigzag": self.texture_zigzag,
            "per_component": {},
        }
        for key in values:
            if key in overrides:
                values[key] = overrides[key]
        return UnwrapConstraints(**values)

    def to_dict(self) -> dict[str, Any]:
        return {
            "boundary_strategy": self.boundary_strategy,
            "fixed_vertices_per_component": {
                str(k): [int(v[0]), int(v[1])]
                for k, v in sorted(self.fixed_vertices_per_component.items())
            },
            "max_area_distortion": self.max_area_distortion,
            "max_angle_distortion": self.max_angle_distortion,
            "max_angle_distortion_degrees": math.degrees(self.max_angle_distortion),
            "angle_weight": self.angle_weight,
            "seam_weight": self.seam_weight,
            "optimization_iterations": self.optimization_iterations,
            "texture_difference_threshold": self.texture_difference_threshold,
            "texture_samples_per_seam": self.texture_samples_per_seam,
            "texture_wrap": self.texture_wrap,
            "texture_zigzag": self.texture_zigzag,
            "per_component": self.per_component,
        }


@dataclass
class Mesh:
    """A validated triangular garment mesh.

    ``seams`` are the initial cut edges.  ``required_seams`` cannot be removed
    by the optimizer.  ``candidate_seams`` is the local-replacement search set.
    """

    vertices: np.ndarray
    faces: np.ndarray
    seams: frozenset[Edge] = frozenset()
    required_seams: frozenset[Edge] = frozenset()
    candidate_seams: frozenset[Edge] = frozenset()
    constraints: UnwrapConstraints = field(default_factory=UnwrapConstraints)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.seams = frozenset(self.seams) | frozenset(self.required_seams)
        self.required_seams = frozenset(self.required_seams)
        self.candidate_seams = frozenset(self.candidate_seams)

    @property
    def n_vertices(self) -> int:
        return int(self.vertices.shape[0])

    @property
    def n_faces(self) -> int:
        return int(self.faces.shape[0])

    @property
    def all_required_cuts(self) -> frozenset[Edge]:
        return frozenset(self.seams) | frozenset(self.required_seams)

    def fingerprint(self) -> str:
        return mesh_fingerprint(self.vertices, self.faces)

    def effective_candidates(self, include_seams: bool = True) -> frozenset[Edge]:
        if self.candidate_seams:
            candidates = set(self.candidate_seams)
        elif include_seams:
            candidates = set(self.seams)
        else:
            candidates = set()
        if include_seams:
            candidates.update(self.seams)
        return frozenset(candidates)

    def to_dict(self) -> dict[str, Any]:
        return mesh_to_dict(self)


def _jsonable_float(value: float) -> float:
    # JSON records are deliberately rounded to make fingerprints stable across
    # harmless float formatting differences in input files.
    return float(f"{float(value):.12g}")


def mesh_fingerprint(vertices: np.ndarray, faces: np.ndarray) -> str:
    """Return a stable fingerprint of the geometric mesh (not seam choices)."""

    v = np.asarray(vertices, dtype=np.float64)
    f = np.asarray(faces, dtype=np.int64)
    h = hashlib.sha256()
    h.update(b"garment_uv.mesh.v1\n")
    h.update(f"V {v.shape[0]}\n".encode("ascii"))
    for row in v:
        h.update(
            (" ".join(f"{_jsonable_float(x):.12g}" for x in row) + "\n").encode("ascii")
        )
    h.update(f"F {f.shape[0]}\n".encode("ascii"))
    for row in f:
        h.update((" ".join(str(int(x)) for x in row) + "\n").encode("ascii"))
    return h.hexdigest()


def _parse_edge_list(
    values: Any,
    *,
    field_name: str,
    n_vertices: int,
    partial: dict[str, Any],
) -> frozenset[Edge]:
    if values is None:
        return frozenset()
    if not isinstance(values, (list, tuple)):
        raise ConstraintError(
            "E_CONSTRAINT",
            f"{field_name} must be an array of vertex-index pairs",
            {"field": field_name},
        )
    result: set[Edge] = set()
    for position, item in enumerate(values):
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise SeamError(
                "E_SEAM",
                f"{field_name}[{position}] is not an edge pair",
                {"field": field_name, "position": position},
            )
        try:
            a, b = int(item[0]), int(item[1])
        except (TypeError, ValueError):
            raise index_error(
                f"{field_name}[{position}] contains a non-integer vertex index",
                {"field": field_name, "position": position},
                partial,
            )
        if a < 0 or b < 0 or a >= n_vertices or b >= n_vertices:
            raise index_error(
                f"{field_name}[{position}] index is outside [0, {n_vertices})",
                {
                    "field": field_name,
                    "position": position,
                    "edge": [a, b],
                    "vertex_count": n_vertices,
                },
                partial,
            )
        if a == b:
            raise SeamError(
                "E_SEAM",
                f"{field_name}[{position}] is a self-loop",
                {"field": field_name, "position": position, "edge": [a, b]},
            )
        result.add(canonical_edge(a, b))
    return frozenset(result)


def _numeric_constraint(payload: Mapping[str, Any], names: Sequence[str], default: Any) -> Any:
    for name in names:
        if name in payload and payload[name] is not None:
            return payload[name]
    return default


def parse_constraints(payload: Mapping[str, Any] | None) -> UnwrapConstraints:
    payload = dict(payload or {})
    angle = _numeric_constraint(
        payload,
        ("max_angle_distortion", "angle_distortion_limit"),
        math.radians(8.0),
    )
    angle_degrees = _numeric_constraint(
        payload,
        ("max_angle_distortion_degrees", "angle_distortion_limit_degrees"),
        None,
    )
    if angle_degrees is not None:
        angle = math.radians(float(angle_degrees))

    fixed_raw = _numeric_constraint(
        payload,
        ("fixed_vertices_per_component", "boundary_fixed_vertices"),
        {},
    )
    fixed: dict[int, tuple[int, int]] = {}
    if isinstance(fixed_raw, Mapping):
        for key, pair in fixed_raw.items():
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ConstraintError(
                    "E_CONSTRAINT",
                    "fixed_vertices_per_component values must be pairs",
                    {"component": str(key), "value": pair},
                )
            fixed[int(key)] = (int(pair[0]), int(pair[1]))
    elif fixed_raw:
        raise ConstraintError(
            "E_CONSTRAINT",
            "fixed_vertices_per_component must be an object",
            {"value": fixed_raw},
        )

    per_component_raw = payload.get("per_component", {})
    if not isinstance(per_component_raw, Mapping):
        raise ConstraintError(
            "E_CONSTRAINT", "per_component must be an object", {"value": per_component_raw}
        )
    per_component: dict[int, dict[str, Any]] = {}
    for key, value in per_component_raw.items():
        if not isinstance(value, Mapping):
            raise ConstraintError(
                "E_CONSTRAINT",
                "per_component entries must be objects",
                {"component": str(key), "value": value},
            )
        per_component[int(key)] = dict(value)

    constraints = UnwrapConstraints(
        boundary_strategy=str(
            _numeric_constraint(
                payload, ("boundary_strategy", "fixed_boundary_strategy"), "two_farthest"
            )
        ),
        fixed_vertices_per_component=fixed,
        max_area_distortion=float(
            _numeric_constraint(
                payload,
                ("max_area_distortion", "area_distortion_limit"),
                0.45,
            )
        ),
        max_angle_distortion=float(angle),
        angle_weight=float(_numeric_constraint(payload, ("angle_weight",), 1.0)),
        seam_weight=float(_numeric_constraint(payload, ("seam_weight",), 0.12)),
        optimization_iterations=int(
            _numeric_constraint(
                payload, ("optimization_iterations", "iterations"), 12
            )
        ),
        texture_difference_threshold=float(
            _numeric_constraint(
                payload,
                ("texture_difference_threshold", "texture_threshold", "max_pixel_difference"),
                28.0,
            )
        ),
        texture_samples_per_seam=max(
            3,
            int(
                _numeric_constraint(
                    payload, ("texture_samples_per_seam", "seam_samples"), 11
                )
            ),
        ),
        texture_wrap=str(_numeric_constraint(payload, ("texture_wrap",), "clamp")),
        texture_zigzag=float(
            _numeric_constraint(payload, ("texture_zigzag", "zigzag"), 0.10)
        ),
        per_component=per_component,
    )
    if constraints.boundary_strategy not in {"two_farthest", "first_two", "longest_edge"}:
        raise ConstraintError(
            "E_CONSTRAINT",
            "unknown boundary_strategy",
            {
                "boundary_strategy": constraints.boundary_strategy,
                "supported": ["two_farthest", "first_two", "longest_edge"],
            },
        )
    if constraints.max_area_distortion < 0:
        raise ConstraintError(
            "E_CONSTRAINT",
            "max_area_distortion must be non-negative",
            {"value": constraints.max_area_distortion},
        )
    if constraints.max_angle_distortion < 0:
        raise ConstraintError(
            "E_CONSTRAINT",
            "max_angle_distortion must be non-negative",
            {"value": constraints.max_angle_distortion},
        )
    if constraints.angle_weight < 0 or constraints.seam_weight < 0:
        raise ConstraintError(
            "E_CONSTRAINT",
            "angle_weight and seam_weight must be non-negative",
            {
                "angle_weight": constraints.angle_weight,
                "seam_weight": constraints.seam_weight,
            },
        )
    if constraints.texture_wrap not in {"clamp", "repeat"}:
        raise ConstraintError(
            "E_CONSTRAINT",
            "texture_wrap must be clamp or repeat",
            {"value": constraints.texture_wrap},
        )
    return constraints


def validate_mesh_arrays(
    vertices: Any,
    faces: Any,
    *,
    seams: Any = None,
    required_seams: Any = None,
    candidate_seams: Any = None,
) -> tuple[np.ndarray, np.ndarray, frozenset[Edge], frozenset[Edge], frozenset[Edge]]:
    """Validate geometry and return immutable copies on success.

    On failure the input arrays are never modified.  The raised business error
    includes an ``partial`` snapshot of the parsed-but-unaccepted geometry.
    """

    try:
        raw_vertices = np.asarray(vertices, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise index_error("vertices are not numeric", {"exception": str(exc)})
    if raw_vertices.ndim != 2 or raw_vertices.shape[1] != 3:
        raise index_error(
            "vertices must have shape (n, 3)",
            {"shape": list(raw_vertices.shape)},
        )
    if not np.all(np.isfinite(raw_vertices)):
        bad = np.argwhere(~np.isfinite(raw_vertices))
        raise index_error(
            "vertices contain NaN or infinite coordinates",
            {"first_bad_vertex": int(bad[0, 0])},
        )
    partial = {
        "vertices": raw_vertices.copy(),
        "faces": None,
        "seams": None,
    }

    try:
        raw_faces = np.asarray(faces)
    except (TypeError, ValueError) as exc:
        raise index_error("faces are not an integer array", {"exception": str(exc)}, partial)
    if raw_faces.ndim != 2 or raw_faces.shape[1] != 3:
        raise index_error(
            "faces must have shape (m, 3)",
            {"shape": list(raw_faces.shape)},
            partial,
        )
    if raw_faces.size and not np.issubdtype(raw_faces.dtype, np.integer):
        if not np.all(np.equal(raw_faces, np.floor(raw_faces))):
            raise index_error(
                "faces contain non-integer vertex indices",
                {"shape": list(raw_faces.shape)},
                partial,
            )
    raw_faces = raw_faces.astype(np.int64, copy=True)
    partial["faces"] = raw_faces.copy()
    n_vertices = int(raw_vertices.shape[0])

    if raw_faces.size:
        low = int(raw_faces.min())
        high = int(raw_faces.max())
        if low < 0 or high >= n_vertices:
            bad_rows = np.argwhere((raw_faces < 0) | (raw_faces >= n_vertices))
            raise index_error(
                "face vertex index outside the vertex array",
                {
                    "first_bad_face": int(bad_rows[0, 0]),
                    "first_bad_corner": int(bad_rows[0, 1]),
                    "index": int(raw_faces[tuple(bad_rows[0])]),
                    "vertex_count": n_vertices,
                },
                partial,
            )
    if not raw_faces.size:
        raise degenerate_error(
            "mesh must contain at least one triangle",
            {"face_count": 0},
            partial,
        )

    repeated = (
        (raw_faces[:, 0] == raw_faces[:, 1])
        | (raw_faces[:, 1] == raw_faces[:, 2])
        | (raw_faces[:, 2] == raw_faces[:, 0])
    )
    if np.any(repeated):
        row = int(np.flatnonzero(repeated)[0])
        raise degenerate_error(
            "face has a repeated vertex index",
            {"face": row, "indices": raw_faces[row].tolist()},
            partial,
        )

    p0 = raw_vertices[raw_faces[:, 0]]
    p1 = raw_vertices[raw_faces[:, 1]]
    p2 = raw_vertices[raw_faces[:, 2]]
    areas = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
    bad_area = np.flatnonzero(areas <= 1e-14)
    if bad_area.size:
        row = int(bad_area[0])
        raise degenerate_error(
            "face has zero or near-zero geometric area",
            {"face": row, "area": float(areas[row])},
            partial,
        )

    edge_faces: dict[Edge, list[int]] = {}
    for face_index, (a, b, c) in enumerate(raw_faces):
        for u, v in ((a, b), (b, c), (c, a)):
            key = canonical_edge(int(u), int(v))
            edge_faces.setdefault(key, []).append(face_index)
    nonmanifold = [
        {"edge": [e[0], e[1]], "incident_faces": incident}
        for e, incident in sorted(edge_faces.items())
        if len(incident) > 2
    ]
    if nonmanifold:
        raise manifold_error(
            "mesh contains non-manifold edges",
            {"edges": nonmanifold[:100], "count": len(nonmanifold)},
            partial,
        )

    seam_edges = _parse_edge_list(
        seams, field_name="seams", n_vertices=n_vertices, partial=partial
    )
    required = _parse_edge_list(
        required_seams,
        field_name="required_seams",
        n_vertices=n_vertices,
        partial=partial,
    )
    candidates = _parse_edge_list(
        candidate_seams,
        field_name="candidate_seams",
        n_vertices=n_vertices,
        partial=partial,
    )
    for field_name, edge_set in (
        ("seams", seam_edges),
        ("required_seams", required),
        ("candidate_seams", candidates),
    ):
        invalid = sorted(e for e in edge_set if e not in edge_faces)
        if invalid:
            raise SeamError(
                "E_SEAM",
                f"{field_name} contains edges that do not belong to the mesh",
                {"field": field_name, "edges": [list(e) for e in invalid[:50]]},
            )

    return (
        raw_vertices.copy(),
        raw_faces.copy(),
        seam_edges,
        required,
        candidates,
    )


def create_mesh(
    vertices: Any,
    faces: Any,
    *,
    seams: Any = None,
    required_seams: Any = None,
    candidate_seams: Any = None,
    constraints: UnwrapConstraints | Mapping[str, Any] | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> Mesh:
    v, f, s, r, c = validate_mesh_arrays(
        vertices,
        faces,
        seams=seams,
        required_seams=required_seams,
        candidate_seams=candidate_seams,
    )
    if isinstance(constraints, UnwrapConstraints):
        parsed_constraints = constraints
    else:
        parsed_constraints = parse_constraints(constraints)
    return Mesh(
        vertices=v,
        faces=f,
        seams=frozenset(s) | frozenset(r),
        required_seams=r,
        candidate_seams=c,
        constraints=parsed_constraints,
        metadata=dict(metadata or {}),
    )


def _parse_obj(text: str) -> tuple[list[list[float]], list[list[int]]]:
    vertices: list[list[float]] = []
    faces: list[list[int]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("v "):
            parts = stripped.split()
            if len(parts) < 4:
                raise index_error(
                    "OBJ vertex has too few coordinates",
                    {"line": line_number},
                )
            vertices.append([float(parts[1]), float(parts[2]), float(parts[3])])
        elif stripped.startswith("f "):
            parts = stripped.split()[1:]
            if len(parts) < 3:
                raise index_error(
                    "OBJ face has fewer than three vertices", {"line": line_number}
                )
            indices: list[int] = []
            for token in parts:
                head = token.split("/", 1)[0]
                obj_index = int(head)
                index = obj_index - 1 if obj_index > 0 else len(vertices) + obj_index
                if index < 0 or index >= len(vertices):
                    raise index_error(
                        "OBJ face index is outside the vertex list",
                        {"line": line_number, "index": obj_index},
                    )
                indices.append(index)
            # Fan triangulation is deterministic and sufficient for the garment
            # layout files accepted by this local tool.
            for i in range(1, len(indices) - 1):
                faces.append([indices[0], indices[i], indices[i + 1]])
    return vertices, faces


def load_mesh(path: str | Path) -> Mesh:
    """Read a JSON or OBJ layout mesh.

    JSON fields: ``vertices``, ``faces``, optional ``seams``,
    ``required_seams``, ``candidate_seams``, ``constraints`` and ``metadata``.
    """

    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".obj":
        vertices, faces = _parse_obj(text)
        return create_mesh(vertices, faces)
    if path.suffix.lower() not in {".json", ".mesh.json"}:
        raise GarmentUVError(
            "E_FORMAT",
            "unsupported mesh format",
            {"path": str(path), "supported": [".json", ".obj"]},
        )
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise GarmentUVError(
            "E_FORMAT",
            "mesh JSON is invalid",
            {"path": str(path), "line": exc.lineno, "column": exc.colno},
        )
    if not isinstance(payload, Mapping):
        raise GarmentUVError("E_FORMAT", "mesh JSON root must be an object")
    if "vertices" not in payload or "faces" not in payload:
        raise GarmentUVError(
            "E_FORMAT",
            "mesh JSON requires vertices and faces",
            {"keys": sorted(payload.keys())},
        )
    constraints = parse_constraints(
        payload.get("constraints") if isinstance(payload.get("constraints"), Mapping) else payload
    )
    return create_mesh(
        payload["vertices"],
        payload["faces"],
        seams=payload.get("seams", payload.get("initial_seams")),
        required_seams=payload.get(
            "required_seams", payload.get("must_cut_seams", payload.get("fixed_seams"))
        ),
        candidate_seams=payload.get(
            "candidate_seams",
            payload.get("allowed_seams", payload.get("candidate_cut_edges")),
        ),
        constraints=constraints,
        metadata=payload.get("metadata", {}),
    )


def mesh_to_dict(mesh: Mesh) -> dict[str, Any]:
    return {
        "vertices": mesh.vertices.tolist(),
        "faces": mesh.faces.tolist(),
        "seams": [list(e) for e in sorted(mesh.seams)],
        "required_seams": [list(e) for e in sorted(mesh.required_seams)],
        "candidate_seams": [list(e) for e in sorted(mesh.candidate_seams)],
        "constraints": mesh.constraints.to_dict(),
        "metadata": mesh.metadata,
        "fingerprint": mesh.fingerprint(),
    }


def write_mesh_json(mesh: Mesh, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(mesh_to_dict(mesh), sort_keys=True, separators=(",", ":"))
    path.write_text(text + "\n", encoding="utf-8")
