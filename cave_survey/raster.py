"""Software rasterizer producing per-pixel depth and normal buffers.

Every triangle overlapping a pixel centre is rasterized with a
perspective-correct interpolated forward depth (near-plane clipping is
performed in camera space so interior cameras also work).  The world position
is reconstructed from the depth and the camera ray; the per-pixel normal is
recovered from screen-space derivatives of that position and flipped to face
the camera.  Pixels without coverage, with zero-length derivative normals or
covered by needle triangles are flagged with explicit reason bits; no default
normal is silently substituted (the covering triangle's own geometric normal
is used only as a flagged fallback for zero-derivative pixels).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import DEGEN_REASONS, TAG_MAIN, Config
from .geometry import Camera, face_normals, triangle_world_areas

DEGEN_BIT_NO_COVERAGE = 1
DEGEN_BIT_ZERO_DERIV = 2
DEGEN_BIT_NEEDLE = 4

DEGEN_BIT_REASONS = {
    DEGEN_BIT_NO_COVERAGE: DEGEN_REASONS[1],
    DEGEN_BIT_ZERO_DERIV: DEGEN_REASONS[2],
    DEGEN_BIT_NEEDLE: DEGEN_REASONS[3],
}

NEEDLE_WORLD_AREA = 1e-6   # m^2
NEEDLE_SCREEN_AREA2 = 1e-4  # pixel^2 (twice signed area)
ZERO_DERIV_LEN = 1e-9


@dataclass
class RasterBuffers:
    camera: Camera
    depth: np.ndarray          # (H,W) forward distance, inf when uncovered
    normal: np.ndarray         # (H,W,3) unit normal facing camera; zeros invalid
    valid: np.ndarray          # (H,W) bool, geometry coverage
    degen: np.ndarray          # (H,W) uint8 bitmask of DEGEN_BIT_*
    normal_from_face: np.ndarray  # (H,W) bool, derivative failed -> face fallback
    tri_id: np.ndarray         # (H,W) int64 winning face id, -1 none
    tag_map: np.ndarray        # (H,W) int8 structure tag of winning face
    position: np.ndarray       # (H,W,3) reconstructed world position
    degenerate_triangles: list[dict[str, Any]] = field(default_factory=list)
    raster_time_s: float = 0.0
    triangles_rasterized: int = 0

    @property
    def height(self) -> int:
        return self.camera.height

    @property
    def width(self) -> int:
        return self.camera.width

    def degen_reasons_at(self, x: int, y: int) -> list[str]:
        code = int(self.degen[y, x])
        return [reason for bit, reason in DEGEN_BIT_REASONS.items() if code & bit]


def describe_degen(code: int) -> list[str]:
    return [reason for bit, reason in DEGEN_BIT_REASONS.items() if code & bit]


def _clip_near(cam_verts: np.ndarray, near: float) -> np.ndarray:
    """Sutherland-Hodgman clip of a camera-space polygon against d >= near.

    Input rows are ``(vx, vy, depth)``; returns clipped rows of the same shape.
    """
    points = [tuple(float(v) for v in row) for row in cam_verts]

    def inside(point: tuple[float, float, float]) -> bool:
        return point[2] >= near - 1e-12

    def intersect(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
        denom = b[2] - a[2]
        t = 0.0 if abs(denom) < 1e-15 else (near - a[2]) / denom
        return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), near)

    result: list[tuple[float, float, float]] = []
    if not points:
        return np.zeros((0, 3), dtype=np.float64)
    previous = points[-1]
    previous_in = inside(previous)
    for current in points:
        current_in = inside(current)
        if current_in:
            if not previous_in:
                result.append(intersect(previous, current))
            result.append(current)
        elif previous_in:
            result.append(intersect(previous, current))
        previous = current
        previous_in = current_in
    return np.asarray(result, dtype=np.float64).reshape(-1, 3) if result else np.zeros((0, 3))


def _raster_triangle(
    sx: np.ndarray, sy: np.ndarray, depths: np.ndarray, face_id: int, tag: int,
    camera: Camera, depth_buf: np.ndarray, tri_buf: np.ndarray, tag_buf: np.ndarray,
) -> bool:
    """Rasterize one screen-space triangle into the depth/id/tag buffers."""
    h, w = depth_buf.shape
    ax, ay = float(sx[0]), float(sy[0])
    bx, by = float(sx[1]), float(sy[1])
    cx, cy = float(sx[2]), float(sy[2])
    if not all(math.isfinite(v) for v in (ax, ay, bx, by, cx, cy)):
        return False
    area2 = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
    if abs(area2) < 1e-10:
        return False

    x0 = max(0, int(math.floor(min(ax, bx, cx))))
    x1 = min(w - 1, int(math.ceil(max(ax, bx, cx))))
    y0 = max(0, int(math.floor(min(ay, by, cy))))
    y1 = min(h - 1, int(math.ceil(max(ay, by, cy))))
    if x1 < x0 or y1 < y0:
        return False

    px = np.arange(x0, x1 + 1, dtype=np.float64)
    py = np.arange(y0, y1 + 1, dtype=np.float64)
    grid_x, grid_y = np.meshgrid(px, py)

    # Barycentric weights via P = wA*A + wB*B + wC*C.
    v1x, v1y = bx - ax, by - ay
    v2x, v2y = cx - ax, cy - ay
    den = v1x * v2y - v1y * v2x
    e2x = grid_x - ax
    e2y = grid_y - ay
    w_b = (e2x * v2y - e2y * v2x) / den
    w_c = (v1x * e2y - v1y * e2x) / den
    w_a = 1.0 - w_b - w_c
    inside = (w_a >= -1e-7) & (w_b >= -1e-7) & (w_c >= -1e-7)
    if not inside.any():
        return False

    d0, d1, d2 = float(depths[0]), float(depths[1]), float(depths[2])
    inv_d = w_a / d0 + w_b / d1 + w_c / d2
    pix_depth = 1.0 / inv_d
    buf_depth = depth_buf[y0:y1 + 1, x0:x1 + 1]
    closer = inside & (pix_depth < buf_depth)
    if not closer.any():
        return False
    yy, xx = np.nonzero(closer)
    abs_y = yy + y0
    abs_x = xx + x0
    depth_buf[abs_y, abs_x] = pix_depth[closer]
    tri_buf[abs_y, abs_x] = face_id
    tag_buf[abs_y, abs_x] = int(tag)
    return True


def rasterize(
    vertices: np.ndarray,
    faces: np.ndarray,
    face_tags: np.ndarray,
    camera: Camera,
    cfg: Config | None = None,
) -> RasterBuffers:
    import time

    cfg = cfg or Config()
    started = time.perf_counter()
    h, w = camera.height, camera.width
    depth = np.full((h, w), np.inf, dtype=np.float64)
    tri_id = np.full((h, w), -1, dtype=np.int64)
    tag_map = np.full((h, w), TAG_MAIN, dtype=np.int8)
    degen = np.zeros((h, w), dtype=np.uint8)
    normal_from_face = np.zeros((h, w), dtype=bool)

    world_areas = triangle_world_areas(vertices, faces) if len(faces) else np.zeros(0)
    face_n = face_normals(vertices, faces) if len(faces) else np.zeros((0, 3))
    vcam_x, vcam_y, vd = camera.camera_coords(vertices)

    degenerate_triangles: list[dict[str, Any]] = []
    needle_face_ids: set[int] = set()
    recorded_degen: set[int] = set()
    rasterized = 0

    for f in range(len(faces)):
        idx = faces[f]
        cam_verts = np.stack([vcam_x[idx], vcam_y[idx], vd[idx]], axis=1)  # (3,3)
        if not np.all(np.isfinite(cam_verts)):
            continue
        if float(cam_verts[:, 2].max()) <= camera.near:
            continue  # fully behind the camera / near plane
        clipped = _clip_near(cam_verts, camera.near)
        if len(clipped) < 3:
            continue

        world_area = float(world_areas[f])
        face_is_needle_world = world_area < NEEDLE_WORLD_AREA
        face_touched = False
        face_screen_needle = False

        for k in range(1, len(clipped) - 1):
            tri = clipped[[0, k, k + 1]]
            depths = tri[:, 2]
            if np.any(depths <= camera.near):
                continue
            sx = camera.cx + camera.fx * tri[:, 0] / depths
            sy = camera.cy - camera.fy * tri[:, 1] / depths
            area2 = (sx[1] - sx[0]) * (sy[2] - sy[0]) - (sx[2] - sx[0]) * (sy[1] - sy[0])
            if abs(area2) < 1e-10:
                continue
            if abs(area2) < NEEDLE_SCREEN_AREA2:
                face_screen_needle = True
            touched = _raster_triangle(
                sx, sy, depths, int(f), int(face_tags[f]), camera,
                depth, tri_id, tag_map,
            )
            face_touched = face_touched or touched

        if face_touched:
            rasterized += 1
        if (face_is_needle_world or face_screen_needle) and f not in recorded_degen:
            recorded_degen.add(f)
            needle_face_ids.add(int(f))
            degenerate_triangles.append({
                "face_id": int(f),
                "reason": "needle_triangle",
                "world_area_m2": world_area,
                "tag": int(face_tags[f]),
                "screen_needle": bool(face_screen_needle),
            })

    valid = np.isfinite(depth)
    degen[~valid] |= DEGEN_BIT_NO_COVERAGE

    # Reconstruct world positions from depth + pixel rays.
    px_grid = np.broadcast_to(np.arange(w, dtype=np.float64)[None, :], (h, w))
    py_grid = np.broadcast_to(np.arange(h, dtype=np.float64)[:, None], (h, w))
    rays = camera.pixel_ray_world(px_grid, py_grid)
    position = camera.position[None, None, :] + depth[..., None] * rays

    # Screen-space derivative normals (sanitize inf positions first).
    position_for_deriv = np.where(np.isfinite(depth)[..., None], position, 0.0)
    dcol = np.gradient(position_for_deriv, axis=1)
    drow = np.gradient(position_for_deriv, axis=0)
    cross = np.cross(dcol, drow)
    cross_len = np.linalg.norm(cross, axis=-1)
    deriv_normal = cross / np.maximum(cross_len[..., None], 1e-12)

    finite_pos = np.isfinite(position).all(axis=-1, keepdims=True)
    to_camera = np.where(finite_pos, camera.position[None, None, :] - position, 0.0)
    dot_cam = np.sum(deriv_normal * to_camera, axis=-1)
    flip = dot_cam < 0.0
    deriv_normal[flip] *= -1.0

    zero_deriv = valid & (cross_len < ZERO_DERIV_LEN)
    normal = np.zeros((h, w, 3), dtype=np.float64)
    good_deriv = valid & ~zero_deriv
    normal[good_deriv] = deriv_normal[good_deriv]

    if zero_deriv.any():
        degen[zero_deriv] |= DEGEN_BIT_ZERO_DERIV
        normal_from_face[zero_deriv] = True
        win_face = tri_id[zero_deriv]
        fb = face_n[np.clip(win_face, 0, len(face_n) - 1)] if len(face_n) else np.zeros((len(win_face), 3))
        fb_dot = np.sum(fb * to_camera[zero_deriv], axis=-1)
        fb[fb_dot < 0.0] *= -1.0
        normal[zero_deriv] = fb

    if needle_face_ids:
        needle_pixels = np.isin(tri_id, list(needle_face_ids)) & valid
        degen[needle_pixels] |= DEGEN_BIT_NEEDLE

    elapsed = time.perf_counter() - started
    return RasterBuffers(
        camera=camera,
        depth=depth,
        normal=normal,
        valid=valid,
        degen=degen,
        normal_from_face=normal_from_face,
        tri_id=tri_id,
        tag_map=tag_map,
        position=position,
        degenerate_triangles=degenerate_triangles,
        raster_time_s=elapsed,
        triangles_rasterized=rasterized,
    )


def rasterize_dataset(dataset: Any, session_id: str, cfg: Config | None = None) -> RasterBuffers:
    return rasterize(
        dataset.vertices,
        dataset.faces,
        dataset.face_tags,
        dataset.cameras[session_id],
        cfg,
    )


def degen_report(buf: RasterBuffers) -> dict[str, Any]:
    codes = buf.degen
    return {
        "total_pixels": int(buf.height * buf.width),
        "valid_pixels": int(buf.valid.sum()),
        "uncovered_pixels": int((codes & DEGEN_BIT_NO_COVERAGE).sum()),
        "zero_derivative_normal_pixels": int((codes & DEGEN_BIT_ZERO_DERIV).sum()),
        "needle_triangle_pixels": int((codes & DEGEN_BIT_NEEDLE).sum()),
        "normal_from_face_fallback_pixels": int(buf.normal_from_face.sum()),
        "degenerate_triangles": buf.degenerate_triangles,
        "raster_time_s": round(buf.raster_time_s, 4),
        "triangles_touched": int(buf.triangles_rasterized),
    }
