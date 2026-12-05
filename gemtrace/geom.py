"""Mesh parsing, E_GEOM validation and vectorized ray/triangle intersection.

Coordinate convention: all lengths are normalized to millimetres on load
(``length_scale_to_mm`` converts the file unit).  Every mesh is a triangle
soup with one stable ``facet_id`` per triangle; the generated gem stores
duplicated vertices per facet so a single-facet transform cannot move shared
ring vertices.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import GEOM_BUSINESS_CODE

AREA_MIN_MM2 = 1e-10
NORMAL_DOT_MIN = 1.0 - 1e-7
RAY_EPS = 1e-9


class GeomError(Exception):
    """Business rejection with code ``E_GEOM`` and a face-indexed issue list."""

    def __init__(self, issues: list[dict[str, Any]], mesh_name: str = "mesh"):
        self.code = GEOM_BUSINESS_CODE
        self.issues = issues
        self.mesh_name = mesh_name
        super().__init__(
            f"{GEOM_BUSINESS_CODE}: {len(issues)} invalid face(s) in {mesh_name}: "
            + ", ".join(f"{i['facet_id']}({i['kind']})" for i in issues[:12])
        )


@dataclass
class Mesh:
    name: str
    vertices: np.ndarray          # (V,3) float64, mm
    faces: np.ndarray            # (F,3) int64 indices
    facet_ids: list[str]
    groups: list[str]
    stored_normals: np.ndarray | None  # (F,3) or None
    unit: str = "mm"
    length_scale_to_mm: float = 1.0
    tri_verts: np.ndarray = field(init=False)   # (F,3,3)
    geom_normals: np.ndarray = field(init=False)  # (F,3) winding normal
    areas: np.ndarray = field(init=False)       # (F,) mm^2
    centroids: np.ndarray = field(init=False)   # (F,3)

    def __post_init__(self) -> None:
        self.vertices = np.asarray(self.vertices, dtype=np.float64)
        self.faces = np.asarray(self.faces, dtype=np.int64)
        if self.stored_normals is not None:
            self.stored_normals = np.asarray(self.stored_normals, dtype=np.float64)
        v_count = self.vertices.shape[0]
        tri_verts = np.full((self.faces.shape[0], 3, 3), np.nan, dtype=np.float64)
        for fi, face in enumerate(self.faces):
            if all(0 <= int(i) < v_count for i in face):
                tri_verts[fi] = self.vertices[face]
        self.tri_verts = tri_verts
        edge1 = self.tri_verts[:, 1, :] - self.tri_verts[:, 0, :]
        edge2 = self.tri_verts[:, 2, :] - self.tri_verts[:, 0, :]
        cross = np.cross(edge1, edge2)
        self.areas = 0.5 * np.linalg.norm(cross, axis=1)
        norms = np.linalg.norm(cross, axis=1, keepdims=True)
        safe_norms = np.where(np.isfinite(norms), norms, 1.0)
        self.geom_normals = cross / np.maximum(safe_norms, 1e-300)
        self.centroids = self.tri_verts.mean(axis=1)

    @property
    def n_faces(self) -> int:
        return len(self.facet_ids)

    def facet_index(self, facet_id: str) -> int:
        return self.facet_ids.index(facet_id)

    def transform_facet(self, facet_index: int, translation_mm: np.ndarray,
                         axis: np.ndarray, angle_deg: float,
                         pivot: np.ndarray | None = None) -> np.ndarray:
        """Rigidly transform one facet's own vertices about its centre.

        Rotation is Rodrigues about ``axis`` through ``pivot`` (default: facet
        centroid) followed by ``translation_mm``.  Returns the new (F,3,3)
        triangle vertex array for the changed facet only.
        """
        idx = int(facet_index)
        tri = self.tri_verts[idx].copy()
        center = tri.mean(axis=0) if pivot is None else np.asarray(pivot, dtype=np.float64)
        ax = np.asarray(axis, dtype=np.float64)
        ax = ax / max(np.linalg.norm(ax), 1e-300)
        theta = np.deg2rad(float(angle_deg))
        cos_t, sin_t = np.cos(theta), np.sin(theta)
        rotated = np.empty_like(tri)
        for k, p in enumerate(tri):
            v = p - center
            rot = (
                v * cos_t
                + np.cross(ax, v) * sin_t
                + ax * float(np.dot(ax, v)) * (1.0 - cos_t)
            )
            rotated[k] = center + rot + np.asarray(translation_mm, dtype=np.float64)
        self.vertices[self.faces[idx]] = rotated
        self.__post_init__()
        if self.stored_normals is not None:
            self.stored_normals[idx] = self.geom_normals[idx]
        return rotated


def load_mesh(path: str | Path) -> Mesh:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return mesh_from_dict(data)


def mesh_from_dict(data: dict[str, Any]) -> Mesh:
    unit = str(data.get("unit", "mm"))
    scale = float(data.get("length_scale_to_mm", _unit_scale(unit)))
    vertices = np.asarray(data["vertices"], dtype=np.float64) * scale
    faces = np.asarray(data["faces"], dtype=np.int64)
    facet_ids = list(data.get("facet_ids", [f"F{i:04d}" for i in range(len(faces))]))
    groups = list(data.get("groups", ["default"] * len(faces)))
    normals = data.get("normals")
    stored = np.asarray(normals, dtype=np.float64) if normals is not None else None
    return Mesh(
        name=str(data.get("name", "mesh")),
        vertices=vertices,
        faces=faces,
        facet_ids=facet_ids,
        groups=groups,
        stored_normals=stored,
        unit=unit,
        length_scale_to_mm=scale,
    )


def _unit_scale(unit: str) -> float:
    return {"mm": 1.0, "millimetre": 1.0, "millimeter": 1.0,
            "cm": 10.0, "centimetre": 10.0, "m": 1000.0, "meter": 1000.0,
            "um": 1e-3, "µm": 1e-3}.get(unit.lower(), 1.0)


def validate_mesh(mesh: Mesh) -> list[dict[str, Any]]:
    """Return a face-indexed issue list (empty when the mesh is traceable)."""
    issues: list[dict[str, Any]] = []
    v_count = mesh.vertices.shape[0]
    f_count = mesh.faces.shape[0]
    if len(mesh.facet_ids) != f_count:
        issues.append({
            "mesh": mesh.name, "face_index": -1, "facet_id": "<mesh>",
            "kind": "FACET_ID_COUNT_MISMATCH",
            "detail": f"faces={f_count} facet_ids={len(mesh.facet_ids)}",
        })
    if mesh.stored_normals is not None and mesh.stored_normals.shape != (f_count, 3):
        issues.append({
            "mesh": mesh.name, "face_index": -1, "facet_id": "<mesh>",
            "kind": "NORMAL_ARRAY_SHAPE",
            "detail": f"normals shape {mesh.stored_normals.shape} != ({f_count},3)",
        })
    for fi in range(f_count):
        fid = mesh.facet_ids[fi] if fi < len(mesh.facet_ids) else f"face_{fi}"
        face = mesh.faces[fi]
        bad_idx = [int(i) for i in face if int(i) < 0 or int(i) >= v_count]
        if bad_idx:
            issues.append({
                "mesh": mesh.name, "face_index": fi, "facet_id": fid,
                "kind": "INDEX_OUT_OF_RANGE",
                "detail": f"indices {[int(i) for i in face]} outside vertex range [0,{v_count-1}]; bad={bad_idx}",
            })
            continue
        if not np.all(np.isfinite(mesh.tri_verts[fi])):
            issues.append({
                "mesh": mesh.name, "face_index": fi, "facet_id": fid,
                "kind": "NON_FINITE_COORDINATE",
                "detail": "non-finite vertex coordinate",
            })
        if mesh.areas[fi] <= AREA_MIN_MM2 or not np.isfinite(mesh.areas[fi]):
            issues.append({
                "mesh": mesh.name, "face_index": fi, "facet_id": fid,
                "kind": "DEGENERATE_AREA",
                "detail": f"area={mesh.areas[fi]:.3e} mm^2 <= {AREA_MIN_MM2:.0e}",
            })
            continue
        if mesh.stored_normals is not None:
            sn = mesh.stored_normals[fi]
            sn_n = np.linalg.norm(sn)
            if sn_n < 1e-12:
                issues.append({
                    "mesh": mesh.name, "face_index": fi, "facet_id": fid,
                    "kind": "NORMAL_ZERO",
                    "detail": "stored normal has zero length",
                })
            else:
                dot = float(np.dot(mesh.geom_normals[fi], sn / sn_n))
                if dot < NORMAL_DOT_MIN:
                    angle = float(np.degrees(np.arccos(min(1.0, max(-1.0, dot)))))
                    issues.append({
                        "mesh": mesh.name, "face_index": fi, "facet_id": fid,
                        "kind": "NORMAL_FLIPPED",
                        "detail": f"winding normal vs stored normal deviation {angle:.3f} deg (dot={dot:.6f}); winding is reversed",
                    })
    return issues


def validate_or_raise(mesh: Mesh) -> None:
    issues = validate_mesh(mesh)
    if issues:
        raise GeomError(issues, mesh.name)


def intersect_rays(origins: np.ndarray, dirs: np.ndarray, tri_verts: np.ndarray,
                   t_min: float = RAY_EPS, chunk: int = 2048) -> dict[str, np.ndarray]:
    """Nearest ray/triangle intersection for batches of rays (Möller-Trumbore).

    Returns arrays keyed by ``hit`` (bool R), ``t`` (R,; inf when miss),
    ``face`` (R, int64, -1 on miss), ``u``/``v`` (R,) and ``point`` (R,3).
    """
    origins = np.asarray(origins, dtype=np.float64)
    dirs = np.asarray(dirs, dtype=np.float64)
    r_count = origins.shape[0]
    hit_any = np.zeros(r_count, dtype=bool)
    t_best = np.full(r_count, np.inf, dtype=np.float64)
    face_best = np.full(r_count, -1, dtype=np.int64)
    u_best = np.zeros(r_count, dtype=np.float64)
    v_best = np.zeros(r_count, dtype=np.float64)
    point_best = np.zeros((r_count, 3), dtype=np.float64)

    v0 = tri_verts[:, 0, :]
    edge1 = tri_verts[:, 1, :] - v0
    edge2 = tri_verts[:, 2, :] - v0
    eps = 1e-12

    for start in range(0, r_count, chunk):
        sl = slice(start, min(start + chunk, r_count))
        o = origins[sl]                      # (C,3)
        d = dirs[sl]                        # (C,3)
        c_count = o.shape[0]
        pvec = np.cross(d[:, None, :], edge2[None, :, :])   # (C,F,3)
        det = np.einsum("cfk,fk->cf", pvec, edge1)          # (C,F)
        valid_det = np.abs(det) > eps
        inv_det = np.where(valid_det, 1.0 / np.where(valid_det, det, 1.0), 0.0)
        tvec = o[:, None, :] - v0[None, :, :]                # (C,F,3)
        u = np.einsum("cfk,cfk->cf", tvec, pvec) * inv_det
        qvec = np.cross(tvec, edge1[None, :, :])             # (C,F,3)
        v = np.einsum("cfk,ck->cf", qvec, d) * inv_det
        t = np.einsum("cfk,fk->cf", qvec, edge2) * inv_det
        in_tri = (u >= -1e-9) & (v >= -1e-9) & ((u + v) <= 1.0 + 1e-9)
        valid = valid_det & in_tri & (t >= t_min) & np.isfinite(t)
        t_masked = np.where(valid, t, np.inf)
        local_best = np.argmin(t_masked, axis=1)             # (C,)
        rows = np.arange(c_count)
        best_t = t_masked[rows, local_best]
        got = np.isfinite(best_t)
        global_idx = start + rows[got]
        hit_any[global_idx] = True
        t_best[global_idx] = best_t[got]
        face_best[global_idx] = local_best[got]
        u_best[global_idx] = u[rows[got], local_best[got]]
        v_best[global_idx] = v[rows[got], local_best[got]]
        pts = o[got] + d[got] * best_t[got, None]
        point_best[global_idx] = pts

    return {"hit": hit_any, "t": t_best, "face": face_best,
            "u": u_best, "v": v_best, "point": point_best}


def any_occlusion(origins: np.ndarray, dirs: np.ndarray, tri_verts: np.ndarray,
                  t_min: float = RAY_EPS, chunk: int = 4096) -> dict[str, np.ndarray]:
    """Any-hit visibility test against an occluder mesh; returns nearest hit id."""
    return intersect_rays(origins, dirs, tri_verts, t_min=t_min, chunk=chunk)
