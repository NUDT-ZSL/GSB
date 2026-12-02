"""Deterministic synthetic buoy observation generator.

Every rendered frame is a pure function of ``(seed, scenario, frame_index)``.
The scene is drawn in an ideal undistorted plane, warped through the configured
Brown-Conrady lens, then degraded by sun glare, rain/fog and sensor noise.
Truth poses, calibration, glare masks and both ideal/distorted fiducial
coordinates are written alongside the frames.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .geometry import distort_points

DEFAULT_WIDTH = 640
DEFAULT_HEIGHT = 480
DEFAULT_FRAMES = 36
DEFAULT_FPS = 2.0
SCENARIOS = ("stable", "oscillating", "tilt_increasing", "yaw_wrap", "mixed", "storm")

# Fiducial layout (ideal image offsets from the body centre).  Intensity coding
# makes marker identities observable after denoising, even when some targets
# are temporarily hidden.  The centroid is exactly (0, 0), so the mean of a
# fully visible constellation is the body centre.
FEATURE_LAYOUT = [
    {"id": 0, "name": "bow", "dx": 0.0, "dy": -72.0, "radius": 6.4, "intensity": 255},
    {"id": 1, "name": "port_outer", "dx": -42.0, "dy": 18.0, "radius": 5.0, "intensity": 235},
    {"id": 2, "name": "starboard_outer", "dx": 42.0, "dy": 14.0, "radius": 4.7, "intensity": 215},
    {"id": 3, "name": "port_inner", "dx": -10.0, "dy": 28.0, "radius": 4.3, "intensity": 195},
    {"id": 4, "name": "starboard_inner", "dx": 10.0, "dy": 12.0, "radius": 3.9, "intensity": 175},
]

ATTITUDE_MODEL = {
    "rotation_deg": "roll_deg + yaw_deg",
    "line_intercept_base_px": 132.0,
    "line_pitch_gain": 0.20,
    "body_center_base_px": [320.0, 252.0],
    "body_pitch_gain": 1.0,
    "feature_centroid_px": [0.0, 0.0],
    "notes": "水平参考线角=横摇；浮标特征轴-参考线角=艏向；浮标中心相对参考线位移=纵摇",
}

CALIBRATION_GRID_FRACTIONS = [
    (0.08, 0.12),
    (0.50, 0.10),
    (0.92, 0.14),
    (0.10, 0.50),
    (0.50, 0.50),
    (0.90, 0.52),
    (0.12, 0.88),
    (0.50, 0.90),
    (0.88, 0.86),
]


def _round(value: float, digits: int = 6) -> float:
    return float(round(float(value), digits))


def _wrap_deg(value: float) -> float:
    return float((value + 180.0) % 360.0 - 180.0)


def _smoothstep(x: np.ndarray | float, edge0: float, edge1: float) -> np.ndarray:
    x_arr = np.asarray(x, dtype=np.float64)
    t = np.clip((x_arr - edge0) / (edge1 - edge0), 0.0, 1.0)
    result = t * t * (3.0 - 2.0 * t)
    return result


def _pose_sequence(scenario: str, frames: int, fps: float, seed: int) -> list[dict[str, float]]:
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}; choose from {SCENARIOS}")
    t = np.arange(frames, dtype=np.float64) / fps
    duration = max((frames - 1) / fps, 1.0)
    phase = np.asarray(t, dtype=np.float64)

    if scenario == "stable":
        roll = 0.9 * np.sin(2 * np.pi * phase / 7.0 + 0.2) + 0.15
        pitch = 0.55 * np.sin(2 * np.pi * phase / 6.0 + 0.6) - 0.2
        yaw = 180.0 + 9.0 * np.sin(2 * np.pi * phase / 11.0) + (seed % 7 - 3) * 0.2
    elif scenario == "oscillating":
        roll = 5.6 * np.sin(2 * np.pi * phase / 4.0 + 0.15) + 0.4
        pitch = 2.5 * np.sin(2 * np.pi * phase / 6.0 + 0.7)
        yaw = 180.0 + 16.0 * np.sin(2 * np.pi * phase / 9.0)
    elif scenario == "tilt_increasing":
        progress = np.clip(phase / duration, 0.0, 1.0)
        roll = 2.0 + 11.2 * progress + 1.1 * np.sin(2 * np.pi * phase / 6.0)
        pitch = 1.5 + 5.2 * progress + 0.7 * np.sin(2 * np.pi * phase / 5.0)
        yaw = 180.0 + 12.0 * np.sin(2 * np.pi * phase / 13.0)
    elif scenario == "yaw_wrap":
        roll = 2.6 * np.sin(2 * np.pi * phase / 5.5) + 0.4
        pitch = 1.1 * np.sin(2 * np.pi * phase / 7.0)
        yaw_unwrapped = 177.0 + 16.0 * np.sin(2 * np.pi * phase / max(duration, 1.0))
        return [
            {
                "roll_deg": _round(roll[i], 3),
                "pitch_deg": _round(pitch[i], 3),
                "yaw_deg": _round(_wrap_deg(yaw_unwrapped[i]), 3),
                "yaw_unwrapped_deg": _round(yaw_unwrapped[i], 3),
            }
            for i in range(frames)
        ]
    elif scenario == "storm":
        roll = 4.1 * np.sin(2 * np.pi * phase / 4.5 + 0.3) + 3.4
        pitch = 2.2 * np.sin(2 * np.pi * phase / 5.5 + 0.2) + 1.8
        yaw = 180.0 + 18.0 * np.sin(2 * np.pi * phase / 8.5)
    else:  # mixed
        oscillation_gate = _smoothstep(phase, 3.5, 7.0)
        tilt_ramp = np.clip((phase - 9.0) / max(duration - 9.0, 1.0), 0.0, 1.0)
        slope = 13.5 * tilt_ramp * tilt_ramp
        roll = 1.1 * np.sin(2 * np.pi * phase / 7.0 + 0.2) + 4.6 * oscillation_gate * np.sin(
            2 * np.pi * phase / 4.3
        ) + slope
        pitch = 0.5 * np.sin(2 * np.pi * phase / 6.0 + 0.5) + 2.3 * oscillation_gate * np.sin(
            2 * np.pi * phase / 5.0 + 0.3
        ) + 0.42 * slope
        yaw = 180.0 + 15.0 * np.sin(2 * np.pi * phase / 14.0)

    return [
        {
            "roll_deg": _round(roll[i], 3),
            "pitch_deg": _round(pitch[i], 3),
            "yaw_deg": _round(_wrap_deg(yaw[i]), 3),
            "yaw_unwrapped_deg": _round(yaw[i], 3),
        }
        for i in range(frames)
    ]


def _environment_sequence(scenario: str, frames: int, fps: float, seed: int) -> list[dict[str, Any]]:
    t = np.arange(frames) / fps
    heavy: list[int] = []
    partial: list[int] = []
    if scenario == "mixed":
        heavy = [9, 10, 21, 22, 24, 27]
        partial = [28, 30, 32]
    elif scenario == "storm":
        heavy = list(range(4, frames, 5))
        partial = list(range(2, frames, 5))
    elif scenario == "oscillating":
        heavy = [8, 20, 30]
        partial = [7, 19, 29]
    elif scenario == "tilt_increasing":
        heavy = [5, 17, 29]
        partial = [6, 18, 30]
    elif scenario == "yaw_wrap":
        heavy = [4, 16, 28]
        partial = [5, 17, 29]
    elif scenario == "stable":
        heavy = [4, 15, 26]
        partial = [3, 14, 25]

    rr = np.random.default_rng(seed * 7919 + 17)
    result = []
    for i in range(frames):
        fog = 0.12 + 0.05 * (0.5 + 0.5 * np.sin(2 * np.pi * t[i] / 11.0 + 0.7)) + rr.uniform(0.0, 0.025)
        rain = 0.06 + 0.08 * (0.5 + 0.5 * np.sin(2 * np.pi * t[i] / 7.3 + 0.2)) + rr.uniform(0.0, 0.03)
        if i in heavy:
            fog += rr.uniform(0.28, 0.38)
            rain += rr.uniform(0.24, 0.40)
        elif i in partial:
            fog += rr.uniform(0.10, 0.18)
            rain += rr.uniform(0.08, 0.15)
        if scenario == "storm":
            fog += 0.08
            rain += 0.08

        result.append(
            {
                "fog": _round(min(fog, 0.68), 4),
                "rain": _round(min(rain, 0.72), 4),
                "glare_mode": "occlude" if i in heavy else ("partial" if i in partial else "ambient"),
                "glare_strength": _round(0.95 if i in heavy else (0.72 if i in partial else 0.45), 3),
                "glare_phase": _round(float(t[i]), 3),
            }
        )
    return result


def _rotate_offsets(offsets: np.ndarray, theta_rad: float) -> np.ndarray:
    c = math.cos(theta_rad)
    s = math.sin(theta_rad)
    rotation = np.array([[c, -s], [s, c]], dtype=np.float64)
    return offsets @ rotation.T


def _line_y_at(x: float, roll_deg: float, pitch_deg: float, model: dict[str, Any], fy: float) -> float:
    return (
        model["line_intercept_base_px"]
        + model["line_pitch_gain"] * fy * math.tan(math.radians(pitch_deg))
        + math.tan(math.radians(roll_deg)) * (x - model["body_center_base_px"][0])
    )


def _truth_geometry(
    pose: dict[str, float],
    calibration: dict[str, float],
    model: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, dict[str, float]]:
    fx = calibration["fx"]
    fy = calibration["fy"]
    roll = pose["roll_deg"]
    pitch = pose["pitch_deg"]
    theta = math.radians(roll + pose["yaw_deg"])
    pitch_tan = math.tan(math.radians(pitch))
    body_center = np.array(
        [
            model["body_center_base_px"][0],
            model["body_center_base_px"][1] + model["body_pitch_gain"] * fy * pitch_tan,
        ],
        dtype=np.float64,
    )
    offsets = np.array([[item["dx"], item["dy"]] for item in FEATURE_LAYOUT], dtype=np.float64)
    features = body_center + _rotate_offsets(offsets, theta)
    distorted = distort_points(features, calibration)
    line_at_center = _line_y_at(body_center[0], roll, pitch, model, fy)
    info = {
        "line_y_at_center_px": _round(line_at_center, 6),
        "line_slope": _round(math.tan(math.radians(roll)), 8),
        "body_center_x_px": _round(body_center[0], 6),
        "body_center_y_px": _round(body_center[1], 6),
        "feature_axis_deg": _round(roll + pose["yaw_deg"], 6),
        "focal_length_px": _round(fx, 6),
    }
    return features, distorted, info


def _draw_rotated_line(
    draw: ImageDraw.ImageDraw,
    center: np.ndarray,
    offsets: list[tuple[float, float]],
    theta: float,
    *,
    fill: int,
    width: int,
    scale: int,
) -> None:
    rotated = _rotate_offsets(np.asarray(offsets, dtype=np.float64), theta)
    pts = [(float(center[0] + p[0]) * scale, float(center[1] + p[1]) * scale) for p in rotated]
    draw.line(pts, fill=fill, width=max(1, int(width * scale)), joint="curve")


def _draw_polygon(
    draw: ImageDraw.ImageDraw,
    center: np.ndarray,
    offsets: list[tuple[float, float]],
    theta: float,
    *,
    fill: int,
    outline: int | None = None,
    width: int = 1,
    scale: int,
) -> None:
    rotated = _rotate_offsets(np.asarray(offsets, dtype=np.float64), theta)
    pts = [(float(center[0] + p[0]) * scale, float(center[1] + p[1]) * scale) for p in rotated]
    draw.polygon(pts, fill=fill, outline=outline, width=max(1, int(width * scale)))


def _render_ideal_scene(
    width: int,
    height: int,
    pose: dict[str, float],
    calibration: dict[str, float],
    model: dict[str, Any],
    *,
    scale: int = 2,
    seed: int = 0,
    frame_index: int = 0,
) -> tuple[np.ndarray, np.ndarray]:
    """Render the ideal (undistorted) grayscale scene at ``scale`` resolution."""

    sh, sw = height * scale, width * scale
    yy, xx = np.mgrid[0:sh, 0:sw].astype(np.float64)
    x = xx / scale
    y = yy / scale

    roll = pose["roll_deg"]
    pitch = pose["pitch_deg"]
    line_y = _line_y_at(x, roll, pitch, model, calibration["fy"])
    sky_mask = y <= line_y
    cloud = (
        13.0 * np.sin(0.018 * x + 0.7 + 0.04 * seed)
        + 8.0 * np.sin(0.041 * x + 1.2)
        + 5.0 * np.cos(0.009 * y + 0.2 * seed)
    )
    sky = 154.0 + 34.0 * (1.0 - y / max(line_y.mean(), 1.0)) + cloud
    wave = (
        18.0 * np.sin(0.045 * x + 0.10 * y + 0.03 * frame_index)
        + 10.0 * np.sin(0.13 * x - 0.20 * y + 1.1)
        + 7.0 * np.cos(0.022 * x - 0.30 * y)
    )
    sea = 76.0 + 20.0 * (y - line_y) / max(height - line_y.mean(), 1.0) + wave
    sky = np.where(sky_mask, sky, sea)
    high_frequency = 3.5 * np.sin(0.55 * x + 0.42 * y + frame_index * 0.17)
    base = sky + high_frequency
    ideal = np.clip(base, 0, 255).astype(np.uint8)

    image = Image.fromarray(ideal, mode="L")
    draw = ImageDraw.Draw(image)

    # Reference line: a bright band with a dark lower edge.  It is deliberately
    # high-contrast so the line can be recovered under partial glare.
    line_center = model["body_center_base_px"][0]
    line_points = []
    for x0 in (-20.0, width + 20.0):
        y0 = (
            model["line_intercept_base_px"]
            + model["line_pitch_gain"] * calibration["fy"] * math.tan(math.radians(pitch))
            + math.tan(math.radians(roll)) * (x0 - line_center)
        )
        line_points.append((x0 * scale, y0 * scale))
    draw.line(line_points, fill=238, width=max(2, 4 * scale))
    draw.line(
        [(line_points[0][0], line_points[0][1] + 3 * scale), (line_points[1][0], line_points[1][1] + 3 * scale)],
        fill=18,
        width=max(1, scale),
    )

    theta = math.radians(roll + pose["yaw_deg"])
    body_center = np.array(
        [
            model["body_center_base_px"][0],
            model["body_center_base_px"][1] + model["body_pitch_gain"] * calibration["fy"] * math.tan(math.radians(pitch)),
        ],
        dtype=np.float64,
    )

    # Hull, deck and mast.  The marker arms rotate with the same buoy heading
    # observable used by the tracker.
    _draw_polygon(
        draw,
        body_center,
        [(-52, 17), (52, 17), (43, 66), (-43, 66)],
        theta,
        fill=42,
        outline=18,
        width=2,
        scale=scale,
    )
    _draw_polygon(
        draw,
        body_center,
        [(-65, 10), (65, 10), (54, 18), (-54, 18)],
        theta,
        fill=88,
        outline=20,
        width=2,
        scale=scale,
    )
    _draw_rotated_line(
        draw,
        body_center,
        [(0, 10), (0, -47)],
        theta,
        fill=24,
        width=4,
        scale=scale,
    )
    _draw_rotated_line(
        draw,
        body_center,
        [(-26, -42), (26, -42)],
        theta,
        fill=48,
        width=3,
        scale=scale,
    )
    _draw_rotated_line(
        draw,
        body_center,
        [(0, -46), (0, -77)],
        theta,
        fill=15,
        width=2,
        scale=scale,
    )

    # Dark halo plus intensity-coded bright target.  The halo creates a
    # strong edge-preserving local contrast cue for blob detection.
    offsets = _rotate_offsets(
        np.array([[item["dx"], item["dy"]] for item in FEATURE_LAYOUT], dtype=np.float64),
        theta,
    )
    for item, offset in zip(FEATURE_LAYOUT, offsets):
        cx = (body_center[0] + offset[0]) * scale
        cy = (body_center[1] + offset[1]) * scale
        halo_r = (item["radius"] + 2.2) * scale
        mark_r = item["radius"] * scale
        draw.ellipse((cx - halo_r, cy - halo_r, cx + halo_r, cy + halo_r), fill=12)
        draw.ellipse((cx - mark_r, cy - mark_r, cx + mark_r, cy + mark_r), fill=item["intensity"])

    return np.asarray(image, dtype=np.uint8)


def _glare_fields(
    width: int,
    height: int,
    pose: dict[str, float],
    calibration: dict[str, float],
    model: dict[str, Any],
    environment: dict[str, Any],
    seed: int,
    frame_index: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Return raw-frame glare intensity and mask."""

    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
    mode = environment["glare_mode"]
    strength = environment["glare_strength"]
    body = np.array(
        [
            model["body_center_base_px"][0],
            model["body_center_base_px"][1] + model["body_pitch_gain"] * calibration["fy"] * math.tan(math.radians(pose["pitch_deg"])),
        ]
    )
    t = environment["glare_phase"]
    glare = np.zeros((height, width), dtype=np.float64)
    # A broad reflected sunlight band always present somewhere over the water.
    ambient_x = width * 0.25 + width * 0.42 * (0.5 + 0.5 * math.sin(2 * np.pi * t / 9.0 + seed * 0.13))
    ambient_y = model["line_intercept_base_px"] + 55 + 22 * math.sin(2 * np.pi * t / 7.0)
    glare += 52.0 * np.exp(
        -((xx - ambient_x) ** 2 / (2 * 38.0**2) + (yy - ambient_y) ** 2 / (2 * 18.0**2))
    )
    glare += 20.0 * np.exp(-((yy - ambient_y - 13 * np.sin(xx / 31 + t)) ** 2) / (2 * 6.0**2))

    if mode in {"occlude", "partial"}:
        sx = 63.0 if mode == "occlude" else 24.0
        sy = 72.0 if mode == "occlude" else 24.0
        cx = body[0] + (11 if frame_index % 2 else -13)
        cy = body[1] - 6
        glare += strength * 135.0 * np.exp(
            -((xx - cx) ** 2 / (2 * sx**2) + (yy - cy) ** 2 / (2 * sy**2))
        )
        # Add a narrow hot core to produce saturated pixels and a clear mask.
        glare += strength * 65.0 * np.exp(
            -((xx - cx) ** 2 / (2 * (sx * 0.55) ** 2) + (yy - cy) ** 2 / (2 * (sy * 0.45) ** 2))
        )
    elif mode == "ambient":
        glare += strength * 24.0 * np.exp(
            -((xx - ambient_x) ** 2 / (2 * 22.0**2) + (yy - ambient_y) ** 2 / (2 * 10.0**2))
        )

    mask_threshold = 68.0 if mode != "ambient" else 82.0
    mask = (glare >= mask_threshold).astype(np.uint8) * 255
    return glare, mask


