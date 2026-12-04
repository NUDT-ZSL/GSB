from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .color import (
    hue_shift_degrees,
    lab_chroma,
    lab_hue_degrees,
    lab_to_rgb,
    rgb_to_lab,
)
from .params import MappingParams, TargetGamut


@dataclass(frozen=True)
class GamutResult:
    mapped_rgb: np.ndarray
    mapped_lossless_rgb: np.ndarray
    hue_shift_map: np.ndarray
    original_hue_map: np.ndarray
    mapped_hue_map: np.ndarray
    outside_gamut_mask: np.ndarray
    exceeded_mask: np.ndarray
    out_of_gamut_records: list[dict[str, float | int]]
    violation_records: list[dict[str, float | int]]
    hue_shift_distribution: dict[str, int]
    hue_shift_stats: dict[str, float]
    limit_deg: float


def _is_inside_gamut(lab: np.ndarray, gamut: TargetGamut) -> np.ndarray:
    lightness = lab[..., 0]
    chroma = lab_chroma(lab)
    return (
        (lightness >= gamut.l_min)
        & (lightness <= gamut.l_max)
        & (chroma <= gamut.chroma_max)
    )


def _to_boundary_lab(lab: np.ndarray, gamut: TargetGamut) -> np.ndarray:
    target = lab.copy()
    target[..., 0] = np.clip(target[..., 0], gamut.l_min, gamut.l_max)
    chroma = lab_chroma(target)
    ratio = np.ones_like(chroma)
    nonzero = chroma > 1e-12
    ratio[nonzero] = np.minimum(1.0, gamut.chroma_max / chroma[nonzero])
    target[..., 1] *= ratio
    target[..., 2] *= ratio
    return target


def _hue_distribution(shifts: np.ndarray, limit: float) -> dict[str, int]:
    if limit <= 0.0:
        return {
            "equal_0": int(np.count_nonzero(shifts == 0.0)),
            "over_limit": int(np.count_nonzero(shifts > 0.0)),
        }
    edges = sorted({0.0, limit * 0.25, limit * 0.5, limit * 0.75, limit})
    bins: list[tuple[str, float, float]] = []
    for lower, upper in zip(edges[:-1], edges[1:]):
        bins.append((f"{lower:.6g}_to_{upper:.6g}", lower, upper))
    distribution: dict[str, int] = {}
    for name, lower, upper in bins:
        if upper == edges[-1]:
            count = int(np.count_nonzero((shifts >= lower) & (shifts <= upper)))
        else:
            count = int(np.count_nonzero((shifts >= lower) & (shifts < upper)))
        distribution[name] = count
    distribution["over_limit"] = int(np.count_nonzero(shifts > limit))
    return distribution


def map_single_lossless(
    rgb: np.ndarray,
    params: MappingParams,
) -> tuple[bool, np.ndarray, float, float, float]:
    lab = rgb_to_lab(np.asarray(rgb, dtype=np.uint8))
    original_hue = float(lab_hue_degrees(lab))
    inside = bool(_is_inside_gamut(lab.reshape(1, 3), params.target_gamut)[0])
    if inside:
        return False, np.asarray(rgb, dtype=np.uint8).copy(), 0.0, original_hue, original_hue

    desired = _to_boundary_lab(lab, params.target_gamut)
    mapped_rgb = lab_to_rgb(desired)
    mapped_hue = float(lab_hue_degrees(rgb_to_lab(mapped_rgb)))
    shift = abs(float(hue_shift_degrees(original_hue, mapped_hue)))
    if shift > params.hue_shift_limit_deg:
        for fraction in np.linspace(0.95, 0.05, 19):
            candidate_lab = lab + fraction * (desired - lab)
            if not bool(
                _is_inside_gamut(candidate_lab.reshape(1, 3), params.target_gamut)[0]
            ):
                continue
            candidate_rgb = lab_to_rgb(candidate_lab)
            candidate_hue = float(lab_hue_degrees(rgb_to_lab(candidate_rgb)))
            candidate_shift = abs(
                float(hue_shift_degrees(original_hue, candidate_hue))
            )
            if candidate_shift <= params.hue_shift_limit_deg:
                mapped_rgb = candidate_rgb
                mapped_hue = candidate_hue
                shift = candidate_shift
                break
    return True, mapped_rgb, shift, original_hue, mapped_hue


