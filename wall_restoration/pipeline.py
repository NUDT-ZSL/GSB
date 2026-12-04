from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .color import lab_hue_degrees, lab_to_rgb, rgb_to_lab
from .contrast import (
    ContrastResult,
    local_contrast_map,
    measure_damage_contrast,
    summarize_contrast_maps,
)
from .fusion import FusionResult, fuse_layers
from .gamut import (
    GamutResult,
    build_gamut_result_from_maps,
    map_lossless_gamut,
    map_single_lossless,
)
from .params import MappingParams
from .quantization import QuantizationResult, quantization_boundaries, quantize_damage
from .errors import ParameterError
from .sample import CLASS_NAMES, LayerSet, validate_layers


@dataclass(frozen=True)
class PipelineResult:
    seed: int
    layers: LayerSet
    params: MappingParams
    fusion: FusionResult
    quantization: QuantizationResult
    gamut: GamutResult
    contrast: ContrastResult

    @property
    def fused_rgb(self) -> np.ndarray:
        return self.fusion.fused_rgb

    @property
    def region_class(self) -> np.ndarray:
        return self.fusion.region_class

    @property
    def quantized_rgb(self) -> np.ndarray:
        return self.quantization.quantized_rgb

    @property
    def level_map(self) -> np.ndarray:
        return self.quantization.level_map

    @property
    def mapped_rgb(self) -> np.ndarray:
        return self.gamut.mapped_rgb


def run_pipeline(layers: LayerSet, params: MappingParams, seed: int = 20260517) -> PipelineResult:
    params.validate()
    validate_layers(
        layers.base,
        layers.retouch,
        layers.damage,
        layers.damage_mask,
        layers.category_labels,
    )
    fusion = fuse_layers(
        layers.base,
        layers.retouch,
        layers.damage,
        layers.damage_mask,
        opacity=params.opacity,
        category_labels=layers.category_labels,
    )
    quantization = quantize_damage(fusion.fused_rgb, fusion.region_class, params)
    gamut = map_lossless_gamut(fusion.fused_rgb, fusion.region_class, params)
    contrast = measure_damage_contrast(
        quantization.enhanced_rgb,
        quantization.quantized_rgb,
        fusion.region_class,
        window=params.window,
        low_contrast_threshold=params.low_contrast_threshold,
    )
    return PipelineResult(
        seed=seed,
        layers=layers,
        params=params,
        fusion=fusion,
        quantization=quantization,
        gamut=gamut,
        contrast=contrast,
    )


@dataclass(frozen=True)
class IncrementalResult:
    result: PipelineResult
    changed_mask_pixels: np.ndarray
    recomputed_scope: np.ndarray
    recomputed_pixel_count: int
    blend_changed: bool
    emphasis_changed: bool
    diff_arrays: tuple[str, ...]
    diff_pixels: list[dict[str, object]]
    diff_count: int


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return mask.copy()
    padded = np.pad(mask, radius, mode="constant", constant_values=False)
    height, width = mask.shape
    output = np.zeros_like(mask, dtype=bool)
    for delta_y in range(-radius, radius + 1):
        for delta_x in range(-radius, radius + 1):
            output |= padded[
                radius + delta_y : radius + delta_y + height,
                radius + delta_x : radius + delta_x + width,
            ]
    return output