def _apply_environment(
    raw: np.ndarray,
    glare: np.ndarray,
    environment: dict[str, Any],
    *,
    seed: int,
    frame_index: int,
) -> np.ndarray:
    img = raw.astype(np.float64)
    fog = float(environment["fog"])
    rain = float(environment["rain"])

    haze = 116.0 + 8.0 * math.sin(frame_index * 0.31 + seed * 0.01)
    img = img * (1.0 - 0.58 * fog) + haze * (0.58 * fog)
    img = (img - 128.0) * (1.0 - 0.30 * fog) + 128.0
    img = img + glare

    # Diagonal rain streaks, deterministic for this frame.  They are thin and
    # mostly removed by the edge-preserving filter, but dense bursts remain
    # visible evidence in the raw frame.
    rng = np.random.default_rng(seed * 1000003 + frame_index * 7919 + 31)
    rain_image = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), mode="L")
    draw = ImageDraw.Draw(rain_image)
    streak_count = int(14 + 110 * rain)
    for _ in range(streak_count):
        x0 = rng.uniform(-20, raw.shape[1] + 20)
        y0 = rng.uniform(-20, raw.shape[0] + 20)
        length = rng.uniform(8, 27)
        slant = rng.uniform(3, 9)
        bright = int(rng.uniform(120, 205))
        draw.line([(x0, y0), (x0 + slant, y0 + length)], fill=bright, width=1)
    img = np.asarray(rain_image, dtype=np.float64)

    noise_sigma = 4.5 + 12.0 * rain
    img = img + rng.normal(0.0, noise_sigma, size=img.shape)
    return np.clip(np.rint(img), 0, 255).astype(np.uint8)


