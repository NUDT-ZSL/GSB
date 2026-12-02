"""Two-dimensional vector-base amplitude panning and delay alignment."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .geometry import angular_difference_deg, horizontal_azimuth_deg


def _continuous_angle(angle: float, reference: float) -> float:
    while angle < reference - 180.0:
        angle += 360.0
    while angle >= reference + 180.0:
        angle -= 360.0
    return angle


def select_adjacent_pair(
    target_azimuth_deg: float,
    speaker_azimuths_deg: dict[str, float],
) -> tuple[str, str, float, float]:
    """Select the unique adjacent speaker pair that brackets the target."""

    angles = sorted((float(angle), speaker) for speaker, angle in speaker_azimuths_deg.items())
    if len(angles) < 2:
        raise ValueError("at least two directional speakers are required")
    target = float(target_azimuth_deg)
    intervals: list[tuple[float, float, str, str]] = []
    for index, (left_angle, left_id) in enumerate(angles):
        if index + 1 < len(angles):
            right_angle, right_id = angles[index + 1]
        else:
            right_angle = angles[0][0] + 360.0
            right_id = angles[0][1]
        left_cont = left_angle
        right_cont = right_angle
        target_cont = _continuous_angle(target, left_cont)
        if left_cont <= target_cont <= right_cont + 1e-9:
            intervals.append((left_cont, right_cont, left_id, right_id))
    if not intervals:
        # A very tight angular wrap can land exactly on +/-180; choose the
        # closest clockwise pair as a deterministic fallback.
        left_angle, left_id = angles[-1]
        right_angle = angles[0][0] + 360.0
        return left_id, angles[0][1], left_angle, right_angle
    # Prefer the smaller half-space whenever two intervals touch a speaker
    # exactly (for example a centre speaker at 0 degrees).
    left_cont, right_cont, left_id, right_id = min(intervals, key=lambda item: item[1] - item[0])
    return left_id, right_id, left_cont, right_cont


def vector_base_panning(
    target_azimuth_deg: float,
    speaker_azimuths_deg: dict[str, float],
) -> dict[str, Any]:
    """Calculate normalized VBAP gains for one horizontal object direction.

    The raw solution of ``L g = p`` produces the target direction exactly.
    Normalizing ``g`` to unit norm preserves that direction while enforcing
    the required ``sum(g_i^2) = 1`` energy-conservation constraint.
    """

    if not speaker_azimuths_deg:
        raise ValueError("speaker azimuths are required")
    if len(speaker_azimuths_deg) == 1:
        speaker_id = next(iter(speaker_azimuths_deg))
        return {
            "pair": [speaker_id],
            "pair_azimuths_deg": [float(speaker_azimuths_deg[speaker_id])],
            "raw_gains": {speaker_id: 1.0},
            "gains": {speaker_id: 1.0},
            "gain_square_sum": 1.0,
            "reconstructed_azimuth_deg": float(speaker_azimuths_deg[speaker_id]),
            "azimuth_error_deg": angular_difference_deg(
                target_azimuth_deg, float(speaker_azimuths_deg[speaker_id])
            ),
            "target_azimuth_deg": target_azimuth_deg,
        }
    left_id, right_id, left_angle, right_angle = select_adjacent_pair(target_azimuth_deg, speaker_azimuths_deg)
    target_cont = _continuous_angle(float(target_azimuth_deg), left_angle)
    theta1 = math.radians(left_angle)
    theta2 = math.radians(right_angle)
    theta_t = math.radians(target_cont)
    determinant = math.sin(theta2 - theta1)
    if abs(determinant) < 1e-12:
        raise ValueError("selected panning pair is degenerate")
    raw_left = (math.cos(theta_t) * math.sin(theta2) - math.sin(theta_t) * math.cos(theta2)) / determinant
    raw_right = (math.cos(theta1) * math.sin(theta_t) - math.sin(theta1) * math.cos(theta_t)) / determinant
    if abs(raw_left) < 1e-10:
        raw_left = 0.0
    if abs(raw_right) < 1e-10:
        raw_right = 0.0
    if raw_left < -1e-9 or raw_right < -1e-9:
        raise ValueError("target is outside the selected adjacent speaker interval")
    norm = math.hypot(raw_left, raw_right)
    if norm <= 1e-15:
        raise ValueError("panning solution has zero norm")
    left_gain = raw_left / norm
    right_gain = raw_right / norm
    reconstructed = math.degrees(
        math.atan2(
            left_gain * math.sin(theta1) + right_gain * math.sin(theta2),
            left_gain * math.cos(theta1) + right_gain * math.cos(theta2),
        )
    )
    reconstructed = ((reconstructed + 180.0) % 360.0) - 180.0
    gains = {left_id: left_gain, right_id: right_gain}
    # Tiny zero-padding for deterministic JSON output.
    gains = {speaker: 0.0 if abs(gain) < 1e-12 else gain for speaker, gain in gains.items()}
    return {
        "pair": [left_id, right_id],
        "pair_azimuths_deg": [round(left_angle, 8), round(right_angle, 8)],
        "raw_gains": {left_id: raw_left, right_id: raw_right},
        "gains": gains,
        "gain_square_sum": left_gain * left_gain + right_gain * right_gain,
        "reconstructed_azimuth_deg": round(reconstructed, 8),
        "azimuth_error_deg": round(angular_difference_deg(float(target_azimuth_deg), reconstructed), 8),
        "target_azimuth_deg": float(target_azimuth_deg),
    }


def panning_azimuths_at_center(
    speakers: list[dict[str, Any]], center_position: dict[str, float]
) -> dict[str, float]:
    result: dict[str, float] = {}
    for speaker in speakers:
        if speaker["id"] == "LFE":
            continue
        result[speaker["id"]] = horizontal_azimuth_deg(center_position, speaker["position_m"])
    return result


def alignment_delays_samples(
    pair: list[str],
    arrive_samples: dict[str, float],
) -> dict[str, float]:
    """Delay each path to the latest arrival, preserving relative alignment."""

    available = {speaker: float(arrive_samples[speaker]) for speaker in pair if speaker in arrive_samples}
    if not available:
        return {}
    target = max(available.values())
    return {speaker: target - value for speaker, value in available.items()}


def estimate_direction_error(
    target_azimuth_deg: float,
    pair: list[str],
    panning_gains: dict[str, float],
    speaker_azimuths_deg: dict[str, float],
    direct_amplitudes: dict[str, float],
    residual_delays_samples: dict[str, float],
    sample_rate_hz: float,
    precedence_tau_ms: float = 1.2,
) -> dict[str, Any]:
    """Estimate off-centre localization drift with amplitude and precedence cues."""

    weights: list[float] = []
    angles: list[float] = []
    arrival_values = [float(residual_delays_samples.get(speaker, 0.0)) for speaker in pair]
    earliest = min(arrival_values) if arrival_values else 0.0
    for speaker in pair:
        gain = max(0.0, float(panning_gains.get(speaker, 0.0)))
        amplitude = max(1e-12, float(direct_amplitudes.get(speaker, 1.0)))
        residual_ms = max(0.0, (float(residual_delays_samples.get(speaker, 0.0)) - earliest) * 1000.0 / sample_rate_hz)
        delay_weight = math.exp(-residual_ms / precedence_tau_ms)
        weights.append(gain * amplitude * delay_weight)
        angles.append(float(speaker_azimuths_deg.get(speaker, 0.0)))
    if not any(weight > 1e-15 for weight in weights):
        return {
            "estimated_azimuth_deg": None,
            "error_deg": None,
            "valid": False,
            "reason": "zero_panning_weight",
        }
    weight_array = np.asarray(weights, dtype=np.float64)
    angle_array = np.asarray(angles, dtype=np.float64)
    radians = np.deg2rad(angle_array)
    estimated = math.degrees(
        math.atan2(float(np.sum(weight_array * np.sin(radians))), float(np.sum(weight_array * np.cos(radians))))
    )
    estimated = ((estimated + 180.0) % 360.0) - 180.0
    return {
        "estimated_azimuth_deg": round(estimated, 8),
        "error_deg": round(angular_difference_deg(target_azimuth_deg, estimated), 8),
        "valid": True,
        "reason": None,
    }
