"""Vector-base amplitude panning (VBAP), spherical distance attenuation and
per-frame multi-channel gain curves with energy-conserving normalization."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import RenderConfig
from .geometry import bearings_in_head_frame, head_direction_unit, wrap_rad


@dataclass
class RenderResult:
    az_deg: np.ndarray  # (N, S)
    el_deg: np.ndarray  # (N, S)
    distance_m: np.ndarray  # (N, S)
    attenuation: np.ndarray  # (N, S)
    directivity: np.ndarray  # (N, S)
    scalar_amplitude: np.ndarray  # (N, S) emission * attenuation * directivity
    vbap_gains: np.ndarray  # (N, S, M) unit-energy directional gains
    gains_raw: np.ndarray  # (N, S, M) before normalization
    gains: np.ndarray  # (N, S, M) after energy normalization
    energy_raw: np.ndarray  # (N, S) sum raw^2
    energy_target: np.ndarray  # (N, S) scalar^2 analytic intended energy
    energy_norm: np.ndarray  # (N, S) sum normalized^2
    norm_factor: np.ndarray  # (N, S)
    rel_error_raw: np.ndarray  # (N, S)
    rel_error_norm: np.ndarray  # (N, S)
    mix_gains: np.ndarray  # (N, M) summed object mix
    speaker_vectors: np.ndarray  # (M, 3)


def speaker_directions(config: RenderConfig) -> np.ndarray:
    """Speaker unit vectors in head coordinates ``(e_r, e_f, e_u)``."""
    return head_direction_unit(
        np.asarray(config.speaker_azimuth_deg, dtype=float),
        np.asarray(config.speaker_elevation_deg, dtype=float),
    )


def vbap_pair_gains(az_deg: np.ndarray, speaker_az_deg: list[float]) -> np.ndarray:
    """2D vector-base amplitude panning on a horizontal speaker ring.

    For each source azimuth the adjacent speaker pair is found and the gain
    basis is solved with the sine-law vector basis
    ``g0 = sin(a1-a)/sin(a1-a0)``, ``g1 = sin(a-a0)/sin(a1-a0)``.
    The pair gains are then L2-normalised so the directional gain vector has
    unit energy (the VBAP energy-conservation convention).

    Parameters
    ----------
    az_deg:
        Source azimuths in degrees, any shape.
    speaker_az_deg:
        Speaker azimuths in degrees in ``[0, 360)`` (sorted ascending).

    Returns
    -------
    gains:
        Array shaped ``az_deg.shape + (M,)`` with ``sum_k gains[..., k]**2 = 1``.
    """
    alpha = wrap_rad(np.radians(np.asarray(az_deg, dtype=float))) % (2.0 * np.pi)
    sa = np.radians(np.asarray(speaker_az_deg, dtype=float)) % (2.0 * np.pi)
    sa = np.sort(sa)
    m = sa.shape[0]
    gains = np.zeros(alpha.shape + (m,), dtype=float)

    flat_alpha = alpha.reshape(-1)
    flat_gains = gains.reshape(-1, m)
    for i, a in enumerate(flat_alpha):
        idx = int(np.searchsorted(sa, a, side="right")) - 1
        if idx < 0:
            idx = 0
        if idx >= m - 1:
            # Wrap pair: last ring speaker -> first speaker at +2pi.
            a0 = sa[m - 1]
            a1 = sa[0] + 2.0 * np.pi
            a_wrapped = a if a >= a0 else a + 2.0 * np.pi
            g0 = np.sin(a1 - a_wrapped) / np.sin(a1 - a0)
            g1 = np.sin(a_wrapped - a0) / np.sin(a1 - a0)
            flat_gains[i, m - 1] = g0
            flat_gains[i, 0] = g1
        else:
            a0 = sa[idx]
            a1 = sa[idx + 1]
            g0 = np.sin(a1 - a) / np.sin(a1 - a0)
            g1 = np.sin(a - a0) / np.sin(a1 - a0)
            flat_gains[i, idx] = g0
            flat_gains[i, idx + 1] = g1

    norms = np.sqrt((gains**2).sum(axis=-1, keepdims=True))
    gains = gains / np.maximum(norms, 1e-300)
    return gains


def spherical_distance_attenuation(distance_m: np.ndarray, config: RenderConfig) -> np.ndarray:
    """Spherical spreading amplitude attenuation ``(ref / max(d, floor))**exp``."""
    effective = np.maximum(np.asarray(distance_m, dtype=float), config.distance_floor_m)
    return (config.distance_ref_m / effective) ** config.attenuation_exponent


def specimen_directivity(
    head_pos: np.ndarray,
    source_pos: np.ndarray,
    display_yaw_deg: np.ndarray,
    config: RenderConfig,
) -> np.ndarray:
    """Mild cardioid-like directivity from each specimen display facing.

    ``D = floor + (1-floor) * max(cos(angle(source->listener), facing))**order``.
    Shape ``(N, S)``.
    """
    delta = head_pos[:, None, :] - source_pos[None, :, :]  # source -> head
    norm = np.linalg.norm(delta, axis=-1)
    psi = np.radians(np.asarray(display_yaw_deg, dtype=float))
    facing = np.stack([np.cos(psi), np.sin(psi), np.zeros_like(psi)], axis=-1)  # (S,3)
    cos_angle = np.einsum("nsd,sd->ns", delta, facing) / np.maximum(norm, 1e-12)
    cos_angle = np.clip(cos_angle, -1.0, 1.0)
    forward = np.maximum(cos_angle, 0.0) ** config.directivity_order
    return config.directivity_floor + (1.0 - config.directivity_floor) * forward


def render_route(
    head_pos: np.ndarray,
    yaw_deg: np.ndarray,
    pitch_deg: np.ndarray,
    source_pos: np.ndarray,
    emission: np.ndarray,
    display_yaw_deg: np.ndarray,
    config: RenderConfig,
) -> RenderResult:
    """Compute the full per-frame multi-channel gain field for a route."""
    az_deg, el_deg, distance = bearings_in_head_frame(head_pos, yaw_deg, pitch_deg, source_pos)
    attenuation = spherical_distance_attenuation(distance, config)
    directivity = specimen_directivity(head_pos, source_pos, display_yaw_deg, config)

    vbap = vbap_pair_gains(az_deg, config.speaker_azimuth_deg)  # (N,S,M)
    scalar = emission[None, :] * attenuation * directivity  # (N,S)

    gains_raw = vbap * scalar[..., None]
    energy_raw = (gains_raw**2).sum(axis=-1)
    energy_target = scalar**2
    norm_factor = np.sqrt(np.maximum(energy_target, 0.0) / np.maximum(energy_raw, 1e-300))
    gains = gains_raw * norm_factor[..., None]
    energy_norm = (gains**2).sum(axis=-1)

    rel_error_raw = np.abs(energy_raw - energy_target) / np.maximum(energy_target, 1e-300)
    rel_error_norm = np.abs(energy_norm - energy_target) / np.maximum(energy_target, 1e-300)
    mix_gains = gains.sum(axis=1)  # (N, M)
    speaker_vectors = speaker_directions(config)

    return RenderResult(
        az_deg=az_deg,
        el_deg=el_deg,
        distance_m=distance,
        attenuation=attenuation,
        directivity=directivity,
        scalar_amplitude=scalar,
        vbap_gains=vbap,
        gains_raw=gains_raw,
        gains=gains,
        energy_raw=energy_raw,
        energy_target=energy_target,
        energy_norm=energy_norm,
        norm_factor=norm_factor,
        rel_error_raw=rel_error_raw,
        rel_error_norm=rel_error_norm,
        mix_gains=mix_gains,
        speaker_vectors=speaker_vectors,
    )
