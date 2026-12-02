"""Fixed-seed shoebox-room simulator used to create reproducible design packages."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from .dsp import octave_band_filter, octave_band_mask
from .geometry import (
    SPEED_OF_SOUND_M_S,
    direct_delay_samples,
    distance,
    first_order_reflections,
    horizontal_azimuth_deg,
    reflection_coefficient,
    sabine_rt60_seconds,
)


DEFAULT_SEED = 20261203
DEFAULT_SAMPLE_RATE_HZ = 12000
DEFAULT_RIR_SECONDS = 0.85

DEFAULT_ABSORPTION = {
    "front_wall": {"125": 0.18, "250": 0.20, "500": 0.22, "1000": 0.25, "2000": 0.28, "4000": 0.30},
    "rear_wall": {"125": 0.12, "250": 0.14, "500": 0.16, "1000": 0.20, "2000": 0.24, "4000": 0.28},
    "left_wall": {"125": 0.20, "250": 0.23, "500": 0.26, "1000": 0.30, "2000": 0.34, "4000": 0.38},
    "right_wall": {"125": 0.20, "250": 0.23, "500": 0.26, "1000": 0.30, "2000": 0.34, "4000": 0.38},
    "ceiling": {"125": 0.28, "250": 0.30, "500": 0.34, "1000": 0.38, "2000": 0.42, "4000": 0.46},
    "floor": {"125": 0.16, "250": 0.18, "500": 0.20, "1000": 0.23, "2000": 0.26, "4000": 0.30},
}

BASE_SPEAKERS = {
    "FL": {"position_m": {"x": 1.70, "y": 0.90, "z": 1.10}, "role": "front_left"},
    "FR": {"position_m": {"x": 1.70, "y": 5.10, "z": 1.10}, "role": "front_right"},
    "C": {"position_m": {"x": 1.60, "y": 3.00, "z": 1.10}, "role": "center"},
    "LFE": {"position_m": {"x": 0.70, "y": 2.05, "z": 0.55}, "role": "lfe"},
    "RL": {"position_m": {"x": 7.50, "y": 0.80, "z": 1.80}, "role": "rear_left"},
    "RR": {"position_m": {"x": 7.50, "y": 5.20, "z": 1.80}, "role": "rear_right"},
}

BASE_GRID = {
    "rows": 3,
    "cols": 3,
    "x": (4.30, 5.00, 5.70),
    "y": (2.35, 3.00, 3.65),
    "z": 1.20,
}


def _room_absorption_average(absorption: dict[str, dict[str, float]], surface: str) -> float:
    values = [float(value) for value in absorption[surface].values()]
    return float(np.mean(values))


def _add_fractional_pulse(buffer: np.ndarray, delay_samples: float, amplitude: float, radius: int = 12) -> None:
    left = int(math.floor(delay_samples))
    fraction = delay_samples - left
    offsets = np.arange(-radius, radius + 1)
    window = 0.5 + 0.5 * np.cos(np.pi * offsets / (radius + 1.0))
    kernel = np.sinc(offsets - fraction) * window
    for offset, value in zip(offsets, kernel, strict=True):
        index = left + int(offset)
        if 0 <= index < buffer.size:
            buffer[index] += amplitude * float(value)


def _shaped_noise(
    rng: np.random.Generator,
    length: int,
    sample_rate_hz: float,
    center_hz: float,
) -> np.ndarray:
    noise = rng.standard_normal(length)
    spectrum = np.fft.rfft(noise)
    frequencies = np.fft.rfftfreq(length, d=1.0 / sample_rate_hz)
    band = np.fft.irfft(spectrum * octave_band_mask(frequencies, center_hz), n=length)
    return band


def _directivity_factor(speaker: dict[str, Any], receiver: dict[str, float]) -> float:
    orientation = speaker.get("orientation_deg", {})
    facing = float(orientation.get("azimuth_deg", 0.0))
    actual = horizontal_azimuth_deg(speaker["position_m"], receiver)
    difference = math.radians(((actual - facing + 180.0) % 360.0) - 180.0)
    return max(0.35, math.cos(difference))


def _speaker_orientation(speaker_position: dict[str, float], center: dict[str, float]) -> dict[str, float]:
    elevation = math.degrees(
        math.atan2(
            center["z"] - speaker_position["z"],
            math.hypot(center["x"] - speaker_position["x"], center["y"] - speaker_position["y"]),
        )
    )
    return {
        "azimuth_deg": round(horizontal_azimuth_deg(speaker_position, center), 6),
        "elevation_deg": round(elevation, 6),
    }


def _synthesize_rir(
    *,
    speaker: dict[str, Any],
    receiver: dict[str, float],
    room: dict[str, float],
    absorption: dict[str, dict[str, float]],
    bands_hz: list[int],
    sample_rate_hz: float,
    length: int,
    seed: int,
    speaker_index: int,
    point_index: int,
    rng_label: int,
) -> tuple[np.ndarray, dict[str, Any]]:
    direct = direct_delay_samples(speaker["position_m"], receiver, sample_rate_hz)
    geometric = first_order_reflections(speaker["position_m"], receiver, room)
    source = speaker["position_m"]
    orientation = _directivity_factor(speaker, receiver)
    event_train = np.zeros(length, dtype=np.float64)
    direct_amplitude = orientation / max(0.75, direct["distance_m"])
    _add_fractional_pulse(event_train, direct["total_samples"], direct_amplitude)
    geometric_truth: list[dict[str, Any]] = []
    for path in geometric:
        alpha = _room_absorption_average(absorption, path["surface"])
        amplitude = reflection_coefficient(alpha) / max(0.75, path["distance_m"])
        delay_samples = path["delay_seconds"] * sample_rate_hz
        _add_fractional_pulse(event_train, delay_samples, amplitude)
        geometric_truth.append(
            {
                "surface": path["surface"],
                "plane": path["plane"],
                "distance_m": round(path["distance_m"], 8),
                "delay_seconds": round(path["delay_seconds"], 10),
                "delay_samples": round(delay_samples, 8),
            }
        )

    sabine = sabine_rt60_seconds(room, absorption)
    point_scale = 1.0 + ((point_index % 5) - 2) * 0.006 + (speaker_index % 3 - 1) * 0.004
    tail_start = int(round(0.055 * sample_rate_hz))
    time = np.arange(length, dtype=np.float64) / sample_rate_hz
    relative_tail_db = 2.0 + 0.6 * (speaker_index % 3)
    if speaker["id"] in ("RL", "RR"):
        relative_tail_db += 4.5
    point_rear_factor = 0.45 * max(0.0, receiver["x"] - 5.0)
    relative_tail_db += point_rear_factor
    rir = np.zeros(length, dtype=np.float64)
    target_rt_by_band: dict[str, float] = {}
    for band_index, band in enumerate(bands_hz):
        band_early = octave_band_filter(event_train, sample_rate_hz, float(band))
        direct_start = max(0, int(round((direct["delay_seconds"] - 0.0015) * sample_rate_hz)))
        direct_end = min(length, int(round((direct["delay_seconds"] + 0.0025) * sample_rate_hz)))
        direct_band_energy = float(np.sum(band_early[direct_start:direct_end] ** 2))
        t60 = sabine[band] * point_scale
        target_rt_by_band[str(band)] = round(t60, 8)
        target_late_energy = direct_band_energy * 10.0 ** (relative_tail_db / 10.0)
        if not math.isfinite(t60) or t60 <= 0.0:
            tail = np.zeros(length, dtype=np.float64)
        else:
            noise_seed = (
                seed
                + 1000003 * (speaker_index + 1)
                + 7919 * (point_index + 1)
                + 131 * (band_index + 1)
                + rng_label
            )
            rng = np.random.default_rng(noise_seed)
            tail = _shaped_noise(rng, length, sample_rate_hz, float(band))
            envelope = np.zeros(length, dtype=np.float64)
            tail_time = time[tail_start:]
            envelope[tail_start:] = np.exp(-6.907755278982137 * tail_time / t60)
            tail *= envelope
            current_energy = float(np.sum(tail * tail))
            if current_energy > 1e-30:
                tail *= math.sqrt(target_late_energy / current_energy)
        rir += band_early + tail
    peak = float(np.max(np.abs(rir)))
    if peak > 0:
        rir /= peak
    truth = {
        "distance_m": round(direct["distance_m"], 8),
        "direct_delay_seconds": round(direct["delay_seconds"], 10),
        "direct_delay_samples": round(direct["total_samples"], 8),
        "early_reflections": geometric_truth,
        "target_rt60_by_band": target_rt_by_band,
        "sabine_rt60_by_band": {str(k): round(v, 8) for k, v in sabine.items()},
        "relative_tail_to_direct_db": round(relative_tail_db, 6),
    }
    return rir.astype(np.float32), truth


def _grid_points() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    points: list[dict[str, Any]] = []
    index = 0
    for row, x in enumerate(BASE_GRID["x"]):
        for col, y in enumerate(BASE_GRID["y"]):
            index += 1
            points.append(
                {
                    "id": f"LP-{index:02d}",
                    "position_m": {"x": round(x, 6), "y": round(y, 6), "z": BASE_GRID["z"]},
                    "row": row,
                    "col": col,
                }
            )
    grid = {"rows": BASE_GRID["rows"], "cols": BASE_GRID["cols"]}
    return grid, points


def generate_design_package(
    seed: int = DEFAULT_SEED,
    *,
    asymmetric: bool = False,
    include_truth: bool = True,
    sample_rate_hz: float = DEFAULT_SAMPLE_RATE_HZ,
    rir_seconds: float = DEFAULT_RIR_SECONDS,
) -> dict[str, Any]:
    """Create a deterministic studio design package.

    The asymmetric variant moves the right-rear speaker, while object target
    azimuths remain unchanged. This exposes actual compensation and panning
    differences suitable for mirror/panning acceptance checks.
    """

    seed = int(seed)
    room = {"length_m": 8.0, "width_m": 6.0, "height_m": 3.20}
    grid, points = _grid_points()
    center_point = next(point for point in points if point["id"] == "LP-05")
    center_position = center_point["position_m"]
    template_speakers = {
        channel: {
            **value,
            "orientation_deg": _speaker_orientation(value["position_m"], center_position),
        }
        for channel, value in BASE_SPEAKERS.items()
    }
    speakers = {channel: {"position_m": dict(value["position_m"])} for channel, value in template_speakers.items()}
    if asymmetric:
        speakers["RR"]["position_m"] = {"x": 7.35, "y": 4.72, "z": 1.72}
        speakers["FL"]["position_m"] = {"x": 1.78, "y": 0.84, "z": 1.04}
    # Object azimuths are design targets from the nominal symmetric layout.
    target_azimuths = {
        channel: horizontal_azimuth_deg(center_position, template_speakers[channel]["position_m"])
        for channel in template_speakers
    }
    speaker_items: list[dict[str, Any]] = []
    for channel in ("FL", "FR", "C", "LFE", "RL", "RR"):
        item = {
            "id": channel,
            "role": BASE_SPEAKERS[channel]["role"],
            "position_m": speakers[channel]["position_m"],
            "orientation_deg": _speaker_orientation(speakers[channel]["position_m"], center_position),
        }
        speaker_items.append(item)

    host = {"id": "SRC-HOST", "position_m": {"x": 4.05, "y": 2.35, "z": 1.35}}
    guest = {"id": "SRC-GUEST", "position_m": {"x": 4.05, "y": 3.65, "z": 1.35}}
    dialogue = {"id": "SRC-DIALOGUE", "position_m": {"x": 3.95, "y": 3.00, "z": 1.35}}
    object_sources = {
        "FL": host["position_m"],
        "FR": guest["position_m"],
        "C": dialogue["position_m"],
        "LFE": dialogue["position_m"],
        "RL": None,
        "RR": None,
    }
    object_ids = {
        "FL": "OBJ-HOST",
        "FR": "OBJ-GUEST",
        "C": "OBJ-DIALOGUE",
        "LFE": "OBJ-LFE",
        "RL": "OBJ-REAR_LEFT",
        "RR": "OBJ-REAR_RIGHT",
    }
    objects = [
        {
            "id": object_ids[channel],
            "channel": channel,
            "azimuth_deg": round(target_azimuths[channel], 6),
            "directional": channel != "LFE",
            "source_position_m": object_sources[channel],
        }
        for channel in ("FL", "FR", "C", "LFE", "RL", "RR")
    ]
    bands_hz = [125, 250, 500, 1000, 2000, 4000]
    sample_rate_hz = float(sample_rate_hz)
    length = int(round(float(rir_seconds) * sample_rate_hz))
    responses: dict[str, dict[str, list[float]]] = {}
    truth_direct: dict[str, dict[str, Any]] = {}
    truth_reflections: dict[str, dict[str, Any]] = {}
    truth_rt: dict[str, dict[str, Any]] = {}
    for speaker_index, speaker in enumerate(speaker_items):
        responses[speaker["id"]] = {}
        truth_direct[speaker["id"]] = {}
        truth_reflections[speaker["id"]] = {}
        truth_rt[speaker["id"]] = {}
        for point_index, point in enumerate(points):
            rng_label = 0 if not asymmetric else 17
            rir, truth = _synthesize_rir(
                speaker=speaker,
                receiver=point["position_m"],
                room=room,
                absorption=DEFAULT_ABSORPTION,
                bands_hz=bands_hz,
                sample_rate_hz=sample_rate_hz,
                length=length,
                seed=seed,
                speaker_index=speaker_index,
                point_index=point_index,
                rng_label=rng_label,
            )
            responses[speaker["id"]][point["id"]] = np.round(rir.astype(np.float64), 7).tolist()
            truth_direct[speaker["id"]][point["id"]] = {
                "distance_m": truth["distance_m"],
                "delay_seconds": truth["direct_delay_seconds"],
                "total_samples": truth["direct_delay_samples"],
            }
            truth_reflections[speaker["id"]][point["id"]] = truth["early_reflections"]
            truth_rt[speaker["id"]][point["id"]] = {
                "target_rt60_by_band": truth["target_rt60_by_band"],
                "sabine_rt60_by_band": truth["sabine_rt60_by_band"],
            }
    sabine = {str(band): round(value, 8) for band, value in sabine_rt60_seconds(room, DEFAULT_ABSORPTION).items()}
    package: dict[str, Any] = {
        "schema_version": "studio-acoustics/1.0",
        "design_id": f"studio-51-{'asymmetric' if asymmetric else 'symmetric'}-{seed}",
        "seed": seed,
        "layout_variant": "asymmetric" if asymmetric else "symmetric",
        "room": {
            "length_m": room["length_m"],
            "width_m": room["width_m"],
            "height_m": room["height_m"],
            "absorption_coefficients": DEFAULT_ABSORPTION,
        },
        "listening_area": {
            "grid": {**grid, "center_point_id": "LP-05"},
            "center_point_id": "LP-05",
            "points": points,
        },
        "sources": [host, guest, dialogue],
        "speakers": {
            "layout": "5.1",
            "symmetry": "symmetric" if not asymmetric else "asymmetric",
            "items": speaker_items,
        },
        "objects": objects,
        "impulse_responses": {
            "sample_rate_hz": sample_rate_hz,
            "length_samples": length,
            "responses": responses,
            "units": "normalized_pressure",
        },
        "constraints": {
            "bands_hz": bands_hz,
            "early_reflection_window_ms": 30.0,
            "reflection_energy_threshold_db": -18.0,
            "direct_window_ms": 5.0,
            "late_start_ms": 25.0,
            "edc_fit_start_db": -5.0,
            "edc_fit_end_db": -35.0,
            "eq_max_boost_db": 6.0,
            "eq_max_cut_db": 9.0,
            "total_gain_margin_db": 3.0,
            "target_drr_db": 8.0,
        },
        "tolerances": {
            "direct_delay_samples": 2.0,
            "fractional_delay_samples": 0.35,
            "reflection_delay_samples": 3.0,
            "rt60_seconds": 0.10,
            "panning_azimuth_deg": 5.0,
            "reproduction_azimuth_deg": 8.0,
            "coverage_uniformity_min": 0.80,
            "coverage_level_range_db": 4.0,
            "reflection_match_window_ms": 30.0,
        },
        "metadata": {
            "generator": "studio_acoustics.simulator",
            "room_model": "shoebox first-order image sources plus octave-decayed diffuse tail",
            "generated_for": "5.1 studio interview acoustic commissioning",
        },
    }
    if include_truth:
        package["analytic_truth"] = {
            "coordinate_system": {
                "x": "front-to-rear, metres",
                "y": "left-to-right, metres",
                "z": "floor-to-ceiling, metres",
                "azimuth_deg": "0=facing front wall, +90=right, +/-180=rear",
            },
            "speed_of_sound_m_s": SPEED_OF_SOUND_M_S,
            "sample_rate_hz": sample_rate_hz,
            "direct_paths": truth_direct,
            "early_reflections": truth_reflections,
            "sabine_rt60_by_band": sabine,
            "rt60_measurement_targets": truth_rt,
            "speaker_azimuths_at_center_deg": {
                channel: round(target_azimuths[channel], 8) for channel in target_azimuths
            },
            "object_target_azimuths_deg": {obj["id"]: obj["azimuth_deg"] for obj in objects},
        }
    return package


def write_design_package(
    path: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    asymmetric: bool = False,
    include_truth: bool = True,
) -> Path:
    package = generate_design_package(
        seed=seed,
        asymmetric=asymmetric,
        include_truth=include_truth,
    )
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as handle:
        json.dump(package, handle, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return output