def _mask_coverage(mask: np.ndarray, feature_points: np.ndarray | None = None) -> dict[str, Any]:
    total = int(mask.size)
    covered = int(np.count_nonzero(mask))
    result = {
        "frame_fraction": _round(covered / total if total else 0.0, 6),
        "covered_pixels": covered,
    }
    if feature_points is not None and len(feature_points):
        covered_ids = []
        for index, (x, y) in enumerate(feature_points):
            xi = int(np.clip(round(float(x)), 0, mask.shape[1] - 1))
            yi = int(np.clip(round(float(y)), 0, mask.shape[0] - 1))
            if mask[yi, xi] > 0:
                covered_ids.append(index)
        result["covered_feature_ids"] = covered_ids
    return result


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _build_calibration(width: int, height: int, seed: int) -> dict[str, Any]:
    # Values are fixed per seed but within a comfortable invertible domain.
    rng = np.random.default_rng(seed * 997 + 11)
    k1 = float(rng.uniform(0.065, 0.095))
    k2 = float(rng.uniform(-0.025, -0.010))
    return {
        "fx": _round(548.0 + rng.uniform(-8.0, 8.0), 3),
        "fy": _round(536.0 + rng.uniform(-8.0, 8.0), 3),
        "cx": _round(width * 0.5 + rng.uniform(-2.0, 2.0), 3),
        "cy": _round(height * 0.5 + rng.uniform(-2.0, 2.0), 3),
        "k1": _round(k1, 6),
        "k2": _round(k2, 6),
        "distortion_model": "brown_conrady_radial",
        "control_point_tolerance_px": 0.5,
        "max_radial_residual_px": 0.05,
    }


