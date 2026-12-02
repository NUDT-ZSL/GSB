"""Deterministic robot scene, software rasterizer and analytic references.

The scene is a planar rotating robot link (revolute joint about the camera-X
axis) swinging across a fixed collision-zone board.  Everything here is
analytic and seed-deterministic; the produced ``truth_blur`` is the
independent reference the blur kernel is checked against.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import (
    DEFAULT_ANGULAR_SPEED,
    DEFAULT_TRUTH_SUBSAMPLES,
    FRAME_DT,
    HEIGHT,
    N_FRAMES,
    WIDTH,
)
from .geometry import (
    camera_center,
    cone_weight,
    make_intrinsics,
    project_points,
    rotate_about_axis,
)

# --- scene geometry (world coordinates == default front-camera coordinates)
JOINT_ORIGIN = np.array([0.0, -1.0, 3.40])
JOINT_AXIS = np.array([1.0, 0.0, 0.0])  # rotation about horizontal screen-X
LINK_LENGTH = 1.70
LINK_HALF_WIDTH = 0.16
TIP_DISC_RADIUS = 0.15
BOARD_Z = 6.0
BOUNDARY_Y = 0.60

FX = 260.0

# --- seeded-but-deterministic angular-speed profile (always positive) ------
PROFILE_MODULATION = 0.30
PROFILE_PERIOD = 0.90
PROFILE_PHASE = 0.50
THETA_START = -0.85


def frame_times(n_frames: int = N_FRAMES, frame_dt: float = FRAME_DT) -> np.ndarray:
    return np.arange(n_frames, dtype=np.float64) * frame_dt


def angular_speed_at(t: float | np.ndarray, speed: float = DEFAULT_ANGULAR_SPEED
                     ) -> np.ndarray:
    """Positive per-time angular speed: ``speed * (1 + 0.3 cos(...))``."""
    phase = 2.0 * np.pi * np.asarray(t, dtype=np.float64) / PROFILE_PERIOD + PROFILE_PHASE
    return speed * (1.0 + PROFILE_MODULATION * np.cos(phase))


def build_trajectory(speed: float = DEFAULT_ANGULAR_SPEED,
                     n_frames: int = N_FRAMES,
                     frame_dt: float = FRAME_DT
                     ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return ``(t, theta, omega)`` keyframe arrays.

    Angles are trapezoid-integrated from the positive speed profile; within a
    frame's exposure the motion is exactly linear in ``omega[f]`` so the
    analytic reference and the depth-reprojection kernel share one model.
    """
    times = frame_times(n_frames, frame_dt)
    omega = angular_speed_at(times, speed)
    theta = np.zeros(n_frames, dtype=np.float64)
    theta[0] = THETA_START
    for f in range(1, n_frames):
        theta[f] = theta[f - 1] + 0.5 * (omega[f - 1] + omega[f]) * frame_dt
    return times, theta, omega


@dataclass
class RenderedFrame:
    color: np.ndarray       # H,W,3 uint8
    depth: np.ndarray       # H,W float32 (camera metric z)
    normals: np.ndarray     # H,W,3 float32 unit normals in camera frame
    dynamic: np.ndarray     # H,W bool, rotating link pixels
    link_world: np.ndarray  # H,W,3 world point on the link (nan elsewhere)


