"""Deterministic analytic sample meshes and fabric textures."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import hashlib
import io
import json
import math

import numpy as np
from PIL import Image

from .mesh import Mesh, UnwrapConstraints, canonical_edge, write_mesh_json


@dataclass
class GeneratedSample:
    name: str
    mesh: Mesh
    texture: np.ndarray
    reference_face_uv: np.ndarray | None
    analytic_angle_error: float | None
    reference_kind: str
    seed: int

    @property
    def texture_size(self) -> tuple[int, int]:
        return int(self.texture.shape[1]), int(self.texture.shape[0])

    def texture_png_bytes(self) -> bytes:
        buffer = io.BytesIO()
        Image.fromarray(self.texture).save(
            buffer, format="PNG", optimize=False
        )
        return buffer.getvalue()

    def texture_digest(self) -> str:
        return hashlib.sha256(self.texture_png_bytes()).hexdigest()

    def manifest(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "seed": int(self.seed),
            "mesh_fingerprint": self.mesh.fingerprint(),
            "texture_size": list(self.texture_size),
            "texture_digest": self.texture_digest(),
            "analytic_angle_error": self.analytic_angle_error,
            "reference_kind": self.reference_kind,
            "generator_version": 1,
        }
        if self.reference_face_uv is not None:
            payload["reference_face_uv"] = self.reference_face_uv.tolist()
        return payload

    def write(self, output_dir: str | Path) -> dict[str, str]:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        mesh_path = output_dir / f"{self.name}.mesh.json"
        texture_path = output_dir / f"{self.name}.texture.png"
        manifest_path = output_dir / f"{self.name}.manifest.json"
        write_mesh_json(self.mesh, mesh_path)
        texture_path.write_bytes(self.texture_png_bytes())
        manifest_path.write_text(
            json.dumps(self.manifest(), sort_keys=True, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        return {
            "mesh": str(mesh_path),
            "texture": str(texture_path),
            "manifest": str(manifest_path),
        }


def _grid_faces(nx: int, ny: int, *, offset: int = 0) -> list[list[int]]:
    faces: list[list[int]] = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a = offset + j * nx + i
            b = offset + j * nx + i + 1
            c = offset + (j + 1) * nx + i + 1
            d = offset + (j + 1) * nx + i
            faces.append([a, b, c])
            faces.append([a, c, d])
    return faces


def _cylinder_mesh(seed: int, *, segments: int = 24, rings: int = 9) -> GeneratedSample:
    radius = 0.22
    height = 0.68
    vertices: list[list[float]] = []
    for j in range(rings + 1):
        y = -height * 0.5 + height * j / rings
        for i in range(segments):
            theta = 2.0 * math.pi * i / segments
            vertices.append([radius * math.cos(theta), y, radius * math.sin(theta)])
    faces: list[list[int]] = []
    for j in range(rings):
        for i in range(segments):
            i_next = (i + 1) % segments
            a = j * segments + i
            b = j * segments + i_next
            c = (j + 1) * segments + i_next
            d = (j + 1) * segments + i
            faces.append([a, b, c])
            faces.append([a, c, d])

    def index(i: int, j: int) -> int:
        return j * segments + i

    required_path = [
        canonical_edge(index(0, j), index(0, j + 1)) for j in range(rings)
    ]
    extra_column = segments // 2
    extra_path = [
        canonical_edge(index(extra_column, j), index(extra_column, j + 1))
        for j in range(rings)
    ]
    # Keep the optimization search local: the required seam and the deliberately
    # over-cut alternate seam.  A production layout can supply a larger set.
    candidate_edges = list(required_path) + list(extra_path)

    constraints = UnwrapConstraints(
        boundary_strategy="two_farthest",
        max_area_distortion=0.25,
        max_angle_distortion=math.radians(2.0),
        seam_weight=0.18,
        optimization_iterations=max(4, len(extra_path)),
        texture_difference_threshold=24.0,
    )
    mesh = Mesh(
        vertices=np.asarray(vertices, dtype=np.float64),
        faces=np.asarray(faces, dtype=np.int64),
        seams=frozenset(required_path) | frozenset(extra_path),
        required_seams=frozenset(required_path),
        candidate_seams=frozenset(candidate_edges),
        constraints=constraints,
        metadata={
            "generator": "analytic_cylinder",
            "seam_required_column": 0,
            "seam_initial_extra_column": extra_column,
        },
    )

    reference = np.empty((len(faces), 3, 2), dtype=np.float64)
    segment_angle = 2.0 * math.pi / segments
    chord = 2.0 * radius * math.sin(segment_angle * 0.5)
    for face_index, face in enumerate(faces):
        angles = np.asarray(
            [math.atan2(vertices[v][2], vertices[v][0]) for v in face]
        )
        # Rotate each face into one branch around its mean angle so the
        # reference is a locally continuous isometric development.
        center = math.atan2(
            np.mean([math.sin(a) for a in angles]),
            np.mean([math.cos(a) for a in angles]),
        )
        unwrapped = angles + 2.0 * math.pi * np.round((center - angles) / (2 * math.pi))
        # The prism's isometric unfolding uses chord width, not arc length.
        reference[face_index, :, 0] = (unwrapped / segment_angle) * chord
        reference[face_index, :, 1] = [vertices[v][1] for v in face]
    texture = _fabric_texture(seed, seam_friendly=True, stripes=True)
    return GeneratedSample(
        name="cylinder",
        mesh=mesh,
        texture=texture,
        reference_face_uv=reference,
        analytic_angle_error=0.0,
        reference_kind="isometric_unfolding",
        seed=seed,
    )


def _sphere_mesh(seed: int, *, longitude: int = 28, latitude: int = 12) -> GeneratedSample:
    radius = 0.24
    north = 0
    vertices: list[list[float]] = [[0.0, radius, 0.0]]
    ring_ids: list[list[int]] = []
    for k in range(1, latitude):
        phi = -math.pi * 0.5 + math.pi * k / latitude
        ring: list[int] = []
        for i in range(longitude):
            theta = 2.0 * math.pi * i / longitude
            ring.append(len(vertices))
            vertices.append(
                [
                    radius * math.cos(phi) * math.cos(theta),
                    radius * math.sin(phi),
                    radius * math.cos(phi) * math.sin(theta),
                ]
            )
        ring_ids.append(ring)
    south = len(vertices)
    vertices.append([0.0, -radius, 0.0])

    faces: list[list[int]] = []
    first = ring_ids[0]
    for i in range(longitude):
        faces.append([north, first[i], first[(i + 1) % longitude]])
    for k in range(len(ring_ids) - 1):
        lower = ring_ids[k]
        upper = ring_ids[k + 1]
        for i in range(longitude):
            i_next = (i + 1) % longitude
            faces.append([lower[i], upper[i], upper[i_next]])
            faces.append([lower[i], upper[i_next], lower[i_next]])
    last = ring_ids[-1]
    for i in range(longitude):
        faces.append([last[i], south, last[(i + 1) % longitude]])

    required_path: list[tuple[int, int]] = [
        canonical_edge(north, first[0]),
    ]
    for k in range(len(ring_ids) - 1):
        required_path.append(
            canonical_edge(ring_ids[k][0], ring_ids[k + 1][0])
        )
    required_path.append(canonical_edge(last[0], south))
    alternate_column = longitude // 2
    alternate_path: list[tuple[int, int]] = [
        canonical_edge(north, first[alternate_column]),
    ]
    for k in range(len(ring_ids) - 1):
        alternate_path.append(
            canonical_edge(
                ring_ids[k][alternate_column],
                ring_ids[k + 1][alternate_column],
            )
        )
    alternate_path.append(canonical_edge(last[alternate_column], south))

    constraints = UnwrapConstraints(
        boundary_strategy="two_farthest",
        max_area_distortion=0.85,
        max_angle_distortion=math.radians(18.0),
        seam_weight=0.24,
        optimization_iterations=6,
        texture_difference_threshold=32.0,
    )
    mesh = Mesh(
        vertices=np.asarray(vertices, dtype=np.float64),
        faces=np.asarray(faces, dtype=np.int64),
        seams=frozenset(required_path),
        required_seams=frozenset(required_path),
        candidate_seams=frozenset(required_path) | frozenset(alternate_path),
        constraints=constraints,
        metadata={
            "generator": "analytic_sphere",
            "seam_required_column": 0,
            "seam_alternate_column": alternate_column,
            "note": "sphere has no zero-distortion planar conformal map",
        },
    )
    texture = _fabric_texture(seed, seam_friendly=False, stripes=False)
    return GeneratedSample(
        name="sphere",
        mesh=mesh,
        texture=texture,
        reference_face_uv=None,
        analytic_angle_error=None,
        reference_kind="none_global_planar_isometry",
        seed=seed,
    )


def _plate_mesh(seed: int, *, columns: int = 13, rows: int = 7) -> GeneratedSample:
    width = 1.1
    height = 0.55
    vertices: list[list[float]] = []
    for j in range(rows):
        y = height * j / (rows - 1)
        for i in range(columns):
            x = -width * 0.5 + width * i / (columns - 1)
            vertices.append([x, y, 0.0])
    faces = _grid_faces(columns, rows)
    center = columns // 2
    center_path = [
        canonical_edge(j * columns + center, (j + 1) * columns + center)
        for j in range(rows - 1)
    ]
    constraints = UnwrapConstraints(
        boundary_strategy="two_farthest",
        max_area_distortion=0.12,
        max_angle_distortion=math.radians(0.5),
        seam_weight=0.22,
        optimization_iterations=max(5, len(center_path)),
        texture_difference_threshold=20.0,
    )
    mesh = Mesh(
        vertices=np.asarray(vertices, dtype=np.float64),
        faces=np.asarray(faces, dtype=np.int64),
        seams=frozenset(center_path),
        required_seams=frozenset(),
        candidate_seams=frozenset(center_path),
        constraints=constraints,
        metadata={
            "generator": "connected_planar_plates",
            "initial_split_column": center,
            "note": "the optimization can remove all non-required center seams",
        },
    )
    reference = np.empty((len(faces), 3, 2), dtype=np.float64)
    for face_index, face in enumerate(faces):
        for corner, vertex in enumerate(face):
            reference[face_index, corner] = [vertices[vertex][0], vertices[vertex][1]]
    texture = _fabric_texture(seed, seam_friendly=True, stripes=True)
    return GeneratedSample(
        name="plates",
        mesh=mesh,
        texture=texture,
        reference_face_uv=reference,
        analytic_angle_error=0.0,
        reference_kind="isometric_unfolding",
        seed=seed,
    )


def _fabric_texture(seed: int, *, seam_friendly: bool, stripes: bool) -> np.ndarray:
    size = 256
    rng = np.random.Generator(np.random.PCG64(int(seed) & 0xFFFFFFFFFFFFFFFF))
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float64) / float(size - 1)
    phase = float(rng.uniform(0.0, 2.0 * math.pi))
    if stripes:
        primary = 0.5 + 0.5 * np.sin(2.0 * math.pi * (7.0 * xx + 2.0 * yy) + phase)
        secondary = 0.5 + 0.5 * np.cos(2.0 * math.pi * (3.0 * xx - 5.0 * yy) - phase)
        base = 0.56 * primary + 0.24 * secondary + 0.20 * 0.5
    else:
        primary = 0.5 + 0.5 * np.sin(2.0 * math.pi * (4.0 * xx + 3.0 * yy) + phase)
        secondary = 0.5 + 0.5 * np.cos(2.0 * math.pi * (2.0 * xx - 2.0 * yy) - phase)
        base = 0.42 * primary + 0.23 * secondary + 0.35 * (xx + yy) * 0.5
    noise = rng.integers(-9, 10, size=(size, size, 3), dtype=np.int16)
    color = np.empty((size, size, 3), dtype=np.float64)
    color[..., 0] = 205.0 * base + 20.0
    color[..., 1] = 126.0 * base + 58.0
    color[..., 2] = 95.0 * (1.0 - base) + 30.0
    color += noise
    if seam_friendly:
        # Low-frequency fabric variation keeps the analytic seam comparison
        # dominated by geometric sampling rather than high-frequency aliasing.
        color = 0.64 * color + 0.36 * np.mean(color, axis=2, keepdims=True)
    return np.clip(np.rint(color), 0, 255).astype(np.uint8)


SAMPLE_NAMES = ("cylinder", "sphere", "plates")


def generate_sample(name: str, seed: int = 20261205) -> GeneratedSample:
    normalized = name.lower()
    if normalized in {"cylinder", "cyl"}:
        return _cylinder_mesh(seed)
    if normalized in {"sphere", "ball"}:
        return _sphere_mesh(seed)
    if normalized in {"plates", "plate", "two_plates", "flat"}:
        return _plate_mesh(seed)
    raise ValueError(
        f"unknown sample {name!r}; expected one of {', '.join(SAMPLE_NAMES)}"
    )


def generate_all(
    output_dir: str | Path | None = None,
    seed: int = 20261205,
) -> dict[str, GeneratedSample]:
    samples = {name: generate_sample(name, seed=seed) for name in SAMPLE_NAMES}
    if output_dir is not None:
        root = Path(output_dir)
        root.mkdir(parents=True, exist_ok=True)
        manifest = {
            "seed": int(seed),
            "generator_version": 1,
            "samples": {name: sample.manifest() for name, sample in samples.items()},
        }
        (root / "manifest.json").write_text(
            json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        for sample in samples.values():
            sample.write(root)
    return samples