def generate_batch(
    output_dir: str | Path,
    *,
    seed: int = 42,
    scenario: str = "mixed",
    frames: int = DEFAULT_FRAMES,
    fps: float = DEFAULT_FPS,
    buoy_id: str = "BUOY-01",
    batch_id: str | None = None,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> dict[str, Any]:
    """Generate a complete deterministic batch and return its manifest."""

    if frames <= 0:
        raise ValueError("frames must be positive")
    if fps <= 0:
        raise ValueError("fps must be positive")
    if width < 320 or height < 240:
        raise ValueError("image dimensions are too small")
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}; choose from {SCENARIOS}")

    output = Path(output_dir)
    frames_dir = output / "frames"
    glare_dir = output / "glare_masks"
    truth_dir = output / "truth"
    for directory in (frames_dir, glare_dir, truth_dir):
        directory.mkdir(parents=True, exist_ok=True)

    batch_id = batch_id or f"{buoy_id}-{scenario}-S{seed:04d}"
    calibration = _build_calibration(width, height, seed)
    poses = _pose_sequence(scenario, frames, fps, seed)
    environments = _environment_sequence(scenario, frames, fps, seed)
    model = dict(ATTITUDE_MODEL)

    manifest_frames = []
    for index, (pose, environment) in enumerate(zip(poses, environments)):
        truth_features, distorted_features, info = _truth_geometry(pose, calibration, model)
        ideal_highres = _render_ideal_scene(
            width,
            height,
            pose,
            calibration,
            model,
            scale=2,
            seed=seed,
            frame_index=index,
        )
        # The generator's ideal image is at 2x resolution.  Map each raw pixel
        # through undistortion and sample the high-resolution scene.
        yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
        from .geometry import undistort_points

        undist = undistort_points(
            np.column_stack((xx.ravel(), yy.ravel())),
            calibration,
            validate=False,
        )
        ux = undist[:, 0].reshape(height, width) * 2.0
        uy = undist[:, 1].reshape(height, width) * 2.0
        raw_ideal = _sample_bilinear(ideal_highres.astype(np.float64), ux, uy)
        raw_base = np.clip(np.rint(raw_ideal), 0, 255).astype(np.uint8)

        glare, glare_mask = _glare_fields(width, height, pose, calibration, model, environment, seed, index)
        raw = _apply_environment(raw_base, glare, environment, seed=seed, frame_index=index)

        frame_name = f"frame_{index:04d}.png"
        mask_name = f"frame_{index:04d}.png"
        frame_path = frames_dir / frame_name
        mask_path = glare_dir / mask_name
        Image.fromarray(raw, mode="L").save(frame_path, format="PNG", optimize=False)
        Image.fromarray(glare_mask, mode="L").save(mask_path, format="PNG", optimize=False)

        coverage = _mask_coverage(glare_mask, distorted_features)
        # Approximate the body footprint for UI/evidence.  It intentionally
        # does not use detected points, so it remains available on lost frames.
        body_cx, body_cy = info["body_center_x_px"], info["body_center_y_px"]
        x0 = int(max(0, body_cx - 85))
        x1 = int(min(width, body_cx + 86))
        y0 = int(max(0, body_cy - 112))
        y1 = int(min(height, body_cy + 86))
        body_mask = glare_mask[y0:y1, x0:x1]
        coverage["body_fraction"] = _round(float(np.mean(body_mask > 0)) if body_mask.size else 0.0, 6)
        coverage["body_roi"] = [x0, y0, x1, y1]

        calibration_grid = [
            {
                "id": f"G{grid_index}",
                "name": f"calibration_grid_{grid_index}",
                "undistorted": [width * fx_frac, height * fy_frac],
            }
            for grid_index, (fx_frac, fy_frac) in enumerate(CALIBRATION_GRID_FRACTIONS)
        ]
        for point in calibration_grid:
            point["distorted"] = distort_points([point["undistorted"]], calibration)[0].tolist()
        calibration_grid = [
            {
                "id": point["id"],
                "name": point["name"],
                "undistorted": [_round(value, 6) for value in point["undistorted"]],
                "distorted": [_round(value, 6) for value in point["distorted"]],
            }
            for point in calibration_grid
        ]
        truth_record = {
            "frame_index": index,
            "time_s": _round(index / fps, 6),
            "pose": pose,
            "pose_geometry": info,
            "features_undistorted": [[_round(v, 6) for v in p] for p in truth_features.tolist()],
            "features_distorted": [[_round(v, 6) for v in p] for p in distorted_features.tolist()],
            "glare_coverage": coverage,
            "environment": environment,
            "control_points": [
                {
                    "id": item["id"],
                    "name": item["name"],
                    "undistorted": [_round(v, 6) for v in truth_features[i].tolist()],
                    "distorted": [_round(v, 6) for v in distorted_features[i].tolist()],
                }
                for i, item in enumerate(FEATURE_LAYOUT)
            ]
            + calibration_grid,
        }
        with (truth_dir / f"frame_{index:04d}.json").open("w", encoding="utf-8") as handle:
            json.dump(truth_record, handle, ensure_ascii=False, indent=2, sort_keys=True)

        manifest_frames.append(
            {
                "index": index,
                "time_s": _round(index / fps, 6),
                "frame_path": f"frames/{frame_name}",
                "glare_mask_path": f"glare_masks/{mask_name}",
                "truth_path": f"truth/frame_{index:04d}.json",
                "frame_sha256": _sha256_file(frame_path),
                "glare_mask_sha256": _sha256_file(mask_path),
                "pose": pose,
                "pose_geometry": info,
                "features_undistorted": [[_round(v, 6) for v in p] for p in truth_features.tolist()],
                "features_distorted": [[_round(v, 6) for v in p] for p in distorted_features.tolist()],
                "glare_coverage": coverage,
                "environment": environment,
                "control_points": truth_record["control_points"],
            }
        )

    manifest = {
        "schema_version": 1,
        "generator": "buoy_diag.generator",
        "deterministic": True,
        "seed": int(seed),
        "scenario": scenario,
        "buoy_id": buoy_id,
        "batch_id": batch_id,
        "fps": fps,
        "frames": manifest_frames,
        "calibration": calibration,
        "attitude_model": model,
        "feature_layout": FEATURE_LAYOUT,
        "calibration_control_grid": [
            {
                "id": point["id"],
                "name": point["name"],
                "undistorted": point["undistorted"],
            }
            for point in calibration_grid
        ],
        "image": {"width": width, "height": height, "mode": "L", "dtype": "uint8"},
        "truth": {
            "pose_units": "degrees",
            "yaw_convention": "wrapped to [-180, 180), yaw_unwrapped_deg preserves continuity",
            "feature_coordinates": "undistorted ideal pixels; distorted coordinates are in raw camera pixels",
        },
        "environment": {
            "effects": ["sun_glare", "rain_fog_attenuation", "gaussian_sensor_noise"],
            "glare_mask": "raw-frame boolean mask, 255=glare covered",
        },
    }
    with (output / "dataset.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
    return manifest


def _sample_bilinear(image: np.ndarray, source_x: np.ndarray, source_y: np.ndarray, *, fill: float = 0.0) -> np.ndarray:
    """Small local bilinear sampler used during deterministic scene rendering."""

    height, width = image.shape
    x0 = np.floor(source_x).astype(np.int64)
    y0 = np.floor(source_y).astype(np.int64)
    fx = source_x - x0
    fy = source_y - y0
    valid = (x0 >= 0) & (x0 < width - 1) & (y0 >= 0) & (y0 < height - 1)
    x1 = np.clip(x0 + 1, 0, width - 1)
    y1 = np.clip(y0 + 1, 0, height - 1)
    x0c = np.clip(x0, 0, width - 1)
    y0c = np.clip(y0, 0, height - 1)
    top = image[y0c, x0c] * (1 - fx) + image[y0c, x1] * fx
    bottom = image[y1, x0c] * (1 - fx) + image[y1, x1] * fx
    sampled = top * (1 - fy) + bottom * fy
    return np.where(valid, sampled, fill)


def load_dataset(path: str | Path) -> dict[str, Any]:
    manifest_path = Path(path)
    if manifest_path.is_dir():
        manifest_path = manifest_path / "dataset.json"
    with manifest_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def dataset_paths(dataset_dir: str | Path, frame: dict[str, Any]) -> tuple[Path, Path]:
    root = Path(dataset_dir)
    return root / frame["frame_path"], root / frame["glare_mask_path"]


def regenerate_clean(output_dir: str | Path, **kwargs: Any) -> dict[str, Any]:
    """Remove a previous generated batch directory and regenerate it."""

    path = Path(output_dir)
    if path.exists():
        shutil.rmtree(path)
    return generate_batch(path, **kwargs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a deterministic buoy observation batch")
    parser.add_argument("--out", required=True, help="output batch directory")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scenario", choices=SCENARIOS, default="mixed")
    parser.add_argument("--frames", type=int, default=DEFAULT_FRAMES)
    parser.add_argument("--fps", type=float, default=DEFAULT_FPS)
    parser.add_argument("--buoy-id", default="BUOY-01")
    parser.add_argument("--batch-id", default=None)
    parser.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    parser.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    args = parser.parse_args(argv)
    manifest = regenerate_clean(
        args.out,
        seed=args.seed,
        scenario=args.scenario,
        frames=args.frames,
        fps=args.fps,
        buoy_id=args.buoy_id,
        batch_id=args.batch_id,
        width=args.width,
        height=args.height,
    )
    print(
        json.dumps(
            {
                "batch_id": manifest["batch_id"],
                "buoy_id": manifest["buoy_id"],
                "scenario": manifest["scenario"],
                "frames": len(manifest["frames"]),
                "dataset": str(Path(args.out) / "dataset.json"),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
