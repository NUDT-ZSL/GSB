"""Deterministic hemisphere ambient occlusion and contact-shadow estimation.

Directions come from a Fibonacci low-discrepancy hemisphere lattice
(uniform in solid angle).  For every direction the kernel marches up to
``cfg.radius`` in ``cfg.steps`` increments; each candidate point is projected
into the camera and compared against the scene depth buffer at its pixel.
A direction is counted as occluded when the candidate lies behind the
stored nearest surface (depth comparison with a small bias).  The occluded
fraction is the AO factor; a direction whose first blocking hit is inside
``contact_radius`` contributes to the contact-shadow mask.

Per-pixel Bernoulli variance ``p(1-p)/K`` gives the sampling-noise estimate.
The kernel is pure over its inputs, so recomputing an arbitrary pixel subset
produces bit-identical values for those pixels (used by incremental recompute).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import Config
from .raster import RasterBuffers

GOLDEN_ANGLE = 2.39996322972865332
WORLD_UP = np.array([0.0, 0.0, 1.0])
WORLD_X = np.array([1.0, 0.0, 0.0])


def fibonacci_hemisphere(count: int) -> np.ndarray:
    """Return (count, 3) unit directions on the upper hemisphere (z_local>=0).

    The z coordinate is stratified uniformly in cos(theta), i.e. uniformly in
    solid angle, and azimuth advances by the golden angle.
    """
    idx = np.arange(count, dtype=np.float64)
    z = 1.0 - (idx + 0.5) / count
    radius_xy = np.sqrt(np.maximum(0.0, 1.0 - z * z))
    azimuth = idx * GOLDEN_ANGLE
    return np.stack([radius_xy * np.cos(azimuth), radius_xy * np.sin(azimuth), z], axis=1)


def tangent_frames(normals: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Build orthonormal tangent frames (t1, t2) for rows of unit normals."""
    n = normals / np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    t1 = np.cross(n, WORLD_UP)
    lengths = np.linalg.norm(t1, axis=1)
    bad = lengths < 1e-8
    if bad.any():
        t1[bad] = np.cross(n[bad], WORLD_X)
        lengths[bad] = np.linalg.norm(t1[bad], axis=1)
    t1 = t1 / np.maximum(lengths[:, None], 1e-12)
    t2 = np.cross(n, t1)
    t2 = t2 / np.maximum(np.linalg.norm(t2, axis=1, keepdims=True), 1e-12)
    return t1, t2


@dataclass
class AOResult:
    ao: np.ndarray                 # (H,W) float64 in [0,1], 0 on invalid
    contact: np.ndarray            # (H,W) bool
    variance: np.ndarray          # (H,W) float64 Bernoulli variance of the mean
    noise_std: np.ndarray         # (H,W) float64 sqrt(variance)
    block_count: np.ndarray        # (H,W) int32
    footprint_radius: np.ndarray   # (H,W) float64 max query offset in pixels
    samples: int
    radius: float
    ao_time_s: float = 0.0

    def as_report(self) -> dict[str, Any]:
        valid = self.block_count >= 0  # all allocated
        return {
            "samples": int(self.samples),
            "radius_m": float(self.radius),
            "ao_mean_valid": float(self.ao[self.block_count > 0].mean()) if (self.block_count > 0).any() else 0.0,
            "contact_pixels": int(self.contact.sum()),
            "noise_std_max": float(self.noise_std.max()),
            "noise_std_mean": float(self.noise_std[self.block_count > 0].mean()) if (self.block_count > 0).any() else 0.0,
        }


