"""Coordinate transforms and angle helpers.

World convention (metres, right handed):

* ``X`` along the hall / outbound route direction.
* ``Y`` across the aisle toward the rack rows (racks at ``Y = +/- 2.2``).
* ``Z`` up.

Head frame convention used by the renderer:

* ``e_r`` = head right,
* ``e_f`` = head forward (yaw ``psi`` from +X toward +Y, pitch ``theta``
  positive looking up),
* ``e_u`` = head up.

Source bearing in the head frame is
``az = atan2(d . e_r, d . e_f)`` (0 deg straight ahead, +90 deg right) and
``el = atan2(d . e_u, hypot(d . e_r, d . e_f))`` (positive up).
"""
from __future__ import annotations

import numpy as np

DEG = 180.0 / np.pi
RAD = np.pi / 180.0


def wrap_deg(angle: np.ndarray | float) -> np.ndarray | float:
    """Wrap degrees into ``[-180, 180)``."""
    return (np.asarray(angle, dtype=float) + 180.0) % 360.0 - 180.0


def wrap_rad(angle: np.ndarray | float) -> np.ndarray | float:
    """Wrap radians into ``[-pi, pi)``."""
    return (np.asarray(angle, dtype=float) + np.pi) % (2.0 * np.pi) - np.pi


def unwrap_deg(angle_deg: np.ndarray) -> np.ndarray:
    """Unwrap a degree trajectory (removes +-180 deg jumps)."""
    return np.degrees(np.unwrap(np.radians(np.asarray(angle_deg, dtype=float))))


def circular_delta_deg(from_deg: float, to_deg: float) -> float:
    """Shortest signed angular difference ``to - from`` in degrees."""
    return float(wrap_deg(to_deg - from_deg))


def lerp_angle_deg(start_deg: float, end_deg: float, u: np.ndarray | float) -> np.ndarray | float:
    """Interpolate angles along the shortest arc with parameter ``u``."""
    delta = circular_delta_deg(start_deg, end_deg)
    return wrap_deg(start_deg + delta * np.asarray(u, dtype=float))


def smoothstep(u: np.ndarray | float) -> np.ndarray | float:
    u = np.clip(np.asarray(u, dtype=float), 0.0, 1.0)
    return u * u * (3.0 - 2.0 * u)


def head_basis(yaw_deg: np.ndarray, pitch_deg: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return head basis vectors ``(e_r, e_f, e_u)`` each shape ``(N, 3)``."""
    psi = np.radians(np.asarray(yaw_deg, dtype=float))
    theta = np.radians(np.asarray(pitch_deg, dtype=float))
    c_psi, s_psi = np.cos(psi), np.sin(psi)
    c_theta, s_theta = np.cos(theta), np.sin(theta)
    e_r = np.stack([s_psi, -c_psi, np.zeros_like(psi)], axis=-1)
    e_f = np.stack([c_theta * c_psi, c_theta * s_psi, s_theta], axis=-1)
    e_u = np.stack([-s_theta * c_psi, -s_theta * s_psi, c_theta], axis=-1)
    return e_r, e_f, e_u


def bearings_in_head_frame(
    head_pos: np.ndarray,
    yaw_deg: np.ndarray,
    pitch_deg: np.ndarray,
    source_pos: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute per-frame/per-source azimuth, elevation and distance.

    Parameters
    ----------
    head_pos:
        ``(N, 3)`` listener/head world positions.
    yaw_deg, pitch_deg:
        ``(N,)`` head orientation sequences in degrees.
    source_pos:
        ``(S, 3)`` fixed source world positions.

    Returns
    -------
    az_deg, el_deg, distance:
        Arrays of shape ``(N, S)``.
    """
    head_pos = np.asarray(head_pos, dtype=float)
    source_pos = np.asarray(source_pos, dtype=float)
    delta = source_pos[None, :, :] - head_pos[:, None, :]  # (N, S, 3)
    e_r, e_f, e_u = head_basis(yaw_deg, pitch_deg)  # (N, 3)

    x_right = np.einsum("nsd,nd->ns", delta, e_r)
    y_front = np.einsum("nsd,nd->ns", delta, e_f)
    z_up = np.einsum("nsd,nd->ns", delta, e_u)

    az_deg = np.degrees(np.atan2(x_right, y_front))
    horizontal = np.hypot(x_right, y_front)
    el_deg = np.degrees(np.atan2(z_up, horizontal))
    distance = np.linalg.norm(delta, axis=-1)
    return az_deg, el_deg, distance


def head_direction_unit(az_deg: np.ndarray, el_deg: np.ndarray) -> np.ndarray:
    """Unit direction vector in head coordinates ``(e_r, e_f, e_u)``."""
    az = np.radians(np.asarray(az_deg, dtype=float))
    el = np.radians(np.asarray(el_deg, dtype=float))
    return np.stack(
        [np.sin(az) * np.cos(el), np.cos(az) * np.cos(el), np.sin(el)],
        axis=-1,
    )


def azimuth_from_head_coords(x_right: np.ndarray, y_front: np.ndarray) -> np.ndarray:
    return np.degrees(np.atan2(x_right, y_front))


def find_zone_crossings(
    x_frames: np.ndarray,
    t_frames: np.ndarray,
    zones: list,
) -> list[dict]:
    """Find frames where the head position crosses a zone end boundary."""
    events: list[dict] = []
    x = np.asarray(x_frames, dtype=float)
    t = np.asarray(t_frames, dtype=float)
    for zone in zones:
        boundary = zone.x_end
        if boundary >= max(z.x_start for z in zones) and boundary < float(x.max() + 1e-9):
            below = x < boundary
            cross_idx = np.where(below[:-1] & (x[1:] >= boundary))[0]
            if cross_idx.size == 0:
                idx = int(np.searchsorted(x, boundary, side="left"))
                if 0 < idx < len(x):
                    cross_idx = np.array([idx - 1])
            for i in cross_idx:
                frame = int(i + 1)
                events.append(
                    {
                        "event_type": "zone_boundary_cross",
                        "boundary_x_m": float(boundary),
                        "from_zone_id": zone.id,
                        "to_zone_id": _zone_at_x(x[frame], zones).id,
                        "frame": frame,
                        "t_s": float(t[frame]),
                        "x_m": float(x[frame]),
                    }
                )
    events.sort(key=lambda e: e["frame"])
    return events


def _zone_at_x(x: float, zones: list):
    for zone in zones:
        if zone.contains_x(x):
            return zone
    return zones[-1]
