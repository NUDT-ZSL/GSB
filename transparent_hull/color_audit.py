"""Color-cast audit against the independent spherical-shell reference."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .compositing import CompositeResult
from .models import Scene


@dataclass(frozen=True)
class ColorAuditResult:
    layer_ids: tuple[int, ...]
    pit_ids: tuple[str, ...]
    total_delta: np.ndarray
    thickness_delta: np.ndarray
    opacity_delta: np.ndarray
    tint_residual: np.ndarray
    pixel_delta: np.ndarray
    over_mask: np.ndarray
    owner_layer: np.ndarray
    owner_pit: np.ndarray
    layer_summary: dict[int, dict]
    over_summary: dict
    tolerance: float


def _direction(vec: np.ndarray) -> tuple[list[float], str]:
    v = np.asarray(vec, dtype=np.float64)
    n = float(np.linalg.norm(v))
    if n <= 1e-15:
        return [0.0, 0.0, 0.0], "neutral"
    d = v / n
    names = []
    if d[0] > 0.1:
        names.append("+R")
    elif d[0] < -0.1:
        names.append("-R")
    if d[1] > 0.1:
        names.append("+G")
    elif d[1] < -0.1:
        names.append("-G")
    if d[2] > 0.1:
        names.append("+B")
    elif d[2] < -0.1:
        names.append("-B")
    return [float(d[0]), float(d[1]), float(d[2])], "/".join(names) or "neutral"


def audit_color(
    scene: Scene,
    composite: CompositeResult,
    pit_id_map: np.ndarray,
    *,
    tolerance: float = 0.020,
) -> ColorAuditResult:
    """Decompose reference color deviation into thickness and opacity factors.

    Thickness factor:
        T_i * alpha_i * (C_ref(t_measured) - C_ref(t_nominal))

    Opacity weighting factor:
        T_i * (alpha_i - alpha_shell_ref(t_measured)) * C_ref(t_measured)

    ``alpha_shell_ref`` is derived independently from the spherical-shell
    transmittance table. The tint residual compares the rendered tint with the
    reference lookup at the measured thickness.
    """
    h, w = scene.camera.height, scene.camera.width
    layer_ids = composite.layer_ids
    idx = {layer_id: i for i, layer_id in enumerate(layer_ids)}
    layers = {layer.layer_id: layer for layer in scene.layers}
    total = np.zeros((h, w, len(layer_ids), 3), dtype=np.float64)
    thickness_delta = np.zeros_like(total)
    opacity_delta = np.zeros_like(total)
    residual = np.zeros_like(total)
    alpha_ref_array = np.full((h, w, len(layer_ids)), np.nan, dtype=np.float64)

    for layer_id in layer_ids:
        li = idx[layer_id]
        present = composite.layer_presence[:, :, li]
        layer = layers[layer_id]
        for v, u in zip(*np.nonzero(present), strict=True):
            t_meas = float(composite.layer_thickness[v, u, li])
            trans = scene.color_reference.transmission(t_meas, layer.ior)
            alpha_ref = float(1.0 - np.mean(trans))
            alpha_ref_array[v, u, li] = alpha_ref
            c_meas = composite.layer_actual_tint[v, u, li]
            c_nom = composite.layer_nominal_tint[v, u, li]
            c_ref = scene.color_reference.tinted_color(
                t_meas, layer.ior, layer.base_rgb
            )
            prefix_t = float(composite.layer_prefix_transmittance[v, u, li])
            td = prefix_t * float(layer.opacity) * (c_meas - c_nom)
            od = (
                prefix_t
                * (float(layer.opacity) - alpha_ref)
                * c_meas
            )
            rr = prefix_t * float(layer.opacity) * (c_meas - c_ref)
            thickness_delta[v, u, li] = td
            opacity_delta[v, u, li] = od
            residual[v, u, li] = rr
            total[v, u, li] = td + od + rr

    pixel_delta = total.sum(axis=2)
    pixel_norm = np.linalg.norm(pixel_delta, axis=2)
    over_mask = pixel_norm > tolerance
    owner_layer = np.full((h, w), -1, dtype=np.int64)
    per_layer_norm = np.linalg.norm(total, axis=3)
    if len(layer_ids):
        owner_idx = np.argmax(per_layer_norm, axis=2)
        owner_layer = np.where(
            np.any(per_layer_norm > 0.0, axis=2),
            np.asarray(layer_ids, dtype=np.int64)[owner_idx],
            -1,
        )
    owner_pit = pit_id_map.copy()

    layer_summary: dict[int, dict] = {}
    for layer_id in layer_ids:
        li = idx[layer_id]
        mask = composite.layer_presence[:, :, li]
        td_vec = (
            np.mean(thickness_delta[:, :, li][mask], axis=0)
            if mask.any()
            else np.zeros(3)
        )
        od_vec = (
            np.mean(opacity_delta[:, :, li][mask], axis=0)
            if mask.any()
            else np.zeros(3)
        )
        total_vec = (
            np.mean(total[:, :, li][mask], axis=0) if mask.any() else np.zeros(3)
        )
        layer_summary[layer_id] = {
            "layer_id": layer_id,
            "pixel_count": int(mask.sum()),
            "thickness_shift_mean_rgb": [float(x) for x in td_vec],
            "thickness_shift_direction_rgb": _direction(td_vec)[0],
            "thickness_shift_direction_label": _direction(td_vec)[1],
            "thickness_shift_magnitude": float(
                np.mean(
                    np.linalg.norm(thickness_delta[:, :, li][mask], axis=1)
                )
                if mask.any()
                else 0.0
            ),
            "opacity_weighted_shift_mean_rgb": [float(x) for x in od_vec],
            "opacity_weighted_shift_direction_rgb": _direction(od_vec)[0],
            "opacity_weighted_shift_direction_label": _direction(od_vec)[1],
            "opacity_weighted_shift_magnitude": float(
                np.mean(np.linalg.norm(opacity_delta[:, :, li][mask], axis=1))
                if mask.any()
                else 0.0
            ),
            "total_shift_mean_rgb": [float(x) for x in total_vec],
            "total_shift_direction_rgb": _direction(total_vec)[0],
            "total_shift_direction_label": _direction(total_vec)[1],
            "total_shift_magnitude": float(
                np.mean(np.linalg.norm(total[:, :, li][mask], axis=1))
                if mask.any()
                else 0.0
            ),
            "mean_reference_alpha_from_shell": float(
                np.nanmean(alpha_ref_array[:, :, li])
                if np.any(~np.isnan(alpha_ref_array[:, :, li]))
                else 0.0
            ),
        }

    per_layer_over = {}
    for layer_id in layer_ids:
        per_layer_over[str(layer_id)] = int(
            (over_mask & (owner_layer == layer_id)).sum()
        )
    per_pit_over = {}
    for pi, pit in enumerate(scene.pits):
        per_pit_over[pit.pit_id] = int((over_mask & (owner_pit == pi)).sum())
    ys, xs = np.nonzero(over_mask)
    bbox = None
    if xs.size:
        bbox = {
            "u_min": int(xs.min()),
            "v_min": int(ys.min()),
            "u_max": int(xs.max()),
            "v_max": int(ys.max()),
        }
    over_summary = {
        "tolerance_rgb_l2": float(tolerance),
        "over_tolerance_pixel_count": int(over_mask.sum()),
        "over_tolerance_fraction": float(over_mask.sum() / (h * w)),
        "bbox": bbox,
        "per_owner_layer": per_layer_over,
        "per_pit": per_pit_over,
    }
    return ColorAuditResult(
        layer_ids=layer_ids,
        pit_ids=tuple(p.pit_id for p in scene.pits),
        total_delta=total,
        thickness_delta=thickness_delta,
        opacity_delta=opacity_delta,
        tint_residual=residual,
        pixel_delta=pixel_delta,
        over_mask=over_mask,
        owner_layer=owner_layer,
        owner_pit=owner_pit,
        layer_summary=layer_summary,
        over_summary=over_summary,
        tolerance=tolerance,
    )