def build_gamut_result_from_maps(
    fused_rgb: np.ndarray,
    damage_mask: np.ndarray,
    mapped_rgb: np.ndarray,
    hue_shift_map: np.ndarray,
    original_hue_map: np.ndarray,
    mapped_hue_map: np.ndarray,
    outside_gamut_mask: np.ndarray,
    params: MappingParams,
) -> GamutResult:
    fused = np.asarray(fused_rgb, dtype=np.uint8)
    mask = np.asarray(damage_mask, dtype=np.uint8)
    lossless = mask == 0
    exceeded = outside_gamut_mask & (hue_shift_map > params.hue_shift_limit_deg)
    out_records: list[dict[str, float | int]] = []
    violation_records: list[dict[str, float | int]] = []
    for row, col in np.argwhere(outside_gamut_mask):
        row_i = int(row)
        col_i = int(col)
        lab_value = rgb_to_lab(fused[row_i, col_i])
        record: dict[str, float | int] = {
            "x": col_i,
            "y": row_i,
            "original_lightness": round(float(lab_value[0]), 6),
            "original_chroma": round(float(lab_chroma(lab_value)), 6),
            "original_hue_deg": round(float(original_hue_map[row_i, col_i]), 6),
            "mapped_hue_deg": round(float(mapped_hue_map[row_i, col_i]), 6),
            "hue_shift_deg": round(float(hue_shift_map[row_i, col_i]), 6),
            "exceeded": bool(exceeded[row_i, col_i]),
        }
        out_records.append(record)
        if exceeded[row_i, col_i]:
            violation_records.append(
                {
                    "x": col_i,
                    "y": row_i,
                    "damage_class": 0,
                    "original_hue_deg": record["original_hue_deg"],
                    "mapped_hue_deg": record["mapped_hue_deg"],
                    "hue_shift_deg": record["hue_shift_deg"],
                    "limit_deg": params.hue_shift_limit_deg,
                }
            )

    lossless_shifts = hue_shift_map[lossless]
    if lossless_shifts.size:
        hue_stats = {
            "mean_deg": round(float(np.mean(lossless_shifts)), 6),
            "p95_deg": round(float(np.percentile(lossless_shifts, 95)), 6),
            "max_deg": round(float(np.max(lossless_shifts)), 6),
        }
    else:
        hue_stats = {"mean_deg": 0.0, "p95_deg": 0.0, "max_deg": 0.0}
    mapped_lossless = np.zeros_like(fused)
    mapped_lossless[lossless] = mapped_rgb[lossless]
    return GamutResult(
        mapped_rgb=mapped_rgb,
        mapped_lossless_rgb=mapped_lossless,
        hue_shift_map=hue_shift_map,
        original_hue_map=original_hue_map,
        mapped_hue_map=mapped_hue_map,
        outside_gamut_mask=outside_gamut_mask,
        exceeded_mask=exceeded,
        out_of_gamut_records=out_records,
        violation_records=violation_records,
        hue_shift_distribution=_hue_distribution(
            lossless_shifts,
            params.hue_shift_limit_deg,
        ),
        hue_shift_stats=hue_stats,
        limit_deg=params.hue_shift_limit_deg,
    )


def map_lossless_gamut(
    fused_rgb: np.ndarray,
    damage_mask: np.ndarray,
    params: MappingParams,
) -> GamutResult:
    params.validate()
    fused = np.asarray(fused_rgb, dtype=np.uint8)
    mask = np.asarray(damage_mask, dtype=np.uint8)
    if fused.ndim != 3 or fused.shape[2] != 3:
        raise ValueError("fused_rgb must be HxWx3.")
    if mask.shape != fused.shape[:2]:
        raise ValueError("damage_mask must align with fused_rgb.")

    lossless = mask == 0
    fused_lab = rgb_to_lab(fused)
    original_hue = lab_hue_degrees(fused_lab)
    outside = lossless & ~_is_inside_gamut(fused_lab, params.target_gamut)
    mapped_rgb = fused.copy()
    mapped_hue = original_hue.copy()
    shift = np.zeros(mask.shape, dtype=np.float64)
    shift[~lossless] = 0.0

    for row, col in np.argwhere(outside):
        row_i = int(row)
        col_i = int(col)
        is_outside, pixel_rgb, pixel_shift, pixel_original_hue, pixel_mapped_hue = (
            map_single_lossless(fused[row_i, col_i], params)
        )
        mapped_rgb[row_i, col_i] = pixel_rgb
        shift[row_i, col_i] = pixel_shift
        mapped_hue[row_i, col_i] = pixel_mapped_hue
        original_hue[row_i, col_i] = pixel_original_hue
        if not is_outside:
            outside[row_i, col_i] = False
    return build_gamut_result_from_maps(
        fused,
        mask,
        mapped_rgb=mapped_rgb,
        hue_shift_map=shift,
        original_hue_map=original_hue,
        mapped_hue_map=mapped_hue,
        outside_gamut_mask=outside,
        params=params,
    )