def ao_for_pixels(
    buf: RasterBuffers,
    cfg: Config,
    ys: np.ndarray,
    xs: np.ndarray,
    directions: np.ndarray | None = None,
) -> dict[str, np.ndarray]:
    """Evaluate the AO kernel for the given pixel coordinate arrays."""
    ys = np.asarray(ys, dtype=np.int64)
    xs = np.asarray(xs, dtype=np.int64)
    m = len(ys)
    h, w = buf.depth.shape
    cam = buf.camera

    f32 = np.float32
    dirs_local = (fibonacci_hemisphere(cfg.samples) if directions is None else directions).astype(f32)
    k_count = dirs_local.shape[0]
    march_t = ((np.arange(cfg.steps) + 1.0) * (cfg.radius / cfg.steps)).astype(f32)

    block_count = np.zeros(m, dtype=np.int32)
    footprint = np.zeros(m, dtype=np.float64)
    depth32 = buf.depth.astype(f32)
    cam_pos = cam.position.astype(f32)
    right32 = cam.right.astype(f32)
    up32 = cam.up.astype(f32)
    fwd32 = cam.forward.astype(f32)
    fx32 = f32(cam.fx)
    fy32 = f32(cam.fy)
    cx32 = f32(cam.cx)
    cy32 = f32(cam.cy)
    near32 = f32(cam.near)
    bias32 = f32(cfg.depth_bias)
    nb32 = f32(cfg.normal_bias)
    chunk = 2048

    for start in range(0, m, chunk):
        end = min(m, start + chunk)
        cy = ys[start:end]
        cx = xs[start:end]
        c_size = end - start
        points = buf.position[cy, cx]
        normals = buf.normal[cy, cx]
        t1, t2 = tangent_frames(normals)
        t1f = t1.astype(f32)
        t2f = t2.astype(f32)
        nf = normals.astype(f32)
        origin = points.astype(f32) + nf * nb32

        # World-space directions: (C, K, 3).
        direction = (
            dirs_local[None, :, 0, None] * t1f[:, None, :]
            + dirs_local[None, :, 1, None] * t2f[:, None, :]
            + dirs_local[None, :, 2, None] * nf[:, None, :]
        )
        # Candidates along every direction and march step: (C, K, S, 3).
        rel = origin[:, None, None, :] + direction[:, :, None, :] * march_t[None, None, :, None]
        rel -= cam_pos  # now camera-relative coordinates
        zc = (rel * fwd32).sum(axis=-1)
        vx = (rel * right32).sum(axis=-1)
        vy = (rel * up32).sum(axis=-1)
        px = cx32 + fx32 * vx / zc
        py = cy32 - fy32 * vy / zc
        qx = np.rint(px).astype(np.int64)
        qy = np.rint(py).astype(np.int64)

        offset = np.sqrt((qx - cx[:, None, None]) ** 2 + (qy - cy[:, None, None]) ** 2)
        footprint[start:end] = np.maximum(
            footprint[start:end], offset.max(axis=(1, 2)).astype(np.float64)
        )

        in_bounds = (qx >= 0) & (qx < w) & (qy >= 0) & (qy < h) & (zc > cam.near)
        scene_depth = depth32[np.clip(qy, 0, h - 1), np.clip(qx, 0, w - 1)]
        occluded = in_bounds & np.isfinite(scene_depth) & (zc > scene_depth + bias32)
        dir_blocked = occluded.any(axis=2)  # (C, K)
        block_count[start:end] += dir_blocked.sum(axis=1).astype(np.int32)

    ao = block_count.astype(np.float64) / k_count
    variance = ao * (1.0 - ao) / k_count
    return {
        "ao": ao,
        "variance": variance,
        "noise_std": np.sqrt(variance),
        "block_count": block_count,
        "footprint_radius": footprint,
    }


