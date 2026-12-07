"""Surface extraction from the voxel field plus OBJ/NPZ/STL persistence and mesh self-intersection scan."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np


def extract_surface(occ: np.ndarray, axes: tuple[np.ndarray, np.ndarray, np.ndarray],
                    level: float = 0.5) -> tuple[np.ndarray, np.ndarray]:
    """Extract vertices Nx3 (mm) and triangles Mx3 from the occupancy field."""
    xs, ys, zs = axes
    hx = float(xs[1] - xs[0])
    hy = float(ys[1] - ys[0])
    hz = float(zs[1] - zs[0])
    try:
        from scipy import measure
        verts, faces, _normals, _values = measure.marching_cubes(
            occ.astype(np.float32), level=level, spacing=(hx, hy, hz))
        verts = verts.copy()
        verts[:, 0] += float(xs[0])
        verts[:, 1] += float(ys[0])
        verts[:, 2] += float(zs[0])
        return np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int64)
    except Exception:
        return boundary_quad_mesh(occ, axes)


def boundary_quad_mesh(occ: np.ndarray, axes: tuple[np.ndarray, np.ndarray, np.ndarray]
                       ) -> tuple[np.ndarray, np.ndarray]:
    """NumPy-only fallback: boundary quads split into triangles between sample points."""
    xs, ys, zs = axes
    h = float(xs[1] - xs[0])
    ox, oy, oz = float(xs[0]), float(ys[0]), float(zs[0])
    verts: list[tuple[float, float, float]] = []
    tris: list[tuple[int, int, int]] = []

    def add_quad(corners: list[tuple[float, float, float]]) -> None:
        base = len(verts)
        verts.extend(corners)
        tris.append((base, base + 1, base + 2))
        tris.append((base, base + 2, base + 3))

    occ_b = occ.astype(bool)
    for axis, sl_self, sl_nei, sign in [
        (0, slice(0, -1), slice(1, None), +1), (0, slice(1, None), slice(0, -1), -1),
        (1, slice(0, -1), slice(1, None), +1), (1, slice(1, None), slice(0, -1), -1),
        (2, slice(0, -1), slice(1, None), +1), (2, slice(1, None), slice(0, -1), -1),
    ]:
        if axis == 0:
            boundary = occ_b[sl_self, :, :] & ~occ_b[sl_nei, :, :]
            for i, j, k in np.argwhere(boundary):
                x = ox + i * h + (h if sign > 0 else 0.0) + (h / 2 if sign < 0 else 0)
                y0, y1 = oy + j * h, oy + (j + 1) * h
                z0, z1 = oz + k * h, oz + (k + 1) * h
                add_quad([(x, y0, z0), (x, y1, z0), (x, y1, z1), (x, y0, z1)])
        elif axis == 1:
            boundary = occ_b[:, sl_self, :] & ~occ_b[:, sl_nei, :]
            for i, j, k in np.argwhere(boundary):
                y = oy + j * h + (h if sign > 0 else 0.0) + (h / 2 if sign < 0 else 0)
                x0, x1 = ox + i * h, ox + (i + 1) * h
                z0, z1 = oz + k * h, oz + (k + 1) * h
                add_quad([(x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1)])
        else:
            boundary = occ_b[:, :, sl_self] & ~occ_b[:, :, sl_nei]
            for i, j, k in np.argwhere(boundary):
                z = oz + k * h + (h if sign > 0 else 0.0) + (h / 2 if sign < 0 else 0)
                x0, x1 = ox + i * h, ox + (i + 1) * h
                y0, y1 = oy + j * h, oy + (j + 1) * h
                add_quad([(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)])
    return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.int64)


def write_obj(path: str | Path, verts: np.ndarray, faces: np.ndarray) -> None:
    path = Path(path)
    with path.open("w", encoding="utf-8") as fh:
        fh.write("# luthier_geom surface mesh (units: mm)\n")
        for v in verts:
            fh.write(f"v {v[0]:.4f} {v[1]:.4f} {v[2]:.4f}\n")
        for f in faces:
            fh.write(f"f {int(f[0]) + 1} {int(f[1]) + 1} {int(f[2]) + 1}\n")


def write_npz(path: str | Path, verts: np.ndarray, faces: np.ndarray) -> None:
    np.savez_compressed(Path(path), vertices=verts.astype(np.float64),
                        triangles=faces.astype(np.int64))


def write_stl(path: str | Path, verts: np.ndarray, faces: np.ndarray) -> None:
    """Write binary STL (compact, fast, widely loadable)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tris = np.asarray(faces, dtype=np.int64)
    v = np.asarray(verts, dtype=np.float64)
    data = np.empty(len(tris), dtype=[
        ("normal", "<f4", 3), ("v0", "<f4", 3), ("v1", "<f4", 3), ("v2", "<f4", 3),
        ("attr", "<u2")])
    for i, f in enumerate(tris):
        a, b, c = v[int(f[0])], v[int(f[1])], v[int(f[2])]
        n = np.cross(b - a, c - a)
        norm = float(np.linalg.norm(n))
        if norm > 0:
            n = n / norm
        data[i]["normal"] = n.astype(np.float32)
        data[i]["v0"] = a.astype(np.float32)
        data[i]["v1"] = b.astype(np.float32)
        data[i]["v2"] = c.astype(np.float32)
        data[i]["attr"] = 0
    header = b"luthier_geom binary STL (units mm)".ljust(80, b"\0")
    with path.open("wb") as fh:
        fh.write(header)
        fh.write(np.asarray(len(tris), dtype="<u4").tobytes())
        fh.write(data.tobytes())


