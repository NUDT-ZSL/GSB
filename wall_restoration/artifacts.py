from __future__ import annotations

import csv
import json
import hashlib
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .image_io import write_label_png, write_png
from .params import MappingParams
from .pipeline import IncrementalResult, PipelineResult, full_arrays_for_comparison
from .sample import CLASS_COLORS, CLASS_NAMES, CLASS_NAMES_ZH, save_sample
from .snapshot import level_map_rgb, parameter_version_id
from .verification import write_verification_truth


def write_json(path: str | Path, payload: Any) -> None:
    Path(path).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _write_csv(path: str | Path, fieldnames: list[str], rows: Iterable[dict[str, Any]]) -> None:
    with Path(path).open("w", newline="", encoding="utf-8") as file_handle:
        writer = csv.DictWriter(file_handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _float32(array: np.ndarray) -> np.ndarray:
    return np.asarray(array, dtype=np.float32)


def _gray_rgb(values: np.ndarray, value_min: float = 0.0, value_max: float = 100.0) -> np.ndarray:
    normalized = np.clip((values - value_min) / max(value_max - value_min, 1e-9), 0.0, 1.0)
    gray = np.rint(normalized * 255.0).astype(np.uint8)
    return np.repeat(gray[..., None], 3, axis=2)


def _hue_heatmap(values: np.ndarray, limit: float, lossless: np.ndarray) -> np.ndarray:
    maximum = max(limit, float(np.max(values)) if values.size else 1.0, 1.0)
    normalized = np.clip(values / maximum, 0.0, 1.0)
    red = np.rint(normalized * 220.0).astype(np.uint8)
    blue = np.rint((1.0 - normalized) * 210.0).astype(np.uint8)
    rgb = np.stack((red, np.full_like(red, 45), blue), axis=-1)
    rgb[~lossless] = (225, 222, 213)
    return rgb


def _class_boundary_overlay(fused_rgb: np.ndarray, region_class: np.ndarray) -> np.ndarray:
    boundary = np.zeros(region_class.shape, dtype=bool)
    height, width = region_class.shape
    for delta_row, delta_col in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        shifted = np.full_like(region_class, 255)
        source_row_start = max(0, delta_row)
        source_row_end = height + min(0, delta_row)
        source_col_start = max(0, delta_col)
        source_col_end = width + min(0, delta_col)
        target_row_start = max(0, -delta_row)
        target_row_end = target_row_start + (source_row_end - source_row_start)
        target_col_start = max(0, -delta_col)
        target_col_end = target_col_start + (source_col_end - source_col_start)
        shifted[target_row_start:target_row_end, target_col_start:target_col_end] = (
            region_class[source_row_start:source_row_end, source_col_start:source_col_end]
        )
        boundary |= shifted != region_class
    overlay = fused_rgb.copy().astype(np.float64)
    for class_id in range(4):
        class_boundary = boundary & (region_class == class_id)
        color = np.array(CLASS_COLORS[class_id], dtype=np.float64)
        overlay[class_boundary] = 0.28 * overlay[class_boundary] + 0.72 * color
    return np.clip(np.rint(overlay), 0, 255).astype(np.uint8)


def _montage(panels: list[np.ndarray]) -> np.ndarray:
    if not panels:
        raise ValueError("At least one diagnostic panel is required.")
    height, width = panels[0].shape[:2]
    for panel in panels:
        if panel.shape[:2] != (height, width):
            raise ValueError("All diagnostic panels must have the same dimensions.")
    columns = 3
    rows = (len(panels) + columns - 1) // columns
    gap = 8
    canvas = np.full(
        (rows * height + (rows - 1) * gap, columns * width + (columns - 1) * gap, 3),
        30,
        dtype=np.uint8,
    )
    for index, panel in enumerate(panels):
        row_index, column_index = divmod(index, columns)
        top = row_index * (height + gap)
        left = column_index * (width + gap)
        canvas[top : top + height, left : left + width] = panel
    return canvas


def save_fusion_artifacts(result: PipelineResult, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    np.save(directory / "fused_rgb.npy", result.fusion.fused_rgb)
    np.save(directory / "region_class.npy", result.fusion.region_class)
    write_png(directory / "fused_rgb.png", result.fusion.fused_rgb)
    write_label_png(directory / "region_class.png", result.fusion.region_class, CLASS_COLORS)
    write_png(
        directory / "fused_boundary_overlay.png",
        _class_boundary_overlay(result.fusion.fused_rgb, result.fusion.region_class),
    )
    write_json(
        directory / "pixel_counts.json",
        {
            "counts": result.fusion.pixel_counts,
            "opacity": result.params.opacity,
            "class_names": CLASS_NAMES,
            "class_names_zh": CLASS_NAMES_ZH,
        },
    )


def save_quantization_artifacts(result: PipelineResult, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    quantization = result.quantization
    np.save(directory / "quantized_rgb.npy", quantization.quantized_rgb)
    np.save(directory / "enhanced_rgb.npy", quantization.enhanced_rgb)
    np.save(directory / "level_map.npy", quantization.level_map)
    write_png(directory / "quantized_rgb.png", quantization.quantized_rgb)
    write_png(directory / "enhanced_rgb.png", quantization.enhanced_rgb)
    write_png(directory / "level_map.png", level_map_rgb(quantization.level_map, result.params.levels))
    np.savez_compressed(
        directory / "boundary_arrays.npz",
        stretched_lightness=_float32(quantization.stretched_lightness),
        lower_bound=_float32(quantization.lower_bound),
        upper_bound=_float32(quantization.upper_bound),
        level_center=_float32(quantization.level_center),
    )
    boundaries_payload = {
        "levels": result.params.levels,
        "emphasis": result.params.emphasis,
        "boundaries": [round(float(value), 9) for value in quantization.boundaries],
        "boundary_convention": "lower <= stretched_L < upper; final level includes L=100",
        "level_counts": [
            {
                "level": level,
                "lower": round(float(quantization.boundaries[level]), 9),
                "upper": round(float(quantization.boundaries[level + 1]), 9),
                "count": int(quantization.level_counts[level]),
            }
            for level in range(result.params.levels)
        ],
    }
    write_json(directory / "boundaries.json", boundaries_payload)

    records: list[dict[str, Any]] = []
    for row, col in np.argwhere(result.region_class > 0):
        row_i = int(row)
        col_i = int(col)
        level = int(quantization.level_map[row_i, col_i])
        records.append(
            {
                "x": col_i,
                "y": row_i,
                "damage_class": int(result.region_class[row_i, col_i]),
                "stretched_L": round(float(quantization.stretched_lightness[row_i, col_i]), 9),
                "level": level,
                "lower_bound": round(float(quantization.lower_bound[row_i, col_i]), 9),
                "upper_bound": round(float(quantization.upper_bound[row_i, col_i]), 9),
                "level_center": round(float(quantization.level_center[row_i, col_i]), 9),
            }
        )
    _write_csv(
        directory / "boundary_decision_records.csv",
        [
            "x",
            "y",
            "damage_class",
            "stretched_L",
            "level",
            "lower_bound",
            "upper_bound",
            "level_center",
        ],
        records,
    )


def save_gamut_artifacts(result: PipelineResult, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    gamut = result.gamut
    lossless = result.region_class == 0
    np.save(directory / "mapped_rgb.npy", gamut.mapped_rgb)
    np.save(directory / "mapped_lossless_rgb.npy", gamut.mapped_lossless_rgb)
    np.save(directory / "hue_shift_deg.npy", _float32(gamut.hue_shift_map))
    np.save(directory / "outside_gamut_mask.npy", gamut.outside_gamut_mask)
    np.save(directory / "hue_limit_exceeded_mask.npy", gamut.exceeded_mask)
    write_png(directory / "mapped_rgb.png", gamut.mapped_rgb)
    write_png(directory / "mapped_lossless_rgb.png", gamut.mapped_lossless_rgb)
    write_png(
        directory / "hue_shift_heatmap.png",
        _hue_heatmap(gamut.hue_shift_map, result.params.hue_shift_limit_deg, lossless),
    )
    write_png(
        directory / "hue_limit_exceeded_mask.png",
        np.where(
            gamut.exceeded_mask[..., None],
            np.array([210, 45, 45], dtype=np.uint8),
            np.array([230, 228, 219], dtype=np.uint8),
        ),
    )

    _write_csv(
        directory / "out_of_gamut_records.csv",
        [
            "x",
            "y",
            "original_lightness",
            "original_chroma",
            "original_hue_deg",
            "mapped_hue_deg",
            "hue_shift_deg",
            "exceeded",
        ],
        gamut.out_of_gamut_records,
    )
    _write_csv(
        directory / "hue_violations.csv",
        [
            "x",
            "y",
            "damage_class",
            "original_hue_deg",
            "mapped_hue_deg",
            "hue_shift_deg",
            "limit_deg",
        ],
        gamut.violation_records,
    )
    write_json(
        directory / "hue_violations.json",
        {
            "limit_deg": gamut.limit_deg,
            "violation_count": len(gamut.violation_records),
            "violations": gamut.violation_records,
        },
    )
    write_json(
        directory / "summary.json",
        {
            "target_gamut": result.params.target_gamut.to_dict(),
            "hue_shift_limit_deg": gamut.limit_deg,
            "lossless_pixel_count": int(np.count_nonzero(lossless)),
            "outside_gamut_count": int(np.count_nonzero(gamut.outside_gamut_mask)),
            "hue_limit_exceeded_count": int(np.count_nonzero(gamut.exceeded_mask)),
            "hue_shift_distribution": gamut.hue_shift_distribution,
            "hue_shift_stats": gamut.hue_shift_stats,
        },
    )


def save_contrast_artifacts(result: PipelineResult, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    contrast = result.contrast
    np.save(directory / "contrast_before.npy", _float32(contrast.before_map))
    np.save(directory / "contrast_after.npy", _float32(contrast.after_map))
    np.save(directory / "contrast_gain.npy", _float32(contrast.gain_map))
    np.save(directory / "low_contrast_mask.npy", contrast.low_contrast_mask)
    write_png(
        directory / "contrast_before.png",
        _gray_rgb(contrast.before_map, value_min=0.0, value_max=30.0),
    )
    write_png(
        directory / "contrast_after.png",
        _gray_rgb(contrast.after_map, value_min=0.0, value_max=30.0),
    )
    write_png(
        directory / "contrast_gain.png",
        _gray_rgb(contrast.gain_map, value_min=-20.0, value_max=20.0),
    )
    write_png(
        directory / "low_contrast_mask.png",
        np.where(
            contrast.low_contrast_mask[..., None],
            np.array([215, 77, 48], dtype=np.uint8),
            np.array([226, 223, 215], dtype=np.uint8),
        ),
    )
    _write_csv(
        directory / "low_contrast_points.csv",
        ["x", "y", "class", "class_name", "contrast_before", "contrast_after"],
        contrast.low_contrast_points,
    )
    write_json(
        directory / "low_contrast_regions.json",
        {
            "window": contrast.window,
            "threshold": contrast.threshold,
            "region_count": len(contrast.low_contrast_regions),
            "regions": contrast.low_contrast_regions,
        },
    )
    write_json(
        directory / "summary.json",
        {
            "window": contrast.window,
            "window_convention": "odd square window centered on each damage pixel, edge padding",
            "metric": "max(CIELAB L*) - min(CIELAB L*)",
            "low_contrast_threshold": contrast.threshold,
            "identifiability_index": round(contrast.identifiability_index, 9),
            "identifiability_formula": "mean(contrast_after over damage pixels) / 100",
            "contrast_before_mean": round(contrast.contrast_before_mean, 9),
            "contrast_after_mean": round(contrast.contrast_after_mean, 9),
            "contrast_gain_mean": round(contrast.contrast_gain_mean, 9),
            "low_contrast_pixel_count": len(contrast.low_contrast_points),
            "low_contrast_region_count": len(contrast.low_contrast_regions),
            "per_class": contrast.per_class,
        },
    )


def _low_points_html(result: PipelineResult, limit: int = 500) -> str:
    rows: list[str] = []
    for point in result.contrast.low_contrast_points[:limit]:
        rows.append(
            "<tr>"
            f"<td>{point['x']}</td><td>{point['y']}</td>"
            f"<td>{point['class_name']}</td>"
            f"<td>{point['contrast_after']}</td>"
            "</tr>"
        )
    if not rows:
        return "<p>No low-contrast damage pixels were marked.</p>"
    note = ""
    if len(result.contrast.low_contrast_points) > limit:
        note = (
            f"<p>Showing the first {limit} of {len(result.contrast.low_contrast_points)} points; "
            "the complete list is in <code>contrast/low_contrast_points.csv</code> and "
            "<code>diagnostics.json</code>.</p>"
        )
    return (
        note
        + "<table><thead><tr><th>x</th><th>y</th><th>class</th><th>contrast after</th></tr></thead>"
        + "<tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )


def save_diagnostics(result: PipelineResult, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    version_id = parameter_version_id(
        result.params,
        result.seed,
        result.layers.shape[0],
        result.layers.shape[1],
    )
    diagnostics = {
        "snapshot_version_id": version_id,
        "parameters": result.params.to_dict(),
        "quantization_level_counts": {
            str(level): int(count)
            for level, count in enumerate(result.quantization.level_counts)
        },
        "lossless_hue_shift_distribution": result.gamut.hue_shift_distribution,
        "lossless_hue_shift_stats": result.gamut.hue_shift_stats,
        "hue_limit_exceeded_count": int(np.count_nonzero(result.gamut.exceeded_mask)),
        "hue_limit_exceeded_pixels": result.gamut.violation_records,
        "low_contrast_threshold": result.contrast.threshold,
        "low_contrast_count": len(result.contrast.low_contrast_points),
        "low_contrast_regions": result.contrast.low_contrast_regions,
        "low_contrast_pixels": result.contrast.low_contrast_points,
        "identifiability_index": result.contrast.identifiability_index,
    }
    write_json(directory / "diagnostics.json", diagnostics)

    level_rows = "".join(
        f"<tr><td>{level}</td><td>{count}</td></tr>"
        for level, count in enumerate(result.quantization.level_counts)
    )
    hue_bins = "".join(
        f"<tr><td>{name}</td><td>{count}</td></tr>"
        for name, count in result.gamut.hue_shift_distribution.items()
    )
    region_rows = "".join(
        "<tr>"
        f"<td>{region['region_id']}</td>"
        f"<td>{region['pixel_count']}</td>"
        f"<td>{region['dominant_class']}</td>"
        f"<td>({region['bbox_x0']}, {region['bbox_y0']})-({region['bbox_x1']}, {region['bbox_y1']})</td>"
        f"<td>{region['mean_contrast_after']}</td>"
        "</tr>"
        for region in result.contrast.low_contrast_regions
    )
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>古建彩绘修复诊断视图</title>
<style>
body{{font-family:serif;margin:28px;background:#f7f4ec;color:#27251f}}
h1,h2{{margin:0 0 10px}} .meta{{margin-bottom:20px;color:#59544a}}
.grid{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:18px 0}}
.grid figure{{margin:0;background:#fff;border:1px solid #cfc7b6;padding:8px}}
.grid img{{width:100%;image-rendering:pixelated}} .grid figcaption{{font-size:12px;margin-top:5px}}
table{{border-collapse:collapse;background:#fff;margin:10px 0 22px}}
th,td{{border:1px solid #cfc7b6;padding:5px 8px;text-align:left}}
code{{background:#eee9dc;padding:1px 4px}}
</style></head><body>
<h1>古建彩绘修复诊断视图</h1>
<div class="meta">seed {result.seed} · snapshot <code>{version_id}</code> · {result.layers.shape[1]}×{result.layers.shape[0]} px</div>
<div class="grid">
<figure><img src="../images/base_layer.png"><figcaption>底色层</figcaption></figure>
<figure><img src="../images/retouch_layer.png"><figcaption>补配颜料层</figcaption></figure>
<figure><img src="../images/damage_layer.png"><figcaption>损伤层</figcaption></figure>
<figure><img src="../fusion/fused_boundary_overlay.png"><figcaption>融合呈图与损伤边界</figcaption></figure>
<figure><img src="../quantization/level_map.png"><figcaption>损伤量化色阶图</figcaption></figure>
<figure><img src="../gamut/mapped_rgb.png"><figcaption>色相约束色域映射</figcaption></figure>
<figure><img src="../contrast/contrast_before.png"><figcaption>量化前局部对比度</figcaption></figure>
<figure><img src="../contrast/contrast_after.png"><figcaption>量化后局部对比度</figcaption></figure>
<figure><img src="../contrast/low_contrast_mask.png"><figcaption>低对比度标记</figcaption></figure>
</div>
<h2>量化级像素归属</h2>
<table><thead><tr><th>level</th><th>pixels</th></tr></thead><tbody>{level_rows}</tbody></table>
<h2>无损区色相偏移分布</h2>
<table><thead><tr><th>shift bin (deg)</th><th>pixels</th></tr></thead><tbody>{hue_bins}</tbody></table>
<p>hue over-limit pixels: {int(np.count_nonzero(result.gamut.exceeded_mask))};
mean {result.gamut.hue_shift_stats['mean_deg']}°, p95 {result.gamut.hue_shift_stats['p95_deg']}°, max {result.gamut.hue_shift_stats['max_deg']}°.</p>
<h2>低对比度区域</h2>
<table><thead><tr><th>region</th><th>pixels</th><th>class</th><th>bbox (x0,y0)-(x1,y1)</th><th>mean contrast</th></tr></thead>
<tbody>{region_rows or '<tr><td colspan="5">none</td></tr>'}</tbody></table>
<h2>低对比度坐标标记</h2>
{_low_points_html(result)}
<h2>可辨识度</h2>
<p>index {result.contrast.identifiability_index:.6f}; mean before {result.contrast.contrast_before_mean:.6f};
mean after {result.contrast.contrast_after_mean:.6f}; mean gain {result.contrast.contrast_gain_mean:.6f}.</p>
</body></html>"""
    (directory / "diagnostic_view.html").write_text(html, encoding="utf-8")
    panels = [
        result.layers.base,
        result.layers.retouch,
        result.layers.damage,
        result.fusion.fused_rgb,
        _class_boundary_overlay(result.fusion.fused_rgb, result.fusion.region_class),
        level_map_rgb(result.quantization.level_map, result.params.levels),
        result.gamut.mapped_rgb,
        _gray_rgb(result.contrast.before_map, value_min=0.0, value_max=30.0),
        _gray_rgb(result.contrast.after_map, value_min=0.0, value_max=30.0),
        np.where(
            result.contrast.low_contrast_mask[..., None],
            np.array([215, 77, 48], dtype=np.uint8),
            np.array([226, 223, 215], dtype=np.uint8),
        ),
    ]
    write_png(directory / "diagnostic_view.png", _montage(panels))


def save_run_artifacts(
    result: PipelineResult,
    output_dir: str | Path,
) -> dict[str, Any]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    (root / "images").mkdir(parents=True, exist_ok=True)
    write_png(root / "images" / "base_layer.png", result.layers.base)
    write_png(root / "images" / "retouch_layer.png", result.layers.retouch)
    write_png(root / "images" / "damage_layer.png", result.layers.damage)
    write_label_png(root / "images" / "damage_mask_classes.png", result.layers.damage_mask, CLASS_COLORS)
    save_fusion_artifacts(result, root / "fusion")
    save_quantization_artifacts(result, root / "quantization")
    save_gamut_artifacts(result, root / "gamut")
    save_contrast_artifacts(result, root / "contrast")
    save_diagnostics(result, root / "diagnostics")
    verification = write_verification_truth(root, result)
    return verification


def _sha256_array(array: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(array).tobytes()).hexdigest()


def save_incremental_artifacts(
    incremental: IncrementalResult,
    full: PipelineResult,
    directory: str | Path,
) -> dict[str, Any]:
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    result = incremental.result
    np.save(target / "incremental_fused_rgb.npy", result.fusion.fused_rgb)
    np.save(target / "incremental_quantized_rgb.npy", result.quantization.quantized_rgb)
    np.save(target / "incremental_level_map.npy", result.quantization.level_map)
    np.save(target / "incremental_mapped_rgb.npy", result.gamut.mapped_rgb)
    np.save(target / "incremental_low_contrast_mask.npy", result.contrast.low_contrast_mask)
    np.save(target / "recomputed_scope.npy", incremental.recomputed_scope)
    np.save(target / "changed_mask_pixels.npy", incremental.changed_mask_pixels)
    write_png(target / "incremental_quantized_rgb.png", result.quantization.quantized_rgb)
    write_png(
        target / "recomputed_scope.png",
        np.where(
            incremental.recomputed_scope[..., None],
            np.array([42, 111, 161], dtype=np.uint8),
            np.array([232, 229, 220], dtype=np.uint8),
        ),
    )

    full_dir = target / "full_recompute"
    full_dir.mkdir(parents=True, exist_ok=True)
    full_arrays = full_arrays_for_comparison(full)
    for name, array in full_arrays.items():
        np.save(full_dir / f"{name}.npy", array)
    write_png(full_dir / "quantized_rgb.png", full.quantization.quantized_rgb)
    write_png(full_dir / "level_map.png", level_map_rgb(full.level_map, full.params.levels))

    incremental_arrays = full_arrays_for_comparison(result)
    comparisons: dict[str, dict[str, Any]] = {}
    all_equal = True
    for name, full_array in full_arrays.items():
        incremental_array = incremental_arrays[name]
        equal = bool(np.array_equal(incremental_array, full_array))
        all_equal &= equal
        comparisons[name] = {
            "equal": equal,
            "incremental_sha256": _sha256_array(incremental_array),
            "full_sha256": _sha256_array(full_array),
        }
    diff_payload = {
        "scenario": target.name,
        "parameters_before": full.params.to_dict(),
        "parameters_after": result.params.to_dict(),
        "changed_mask_pixel_count": int(np.count_nonzero(incremental.changed_mask_pixels)),
        "recomputed_pixel_count": incremental.recomputed_pixel_count,
        "emphasis_changed": incremental.emphasis_changed,
        "diff_array_names": list(incremental.diff_arrays),
        "diff_count": incremental.diff_count,
        "diff_pixels": incremental.diff_pixels,
        "array_comparison": comparisons,
        "all_arrays_equal": all_equal,
    }
    write_json(target / "diff_index.json", diff_payload)
    write_json(
        target / "scenario.json",
        {
            "parameters_before": diff_payload["parameters_before"],
            "parameters_after": diff_payload["parameters_after"],
            "changed_mask_pixel_count": int(np.count_nonzero(incremental.changed_mask_pixels)),
            "recomputed_pixel_count": incremental.recomputed_pixel_count,
            "diff_count": incremental.diff_count,
            "all_arrays_equal": all_equal,
        },
    )
    return diff_payload


def prepare_output_directories(output_dir: str | Path) -> Path:
    root = Path(output_dir)
    for name in (
        "images",
        "fusion",
        "quantization",
        "gamut",
        "contrast",
        "diagnostics",
        "verification",
        "snapshot",
        "incremental",
        "report",
    ):
        (root / name).mkdir(parents=True, exist_ok=True)
    return root
