"""Fixed-seed generator for the robot motion-blur sample bundle.

Writes the complete input contract (joint trajectory, camera matrices, depth,
normals, per-frame colour, per-frame angular speed/exposure, analytic expected
flow/path and the cone-weighted analytic truth blur) plus an ordered baseline
manifest used by the ordering validation and incremental store.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from . import (
    DEFAULT_ANGULAR_SPEED,
    DEFAULT_EXPOSURE,
    DEFAULT_TRUTH_SUBSAMPLES,
    FRAME_DT,
    HEIGHT,
    MASTER_SEED,
    N_FRAMES,
    TOOL,
    VERSION,
    WIDTH,
)
from .config import RunConfig
from .errors import AngularSpeedError, ConfigError
from .geometry import camera_for_view
from .scene import (
    JOINT_AXIS,
    JOINT_ORIGIN,
    LINK_HALF_WIDTH,
    LINK_LENGTH,
    RobotSceneRenderer,
    build_trajectory,
    compute_analytic_fields,
    render_truth_blur,
)

SAMPLE_SCHEMA = "robotblur-sample/v1"
BASELINE_SCHEMA = "robotblur-baseline/v1"

REQUIRED_FILES = (
    "manifest.json",
    "baseline.json",
    "camera.npz",
    "joint_trajectory.npz",
    "color.npy",
    "depth.npy",
    "normals.npy",
    "dynamic_mask.npy",
    "flow_expected.npy",
    "path_expected.npy",
    "truth_blur.npy",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_generation_params(seed: int, angular_speed: float, exposure: float,
                               view: str, frame_dt: float) -> None:
    if not isinstance(seed, (int, np.integer)) or int(seed) < 0:
        raise ConfigError("seed must be a non-negative integer",
                         details={"field": "seed", "value": seed})
    speed = float(angular_speed)
    if not np.isfinite(speed) or speed <= 0.0:
        raise AngularSpeedError(
            f"angular_speed must be positive finite rad/s, got {angular_speed!r}",
            details={"field": "angular_speed", "value": angular_speed, "min": ">0"},
        )
    RunConfig(exposure=float(exposure)).validate(frame_dt=frame_dt)
    if view not in ("front", "side", "high"):
        raise ConfigError(f"unknown camera view {view!r}",
                          details={"field": "view", "value": view,
                                   "choices": ["front", "side", "high"]})


def generate_bundle(samples_dir: str | Path,
                   seed: int = MASTER_SEED,
                   view: str = "front",
                   angular_speed: float = DEFAULT_ANGULAR_SPEED,
                   exposure: float = DEFAULT_EXPOSURE,
                   truth_subsamples: int = DEFAULT_TRUTH_SUBSAMPLES,
                   frame_dt: float = FRAME_DT,
                   n_frames: int = N_FRAMES) -> dict[str, Any]:
    """Generate a deterministic sample bundle into ``samples_dir``."""
    _validate_generation_params(seed, angular_speed, exposure, view, frame_dt)
    out = Path(samples_dir)
    out.mkdir(parents=True, exist_ok=True)

    times, theta, omega = build_trajectory(angular_speed, n_frames, frame_dt)
    rotation0, translation0 = camera_for_view(view)
    rotations = np.broadcast_to(rotation0, (n_frames, 3, 3)).copy()
    translations = np.broadcast_to(translation0, (n_frames, 3)).copy()
    eyes = np.stack([-rotation0.T @ translation0] * n_frames, axis=0)

    renderer = RobotSceneRenderer(width=WIDTH, height=HEIGHT, seed=int(seed))

    colors = np.zeros((n_frames, HEIGHT, WIDTH, 3), dtype=np.uint8)
    depths = np.zeros((n_frames, HEIGHT, WIDTH), dtype=np.float32)
    normals = np.zeros((n_frames, HEIGHT, WIDTH, 3), dtype=np.float32)
    dynamic = np.zeros((n_frames, HEIGHT, WIDTH), dtype=bool)
    link_world = np.full((n_frames, HEIGHT, WIDTH, 3), np.nan, dtype=np.float64)

    for f in range(n_frames):
        frame = renderer.render(theta[f], rotations[f], translations[f])
        colors[f] = frame.color
        depths[f] = frame.depth
        normals[f] = frame.normals
        dynamic[f] = frame.dynamic
        link_world[f] = frame.link_world

    flow_expected, path_expected = compute_analytic_fields(
        renderer, times, theta, omega, rotations, translations,
        exposure=float(exposure), keyframe_link_world=link_world,
        keyframe_dynamic=dynamic,
    )
    truth_blur = render_truth_blur(
        renderer, times, theta, omega, rotations, translations,
        exposure=float(exposure), subsamples=int(truth_subsamples),
    )
    exposures = np.full(n_frames, float(exposure), dtype=np.float64)

    np.save(out / "color.npy", colors)
    np.save(out / "depth.npy", depths)
    np.save(out / "normals.npy", normals)
    np.save(out / "dynamic_mask.npy", dynamic)
    np.save(out / "flow_expected.npy", flow_expected.astype(np.float64))
    np.save(out / "path_expected.npy", path_expected.astype(np.float64))
    np.save(out / "truth_blur.npy", truth_blur)
    np.savez(
        out / "camera.npz",
        k=renderer.k_matrix,
        rotation=rotations,
        translation=translations,
        eye=eyes,
    )
    np.savez(
        out / "joint_trajectory.npz",
        t=times,
        theta=theta,
        omega=omega,
        exposure=exposures,
        joint_origin=JOINT_ORIGIN,
        joint_axis=JOINT_AXIS,
        link_length=LINK_LENGTH,
        link_half_width=LINK_HALF_WIDTH,
        boundary_y=0.60,
        board_z=6.0,
    )

    frame_records = []
    for f in range(n_frames):
        frame_records.append({
            "frame": int(f),
            "t_frame": float(times[f]),
            "theta_rad": float(theta[f]),
            "omega_rad_s": float(omega[f]),
            "exposure_s": float(exposure),
            "color_sha256": sha256_bytes(colors[f].tobytes()),
        })
    baseline = {
        "schema": BASELINE_SCHEMA,
        "seed": int(seed),
        "order_key": "t_frame",
        "frame_order": list(range(n_frames)),
        "frames": frame_records,
    }
    (out / "baseline.json").write_text(
        json.dumps(baseline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    artifacts = {name: sha256_file(out / name)
                 for name in REQUIRED_FILES if (out / name).exists()}
    manifest = {
        "schema": SAMPLE_SCHEMA,
        "tool": TOOL,
        "tool_version": VERSION,
        "seed": int(seed),
        "camera_view": view,
        "angular_speed_rad_s": float(angular_speed),
        "exposure_s": float(exposure),
        "truth_subsamples": int(truth_subsamples),
        "frame_dt_s": float(frame_dt),
        "n_frames": int(n_frames),
        "width": WIDTH,
        "height": HEIGHT,
        "fx": float(renderer.k_matrix[0, 0]),
        "fy": float(renderer.k_matrix[1, 1]),
        "files": sorted(REQUIRED_FILES),
        "artifact_sha256": artifacts,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    return manifest


def main_generate(argv: list[str] | None = None) -> int:
    """Small helper used by tests/tooling; CLI wiring lives in ``cli.py``."""
    import argparse

    parser = argparse.ArgumentParser(prog="robotblur generate")
    parser.add_argument("--samples-dir", default="samples")
    parser.add_argument("--seed", type=int, default=MASTER_SEED)
    parser.add_argument("--view", default="front", choices=["front", "side", "high"])
    parser.add_argument("--angular-speed", type=float, default=DEFAULT_ANGULAR_SPEED)
    parser.add_argument("--exposure", type=float, default=DEFAULT_EXPOSURE)
    args = parser.parse_args(argv)
    manifest = generate_bundle(
        args.samples_dir, seed=args.seed, view=args.view,
        angular_speed=args.angular_speed, exposure=args.exposure)
    print(f"generated {manifest['n_frames']} frames seed={args.seed} "
          f"view={args.view} -> {args.samples_dir}")
    return 0


# Re-exported for CLI error handling consistency.
__all__ = [
    "REQUIRED_FILES",
    "SAMPLE_SCHEMA",
    "BASELINE_SCHEMA",
    "generate_bundle",
    "sha256_file",
    "sha256_bytes",
]