def contact_for_pixels(
    buf: RasterBuffers,
    cfg: Config,
    ys: np.ndarray,
    xs: np.ndarray,
) -> np.ndarray:
    """Contact-shadow mask from a short-radius AO pass.

    A pixel is a contact shadow when a meaningful fraction of hemisphere
    directions are occluded within ``cfg.contact_radius``.  This avoids the
    over-triggering of a single first-hit event at screen-depth discontinuities
    and keeps the mask limited to genuine close-range occlusion.
    """
    import dataclasses

    short_steps = max(6, cfg.steps // 2)
    short_cfg = dataclasses.replace(cfg, radius=float(cfg.contact_radius), steps=short_steps)
    values = ao_for_pixels(buf, short_cfg, ys, xs)
    return values["ao"] >= float(cfg.contact_threshold)


def compute_ao_map(buf: RasterBuffers, cfg: Config) -> AOResult:
    started = time.perf_counter()
    h, w = buf.depth.shape
    ys, xs = np.nonzero(buf.valid)
    if len(ys) == 0:
        return AOResult(
            ao=np.zeros((h, w)), contact=np.zeros((h, w), bool),
            variance=np.zeros((h, w)), noise_std=np.zeros((h, w)),
            block_count=np.zeros((h, w), np.int32),
            footprint_radius=np.zeros((h, w)),
            samples=cfg.samples, radius=cfg.radius,
            ao_time_s=0.0,
        )
    values = ao_for_pixels(buf, cfg, ys, xs)
    ao_map = np.zeros((h, w), dtype=np.float64)
    contact_map = np.zeros((h, w), dtype=bool)
    var_map = np.zeros((h, w), dtype=np.float64)
    noise_map = np.zeros((h, w), dtype=np.float64)
    count_map = np.zeros((h, w), dtype=np.int32)
    foot_map = np.zeros((h, w), dtype=np.float64)
    ao_map[ys, xs] = values["ao"]
    contact_map[ys, xs] = contact_for_pixels(buf, cfg, ys, xs)
    var_map[ys, xs] = values["variance"]
    noise_map[ys, xs] = values["noise_std"]
    count_map[ys, xs] = values["block_count"]
    foot_map[ys, xs] = values["footprint_radius"]
    return AOResult(
        ao=ao_map, contact=contact_map, variance=var_map, noise_std=noise_map,
        block_count=count_map, footprint_radius=foot_map,
        samples=cfg.samples, radius=cfg.radius,
        ao_time_s=time.perf_counter() - started,
    )


def trace_pixel(buf: RasterBuffers, cfg: Config, x: int, y: int, sample_count: int | None = None) -> dict[str, Any]:
    """Detailed per-sample occlusion trace for the pixel inspector."""
    h, w = buf.depth.shape
    x = int(np.clip(x, 0, w - 1))
    y = int(np.clip(y, 0, h - 1))
    result: dict[str, Any] = {
        "pixel": [x, y],
        "valid": bool(buf.valid[y, x]),
        "degen_bits": int(buf.degen[y, x]),
        "depth": float(buf.depth[y, x]) if np.isfinite(buf.depth[y, x]) else None,
        "normal": [float(v) for v in buf.normal[y, x]],
        "tag": int(buf.tag_map[y, x]),
        "tri_id": int(buf.tri_id[y, x]),
    }
    if not buf.valid[y, x]:
        result["samples"] = []
        result["blocked_fraction"] = 0.0
        return result

    cfg_trace = Config(**{**cfg.to_dict(), "samples": sample_count or cfg.samples})
    dirs_local = fibonacci_hemisphere(cfg_trace.samples)
    normals = buf.normal[y, x][None, :]  # shape (1, 3)
    t1, t2 = tangent_frames(normals)
    point = buf.position[y, x]
    origin = point + normals[0] * cfg.normal_bias
    step_len = cfg.radius / cfg.steps
    march_t = (np.arange(cfg.steps) + 1.0) * step_len
    cam = buf.camera

    records = []
    blocked_total = 0
    for k in range(dirs_local.shape[0]):
        lx, ly, lz = dirs_local[k]
        direction = lx * t1[0] + ly * t2[0] + lz * normals[0]
        direction = direction / np.linalg.norm(direction)
        blocked = False
        first_t = None
        step_log = []
        for t in march_t:
            candidate = origin + direction * t
            rel = candidate - cam.position
            zc = float(rel @ cam.forward)
            px = cam.cx + cam.fx * float(rel @ cam.right) / zc
            py = cam.cy - cam.fy * float(rel @ cam.up) / zc
            qx = int(round(px))
            qy = int(round(py))
            in_bounds = 0 <= qx < w and 0 <= qy < h and zc > cam.near
            zb = float(buf.depth[np.clip(qy, 0, h - 1), np.clip(qx, 0, w - 1)]) if in_bounds else None
            occ = bool(in_bounds and np.isfinite(zb) and zc > zb + cfg.depth_bias)
            step_log.append({
                "t": round(float(t), 4), "qx": qx, "qy": qy,
                "zc": round(zc, 4), "scene_depth": None if zb is None or not np.isfinite(zb) else round(zb, 4),
                "occluded": occ,
            })
            if occ and not blocked:
                blocked = True
                first_t = float(t)
            if blocked and not occ:
                # Keep marching state simple: first hit stands for the direction.
                pass
        blocked_total += int(blocked)
        records.append({
            "index": k,
            "dir_local": [round(float(lx), 4), round(float(ly), 4), round(float(lz), 4)],
            "dir_world": [round(float(v), 4) for v in direction],
            "blocked": blocked,
            "first_t": None if first_t is None else round(first_t, 4),
            "steps": step_log,
        })
    result["samples"] = records
    result["blocked_fraction"] = blocked_total / len(records)
    result["sample_count"] = len(records)
    return result
