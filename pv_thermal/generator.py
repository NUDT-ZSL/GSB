from __future__ import annotations

import math
from typing import Any

import numpy as np

from .config import GenerationConfig
from .types import FrameTruth, SequenceBundle


def normalize_to_millikelvin(temperature_c: np.ndarray) -> np.ndarray:
    """Convert Celsius to int32 millikelvin using round-to-nearest."""

    values = np.asarray(temperature_c, dtype=np.float64)
    return np.rint(values * 1000.0).astype(np.int32)


def normalized_coordinates(height: int, width: int) -> tuple[np.ndarray, np.ndarray]:
    x = np.linspace(-1.0, 1.0, width, dtype=np.float64)
    y = np.linspace(-1.0, 1.0, height, dtype=np.float64)
    return np.meshgrid(x, y)


def radial_vignette(
    height: int,
    width: int,
    *,
    peak: float,
    drop: float,
    power: float,
    dx: float,
    dy: float,
) -> np.ndarray:
    xx, yy = normalized_coordinates(height, width)
    radius = np.sqrt((xx - dx) ** 2 + (yy - dy) ** 2)
    radius_max = float(radius.max())
    radius_norm = radius / max(radius_max, 1.0e-12)
    gain = peak * (1.0 - drop * np.power(radius_norm, power))
    return np.maximum(gain, 0.05).astype(np.float32)


def shadow_band(
    height: int,
    width: int,
    *,
    angle_deg: float,
    center_x: float,
    center_y: float,
    width_frac: float,
) -> np.ndarray:
    xx, yy = normalized_coordinates(height, width)
    angle = math.radians(angle_deg)
    normal_x = -math.sin(angle)
    normal_y = math.cos(angle)
    distance = normal_x * (xx - center_x) + normal_y * (yy - center_y)
    return (np.abs(distance) <= width_frac).astype(np.bool_)


def _hotspot(
    height: int,
    width: int,
    center_x: float,
    center_y: float,
    radius: float,
    delta_c: float,
) -> np.ndarray:
    xx, yy = normalized_coordinates(height, width)
    squared = (xx - center_x) ** 2 + (yy - center_y) ** 2
    return (delta_c * np.exp(-squared / (2.0 * radius**2))).astype(np.float32)


def _component_hotspot_center(index: int) -> tuple[float, float]:
    centers = (
        (-0.42, 0.18),
        (0.30, -0.22),
        (0.06, 0.34),
        (-0.18, -0.38),
        (0.48, 0.26),
    )
    return centers[index % len(centers)]