def incremental_recompute(
    previous: PipelineResult,
    *,
    new_mask: np.ndarray | None = None,
    new_params: MappingParams | None = None,
    full_reference: PipelineResult | None = None,
) -> IncrementalResult:
    new_params = new_params or previous.params
    new_params.validate()
    changed_parameter_fields = [
        name
        for name in new_params.to_dict()
        if name != "emphasis"
        and new_params.to_dict()[name] != previous.params.to_dict()[name]
    ]
    if changed_parameter_fields:
        raise ParameterError(
            "Incremental recompute supports mask or emphasis changes only.",
            parameter=changed_parameter_fields[0],
        )
    if new_mask is None:
        new_mask = previous.layers.damage_mask
    new_mask = np.asarray(new_mask, dtype=np.uint8)
    validate_layers(
        previous.layers.base,
        previous.layers.retouch,
        previous.layers.damage,
        new_mask,
        new_mask,
    )

    changed_mask_pixels = new_mask != previous.layers.damage_mask
    emphasis_changed = new_params.emphasis != previous.params.emphasis
    quant_scope = changed_mask_pixels | ((new_mask > 0) if emphasis_changed else False)
    gamut_scope = changed_mask_pixels
    contrast_scope = _dilate(quant_scope, new_params.window // 2)

    updated_layers = LayerSet(
        base=previous.layers.base,
        retouch=previous.layers.retouch,
        damage=previous.layers.damage,
        damage_mask=new_mask,
        category_labels=new_mask.copy(),
        region_truth=previous.layers.region_truth,
    )

    fused = previous.fusion.fused_rgb.copy()
    region_class = previous.fusion.region_class.copy()
    changed_coordinates = np.argwhere(changed_mask_pixels)
    if changed_coordinates.size:
        rows = changed_coordinates[:, 0]
        cols = changed_coordinates[:, 1]
        changed_mask_values = new_mask[rows, cols]
        blend = np.clip(
            np.rint(
                (1.0 - new_params.opacity)
                * previous.layers.base[rows, cols].astype(np.float64)
                + new_params.opacity
                * previous.layers.retouch[rows, cols].astype(np.float64)
            ),
            0,
            255,
        ).astype(np.uint8)
        fused[rows, cols] = np.where(
            (changed_mask_values > 0)[:, None],
            previous.layers.damage[rows, cols],
            blend,
        )
        region_class[rows, cols] = np.where(changed_mask_values > 0, changed_mask_values, 0)
    count_array = np.bincount(region_class.ravel(), minlength=4)
    pixel_counts = {CLASS_NAMES[index]: int(count_array[index]) for index in range(4)}
    pixel_counts["total"] = int(region_class.size)

    enhanced = previous.quantization.enhanced_rgb.copy()
    quantized = previous.quantization.quantized_rgb.copy()
    level_map = previous.quantization.level_map.copy()
    stretched = previous.quantization.stretched_lightness.copy()
    lower = previous.quantization.lower_bound.copy()
    upper = previous.quantization.upper_bound.copy()
    centers = previous.quantization.level_center.copy()
    boundaries = quantization_boundaries(new_params.levels)
    level_width = 100.0 / new_params.levels
    quant_coordinates = np.argwhere(quant_scope)
    if quant_coordinates.size:
        rows = quant_coordinates[:, 0]
        cols = quant_coordinates[:, 1]
        fused_pixels = fused[rows, cols]
        mask_values = new_mask[rows, cols]
        enhanced[rows, cols] = fused_pixels
        quantized[rows, cols] = fused_pixels
        level_map[rows, cols] = -1
        stretched[rows, cols] = -1.0
        lower[rows, cols] = -1.0
        upper[rows, cols] = -1.0
        centers[rows, cols] = -1.0
        damaged = mask_values > 0
        if np.any(damaged):
            damage_rows = rows[damaged]
            damage_cols = cols[damaged]
            damage_lab = rgb_to_lab(fused_pixels[damaged])
            stretched_lightness = np.clip(
                new_params.emphasis * (damage_lab[:, 0] - 50.0) + 50.0,
                0.0,
                100.0,
            )
            enhanced_lab = damage_lab.copy()
            enhanced_lab[:, 0] = stretched_lightness
            enhanced[damage_rows, damage_cols] = lab_to_rgb(enhanced_lab)
            level_index = np.searchsorted(
                boundaries[1:],
                stretched_lightness,
                side="right",
            )
            level_index = np.clip(level_index, 0, new_params.levels - 1).astype(np.int16)
            level_centers = (level_index.astype(np.float64) + 0.5) * level_width
            quantized_lab = damage_lab.copy()
            quantized_lab[:, 0] = level_centers
            quantized[damage_rows, damage_cols] = lab_to_rgb(quantized_lab)
            level_map[damage_rows, damage_cols] = level_index
            stretched[damage_rows, damage_cols] = stretched_lightness
            lower[damage_rows, damage_cols] = boundaries[level_index]
            upper[damage_rows, damage_cols] = boundaries[level_index + 1]
            centers[damage_rows, damage_cols] = level_centers
    level_counts = np.bincount(
        level_map[level_map >= 0].ravel(),
        minlength=new_params.levels,
    ).astype(np.int64)

    fusion_updated = FusionResult(
        fused_rgb=fused,
        region_class=region_class,
        pixel_counts=pixel_counts,
        opacity=new_params.opacity,
    )
    quantization_updated = QuantizationResult(
        enhanced_rgb=enhanced,
        quantized_rgb=quantized,
        level_map=level_map,
        level_counts=level_counts,
        boundaries=boundaries,
        stretched_lightness=stretched,
        lower_bound=lower,
        upper_bound=upper,
        level_center=centers,
        emphasis=new_params.emphasis,
        levels=new_params.levels,
    )

    mapped = previous.gamut.mapped_rgb.copy()
    mapped_lossless = previous.gamut.mapped_lossless_rgb.copy()
    hue_shift_map = previous.gamut.hue_shift_map.copy()
    original_hue = previous.gamut.original_hue_map.copy()
    mapped_hue = previous.gamut.mapped_hue_map.copy()
    outside = previous.gamut.outside_gamut_mask.copy()
    for row, col in np.argwhere(gamut_scope):
        row_i = int(row)
        col_i = int(col)
        if new_mask[row_i, col_i] == 0:
            (
                pixel_outside,
                pixel_rgb,
                pixel_shift,
                pixel_original_hue,
                pixel_mapped_hue,
            ) = map_single_lossless(fused[row_i, col_i], new_params)
            mapped[row_i, col_i] = pixel_rgb
            mapped_lossless[row_i, col_i] = pixel_rgb
            hue_shift_map[row_i, col_i] = pixel_shift
            original_hue[row_i, col_i] = pixel_original_hue
            mapped_hue[row_i, col_i] = pixel_mapped_hue
            outside[row_i, col_i] = pixel_outside
        else:
            mapped[row_i, col_i] = fused[row_i, col_i]
            mapped_lossless[row_i, col_i] = (0, 0, 0)
            hue_shift_map[row_i, col_i] = 0.0
            pixel_hue = float(lab_hue_degrees(rgb_to_lab(fused[row_i, col_i])))
            original_hue[row_i, col_i] = pixel_hue
            mapped_hue[row_i, col_i] = pixel_hue
            outside[row_i, col_i] = False
    gamut_updated = build_gamut_result_from_maps(
        fused,
        new_mask,
        mapped,
        hue_shift_map,
        original_hue,
        mapped_hue,
        outside,
        new_params,
    )

    before_map = previous.contrast.before_map.copy()
    after_map = previous.contrast.after_map.copy()
    contrast_coordinates = np.argwhere(contrast_scope)
    if contrast_coordinates.size:
        radius = new_params.window // 2
        row_start = max(0, int(contrast_coordinates[:, 0].min()) - radius)
        row_end = min(enhanced.shape[0], int(contrast_coordinates[:, 0].max()) + radius + 1)
        col_start = max(0, int(contrast_coordinates[:, 1].min()) - radius)
        col_end = min(enhanced.shape[1], int(contrast_coordinates[:, 1].max()) + radius + 1)
        before_crop = local_contrast_map(
            rgb_to_lab(enhanced[row_start:row_end, col_start:col_end])[..., 0],
            new_params.window,
        )
        after_crop = local_contrast_map(
            rgb_to_lab(quantized[row_start:row_end, col_start:col_end])[..., 0],
            new_params.window,
        )
        local_rows = contrast_coordinates[:, 0] - row_start
        local_cols = contrast_coordinates[:, 1] - col_start
        before_values = before_crop[local_rows, local_cols]
        after_values = after_crop[local_rows, local_cols]
        contrast_rows = contrast_coordinates[:, 0]
        contrast_cols = contrast_coordinates[:, 1]
        before_map[contrast_rows, contrast_cols] = before_values
        after_map[contrast_rows, contrast_cols] = after_values
    contrast_updated = summarize_contrast_maps(
        before_map,
        after_map,
        new_mask,
        window=new_params.window,
        low_contrast_threshold=new_params.low_contrast_threshold,
    )
    incremental_result = PipelineResult(
        seed=previous.seed,
        layers=updated_layers,
        params=new_params,
        fusion=fusion_updated,
        quantization=quantization_updated,
        gamut=gamut_updated,
        contrast=contrast_updated,
    )

    diff_arrays: list[str] = []
    diff_coordinate_set: set[tuple[int, int]] = set()
    if full_reference is not None:
        reference_arrays = full_arrays_for_comparison(full_reference)
        for name, reference_array in reference_arrays.items():
            incremental_array = full_arrays_for_comparison(incremental_result)[name]
            if incremental_array.shape != reference_array.shape:
                diff_arrays.append(name)
                continue
            unequal = np.argwhere(incremental_array != reference_array)
            if unequal.size:
                diff_arrays.append(name)
                diff_coordinate_set.update((int(row), int(col)) for row, col in unequal)
    diff_pixels: list[dict[str, object]] = []
    for row, col in sorted(diff_coordinate_set):
        diff_pixels.append(
            {
                "x": col,
                "y": row,
                "class": int(new_mask[row, col]) if 0 <= row < new_mask.shape[0] and 0 <= col < new_mask.shape[1] else 0,
                "class_name": CLASS_NAMES[
                    int(new_mask[row, col]) if 0 <= row < new_mask.shape[0] and 0 <= col < new_mask.shape[1] else 0
                ],
            }
        )
    return IncrementalResult(
        result=incremental_result,
        changed_mask_pixels=changed_mask_pixels,
        recomputed_scope=quant_scope | gamut_scope | contrast_scope | changed_mask_pixels,
        recomputed_pixel_count=int(
            np.count_nonzero(quant_scope | gamut_scope | contrast_scope | changed_mask_pixels)
        ),
        blend_changed=bool(emphasis_changed or np.any(changed_mask_pixels)),
        emphasis_changed=emphasis_changed,
        diff_arrays=tuple(diff_arrays),
        diff_pixels=diff_pixels,
        diff_count=len(diff_pixels),
    )


def full_arrays_for_comparison(result: PipelineResult) -> dict[str, np.ndarray]:
    return {
        "fused_rgb": result.fused_rgb,
        "region_class": result.region_class,
        "enhanced_rgb": result.quantization.enhanced_rgb,
        "quantized_rgb": result.quantized_rgb,
        "level_map": result.level_map,
        "mapped_rgb": result.mapped_rgb,
        "hue_shift_map": result.gamut.hue_shift_map,
        "contrast_before": result.contrast.before_map,
        "contrast_after": result.contrast.after_map,
        "low_contrast_mask": result.contrast.low_contrast_mask,
    }
