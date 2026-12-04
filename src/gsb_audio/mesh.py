"""Seed 3D morphology meshes: deterministic generation, OBJ parsing, features."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass
class Mesh:
    vertices: np.ndarray  # (V, 3) metres
    faces: np.ndarray  # (F, 3) integer indices
    name: str = "seed"

    def transformed(self, translation: np.ndarray, yaw_deg: float = 0.0, pitch_deg: float = 0.0) -> "Mesh":
        """Return a copy with vertices rotated (yaw about Z, pitch about Y) + translated."""
        psi = np.radians(yaw_deg)
        theta = np.radians(pitch_deg)
        rz = np.array(
            [
                [np.cos(psi), -np.sin(psi), 0.0],
                [np.sin(psi), np.cos(psi), 0.0],
                [0.0, 0.0, 1.0],
            ]
        )
        ry = np.array(
            [
                [np.cos(theta), 0.0, np.sin(theta)],
                [0.0, 1.0, 0.0],
                [-np.sin(theta), 0.0, np.cos(theta)],
            ]
        )
        verts = self.vertices @ (rz @ ry).T + np.asarray(translation, dtype=float)
        return Mesh(vertices=verts, faces=self.faces.copy(), name=self.name)


def generate_seed_mesh(
    length_mm: float,
    width_mm: float,
    thickness_mm: float,
    rng: np.random.Generator,
    n_lat: int = 14,
    n_lon: int = 24,
    name: str = "seed",
) -> Mesh:
    """Build a closed, slightly tapered seed-like ellipsoid.

    The long axis is local Z. A deterministic taper and tiny surface ripple
    give each specimen a distinct morphology while staying fully closed and
    watertight enough for tetrahedral volume integration.
    """
    scale_jitter = rng.uniform(0.94, 1.06, size=3)
    a = (width_mm / 2.0) * scale_jitter[0] / 1000.0  # x semi-axis (m)
    b = (thickness_mm / 2.0) * scale_jitter[1] / 1000.0  # y semi-axis (m)
    c = (length_mm / 2.0) * scale_jitter[2] / 1000.0  # z semi-axis (m)
    taper = rng.uniform(0.10, 0.22)
    ripple_amp = rng.uniform(0.008, 0.02)
    ripple_phase = rng.uniform(0.0, 2.0 * np.pi)

    theta = np.linspace(0.0, np.pi, n_lat + 1)  # pole to pole
    phi = np.linspace(0.0, 2.0 * np.pi, n_lon, endpoint=False)
    vertices: list[list[float]] = []
    for th in theta:
        sin_th = np.sin(th)
        cos_th = np.cos(th)
        # Taper toward the +Z tip to suggest a seed's pointed end.
        tip_factor = 1.0 - taper * max(cos_th, 0.0) ** 1.5
        for ph in phi:
            ripple = 1.0 + ripple_amp * np.sin(3.0 * ph + ripple_phase) * sin_th**2
            x = a * sin_th * np.cos(ph) * tip_factor * ripple
            y = b * sin_th * np.sin(ph) * tip_factor * ripple
            z = c * cos_th * (1.0 - 0.05 * np.sin(ph + ripple_phase) * sin_th)
            vertices.append([float(x), float(y), float(z)])

    faces: list[list[int]] = []
    ring = n_lon
    for i in range(n_lat):
        for j in range(n_lon):
            jn = (j + 1) % n_lon
            v00 = i * ring + j
            v01 = i * ring + jn
            v10 = (i + 1) * ring + j
            v11 = (i + 1) * ring + jn
            # Two triangles per quad; winding chosen for outward normals.
            faces.append([v00, v10, v11])
            faces.append([v00, v11, v01])
    return Mesh(vertices=np.asarray(vertices, dtype=float), faces=np.asarray(faces, dtype=int), name=name)


def write_obj(mesh: Mesh, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# GSB deterministic seed mesh: {mesh.name}", f"o {mesh.name}"]
    for v in mesh.vertices:
        lines.append(f"v {v[0]:.9f} {v[1]:.9f} {v[2]:.9f}")
    for face in mesh.faces:
        # OBJ indices are 1-based.
        lines.append(f"f {face[0] + 1} {face[1] + 1} {face[2] + 1}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def parse_obj(path: str | Path) -> Mesh:
    """Parse the subset of OBJ emitted by :func:`write_obj` (v / f lines)."""
    vertices: list[list[float]] = []
    faces: list[list[int]] = []
    name = Path(path).stem
    with Path(path).open("r", encoding="utf-8") as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            tag = parts[0]
            if tag == "v":
                vertices.append([float(parts[1]), float(parts[2]), float(parts[3])])
            elif tag == "o":
                name = parts[1] if len(parts) > 1 else name
            elif tag == "f":
                idx = []
                for token in parts[1:]:
                    # Support ``a/b/c`` and negative indices.
                    first = token.split("/")[0]
                    value = int(first)
                    idx.append(value - 1 if value > 0 else len(vertices) + value)
                if len(idx) == 3:
                    faces.append(idx)
                elif len(idx) > 3:
                    for k in range(1, len(idx) - 1):
                        faces.append([idx[0], idx[k], idx[k + 1]])
    if not vertices or not faces:
        raise ValueError(f"OBJ mesh {path} contains no vertices/faces")
    return Mesh(
        vertices=np.asarray(vertices, dtype=float),
        faces=np.asarray(faces, dtype=int),
        name=name,
    )


def mesh_features(mesh: Mesh) -> dict[str, float]:
    """Compute morphology features used by the intensity mapping curve.

    Volume uses signed tetrahedron decomposition (closed triangle mesh).
    All geometric features are reported in millimetres / cubic millimetres
    in addition to SI metres.
    """
    verts = mesh.vertices
    faces = mesh.faces
    v0 = verts[faces[:, 0]]
    v1 = verts[faces[:, 1]]
    v2 = verts[faces[:, 2]]
    signed_vol = np.einsum("ij,ij->i", v0, np.cross(v1, v2)) / 6.0
    volume_m3 = float(abs(signed_vol.sum()))

    cross = np.cross(v1 - v0, v2 - v0)
    area_m2 = float(0.5 * np.linalg.norm(cross, axis=1).sum())

    centroid_m = verts.mean(axis=0)
    bbox_min = verts.min(axis=0)
    bbox_max = verts.max(axis=0)
    extent_mm = (bbox_max - bbox_min) * 1000.0
    equivalent_radius_mm = (3.0 * volume_m3 / (4.0 * np.pi)) ** (1.0 / 3.0) * 1000.0

    return {
        "volume_m3": volume_m3,
        "volume_mm3": volume_m3 * 1.0e9,
        "surface_area_m2": area_m2,
        "surface_area_mm2": area_m2 * 1.0e6,
        "centroid_x_m": float(centroid_m[0]),
        "centroid_y_m": float(centroid_m[1]),
        "centroid_z_m": float(centroid_m[2]),
        "bbox_length_mm": float(extent_mm[2]),
        "bbox_width_mm": float(extent_mm[0]),
        "bbox_thickness_mm": float(extent_mm[1]),
        "equivalent_radius_mm": float(equivalent_radius_mm),
        "vertex_count": int(verts.shape[0]),
        "face_count": int(faces.shape[0]),
    }
