"""Per-pixel motion vectors from camera matrices + depth reprojection.

For every frame the depth buffer is back-projected with the intrinsics, the
camera transform maps the point into world space, the seeded joint motion
moves it to a (subframe) time, and the predecessor camera transform projects it
back to the image plane.  The resulting displacement field is the kernel's
own motion estimate; it is cross-checked against the generator's analytic
expected field in :mod:`robotblur.verify`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import RunConfig
from .geometry import (
    cam_to_world,
    project_points,
    rotate_about_axis,
    unproject_pixels,
)
from .schema import Bundle


@dataclass
class MotionFields:
    vectors: np.ndarray      # N,H,W,2 float64, canonical open-interval flow
    confidence: np.ndarray   # N,H,W float64 in [0,1]
    roundtrip: np.ndarray     # N,H,W float64 reprojection round-trip error (px)


class MotionEstimator:
    def __init__(self, bundle: Bundle):
        self.b = bundle
        h, w = bundle.height, bundle.width
        self.h, self.w = h, w
        u, v = np.meshgrid(np.arange(w), np.arange(h))
        self.grid_uv = np.stack([u.astype(np.float64), v.astype(np.float64)], axis=-1)
        # Cache world-space keyframe points and dynamic masks per frame.
        self._pw: list[np.ndarray] = []
        self._dyn: list[np.ndarray] = []
        for f in range(bundle.n_frames):
            p_cam = unproject_pixels(self.grid_uv, bundle.depth[f].astype(np.float64),
                                     bundle.k)
            p_world = cam_to_world(p_cam, bundle.rotations[f], bundle.translations[f])
            self._pw.append(p_world)
            self._dyn.append(bundle.dynamic[f])

    # ------------------------------------------------------------------
    def flow_at(self, f: int, t: float | np.ndarray,
                idx: np.ndarray | None = None) -> np.ndarray:
        """Displacement ``uv(t) - uv(t_f)`` in pixels.

        ``idx`` is an optional array of flat ``v*W+u`` pixel indices; when
        omitted the full ``H*W`` grid is used.  ``t`` may be a scalar or an
        array matching the selected pixel count.
        """
        b = self.b
        center_t = float(b.times[f])
        if idx is None:
            uv_f = self.grid_uv.reshape(-1, 2)
            p_world = self._pw[f].reshape(-1, 3)
            dyn = self._dyn[f].reshape(-1)
            t_arr = np.asarray(t, dtype=np.float64)
            scalar_time = t_arr.ndim == 0
            dtheta = float(b.omega[f]) * (float(t_arr) - center_t) if scalar_time \
                else b.omega[f] * (t_arr - center_t)
        else:
            idx = np.asarray(idx, dtype=np.int64)
            v_idx, u_idx = np.divmod(idx, self.w)
            uv_f = np.stack([u_idx.astype(np.float64), v_idx.astype(np.float64)], axis=-1)
            p_world = self._pw[f].reshape(-1, 3)[idx]
            dyn = self._dyn[f].reshape(-1)[idx]
            t_arr = np.asarray(t, dtype=np.float64)
            scalar_time = t_arr.ndim == 0
            dtheta = float(b.omega[f]) * (float(t_arr) - center_t) if scalar_time \
                else b.omega[f] * (t_arr - center_t)

        moved = p_world.copy()
        if bool(np.any(dyn)):
            moving_points = p_world[dyn]
            if scalar_time:
                angle: float | np.ndarray = float(dtheta)
            else:
                angle = np.asarray(dtheta, dtype=np.float64)[dyn]
            rotated = rotate_about_axis(
                moving_points, b.joint_origin, b.joint_axis, angle)
            moved[dyn] = rotated

        uv_t, _ = project_points(moved, b.k, b.rotations[f], b.translations[f])
        return uv_t - uv_f

    def path_length_grid(self, f: int, exposure: float,
                         subdivisions: int = 16) -> np.ndarray:
        """Full-exposure path length per pixel via fine analytic subdivision."""
        t_open = float(self.b.times[f]) - exposure / 2.0
        t_close = float(self.b.times[f]) + exposure / 2.0
        previous = self.grid_uv + self.flow_at(f, t_open).reshape(
            self.h, self.w, 2)
        total = np.zeros((self.h, self.w), dtype=np.float64)
        for q in range(1, subdivisions + 1):
            t_q = t_open + q * (t_close - t_open) / subdivisions
            current = self.grid_uv + self.flow_at(f, t_q).reshape(self.h, self.w, 2)
            total += np.linalg.norm(current - previous, axis=-1)
            previous = current
        return total

    # ------------------------------------------------------------------
    def estimate_fields(self, cfg: RunConfig) -> MotionFields:
        """Canonical motion vector map (current frame -> exposure-open subframe)."""
        n = self.b.n_frames
        vectors = np.zeros((n, self.h, self.w, 2), dtype=np.float64)
        confidence = np.ones((n, self.h, self.w), dtype=np.float64)
        roundtrip = np.zeros((n, self.h, self.w), dtype=np.float64)
        identity_r = np.eye(3)
        zero_t = np.zeros(3)
        for f in range(n):
            t_pre = float(self.b.times[f]) - cfg.exposure / 2.0
            vectors[f] = self.flow_at(f, t_pre).reshape(self.h, self.w, 2)

            p_cam = unproject_pixels(self.grid_uv, self.b.depth[f].astype(np.float64),
                                      self.b.k)
            uv_back, _ = project_points(p_cam, self.b.k, identity_r, zero_t)
            roundtrip[f] = np.linalg.norm(uv_back - self.grid_uv, axis=-1)

            len_mv = np.linalg.norm(vectors[f], axis=-1)
            len_exp = np.linalg.norm(self.b.flow_expected[f], axis=-1)
            len_diff = np.abs(len_mv - len_exp)
            rt_score = np.clip(1.0 - roundtrip[f] / 0.5, 0.0, 1.0)
            agree_score = np.clip(1.0 - len_diff / 0.25, 0.0, 1.0)
            confidence[f] = rt_score * agree_score
        return MotionFields(vectors=vectors, confidence=confidence,
                            roundtrip=roundtrip)


def evaluate_motion(bundle: Bundle, fields: MotionFields,
                   cfg: RunConfig) -> dict[str, Any]:
    """Compare reprojection MV lengths/vectors with the analytic expectation."""
    per_frame: list[dict[str, Any]] = []
    all_len_diff: list[np.ndarray] = []
    all_vec_err: list[np.ndarray] = []
    conf_values: list[np.ndarray] = []
    for f in range(bundle.n_frames):
        expected = bundle.flow_expected[f]
        kernel = fields.vectors[f]
        exp_len = np.linalg.norm(expected, axis=-1)
        mask = bundle.dynamic[f] & (exp_len >= 0.5)
        len_diff = np.abs(np.linalg.norm(kernel, axis=-1) - exp_len)
        vec_err = np.linalg.norm(kernel - expected, axis=-1)
        if mask.any():
            all_len_diff.append(len_diff[mask])
            all_vec_err.append(vec_err[mask])
        conf_values.append(fields.confidence[f][bundle.dynamic[f]])
        per_frame.append({
            "frame": f,
            "checked_pixels": int(mask.sum()),
            "length_max_abs_diff_px": round(float(len_diff[mask].max()), 6)
            if mask.any() else 0.0,
            "length_mean_abs_diff_px": round(float(len_diff[mask].mean()), 6)
            if mask.any() else 0.0,
            "vector_endpoint_mean_px": round(float(vec_err[mask].mean()), 6)
            if mask.any() else 0.0,
            "roundtrip_max_px": round(float(fields.roundtrip[f].max()), 9),
            "confidence_mean_dynamic": round(float(fields.confidence[f][bundle.dynamic[f]].mean()), 5),
        })
    len_all = np.concatenate(all_len_diff) if all_len_diff else np.array([0.0])
    vec_all = np.concatenate(all_vec_err) if all_vec_err else np.array([0.0])
    conf_all = np.concatenate([c.ravel() for c in conf_values if c.size])
    max_len_diff = float(len_all.max())
    passed = bool(max_len_diff <= cfg.mv_len_tol_abs_px
                  and float(conf_all.mean()) >= 0.90)
    return {
        "schema": "robotblur-motion-report/v1",
        "tolerance_abs_px": cfg.mv_len_tol_abs_px,
        "tolerance_rel": cfg.mv_len_tol_rel,
        "length_max_abs_diff_px": round(max_len_diff, 6),
        "length_mean_abs_diff_px": round(float(len_all.mean()), 6),
        "vector_endpoint_mean_px": round(float(vec_all.mean()), 6),
        "confidence_mean_dynamic": round(float(conf_all.mean()), 5) if conf_all.size else 1.0,
        "confidence_min_dynamic": round(float(conf_all.min()), 5) if conf_all.size else 1.0,
        "passed": passed and float(conf_all.mean()) >= 0.90,
        "per_frame": per_frame,
    }
