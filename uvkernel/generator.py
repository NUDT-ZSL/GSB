"""Fixed-seed synthetic underwater training sequence generator.

The generator renders, for every frame:

* an articulated diver (skeleton + hands with phase-dependent poses),
* drifting suspended particles (some passing in front of the diver edge),
* a perturbed water background (advected caustic/warp field),

and synchronously exports analytic ground truth:

* per-pixel optical flow for every frame pair ``t -> t+1``,
* three-class visible-layer labels (``0=background, 1=particle, 2=diver``),
* pixel-coordinate joint truth table projected through the pinhole camera,
* gesture change frames.

All randomness comes from one ``numpy.random.default_rng(seed)`` stream in a
fixed consumption order; rendering uses deterministic NumPy primitives, so
re-generating with the same configuration yields byte-identical arrays.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from . import LAYER_BACKGROUND, LAYER_DIVER, LAYER_PARTICLE
from .kinematics import canonical_to_pixel, ik_two_bone
from .raster import capsule_geometry, coordinate_grid, disc_coverage

GENERATOR_VERSION = "uvkernel-generator/v1"

JOINT_NAMES = [
    "head", "neck", "chest", "pelvis",
    "shoulder_L", "elbow_L", "wrist_L",
    "shoulder_R", "elbow_R", "wrist_R",
    "hip_L", "knee_L", "ankle_L",
    "hip_R", "knee_R", "ankle_R",
]

# Base 3D skeleton in meters. Camera at origin looking along +Z; image
# coordinates are u = cx + fx*X/Z, v = cy - fy*Y/Z (Y points up).
BASE_WORLD: dict[str, tuple[float, float, float]] = {
    "head": (0.00, 1.02, 5.20),
    "neck": (0.00, 0.82, 5.20),
    "chest": (0.00, 0.55, 5.20),
    "pelvis": (0.00, 0.05, 5.20),
    "shoulder_L": (0.20, 0.72, 5.20),   # image-right side (diver's left)
    "shoulder_R": (-0.20, 0.72, 5.20),
    "elbow_R": (-0.30, 0.30, 5.20),
    "wrist_R": (-0.28, -0.05, 5.15),
    "hip_L": (0.12, 0.02, 5.20),
    "hip_R": (-0.12, 0.02, 5.20),
    "knee_L": (0.14, -0.55, 5.25),
    "ankle_L": (0.16, -1.05, 5.30),
    "knee_R": (-0.14, -0.55, 5.25),
    "ankle_R": (-0.16, -1.05, 5.30),
}

# Six canonical wrist key positions (u0, v0) for the active image-right hand
# at the six phase boundaries of the canonical 256x192 program. K0 == K1 keeps
# phase 0 a stationary idle; the other keys drive the four gesture changes.
# Elbow positions are derived with a fixed-length two-bone IK chain so the
# rendered arm never collapses or changes segment length.
WRIST_KEYS_CANON: list[tuple[float, float]] = [
    (149.0, 99.0),    # K0 idle at hip (frame 0)
    (149.0, 99.0),    # K1 idle at hip (frame 12, raise starts)
    (150.0, 30.0),    # K2 raised beside the head (frame 26)
    (92.0, 44.0),     # K3 swept to image-left (frame 40)
    (168.0, 38.0),    # K4 swept back to image-right (frame 52)
    (146.0, 74.0),    # K5 point down-forward (frame 64)
]

# Canonical pixel bone lengths (scaled by focal ratio for other cameras).
ARM_UPPER_PX = 26.0
ARM_FORE_PX = 24.0

PHASE_META = [
    {"name": "idle_hold", "direction": "hold", "activity": "原地待命，手部放松"},
    {"name": "raise_hand_up", "direction": "up", "activity": "举手示意"},
    {"name": "sweep_to_left", "direction": "left", "activity": "手部向左横扫"},
    {"name": "sweep_to_right", "direction": "right", "activity": "手部向右横扫"},
    {"name": "point_down_forward", "direction": "down", "activity": "前下方指示"},
]

HAND_SHAPES = [
    {"spread": 0.18, "length": 5.2, "mode": "relaxed"},
    {"spread": 0.55, "length": 8.4, "mode": "open"},
    {"spread": 0.50, "length": 8.2, "mode": "open"},
    {"spread": 0.50, "length": 8.2, "mode": "open"},
    {"spread": 0.12, "length": 10.6, "mode": "point"},
]

CANONICAL_BOUNDARIES = [0, 12, 26, 40, 52, 64]


def gesture_boundaries(num_frames: int) -> list[int]:
    """Map the canonical 64-frame program onto an arbitrary frame count."""
    if num_frames == 64:
        return list(CANONICAL_BOUNDARIES)
    scaled = [int(round(b * num_frames / 64.0)) for b in CANONICAL_BOUNDARIES]
    scaled[0] = 0
    scaled[-1] = num_frames
    for i in range(1, len(scaled)):
        scaled[i] = max(scaled[i], scaled[i - 1] + 3)
    if scaled[-1] != num_frames:
        scaled[-1] = num_frames
    return scaled


@dataclass
class SequenceData:
    frames: np.ndarray          # uint8 (N, H, W, 3)
    flow_true: np.ndarray       # float32 (N-1, H, W, 2)
    labels_true: np.ndarray     # uint8 (N, H, W)
    joints_true: np.ndarray     # float32 (N, J, 2) pixel (x=u, y=v)
    joint_names: list[str] = field(default_factory=lambda: list(JOINT_NAMES))
    gesture_truth: dict[str, Any] = field(default_factory=dict)
    camera: dict[str, float] = field(default_factory=dict)
    seed: int = 0
    generator_version: str = GENERATOR_VERSION


class SequenceGenerator:
    def __init__(self, params: dict[str, Any]):
        self.params = params
        self.seed = int(params["seed"])
        self.width = int(params["width"])
        self.height = int(params["height"])
        self.num_frames = int(params["num_frames"])
        cam = params["camera"]
        self.fx = float(cam["fx"])
        self.fy = float(cam["fy"])
        self.cx = float(cam["cx"])
        self.cy = float(cam["cy"])
        self.scene = params.get("scene", {})

        self.rng = np.random.default_rng(self.seed)
        self.warp_phases = self.rng.uniform(0.0, 2.0 * np.pi, size=4)
        self.caustic_phases = self.rng.uniform(0.0, 2.0 * np.pi, size=4)
        self.boundaries = gesture_boundaries(self.num_frames)
        self._build_particles()

        self.ys, self.xs = coordinate_grid(self.height, self.width)
        self._build_caustic_waves()

    # ------------------------------------------------------------------ setup
    def _build_caustic_waves(self) -> None:
        # (kx, ky, amplitude) in radians/pixel; mixed scales give matching
        # texture at coarse and fine block sizes. All components are evaluated
        # in warped material coordinates, so the texture moves with the water
        # perturbation field instead of being screen-fixed noise.
        self.caustic_waves = [
            (0.105, 0.082, 9.0, self.caustic_phases[0]),
            (0.168, -0.121, 6.5, self.caustic_phases[1]),
            (0.071, 0.052, 7.5, self.caustic_phases[2]),
            (0.420, 0.310, 3.2, self.caustic_phases[3]),
            (0.300, 0.240, 4.5, 2.399963229728653),
            (0.550, 0.420, 4.0, self.caustic_phases[0] + 1.7),
            (0.900, -0.700, 2.2, self.caustic_phases[1] + 0.6),
        ]

    def _build_particles(self) -> None:
        count = int(self.scene.get("particle_count", 170))
        w, h = self.width, self.height
        rng = self.rng
        self.p_x0 = rng.uniform(0.0, w, count)
        self.p_y0 = rng.uniform(0.0, h, count)
        self.p_r = rng.uniform(0.9, 2.4, count)
        self.p_alpha = rng.uniform(0.45, 0.90, count)
        self.p_tint = rng.uniform(-10.0, 10.0, count)
        self.p_vx = rng.uniform(-0.25, 0.55, count)
        self.p_vy = rng.uniform(-1.70, -0.50, count)
        self.p_amp = rng.uniform(0.4, 1.8, count)
        self.p_wf = rng.uniform(0.05, 0.14, count)
        self.p_ph = rng.uniform(0.0, 2.0 * np.pi, count)
        self.p_front = rng.random(count) < float(
            self.scene.get("front_particle_ratio", 0.45))

        # Dense occlusion burst whose deterministic path crosses the active
        # hand / raised forearm around the gesture change frames.
        burst_n = 24 if self.scene.get("occlusion_burst", True) else 0
        if burst_n:
            bx0, by0, br, ba, bt, bvx, bvy, bamp, bwf, bph, bfront = ([] for _ in range(11))
            for _ in range(burst_n):
                cross_t = rng.uniform(18.0, 28.0) * self.num_frames / 64.0
                cross_x = rng.uniform(138.0, 174.0)
                cross_y = rng.uniform(38.0, 80.0)
                vx = rng.uniform(-0.90, -0.15)
                vy = rng.uniform(-1.70, -0.90)
                bx0.append(cross_x - vx * cross_t)
                by0.append(cross_y - vy * cross_t)
                br.append(rng.uniform(1.2, 2.6))
                ba.append(rng.uniform(0.60, 0.95))
                bt.append(rng.uniform(-10.0, 10.0))
                bvx.append(vx)
                bvy.append(vy)
                bamp.append(rng.uniform(0.3, 1.2))
                bwf.append(rng.uniform(0.06, 0.13))
                bph.append(rng.uniform(0.0, 2.0 * np.pi))
                bfront.append(True)
            self.p_x0 = np.concatenate([self.p_x0, np.asarray(bx0)])
            self.p_y0 = np.concatenate([self.p_y0, np.asarray(by0)])
            self.p_r = np.concatenate([self.p_r, np.asarray(br)])
            self.p_alpha = np.concatenate([self.p_alpha, np.asarray(ba)])
            self.p_tint = np.concatenate([self.p_tint, np.asarray(bt)])
            self.p_vx = np.concatenate([self.p_vx, np.asarray(bvx)])
            self.p_vy = np.concatenate([self.p_vy, np.asarray(bvy)])
            self.p_amp = np.concatenate([self.p_amp, np.asarray(bamp)])
            self.p_wf = np.concatenate([self.p_wf, np.asarray(bwf)])
            self.p_ph = np.concatenate([self.p_ph, np.asarray(bph)])
            self.p_front = np.concatenate([self.p_front, np.asarray(bfront)])

    def particle_positions(self, t: float) -> tuple[np.ndarray, np.ndarray]:
        x = (self.p_x0 + self.p_vx * t
             + self.p_amp * np.sin(self.p_wf * t + self.p_ph))
        y = (self.p_y0 + self.p_vy * t
             + self.p_amp * 0.7 * np.cos(self.p_wf * 0.8 * t + self.p_ph))
        return x, y

    # ------------------------------------------------------------- projection
    def project(self, p3: tuple[float, float, float]) -> tuple[float, float]:
        x, y, z = p3
        return self.cx + self.fx * x / z, self.cy - self.fy * y / z

    def body_sway(self, t: int) -> tuple[float, float]:
        return (0.028 * np.sin(2.0 * np.pi * t / 41.0 + 0.7),
                0.020 * np.sin(2.0 * np.pi * t / 33.0 + 1.3))

    def base_world_pose(self, t: int) -> dict[str, tuple[float, float, float]]:
        """Base 3D skeleton (resting arm + legs) with sway and fin kicks."""
        pose = {name: tuple(coords) for name, coords in BASE_WORLD.items()}
        sway_x, sway_y = self.body_sway(t)
        for name, (x, y, z) in list(pose.items()):
            pose[name] = (x + float(sway_x), y + float(sway_y), z)
        # Alternating fin kicks on the legs.
        kick_l = 0.070 * np.sin(2.0 * np.pi * t / 9.0)
        kick_r = 0.070 * np.sin(2.0 * np.pi * t / 9.0 + np.pi)
        for joint, kick in (("knee_L", kick_l), ("ankle_L", kick_l * 1.25),
                            ("knee_R", kick_r), ("ankle_R", kick_r * 1.25)):
            x, y, z = pose[joint]
            pose[joint] = (x, y + float(kick), z)
        return pose

    def joint_pixels(self) -> np.ndarray:
        table = np.zeros((self.num_frames, len(JOINT_NAMES), 2), dtype=np.float64)
        scale_k = 0.5 * (self.fx / 320.0 + self.fy / 320.0)
        upper = ARM_UPPER_PX * scale_k
        fore = ARM_FORE_PX * scale_k
        prev_elbow = None
        for t in range(self.num_frames):
            pose = self.base_world_pose(t)
            for j, name in enumerate(JOINT_NAMES):
                if name in ("wrist_L", "elbow_L"):
                    continue  # computed below via wrist key + IK
                table[t, j, :] = self.project(pose[name])
            # Active hand: interpolate canonical wrist keys inside the phase.
            phase = self._phase_of(t)
            b = self.boundaries
            u = (t - b[phase]) / max(1, b[phase + 1] - b[phase])
            w0 = WRIST_KEYS_CANON[phase]
            w1 = WRIST_KEYS_CANON[phase + 1]
            wrist = canonical_to_pixel(
                w0[0] + (w1[0] - w0[0]) * u,
                w0[1] + (w1[1] - w0[1]) * u,
                self.params["camera"])
            sway_x, sway_y = self.body_sway(t)
            wrist += np.array([self.fx * sway_x / 5.1,
                               -self.fy * sway_y / 5.1])
            shoulder = table[t, JOINT_NAMES.index("shoulder_L"), :]
            elbow = ik_two_bone(shoulder, wrist, upper, fore,
                                previous_elbow=prev_elbow)
            prev_elbow = elbow
            table[t, JOINT_NAMES.index("wrist_L"), :] = wrist
            table[t, JOINT_NAMES.index("elbow_L"), :] = elbow
        return table

    # ----------------------------------------------------------- background
    def _warp(self, t: float) -> tuple[np.ndarray, np.ndarray, np.ndarray,
                                       np.ndarray]:
        wp = self.warp_phases
        wx = (0.18 * t
              + 3.2 * np.sin(0.018 * self.ys + 0.055 * t + wp[0])
              + 2.0 * np.sin(0.031 * self.xs - 0.045 * t + wp[1]))
        wy = (0.08 * t
              + 2.6 * np.sin(0.016 * self.xs + 0.050 * t + wp[2])
              + 1.6 * np.sin(0.026 * self.ys - 0.040 * t + wp[3]))
        dwdx = 2.0 * 0.031 * np.cos(0.031 * self.xs - 0.045 * t + wp[1])
        dwdy = 3.2 * 0.018 * np.cos(0.018 * self.ys + 0.055 * t + wp[0])
        dwydx = 2.6 * 0.016 * np.cos(0.016 * self.xs + 0.050 * t + wp[2])
        dwydy = 1.6 * 0.026 * np.cos(0.026 * self.ys - 0.040 * t + wp[3])
        jac = (dwdx, dwdy, dwydx, dwydy)
        return wx, wy, jac

    def background(self, t: int) -> tuple[np.ndarray, np.ndarray]:
        """Return float RGB background and its analytic image flow."""
        h, w = self.height, self.width
        g = self.ys / max(1, h - 1)
        top = np.array([36.0, 112.0, 158.0])
        bottom = np.array([5.0, 24.0, 52.0])
        base = top[None, None, :] * (1.0 - g[..., None]) + bottom[None, None, :] * g[..., None]

        wx0, wy0, jac0 = self._warp(float(t))
        wx1, wy1, _ = self._warp(float(t + 1))
        qx = self.xs - wx0
        qy = self.ys - wy0
        caustic = np.zeros((h, w), dtype=np.float64)
        for kx, ky, amp, phase in self.caustic_waves:
            caustic += amp * np.sin(kx * qx + ky * qy + phase)
        gain = np.array([0.50, 0.85, 1.00])
        bg = base + caustic[..., None] * gain[None, None, :]

        # First-order mapping of the warped pattern: f = (I - J)^-1 dW.
        a, b, c, d = jac0
        dwx = wx1 - wx0
        dwy = wy1 - wy0
        det = (1.0 - a) * (1.0 - d) - b * c
        det = np.where(np.abs(det) < 1e-6, 1e-6, det)
        flow_x = ((1.0 - d) * dwx + b * dwy) / det
        flow_y = (c * dwx + (1.0 - a) * dwy) / det
        flow = np.stack([flow_x, flow_y], axis=-1)
        return bg, flow

    # ------------------------------------------------------- local painters
    @staticmethod
    def _patch_bounds(h: int, w: int, cx: float, cy: float, rad: float
                      ) -> tuple[int, int, int, int]:
        x0 = max(0, int(np.floor(cx - rad)))
        x1 = min(w, int(np.ceil(cx + rad)) + 1)
        y0 = max(0, int(np.floor(cy - rad)))
        y1 = min(h, int(np.ceil(cy + rad)) + 1)
        return y0, y1, x0, x1

    def _paint_capsule(self, image: np.ndarray, labels: np.ndarray,
                       flow: np.ndarray, p: tuple[float, float],
                       q: tuple[float, float], r0: float, r1: float,
                       base_rgb: tuple[float, float, float],
                       layer: int, f0: np.ndarray, f1: np.ndarray,
                       shading: str = "cyl", alpha: float = 1.0,
                       texture_phase: float = 0.0) -> None:
        rad = max(r0, r1) + 2.0
        y0, y1, x0, x1 = self._patch_bounds(
            self.height, self.width,
            (p[0] + q[0]) * 0.5, (p[1] + q[1]) * 0.5,
            np.hypot(q[0] - p[0], q[1] - p[1]) * 0.5 + rad)
        if y1 <= y0 or x1 <= x0:
            return
        ly, lx = np.mgrid[y0:y1, x0:x1].astype(np.float64)
        cov, along, perp = capsule_geometry(ly, lx, p, q, r0, r1)
        radius = r0 + (r1 - r0) * along
        seg_len = max(float(np.hypot(q[0] - p[0], q[1] - p[1])), 1e-6)
        s_px = along * seg_len  # physical material coordinate along the limb
        base = np.asarray(base_rgb, dtype=np.float64)
        if shading == "cyl":
            shade = 0.80 + 0.32 * np.clip(
                1.0 - np.abs(perp) / np.maximum(radius, 0.1), 0.0, 1.0)
            fabric = (1.0
                      + 0.08 * np.sin(s_px * 0.55 + perp * 0.80 + texture_phase)
                      * np.sin(perp * 1.10 - s_px * 0.35
                               + texture_phase * 0.7)
                      + 0.030 * np.sin(s_px * 1.60 + perp * 1.90)
                      + 0.015 * np.sin(s_px * 2.20 - perp * 2.00))
            rgb = base[None, None, :] * (shade * fabric)[..., None]
        elif shading == "skin":
            dist = np.hypot(lx - (p[0] + q[0]) * 0.5,
                            ly - (p[1] + q[1]) * 0.5)
            shade = np.clip(1.08 - 0.42 * dist / max(r0, 0.1), 0.62, 1.16)
            rgb = base[None, None, :] * shade[..., None]
        else:
            rgb = np.broadcast_to(base, cov.shape + (3,)).copy()

        amount = np.clip(cov * alpha, 0.0, 1.0)[..., None]
        img_view = image[y0:y1, x0:x1]
        img_view[:] = img_view * (1.0 - amount) + rgb * amount

        own = cov >= 0.5
        labels[y0:y1, x0:x1][own] = layer
        fv = ((1.0 - along[..., None]) * np.asarray(f0, dtype=np.float64)
              + along[..., None] * np.asarray(f1, dtype=np.float64))
        flow_view = flow[y0:y1, x0:x1]
        flow_view[own] = fv[own]

    def _paint_disc(self, image: np.ndarray, labels: np.ndarray,
                    flow: np.ndarray, cx: float, cy: float, radius: float,
                    base_rgb: tuple[float, float, float], layer: int,
                    velocity: np.ndarray, soft: bool = False,
                    alpha: float = 1.0, radial_shade: bool = False) -> None:
        rad = radius * (3.0 if soft else 1.0) + 2.0
        y0, y1, x0, x1 = self._patch_bounds(
            self.height, self.width, cx, cy, rad)
        if y1 <= y0 or x1 <= x0:
            return
        ly, lx = np.mgrid[y0:y1, x0:x1].astype(np.float64)
        sigma = radius * 0.9 if soft else None
        cov = disc_coverage(ly, lx, cx, cy, radius, soft=soft, sigma=sigma)
        base = np.asarray(base_rgb, dtype=np.float64)
        if radial_shade:
            dist = np.hypot(lx - cx, ly - cy) / max(radius, 0.1)
            shade = np.clip(1.10 - 0.45 * dist, 0.62, 1.18)
            shade *= 1.0 + 0.02 * np.sin(lx * 0.8 + ly * 0.6)
            rgb = base[None, None, :] * shade[..., None]
        else:
            rgb = np.broadcast_to(base, cov.shape + (3,)).copy()
        amount = np.clip(cov * alpha, 0.0, 1.0)[..., None]
        img_view = image[y0:y1, x0:x1]
        img_view[:] = img_view * (1.0 - amount) + rgb * amount
        own = cov >= 0.5
        labels[y0:y1, x0:x1][own] = layer
        flow_view = flow[y0:y1, x0:x1]
        flow_view[own] = np.asarray(velocity, dtype=np.float64)

    # ------------------------------------------------------------- gestures
    def _finger_endpoints(self, phase: int, jp: np.ndarray
                         ) -> list[tuple[tuple[float, float], tuple[float, float], float]]:
        """Return ``(base, tip, radius)`` finger capsules for a frame."""
        names = JOINT_NAMES
        wi = names.index("wrist_L")
        ei = names.index("elbow_L")
        wrist = jp[wi]
        elbow = jp[ei]
        phi = np.arctan2(wrist[1] - elbow[1], wrist[0] - elbow[0])
        shape = HAND_SHAPES[phase]
        spread = float(shape["spread"])
        length = float(shape["length"])
        base = (wrist[0] + 1.6 * np.cos(phi), wrist[1] + 1.6 * np.sin(phi))
        result = []
        for finger in range(3):
            if shape["mode"] == "point" and finger == 1:
                flen, frad, fang = length, 1.7, phi + 0.0
            elif shape["mode"] == "point":
                flen, frad, fang = 3.4, 1.5, phi + (finger - 1) * (spread + 0.35)
            else:
                flen = length * (0.92 if finger == 0 else 1.0 if finger == 1 else 0.85)
                frad = 1.6 if finger == 1 else 1.4
                fang = phi + (finger - 1) * spread
            tip = (base[0] + flen * np.cos(fang), base[1] + flen * np.sin(fang))
            result.append((base, tip, frad))
        return result

    def _leg_fin(self, jp: np.ndarray, side: str
                 ) -> tuple[tuple[float, float], ...]:
        names = JOINT_NAMES
        hip = jp[names.index(f"hip_{side}")]
        knee = jp[names.index(f"knee_{side}")]
        ankle = jp[names.index(f"ankle_{side}")]
        direction = ankle - knee
        norm = np.hypot(direction[0], direction[1]) + 1e-9
        fin_tip = ankle + direction / norm * 17.0 + np.array(
            [0.0 if side == "L" else 0.0, 1.5])
        return (np.asarray(hip, dtype=np.float64),
                np.asarray(knee, dtype=np.float64),
                np.asarray(ankle, dtype=np.float64),
                np.asarray(fin_tip, dtype=np.float64))

    # -------------------------------------------------------------- per frame
    def render_frame(self, t: int, joints_px: np.ndarray
                     ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        h, w = self.height, self.width
        image, bg_flow = self.background(t)
        labels = np.full((h, w), LAYER_BACKGROUND, dtype=np.uint8)
        flow = bg_flow.copy()

        jp = joints_px[t]
        jp1 = joints_px[min(t + 1, self.num_frames - 1)]
        jmap = {name: jp[i] for i, name in enumerate(JOINT_NAMES)}
        jmap1 = {name: jp1[i] for i, name in enumerate(JOINT_NAMES)}
        delta = {name: jmap1[name] - jmap[name] for name in JOINT_NAMES}

        # --- particles behind the diver
        px_t, py_t = self.particle_positions(float(t))
        px_n, py_n = self.particle_positions(float(t + 1.0))
        pvx = px_n - px_t
        pvy = py_n - py_t
        for i in range(len(self.p_r)):
            if self.p_front[i]:
                continue
            color = (206.0 + self.p_tint[i], 229.0 + self.p_tint[i],
                     239.0 + self.p_tint[i])
            self._paint_disc(
                image, labels, flow, float(px_t[i]), float(py_t[i]),
                float(self.p_r[i]), color, LAYER_PARTICLE,
                np.array([pvx[i], pvy[i]]), soft=True,
                alpha=float(self.p_alpha[i]))

        suit = (26.0, 40.0, 56.0)
        suit_dark = (17.0, 28.0, 42.0)
        vest = (46.0, 74.0, 98.0)
        orange = (238.0, 150.0, 48.0)
        skin = (219.0, 171.0, 134.0)
        fin_color = (18.0, 26.0, 38.0)
        glass = (150.0, 212.0, 226.0)
        phase_idx = self._phase_of(t)
        tex0 = float(self.seed % 17) * 0.37

        # --- legs and fins (back layer of the diver body)
        for side in ("R", "L"):
            hip, knee, ankle, fin_tip = self._leg_fin(jp, side)
            hip1, knee1, ankle1, fin_tip1 = self._leg_fin(jp1, side)
            self._paint_capsule(image, labels, flow, hip, knee, 6.6, 5.3,
                                suit, LAYER_DIVER, delta[f"hip_{side}"],
                                delta[f"knee_{side}"], texture_phase=tex0 + 1)
            self._paint_capsule(image, labels, flow, knee, ankle, 5.1, 4.0,
                                suit, LAYER_DIVER, delta[f"knee_{side}"],
                                delta[f"ankle_{side}"], texture_phase=tex0 + 2)
            self._paint_capsule(image, labels, flow, ankle, fin_tip, 4.6, 1.3,
                                fin_color, LAYER_DIVER,
                                ankle1 - ankle, fin_tip1 - fin_tip,
                                shading="flat", texture_phase=tex0 + 3)

        # --- resting arm (image-left)
        for a, b, r0, r1, j0, j1 in (
            ("shoulder_R", "elbow_R", 5.3, 4.7, "shoulder_R", "elbow_R"),
            ("elbow_R", "wrist_R", 4.7, 3.9, "elbow_R", "wrist_R"),
        ):
            self._paint_capsule(image, labels, flow, tuple(jmap[a]), tuple(jmap[b]),
                                r0, r1, suit, LAYER_DIVER, delta[j0], delta[j1],
                                texture_phase=tex0 + 5)
            self._paint_capsule(image, labels, flow, tuple(jmap[a]), tuple(jmap[b]),
                                r0 * 0.36, r1 * 0.36, orange, LAYER_DIVER,
                                delta[j0], delta[j1], shading="flat")
        self._paint_disc(image, labels, flow, float(jmap["wrist_R"][0]),
                         float(jmap["wrist_R"][1]), 5.0, skin, LAYER_DIVER,
                         delta["wrist_R"], radial_shade=True)

        # --- torso + vest + shoulder stripe
        self._paint_capsule(image, labels, flow, tuple(jmap["pelvis"]),
                            tuple(jmap["neck"]), 12.0, 15.6, suit, LAYER_DIVER,
                            delta["pelvis"], delta["neck"],
                            texture_phase=tex0 + 7)
        self._paint_capsule(image, labels, flow, tuple(jmap["pelvis"]),
                            tuple(jmap["neck"]), 9.4, 12.4, vest, LAYER_DIVER,
                            delta["pelvis"], delta["neck"],
                            texture_phase=tex0 + 8, alpha=0.94)
        self._paint_capsule(image, labels, flow, tuple(jmap["shoulder_R"]),
                            tuple(jmap["shoulder_L"]), 2.7, 2.7, orange,
                            LAYER_DIVER, delta["shoulder_R"],
                            delta["shoulder_L"], shading="flat")
        # weight belt
        belt_a = jmap["pelvis"] + np.array([-11.0, -2.0])
        belt_b = jmap["pelvis"] + np.array([11.0, -2.0])
        belt_a1 = jmap1["pelvis"] + np.array([-11.0, -2.0])
        belt_b1 = jmap1["pelvis"] + np.array([11.0, -2.0])
        self._paint_capsule(image, labels, flow, tuple(belt_a), tuple(belt_b),
                            2.6, 2.6, suit_dark, LAYER_DIVER,
                            belt_a1 - belt_a, belt_b1 - belt_b, shading="flat")

        # --- head, hood, dive mask, regulator
        head = jmap["head"]
        self._paint_disc(image, labels, flow, float(head[0]), float(head[1]),
                         9.6, suit_dark, LAYER_DIVER, delta["head"],
                         radial_shade=True)
        mx, my = float(head[0]), float(head[1] - 1.6)
        self._paint_capsule(image, labels, flow, (mx - 6.4, my), (mx + 6.4, my),
                            4.4, 4.4, (10.0, 18.0, 28.0), LAYER_DIVER,
                            delta["head"], delta["head"], shading="flat")
        self._paint_capsule(image, labels, flow, (mx - 5.5, my), (mx + 5.5, my),
                            3.0, 3.0, glass, LAYER_DIVER,
                            delta["head"], delta["head"], shading="flat",
                            alpha=0.92)
        reg = (float(head[0]), float(head[1] + 5.6))
        self._paint_disc(image, labels, flow, reg[0], reg[1], 2.2,
                         (12.0, 20.0, 30.0), LAYER_DIVER, delta["head"])
        hose_q = tuple(jmap["chest"] + np.array([2.0, 2.0]))
        hose_q1 = tuple(jmap1["chest"] + np.array([2.0, 2.0]))
        self._paint_capsule(image, labels, flow, reg, hose_q, 1.5, 1.5,
                            (10.0, 16.0, 24.0), LAYER_DIVER,
                            delta["head"], np.asarray(hose_q1) - np.asarray(hose_q),
                            shading="flat")

        # --- active arm (image-right) drawn last so it overlaps the torso
        for a, b, r0, r1 in (
            ("shoulder_L", "elbow_L", 5.4, 4.7),
            ("elbow_L", "wrist_L", 4.7, 3.9),
        ):
            self._paint_capsule(image, labels, flow, tuple(jmap[a]), tuple(jmap[b]),
                                r0, r1, suit, LAYER_DIVER, delta[a], delta[b],
                                texture_phase=tex0 + 11)
            self._paint_capsule(image, labels, flow, tuple(jmap[a]), tuple(jmap[b]),
                                r0 * 0.34, r1 * 0.34, orange, LAYER_DIVER,
                                delta[a], delta[b], shading="flat")
        wrist = jmap["wrist_L"]
        self._paint_disc(image, labels, flow, float(wrist[0]), float(wrist[1]),
                         5.4, skin, LAYER_DIVER, delta["wrist_L"],
                         radial_shade=True)
        fingers = self._finger_endpoints(phase_idx, jp)
        fingers_next = self._finger_endpoints(phase_idx, jp1)
        for (base, tip, frad), (_, tip1, _) in zip(fingers, fingers_next):
            base1 = np.asarray(base) + delta["wrist_L"]
            self._paint_capsule(image, labels, flow, base, tip, frad, frad * 0.7,
                                (210.0, 162.0, 126.0), LAYER_DIVER,
                                base1 - np.asarray(base),
                                np.asarray(tip1) - np.asarray(tip),
                                shading="skin")

        # --- particles in front of the diver (the occlusion challenge)
        for i in range(len(self.p_r)):
            if not self.p_front[i]:
                continue
            color = (206.0 + self.p_tint[i], 229.0 + self.p_tint[i],
                     239.0 + self.p_tint[i])
            self._paint_disc(
                image, labels, flow, float(px_t[i]), float(py_t[i]),
                float(self.p_r[i]), color, LAYER_PARTICLE,
                np.array([pvx[i], pvy[i]]), soft=True,
                alpha=float(self.p_alpha[i]))

        frame_u8 = np.clip(np.round(image), 0.0, 255.0).astype(np.uint8)
        flow_u = flow.astype(np.float32)
        return frame_u8, labels.astype(np.uint8), flow_u

    def _phase_of(self, t: int) -> int:
        b = self.boundaries
        for k in range(5):
            if b[k] <= t < b[k + 1]:
                return k
        return 4

    # --------------------------------------------------------------- generate
    def generate(self) -> SequenceData:
        joints_px = self.joint_pixels()
        frames = np.empty((self.num_frames, self.height, self.width, 3),
                          dtype=np.uint8)
        labels = np.empty((self.num_frames, self.height, self.width),
                          dtype=np.uint8)
        flows = np.empty((self.num_frames, self.height, self.width, 2),
                          dtype=np.float32)
        for t in range(self.num_frames):
            frame, lab, flw = self.render_frame(t, joints_px)
            frames[t] = frame
            labels[t] = lab
            flows[t] = flw
        flow_true = flows[:-1].copy()

        b = self.boundaries
        phases = []
        for k, meta in enumerate(PHASE_META):
            phases.append({
                "phase_id": k,
                "name": meta["name"],
                "direction": meta["direction"],
                "activity": meta["activity"],
                "start_frame": b[k],
                "end_frame": b[k + 1] - 1,
                "boundary_start": b[k],
                "boundary_end": b[k + 1],
            })
        gesture_truth = {
            "generator": GENERATOR_VERSION,
            "seed": self.seed,
            "width": self.width,
            "height": self.height,
            "num_frames": self.num_frames,
            "boundaries": b,
            "switch_frames": b[1:-1],
            "phases": phases,
            "joint_names": list(JOINT_NAMES),
            "layer_ids": {"background": LAYER_BACKGROUND,
                         "particle": LAYER_PARTICLE,
                         "diver": LAYER_DIVER},
            "camera": {"fx": self.fx, "fy": self.fy,
                       "cx": self.cx, "cy": self.cy},
            "particle_count": int(len(self.p_r)),
        }
        return SequenceData(
            frames=frames,
            flow_true=flow_true,
            labels_true=labels,
            joints_true=joints_px.astype(np.float32),
            joint_names=list(JOINT_NAMES),
            gesture_truth=gesture_truth,
            camera={"fx": self.fx, "fy": self.fy, "cx": self.cx, "cy": self.cy},
            seed=self.seed,
        )


def generate_sequence(params: dict[str, Any]) -> SequenceData:
    """Build the fixed-seed sequence described by ``params``."""
    return SequenceGenerator(params).generate()
