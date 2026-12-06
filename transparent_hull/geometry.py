"""Camera rays, robust triangle intersection, projection and mesh checks."""

from __future__ import annotations

import math

import numpy as np

from .errors import SceneValidationError
from .models import Camera, InterfaceMesh


def camera_rays(camera: Camera) -> tuple[np.ndarray, np.ndarray]:
    """Return normalized rays and their camera basis.

    Pixel coordinates use centers: u in [0, width), v in [0, height), and
    v increases downward.
    """
    u = np.arange(camera.width, dtype=np.float64) + 0.5
    v = np.arange(camera.height, dtype=np.float64) + 0.5
    x = (u / camera.width * 2.0 - 1.0) * camera.tan_half_x
    y = (1.0 - v / camera.height * 2.0) * camera.tan_half_y
    xx, yy = np.meshgrid(x, y)
    dirs = (
        camera.forward[None, None, :]
        + xx[:, :, None] * camera.right[None, None, :]
        + yy[:, :, None] * camera.camera_up[None, None, :]
    )
    dirs /= np.linalg.norm(dirs, axis=-1, keepdims=True)
    return dirs.astype(np.float64), np.array(
        [camera.forward, camera.right, camera.camera_up], dtype=np.float64
    )


def project_points(camera: Camera, points: np.ndarray) -> np.ndarray:
    """Project world points to continuous pixel coordinates (u, v)."""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    rel = pts - camera.position[None, :]
    z = rel @ camera.forward
    valid = z > 1e-12
    x = np.full(len(pts), np.nan)
    y = np.full(len(pts), np.nan)
    x[valid] = (rel[valid] @ camera.right) / z[valid]
    y[valid] = (rel[valid] @ camera.camera_up) / z[valid]
    u = (x / camera.tan_half_x * 0.5 + 0.5) * camera.width - 0.5
    v = (0.5 - y / camera.tan_half_y * 0.5) * camera.height - 0.5
    return np.stack([u, v], axis=1)


def intersect_triangles(
    origin: np.ndarray,
    direction: np.ndarray,
    vertices: np.ndarray,
    triangles: np.ndarray,
    *,
    eps: float = 1e-10,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Moller-Trumbore ray/triangle intersection for one ray.

    Returns positive ray parameters, triangle indices and barycentric u/v.
    Boundary hits are accepted once; edge duplicates are removed by callers.
    """
    tri = np.asarray(triangles, dtype=np.int64)
    verts = np.asarray(vertices, dtype=np.float64)
    v0 = verts[tri[:, 0]]
    e1 = verts[tri[:, 1]] - v0
    e2 = verts[tri[:, 2]] - v0
    pvec = np.cross(direction[None, :], e2)
    det = np.einsum("ij,ij->i", e1, pvec)
    valid = np.abs(det) > eps
    inv = np.where(valid, 1.0 / np.where(valid, det, 1.0), 0.0)
    tvec = origin[None, :] - v0
    u = np.einsum("ij,ij->i", tvec, pvec) * inv
    qvec = np.cross(tvec, e1)
    v = (qvec @ direction) * inv
    t = np.einsum("ij,ij->i", e2, qvec) * inv
    tol = 1e-9
    hit = (
        valid
        & (u >= -tol)
        & (u <= 1.0 + tol)
        & (v >= -tol)
        & (u + v <= 1.0 + tol)
        & (t > eps)
    )
    hit_indices = np.nonzero(hit)[0]
    return t[hit], hit_indices, np.stack([u[hit], v[hit]], axis=1)


def deduplicate_hits(
    t: np.ndarray, tri_index: np.ndarray, *, tol: float = 1e-8
) -> tuple[np.ndarray, np.ndarray]:
    """Deduplicate hits on shared mesh edges, keeping the lowest triangle id."""
    if t.size == 0:
        return t, tri_index
    order = np.lexsort((tri_index, t))
    ts = t[order]
    tis = tri_index[order]
    keep = np.ones(ts.size, dtype=bool)
    last_t = -math.inf
    for i in range(ts.size):
        if abs(float(ts[i]) - last_t) <= tol:
            keep[i] = False
        else:
            last_t = float(ts[i])
    return ts[keep], tis[keep]


def mesh_hit_mask(
    camera: Camera, mesh: InterfaceMesh, rays: np.ndarray | None = None
) -> np.ndarray:
    """Exact screen-pixel mask where a camera ray intersects the mesh."""
    if rays is None:
        rays, _ = camera_rays(camera)
    mask = np.zeros((camera.height, camera.width), dtype=bool)
    for v in range(camera.height):
        for u in range(camera.width):
            t, _, _ = intersect_triangles(
                camera.position, rays[v, u], mesh.vertices, mesh.triangles
            )
            mask[v, u] = t.size > 0
    return mask


def validate_mesh(mesh: InterfaceMesh) -> None:
    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    triangles = np.asarray(mesh.triangles, dtype=np.int64)
    if vertices.ndim != 2 or vertices.shape[1] != 3 or len(vertices) == 0:
        raise SceneValidationError(
            "E_GEOM",
            "interface vertices must be a non-empty (N,3) array",
            layer_id=mesh.layer_id,
            interface_id=mesh.interface_id,
            source=mesh.source,
        )
    if triangles.ndim != 2 or triangles.shape[1] != 3 or len(triangles) == 0:
        raise SceneValidationError(
            "E_GEOM",
            "interface triangles must be a non-empty (M,3) array",
            layer_id=mesh.layer_id,
            interface_id=mesh.interface_id,
            source=mesh.source,
        )
    if not np.all(np.isfinite(vertices)):
        raise SceneValidationError(
            "E_GEOM",
            "interface contains non-finite vertices",
            layer_id=mesh.layer_id,
            interface_id=mesh.interface_id,
            source=mesh.source,
        )
    if triangles.min() < 0 or triangles.max() >= len(vertices):
        bad = int(np.argmax((triangles < 0) | (triangles >= len(vertices))))
        raise SceneValidationError(
            "E_GEOM",
            "interface triangle index out of range",
            layer_id=mesh.layer_id,
            interface_id=mesh.interface_id,
            source=mesh.source,
            triangle_index=bad,
        )
    v0 = vertices[triangles[:, 0]]
    v1 = vertices[triangles[:, 1]]
    v2 = vertices[triangles[:, 2]]
    areas = 0.5 * np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1)
    degenerate = np.nonzero(areas <= 1e-12)[0]
    if degenerate.size:
        i = int(degenerate[0])
        raise SceneValidationError(
            "E_GEOM",
            "degenerate interface triangle",
            layer_id=mesh.layer_id,
            interface_id=mesh.interface_id,
            source=mesh.source,
            triangle_index=i,
            area=float(areas[i]),
        )