def read_stl_facet_count(path: str | Path) -> int:
    path = Path(path)
    size = path.stat().st_size
    if size >= 84:
        with path.open("rb") as fh:
            fh.seek(80)
            count = int(np.frombuffer(fh.read(4), dtype="<u4")[0])
        if 84 + count * 50 == size:
            return count
    # ASCII STL fallback
    count = 0
    with path.open(encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            if line.strip().startswith("facet normal"):
                count += 1
    return count


def write_mesh_bundle(mesh_dir: str | Path, verts: np.ndarray, faces: np.ndarray,
                      stem: str = "body") -> dict[str, int]:
    mesh_dir = Path(mesh_dir)
    mesh_dir.mkdir(parents=True, exist_ok=True)
    obj_path = mesh_dir / f"{stem}.obj"
    npz_path = mesh_dir / f"{stem}.npz"
    stl_path = mesh_dir / f"{stem}.stl"
    write_obj(obj_path, verts, faces)
    write_npz(npz_path, verts, faces)
    write_stl(stl_path, verts, faces)
    return {"obj_verts": int(len(verts)), "obj_tris": int(len(faces)),
            "npz_tris": int(len(faces)), "obj": str(obj_path), "npz": str(npz_path),
            "stl": str(stl_path)}


def load_obj_counts(path: str | Path) -> dict[str, int]:
    nv = nt = 0
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("v "):
                nv += 1
            elif line.startswith("f "):
                nt += 1
    return {"obj_verts": nv, "obj_tris": nt}


def load_npz_mesh(path: str | Path) -> tuple[np.ndarray, np.ndarray]:
    data = np.load(Path(path))
    return data["vertices"], data["triangles"]


def _segment_triangle_hit(p0: np.ndarray, p1: np.ndarray,
                          a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray | None:
    d = p1 - p0
    e1 = b - a
    e2 = c - a
    p = np.cross(d, e2)
    det = float(e1 @ p)
    if abs(det) < 1e-12:
        return None
    inv = 1.0 / det
    tvec = p0 - a
    u = float((tvec @ p) * inv)
    if u < -1e-6 or u > 1 + 1e-6:
        return None
    q = np.cross(tvec, e1)
    v = float((d @ q) * inv)
    if v < -1e-6 or u + v > 1 + 1e-6:
        return None
    t = float((e2 @ q) * inv)
    if t < -1e-6 or t > 1 + 1e-6:
        return None
    return p0 + t * d


def scan_mesh_self_intersections(verts: np.ndarray, faces: np.ndarray,
                                 bbox: tuple[float, float, float, float] | None = None,
                                 cell_mm: float = 6.0, max_pairs: int = 200000) -> list[dict[str, Any]]:
    """Spatial-hash triangle-pair self-intersection scan restricted to an xy bbox."""
    if len(faces) == 0:
        return []
    tri_centers = verts[faces].mean(axis=1)
    if bbox is not None:
        x0, x1, y0, y1 = bbox
        in_bbox = np.where((tri_centers[:, 0] >= x0) & (tri_centers[:, 0] <= x1)
                           & (tri_centers[:, 1] >= y0) & (tri_centers[:, 1] <= y1))[0]
    else:
        in_bbox = np.arange(len(faces))
    if len(in_bbox) == 0:
        return []
    grid: dict[tuple[int, int, int], list[int]] = {}
    for ti in in_bbox:
        cx, cy, cz = tri_centers[ti]
        key = (math.floor(cx / cell_mm), math.floor(cy / cell_mm), math.floor(cz / cell_mm))
        grid.setdefault(key, []).append(int(ti))
    findings: list[dict[str, Any]] = []
    seen_pairs: set[tuple[int, int]] = set()
    checked = 0
    for key, tris in grid.items():
        candidates = list(tris)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    candidates.extend(grid.get((key[0] + dx, key[1] + dy, key[2] + dz), []))
        for i in range(len(candidates)):
            for j in range(i + 1, len(candidates)):
                ta, tb = candidates[i], candidates[j]
                if ta == tb:
                    continue
                pair = (min(ta, tb), max(ta, tb))
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                checked += 1
                if checked > max_pairs:
                    return findings
                va = verts[faces[ta]]
                vb = verts[faces[tb]]
                hit_point = None
                for edge in ((va[0], va[1]), (va[1], va[2]), (va[2], va[0])):
                    hit_point = _segment_triangle_hit(edge[0], edge[1], vb[0], vb[1], vb[2])
                    if hit_point is not None:
                        break
                if hit_point is None:
                    for edge in ((vb[0], vb[1]), (vb[1], vb[2]), (vb[2], vb[0])):
                        hit_point = _segment_triangle_hit(edge[0], edge[1], va[0], va[1], va[2])
                        if hit_point is not None:
                            break
                if hit_point is not None:
                    findings.append({
                        "triangle_pair": [int(ta), int(tb)],
                        "point": [round(float(hit_point[0]), 3),
                                  round(float(hit_point[1]), 3),
                                  round(float(hit_point[2]), 3)],
                    })
    return findings