def generate_sequence(config: GenerationConfig | None = None) -> SequenceBundle:
    """Generate a repeatable sequence of component thermal frames.

    The random state for each (component, frame) pair is derived only from the
    fixed seed and its stable indices. Reordering unrelated components therefore
    cannot silently change individual frames.
    """

    cfg = config or GenerationConfig()
    if cfg.frames_per_component <= 0:
        raise ValueError("frames_per_component must be positive")
    if cfg.height < 8 or cfg.width < 8:
        raise ValueError("image dimensions must be at least 8x8")
    if len(cfg.component_ids) == 0:
        raise ValueError("at least one component id is required")

    frames: list[FrameTruth] = []
    anomaly_component = cfg.anomaly_component or str(cfg.component_ids[0])

    for component_index, component_id in enumerate(cfg.component_ids):
        hotspot_x, hotspot_y = _component_hotspot_center(component_index)
        hotspot_strength = 1.0 if component_index % 3 != 2 else 0.62

        for frame_index in range(cfg.frames_per_component):
            rng = np.random.default_rng(
                np.random.SeedSequence([int(cfg.seed), int(component_index), int(frame_index)])
            )

            peak = float(cfg.vignette_peak)
            if cfg.anomaly == "gain-overflow" and component_id == anomaly_component:
                peak = max(float(cfg.allowed_gain_peak_max) * 1.6, peak + 0.8)

            dx = cfg.vignette_dx + 0.008 * math.sin(component_index * 0.9 + frame_index * 0.25)
            dy = cfg.vignette_dy + 0.006 * math.cos(component_index * 0.7 - frame_index * 0.2)
            gain = radial_vignette(
                cfg.height,
                cfg.width,
                peak=peak,
                drop=cfg.vignette_drop,
                power=cfg.vignette_power,
                dx=dx,
                dy=dy,
            )

            shadow_width = cfg.shadow_width_frac + cfg.shadow_width_wave * math.sin(
                0.9 + frame_index * 1.1 + component_index * 0.35
            )
            shadow_center_x = (
                cfg.shadow_center_x
                + cfg.shadow_drift_per_frame * (frame_index - (cfg.frames_per_component - 1) / 2.0)
                + 0.012 * math.sin(component_index)
            )
            shadow_center_y = cfg.shadow_center_y + 0.018 * math.cos(component_index + frame_index)
            actual_shadow = shadow_band(
                cfg.height,
                cfg.width,
                angle_deg=cfg.shadow_angle_deg,
                center_x=shadow_center_x,
                center_y=shadow_center_y,
                width_frac=shadow_width,
            )
            annotation = actual_shadow.copy()
            annotation_mismatch = False

            xx, yy = normalized_coordinates(cfg.height, cfg.width)
            scene_c = (
                cfg.ambient_c
                + cfg.component_rise_c
                + cfg.scene_tilt_c * xx
                + 0.06 * np.sin(2.3 * yy + component_index * 0.5)
            )
            scene_c = scene_c + _hotspot(
                cfg.height,
                cfg.width,
                hotspot_x,
                hotspot_y,
                cfg.hotspot_radius,
                cfg.hotspot_delta_c * hotspot_strength,
            )
            scene_c = scene_c - cfg.shadow_drop_c * actual_shadow

            detector_noise = rng.normal(
                0.0,
                cfg.detector_noise_sigma_c,
                size=(cfg.height, cfg.width),
            )
            raw_c = (scene_c * gain + detector_noise).astype(np.float32)

            if cfg.anomaly == "zero-frame" and component_id == anomaly_component and frame_index == 0:
                raw_c = np.zeros((cfg.height, cfg.width), dtype=np.float32)

            if (
                cfg.anomaly == "shadow-mismatch"
                and component_id == anomaly_component
                and frame_index == 0
            ):
                annotation = shadow_band(
                    cfg.height,
                    cfg.width,
                    angle_deg=cfg.shadow_angle_deg,
                    center_x=shadow_center_x + 0.46,
                    center_y=shadow_center_y,
                    width_frac=shadow_width,
                )
                if not np.any(actual_shadow & annotation):
                    annotation_mismatch = True
                else:
                    annotation = np.zeros_like(actual_shadow)
                    annotation_mismatch = True

            shadow_fraction = float(actual_shadow.mean())
            power_noise = float(rng.normal(0.0, cfg.power_noise_kw))
            power_kw = float(
                cfg.nominal_power_kw * (1.0 - 0.88 * shadow_fraction) + power_noise
            )

            frames.append(
                FrameTruth(
                    component_id=str(component_id),
                    frame_index=frame_index,
                    raw_c=raw_c,
                    raw_mk=normalize_to_millikelvin(raw_c),
                    gain_truth=gain,
                    shadow_truth=actual_shadow,
                    shadow_annotation=annotation,
                    power_kw=power_kw,
                    vignette_peak_truth=peak,
                    vignette_offset_truth=(float(dx), float(dy)),
                    shadow_drop_truth_c=float(cfg.shadow_drop_c),
                    shadow_angle_truth_deg=float(cfg.shadow_angle_deg),
                    zero_frame=bool(cfg.anomaly == "zero-frame" and component_id == anomaly_component and frame_index == 0),
                    annotation_mismatch=annotation_mismatch,
                    metadata={
                        "shadow_fraction": shadow_fraction,
                        "shadow_width_norm": float(shadow_width),
                        "shadow_center": [float(shadow_center_x), float(shadow_center_y)],
                        "component_index": component_index,
                    },
                )
            )

    return SequenceBundle(seed=int(cfg.seed), config=cfg, frames=frames)


def bundle_summary(bundle: SequenceBundle) -> dict[str, Any]:
    return {
        "seed": bundle.seed,
        "component_ids": bundle.component_ids,
        "frame_count": len(bundle.frames),
        "height": int(bundle.frames[0].raw_c.shape[0]),
        "width": int(bundle.frames[0].raw_c.shape[1]),
    }