class RobotSceneRenderer:
    """Small vectorized software rasterizer for the board + robot assembly."""

    def __init__(self, width: int = WIDTH, height: int = HEIGHT,
                 fx: float = FX, grain_sigma: float = 1.0, seed: int = 0):
        self.width = width
        self.height = height
        self.k_matrix = make_intrinsics(width, height, fx)
        self.cx = self.k_matrix[0, 2]
        self.cy = self.k_matrix[1, 2]
        u, v = np.meshgrid(np.arange(width), np.arange(height))
        self.u = u.astype(np.float64)
        self.v = v.astype(np.float64)
        self.rays_cam = np.stack([
            (self.u - self.cx) / self.k_matrix[0, 0],
            (self.v - self.cy) / self.k_matrix[1, 1],
            np.ones_like(self.u),
        ], axis=-1)
        rng = np.random.default_rng(seed)
        self.grain = rng.normal(0.0, grain_sigma, size=(height, width, 3))

    def render(self, theta: float, rotation: np.ndarray, translation: np.ndarray,
               *, use_grain: bool = True) -> RenderedFrame:
        k = self.k_matrix
        eye = camera_center(rotation, translation)
        # world-space ray directions: d_world = R^T @ d_cam
        rays_world = np.einsum("ij,hwj->hwi", rotation.T, self.rays_cam)
        h, w = self.height, self.width

        rgb = np.zeros((h, w, 3), dtype=np.float64)
        normals_world = np.zeros((h, w, 3), dtype=np.float64)
        depth_cam = np.zeros((h, w), dtype=np.float64)
        dynamic = np.zeros((h, w), dtype=bool)
        link_world = np.full((h, w, 3), np.nan, dtype=np.float64)

        # --- collision board (plane z = BOARD_Z) --------------------------
        board_normal = np.array([0.0, 0.0, 1.0])
        board_point = np.array([0.0, 0.0, BOARD_Z])
        p_board, _ = self._intersect_plane(board_point, board_normal, eye, rays_world)
        yb = p_board[..., 1]
        xb = p_board[..., 0]
        safe = yb < BOUNDARY_Y
        rgb[:] = (238.0, 241.0, 245.0)
        rgb[safe] = (214.0, 238.0, 221.0)
        rgb[~safe] = (252.0, 213.0, 213.0)
        hatch = (~safe) & (np.floor((xb + 0.7 * yb) / 0.28).astype(np.int64) % 2 == 0)
        rgb[hatch] = (240.0, 170.0, 170.0)
        half_line_world = 2.4 * BOARD_Z / k[1, 1]
        boundary = np.abs(yb - BOUNDARY_Y) <= half_line_world
        rgb[boundary] = (40.0, 44.0, 52.0)
        dash = boundary & (np.floor((xb + 5.0) / 0.55).astype(np.int64) % 2 == 0)
        rgb[dash] = (250.0, 200.0, 40.0)
        normals_world[:] = board_normal
        depth_cam[:] = (p_board @ rotation.T + translation)[..., 2]

        # --- static mounting plate behind the joint hub --------------------
        p_j_cam = rotation @ JOINT_ORIGIN + translation
        z_j = float(p_j_cam[2])
        uj = self.cx + k[0, 0] * p_j_cam[0] / z_j
        vj = self.cy + k[1, 1] * p_j_cam[1] / z_j
        plate = ((self.u >= uj - 46) & (self.u <= uj + 46)
                 & (self.v >= vj + 2) & (self.v <= vj + 26))
        rgb[plate] = (96.0, 104.0, 118.0)
        plate_edge = plate & ((self.u <= uj - 42) | (self.u >= uj + 42)
                              | (self.v <= vj + 6) | (self.v >= vj + 22))
        rgb[plate_edge] = (52.0, 58.0, 70.0)
        depth_cam[plate] = z_j + 0.05
        normals_world[plate] = board_normal

        # --- rotating link (planar capsule with striped texture) ----------
        cos_t, sin_t = np.cos(theta), np.sin(theta)
        link_dir = np.array([0.0, cos_t, sin_t])
        width_dir = np.array([1.0, 0.0, 0.0])
        link_normal = np.array([0.0, sin_t, -cos_t])
        p_link, _ = self._intersect_plane(JOINT_ORIGIN, link_normal, eye, rays_world)
        relative = p_link - JOINT_ORIGIN
        s_coord = relative @ link_dir
        x_coord = relative @ width_dir
        rect_body = (s_coord >= 0.0) & (s_coord <= LINK_LENGTH) & (np.abs(x_coord) <= LINK_HALF_WIDTH)
        rounded_tip = ((s_coord > LINK_LENGTH)
                       & (x_coord ** 2 + (s_coord - LINK_LENGTH) ** 2 <= LINK_HALF_WIDTH ** 2))
        link_mask = rect_body | rounded_tip
        tip_disc = x_coord ** 2 + (s_coord - LINK_LENGTH) ** 2 <= TIP_DISC_RADIUS ** 2

        link_color = np.broadcast_to(np.array([241.0, 139.0, 40.0]), (h, w, 3)).copy()
        bands = np.floor(s_coord / 0.22).astype(np.int64) % 2 == 0
        link_color[bands] = (217.0, 100.0, 20.0)
        center_stripe = np.abs(x_coord) < 0.035
        link_color[center_stripe] = (255.0, 219.0, 140.0)
        outline = (np.abs(np.abs(x_coord) - LINK_HALF_WIDTH) < 0.035) & (s_coord <= LINK_LENGTH)
        link_color[outline] = (89.0, 41.0, 13.0)
        link_color[tip_disc & link_mask] = (41.0, 191.0, 217.0)
        tip_ring = ((tip_disc & link_mask)
                    & (x_coord ** 2 + (s_coord - LINK_LENGTH) ** 2
                       >= (TIP_DISC_RADIUS - 0.045) ** 2))
        link_color[tip_ring] = (13.0, 64.0, 89.0)

        rgb[link_mask] = link_color[link_mask]
        depth_cam[link_mask] = (p_link[link_mask] @ rotation.T + translation)[..., 2]
        normals_world[link_mask] = link_normal
        dynamic[link_mask] = True
        link_world[link_mask] = p_link[link_mask]

        # --- static joint hub drawn over the link root ---------------------
        r_hub = k[0, 0] * 0.30 / z_j
        hub = (self.u - uj) ** 2 + (self.v - vj) ** 2 <= r_hub ** 2
        rgb[hub] = (70.0, 76.0, 86.0)
        depth_cam[hub] = z_j
        normals_world[hub] = board_normal
        # The static hub occludes the link root: those pixels are static and
        # must not carry the rotating-link motion label.
        dynamic[hub] = False
        hub_inner = (self.u - uj) ** 2 + (self.v - vj) ** 2 <= (r_hub * 0.45) ** 2
        rgb[hub_inner] = (180.0, 186.0, 196.0)
        hub_bolt = (self.u - uj) ** 2 + (self.v - vj) ** 2 <= (r_hub * 0.14) ** 2
        rgb[hub_bolt] = (40.0, 44.0, 52.0)

        if use_grain:
            rgb = rgb + self.grain
        color_u8 = np.clip(np.round(rgb), 0, 255).astype(np.uint8)
        normals_cam = np.einsum("ij,hwj->hwi", rotation, normals_world)
        norms = np.linalg.norm(normals_cam, axis=-1, keepdims=True)
        normals_cam = normals_cam / np.maximum(norms, 1e-12)
        return RenderedFrame(
            color=color_u8,
            depth=depth_cam.astype(np.float32),
            normals=normals_cam.astype(np.float32),
            dynamic=dynamic,
            link_world=link_world,
        )

    @staticmethod
    def _intersect_plane(point0: np.ndarray, normal: np.ndarray, eye: np.ndarray,
                         rays_world: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        denom = rays_world @ normal
        numer = float(normal @ (point0 - eye))
        safe_denom = np.where(np.abs(denom) < 1e-12, 1e-12, denom)
        lam = numer / safe_denom
        return eye + lam[..., None] * rays_world, lam


def compute_analytic_fields(renderer: RobotSceneRenderer,
                            times: np.ndarray, theta: np.ndarray, omega: np.ndarray,
                            rotations: np.ndarray, translations: np.ndarray,
                            exposure: float, path_subdivisions: int = 24,
                            keyframe_link_world: np.ndarray | None = None,
                            keyframe_dynamic: np.ndarray | None = None
                            ) -> tuple[np.ndarray, np.ndarray]:
    """Independent analytic expected flow (open predecessor) and full path length.

    Returns ``(flow_expected [N,H,W,2], path_expected [N,H,W])`` in pixels.
    """
    n_frames = len(times)
    h, w = renderer.height, renderer.width
    grid_uv = np.stack([renderer.u, renderer.v], axis=-1)
    flow_expected = np.zeros((n_frames, h, w, 2), dtype=np.float64)
    path_expected = np.zeros((n_frames, h, w), dtype=np.float64)
    t_open = times - exposure / 2.0
    t_close = times + exposure / 2.0

    for f in range(n_frames):
        if keyframe_link_world is not None and keyframe_dynamic is not None:
            dynamic = keyframe_dynamic[f]
            link_points = keyframe_link_world[f][dynamic]
        else:
            rendered = renderer.render(theta[f], rotations[f], translations[f],
                                       use_grain=False)
            dynamic = rendered.dynamic
            link_points = rendered.link_world[dynamic]
        if link_points.size == 0:
            continue
        r_f, t_f = rotations[f], translations[f]

        # canonical predecessor: exposure-open subframe, half exposure back
        delta_open = omega[f] * (t_open[f] - times[f])
        p_open = rotate_about_axis(link_points, JOINT_ORIGIN, JOINT_AXIS, delta_open)
        uv_open, _ = project_points(p_open, renderer.k_matrix, r_f, t_f)
        flow_expected[f][dynamic] = uv_open - grid_uv[dynamic]

        # full-exposure path length by fine analytic subdivision
        path_len = np.zeros(link_points.shape[0], dtype=np.float64)
        previous_uv = grid_uv[dynamic].copy()
        for q in range(path_subdivisions + 1):
            t_q = t_open[f] + q * (t_close[f] - t_open[f]) / path_subdivisions
            delta_q = omega[f] * (t_q - times[f])
            p_q = rotate_about_axis(link_points, JOINT_ORIGIN, JOINT_AXIS, delta_q)
            uv_q, _ = project_points(p_q, renderer.k_matrix, r_f, t_f)
            path_len += np.linalg.norm(uv_q - previous_uv, axis=-1)
            previous_uv = uv_q
        path_expected[f][dynamic] = path_len
    return flow_expected, path_expected


def render_truth_blur(renderer: RobotSceneRenderer, times: np.ndarray,
                      theta: np.ndarray, omega: np.ndarray,
                      rotations: np.ndarray, translations: np.ndarray,
                      exposure: float,
                      subsamples: int = DEFAULT_TRUTH_SUBSAMPLES
                      ) -> np.ndarray:
    """Cone-weighted dense analytic ground-truth blur (N,H,W,3) uint8."""
    n_frames = len(times)
    h, w = renderer.height, renderer.width
    truth = np.zeros((n_frames, h, w, 3), dtype=np.uint8)
    for f in range(n_frames):
        t_open = times[f] - exposure / 2.0
        accum = np.zeros((h, w, 3), dtype=np.float64)
        weight_sum = 0.0
        for k in range(subsamples):
            t_q = t_open + (k + 0.5) * exposure / subsamples
            theta_q = theta[f] + omega[f] * (t_q - times[f])
            frame = renderer.render(theta_q, rotations[f], translations[f])
            weight = cone_weight(np.array(t_q), times[f], exposure)
            accum += weight * frame.color.astype(np.float64)
            weight_sum += float(weight)
        blurred = accum / max(weight_sum, 1e-12)
        truth[f] = np.clip(np.round(blurred), 0, 255).astype(np.uint8)
    return truth
