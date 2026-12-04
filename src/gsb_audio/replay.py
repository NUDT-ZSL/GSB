"""Deterministic replay and frame-by-frame render comparison."""
from __future__ import annotations

from typing import Any

import numpy as np

from .config import RenderConfig
from .panning import RenderResult, render_route
from .scene import Scene, build_scene


def render_scene(scene: Scene, config: RenderConfig) -> RenderResult:
    """Render every source object along the scene head track."""
    return render_route(
        head_pos=scene.track.head_pos,
        yaw_deg=scene.track.yaw_deg,
        pitch_deg=scene.track.pitch_deg,
        source_pos=scene.source_pos,
        emission=scene.emission,
        display_yaw_deg=scene.display_yaw_deg,
        config=config,
    )


def replay_from_sample(sample_dir: str, params: dict[str, Any], config: RenderConfig) -> tuple[Scene, RenderResult]:
    """Freshly reload the sample and recompute the route render (replay pass)."""
    scene = build_scene(sample_dir, params)
    return scene, render_scene(scene, config)


def compare_renders(
    realtime: RenderResult,
    replay: RenderResult,
    config: RenderConfig,
    leg: list[str] | None = None,
) -> dict[str, Any]:
    """Compare two renders frame by frame under gain/angle tolerances."""
    az_diff = np.abs(realtime.az_deg - replay.az_deg)
    el_diff = np.abs(realtime.el_deg - replay.el_deg)
    gain_diff = np.abs(realtime.gains - replay.gains)
    raw_gain_diff = np.abs(realtime.gains_raw - replay.gains_raw)

    max_az = float(az_diff.max())
    max_el = float(el_diff.max())
    max_angle = max(max_az, max_el)
    max_gain = float(gain_diff.max())
    max_raw_gain = float(raw_gain_diff.max())

    angle_bad = az_diff > config.angle_tol_deg
    el_bad = el_diff > config.angle_tol_deg
    gain_bad = gain_diff > config.gain_tol_abs
    frame_bad = angle_bad.any(axis=1) | el_bad.any(axis=1) | gain_bad.any(axis=(1, 2))
    bad_frames = np.where(frame_bad)[0]

    first_mismatch: dict[str, Any] | None = None
    if bad_frames.size:
        f = int(bad_frames[0])
        s_az = int(np.argmax(az_diff[f]))
        s_el = int(np.argmax(el_diff[f]))
        g_pos = np.unravel_index(int(np.argmax(gain_diff[f])), gain_diff[f].shape)
        first_mismatch = {
            "frame": f,
            "t_s": float(f * 0.1),
            "max_az_diff_deg": float(az_diff[f].max()),
            "max_el_diff_deg": float(el_diff[f].max()),
                "max_gain_diff": float(gain_diff[f].max()),
            "az_source_index": s_az,
            "el_source_index": s_el,
            "gain_source_index": int(g_pos[0]),
            "channel": int(g_pos[1]),
            "angle_tol_deg": config.angle_tol_deg,
            "gain_tol_abs": config.gain_tol_abs,
        }

    leg_stats: dict[str, Any] = {}
    if leg is not None:
        for leg_name in ("outbound", "return"):
            mask = np.asarray([l == leg_name for l in leg], dtype=bool)
            if not mask.any():
                continue
            leg_bad = frame_bad[mask]
            leg_stats[leg_name] = {
                "frame_count": int(mask.sum()),
                "mismatch_frame_count": int(leg_bad.sum()),
                "max_angle_diff_deg": float(max(az_diff[mask].max(), el_diff[mask].max())),
                "max_gain_diff": float(gain_diff[mask].max()),
                "consistent": bool(not leg_bad.any()),
            }

    consistent = bool(bad_frames.size == 0 and max_angle <= config.angle_tol_deg and max_gain <= config.gain_tol_abs)
    return {
        "consistent": consistent,
        "frame_count": int(realtime.az_deg.shape[0]),
        "source_count": int(realtime.az_deg.shape[1]),
        "channel_count": int(realtime.gains.shape[2]),
        "tolerances": {
            "angle_tol_deg": config.angle_tol_deg,
            "gain_tol_abs": config.gain_tol_abs,
        },
        "max_az_diff_deg": max_az,
        "max_el_diff_deg": max_el,
        "max_angle_diff_deg": max_angle,
        "max_gain_diff": max_gain,
        "max_raw_gain_diff": max_raw_gain,
        "mismatch_frame_count": int(bad_frames.size),
        "first_mismatch": first_mismatch,
        "first_inconsistent_time_s": first_mismatch["t_s"] if first_mismatch else None,
        "leg_stats": leg_stats,
        "comparison": "realtime_render_vs_fresh_replay_same_route",
    }


def compare_snapshot_arrays(
    current: RenderResult,
    snapshot_arrays: dict[str, np.ndarray],
    config: RenderConfig,
) -> dict[str, Any]:
    """Compare a freshly recomputed render against arrays stored in a snapshot."""
    checks: dict[str, Any] = {}
    ok = True
    for key, current_arr in (
        ("az_deg", current.az_deg),
        ("el_deg", current.el_deg),
        ("gains", current.gains),
        ("gains_raw", current.gains_raw),
        ("energy_norm", current.energy_norm),
    ):
        stored = snapshot_arrays.get(key)
        if stored is None:
            checks[key] = {"present": False}
            continue
        diff = np.abs(current_arr - stored)
        tol = config.gain_tol_abs if key.startswith("gains") or key == "energy_norm" else config.angle_tol_deg
        within = bool(diff.max() <= tol)
        checks[key] = {
            "present": True,
            "max_abs_diff": float(diff.max()),
            "tolerance": tol,
            "within_tolerance": within,
        }
        ok = ok and within
    return {"snapshot_reproduction_consistent": ok, "checks": checks}
