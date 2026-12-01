"""Seeded step-wise latent generation and contour decoding.

The generator reconstructs a centre spine + half-width profile from the
circled stroke's original closed ring, then walks a seeded latent sequence
step by step.  Each latent step produces a frame-local offset whose magnitude
is scaled by the semantic control coefficients parsed from the instruction.
The deformed spine and width profile are decoded back into a closed ring.

Determinism contract: identical ``source_ring`` + ``seed`` + ``steps`` +
``coefficients`` always yields bit-identical points (a single
``numpy.random.Generator`` is used in a fixed call order; no wall clock or
global RNG is involved).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np

from . import geometry as geo

CURVATURE_JUMP_LIMIT_RAD = 0.9


@dataclass
class GenerationResult:
    points: np.ndarray  # Nx2 decoded closed ring (implicit closure)
    seed: int
    steps: int
    coefficients: dict[str, float]
    diagnostics: dict[str, Any]
    latent_sequence: list[list[float]]

    def to_record(self) -> dict[str, Any]:
        return {
            "points": self.points.tolist(),
            "n_points": int(len(self.points)),
            "seed": self.seed,
            "steps": self.steps,
            "coefficients": self.coefficients,
            "diagnostics": self.diagnostics,
            "latent_sequence": self.latent_sequence,
        }


def _build_ring(
    spine0: np.ndarray,
    half_width0: np.ndarray,
    ts: np.ndarray,
    disp_t: np.ndarray,
    disp_n: np.ndarray,
    lift_pt: float,
    width_scale: float,
    sharp_exponent: float,
) -> np.ndarray:
    """Decode spine displacement + width profile into a closed outline ring."""
    tangents0 = geo.central_tangents(spine0, closed=False)
    normals0 = np.column_stack([-tangents0[:, 1], tangents0[:, 0]])
    deformed = spine0 + tangents0 * disp_t[:, None] + normals0 * disp_n[:, None]

    lift_ramp = geo.smoothstep((ts - 0.70) / 0.30) ** 1.5
    deformed[:, 1] += float(lift_pt) * lift_ramp

    tangents = geo.central_tangents(deformed, closed=False)
    normals = np.column_stack([-tangents[:, 1], tangents[:, 0]])

    widths = np.maximum(half_width0 * float(width_scale), 0.0)
    if sharp_exponent and sharp_exponent > 0.0:
        terminal_zone = np.clip((1.0 - ts) / 0.30, 0.0, 1.0)
        widths = widths * (terminal_zone ** float(sharp_exponent))
    widths = np.maximum(widths, 0.0)

    left = deformed + normals * widths[:, None]
    right = deformed - normals * widths[:, None]
    # One ring: left chain tip->tip, then the right chain back excluding the
    # two duplicated tip vertices.  Topology guarantees closure.
    ring = np.vstack([left, right[-2:0:-1]]) if len(left) >= 3 else np.vstack([left, right[::-1]])
    return ring


def generate_contour(
    source_ring: Sequence[Sequence[float]] | np.ndarray,
    *,
    seed: int,
    steps: int,
    coefficients: dict[str, Any],
) -> GenerationResult:
    """Generate a new closed contour for one target stroke."""
    ring0 = geo.as_points(source_ring)
    seed = int(seed)
    steps = int(steps)
    if steps < 8:
        raise ValueError("steps must be >= 8")

    coeffs = {
        "width_scale": float(coefficients.get("width_scale", 1.0)),
        "curvature_scale": float(coefficients.get("curvature_scale", 1.0)),
        "direction_scale": float(coefficients.get("direction_scale", 1.0)),
        "latent_scale": float(coefficients.get("latent_scale", 1.0)),
        "tip_sharp_exponent": float(coefficients.get("tip_sharp_exponent", 0.0)),
        "tip_lift_pt": float(coefficients.get("tip_lift_pt", 0.0)),
    }

    coeffs["tip_sharp_exponent"] = min(max(coeffs["tip_sharp_exponent"], 0.0), 2.4)
    sharp_exp = coeffs["tip_sharp_exponent"]

    rng = np.random.default_rng(seed)
    k = steps + 1
    ts = np.linspace(0.0, 1.0, k)
    spine0, half_width0 = geo.recover_spine_and_width(ring0, k)
    x0, y0, x1, y1 = geo.bbox_of(ring0)
    bbox_scale = max(x1 - x0, y1 - y0, 1.0)
    lift_ramp = geo.smoothstep((ts - 0.70) / 0.30) ** 1.5

    # Step-wise latent variables: two frame channels per generation step
    # (tangent drift, normal bend).  A fresh seeded Generator is the only
    # source of randomness, so reruns are point-identical.
    latent = rng.uniform(-1.0, 1.0, size=(steps, 2))

    # Per-step offset scale (pt); each semantic slot coefficient scales the
    # corresponding channel's step offset.  The neutral (coefficient == 1)
    # walk is deliberately gentle so a tip-only edit does not drift the
    # stroke's width/curvature style.
    step_scale_t = 0.03 * bbox_scale * coeffs["direction_scale"] * coeffs["latent_scale"]
    step_scale_n = 0.03 * bbox_scale * coeffs["curvature_scale"] * coeffs["latent_scale"]

    signal_t = np.zeros(k)
    signal_n = np.zeros(k)
    for i in range(steps):
        signal_t[i + 1] = float(latent[i, 0]) * step_scale_t
        signal_n[i + 1] = float(latent[i, 1]) * step_scale_n

    window = 15 if steps >= 48 else (9 if steps >= 32 else 5)
    disp_t = geo.smooth_1d(signal_t, window=window)
    disp_n = geo.smooth_1d(signal_n, window=window)
    # Anchor both trajectory ends to the draft spine.
    disp_t[0] = disp_t[-1] = 0.0
    disp_n[0] = disp_n[-1] = 0.0

    # Broad coherent curvature arc driven by the curvature slot coefficient.
    arc_amp = 0.045 * bbox_scale * max(coeffs["curvature_scale"] - 1.0, 0.0)
    if arc_amp > 0.0:
        disp_n = disp_n + arc_amp * np.sin(np.pi * ts)

    def decode(dt: np.ndarray, dn: np.ndarray) -> np.ndarray:
        return _build_ring(
            spine0, half_width0, ts, dt, dn,
            coeffs["tip_lift_pt"], coeffs["width_scale"], sharp_exp,
        )

    def trajectory(dt: np.ndarray, dn: np.ndarray) -> np.ndarray:
        tangents0 = geo.central_tangents(spine0, closed=False)
        normals0 = np.column_stack([-tangents0[:, 1], tangents0[:, 0]])
        traj = spine0 + tangents0 * dt[:, None] + normals0 * dn[:, None]
        traj[:, 1] += coeffs["tip_lift_pt"] * lift_ramp
        return traj

    ring = decode(disp_t, disp_n)
    spine_jump = geo.curvature_jump_max(trajectory(disp_t, disp_n), closed=False)

    # Continuity enforcement on the decoded centre trajectory: smooth the
    # displacement field until the sample-to-sample turning jump is bounded.
    smoothing_passes = 0
    while spine_jump > CURVATURE_JUMP_LIMIT_RAD and smoothing_passes < 6:
        smoothing_passes += 1
        disp_t = geo.smooth_1d(disp_t, window=5)
        disp_n = geo.smooth_1d(disp_n, window=5)
        disp_t[0] = disp_t[-1] = 0.0
        disp_n[0] = disp_n[-1] = 0.0
        ring = decode(disp_t, disp_n)
        spine_jump = geo.curvature_jump_max(trajectory(disp_t, disp_n), closed=False)

    if not np.all(np.isfinite(ring)):
        raise RuntimeError("generated contour contains non-finite coordinates")

    # Ring-level jump is dominated by the intentional tip corner (a sharp tip
    # doubles the boundary back), so it is reported for transparency while the
    # continuity gate is evaluated on the smooth decoded spine.
    ring_jump = geo.curvature_jump_max(ring, closed=True)

    gx0, gy0, gx1, gy1 = geo.bbox_of(ring)
    diagnostics = {
        "closed": geo.ring_is_closed(ring),
        "closure_topology": "implicit-closed-ring",
        "n_points": int(len(ring)),
        "n_spine_samples": k,
        "curvature_continuous": bool(spine_jump <= CURVATURE_JUMP_LIMIT_RAD),
        "curvature_metric": "max cyclic frame-to-frame turning jump of decoded centre spine",
        "curvature_jump_limit_rad": CURVATURE_JUMP_LIMIT_RAD,
        "spine_max_turn_jump_rad": round(spine_jump, 6),
        "ring_max_turn_jump_rad_incl_tip_corner": round(ring_jump, 6),
        "smoothing_passes": smoothing_passes,
        "generated_bbox_pt": [round(gx0, 4), round(gy0, 4), round(gx1, 4), round(gy1, 4)],
        "source_bbox_pt": [round(v, 4) for v in (x0, y0, x1, y1)],
        "bbox_scale_pt": round(bbox_scale, 4),
        "step_offset_scales_pt": {
            "tangent_channel": round(step_scale_t, 4),
            "normal_channel": round(step_scale_n, 4),
            "curvature_arc_amplitude": round(arc_amp, 4),
        },
    }

    return GenerationResult(
        points=ring,
        seed=seed,
        steps=steps,
        coefficients=coeffs,
        diagnostics=diagnostics,
        latent_sequence=latent.tolist(),
    )
