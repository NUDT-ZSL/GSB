"""Text-grid cascade diagnostics generated directly from pipeline arrays."""

from __future__ import annotations

from typing import Any

import numpy as np

from .allocation import AllocationResult
from .cascade import SplitPlan
from .config import AppConfig
from .shadow import SeamReport
from .io_utils import write_png
from pathlib import Path

CASCADE_COLORS = np.array(
    [
        [42, 116, 214],
        [34, 168, 124],
        [238, 178, 48],
        [214, 78, 128],
        [148, 96, 214],
        [80, 190, 220],
    ],
    dtype=np.uint8,
)


def build_text_grids(
    depth_buffer: np.ndarray,
    weights: np.ndarray,
    seam_report: SeamReport,
    plan: SplitPlan,
    config: AppConfig,
) -> dict[str, Any]:
    height, width = depth_buffer.shape
    cols = int(config.seams.diagnostic_cols)
    rows = int(config.seams.diagnostic_rows)
    coverage_lines: list[str] = []
    seam_lines: list[str] = []
    hotspot_cells: list[dict[str, Any]] = []

    for grid_row in range(rows):
        y0 = grid_row * height // rows
        y1 = max(y0 + 1, (grid_row + 1) * height // rows)
        coverage_chars: list[str] = []
        seam_chars: list[str] = []
        for grid_col in range(cols):
            x0 = grid_col * width // cols
            x1 = max(x0 + 1, (grid_col + 1) * width // cols)
            depth_block = depth_buffer[y0:y1, x0:x1]
            valid_block = np.isfinite(depth_block) & (depth_block > 0.0)
            if not np.any(valid_block):
                coverage_chars.append(".")
            else:
                hard = np.digitize(depth_block, plan.boundaries[1:-1])
                hard = np.clip(hard, 0, len(plan.rows) - 1)
                counts = np.bincount(hard[valid_block].ravel(), minlength=len(plan.rows))
                dominant = int(np.argmax(counts))
                coverage_chars.append(str(dominant) if dominant < 10 else chr(ord("A") + dominant - 10))

            is_transition = False
            is_hotspot = False
            for band_index, band in enumerate(plan.bands):
                band_mask = valid_block & (depth_block >= band.overlap_near) & (depth_block <= band.overlap_far)
                if np.any(band_mask):
                    is_transition = True
                step_patch = seam_report.step_maps[band_index][y0:y1, x0:x1]
                step_values = step_patch[band_mask]
                if step_values.size:
                    cell_step = float(np.percentile(step_values, config.seams.hotspot_percentile))
                    cell_mean = float(np.mean(step_values))
                    if cell_step > float(config.seams.luminance_tolerance):
                        is_hotspot = True
                        hotspot_cells.append(
                            {
                                "grid_row": grid_row,
                                "grid_col": grid_col,
                                "pair_id": f"cascade_{band.near_cascade_id}_cascade_{band.far_cascade_id}",
                                "cell_step_p{:d}".format(int(config.seams.hotspot_percentile)): cell_step,
                                "cell_step_mean": cell_mean,
                                "pixel_count": int(step_values.size),
                                "threshold": float(config.seams.luminance_tolerance),
                            }
                        )
            if is_hotspot:
                seam_chars.append("X")
            elif is_transition:
                seam_chars.append("=")
            else:
                seam_chars.append(".")
        coverage_lines.append("".join(coverage_chars))
        seam_lines.append("".join(seam_chars))

    return {
        "coverage_grid": "\n".join(coverage_lines),
        "seam_grid": "\n".join(seam_lines),
        "hotspot_cells": hotspot_cells,
        "cols": cols,
        "rows": rows,
    }


def _format_float(value: Any, digits: int = 4) -> str:
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    return f"{float(value):.{digits}f}"


def build_diagnostic_report(
    config: AppConfig,
    scene_summary: dict[str, Any],
    plan: SplitPlan,
    allocation: AllocationResult,
    seam_report: SeamReport,
    grids: dict[str, Any],
    incremental_info: dict[str, Any] | None = None,
) -> str:
    lines: list[str] = []
    lines.append("=" * 100)
    lines.append("TEA PROCESSING CASCADE SHADOW DIAGNOSTIC")
    lines.append("=" * 100)
    lines.append(
        f"seed={config.seed}  frame={plan.frame_index} ({plan.frame_phase})  "
        f"render={config.render.width}x{config.render.height}  mode={plan.split_mode}"
    )
    lines.append(
        f"requested_cascades={plan.requested_count}  active_cascades={plan.active_count}  "
        f"depth_distribution_samples={plan.distribution_count}"
    )
    samples = scene_summary.get("depth_samples", {})
    near_sample = samples.get("near_dense_rolling", {})
    far_sample = samples.get("far_sparse_baking", {})
    if near_sample:
        lines.append(
            "depth samples: near_dense_rolling "
            f"n={near_sample.get('count')} median={_format_float(near_sample.get('median', 0), 3)}m "
            f"iqr={_format_float(near_sample.get('iqr', 0), 3)}m | far_sparse_baking "
            f"n={far_sample.get('count')} median={_format_float(far_sample.get('median', 0), 3)}m "
            f"iqr={_format_float(far_sample.get('iqr', 0), 3)}m"
        )
    if incremental_info:
        lines.append(
            "incremental: "
            f"rerasterized={incremental_info.get('rerasterized_cascades', [])} "
            f"reused={incremental_info.get('reused_cascades', [])} "
            f"full_pixel_max_abs_diff={incremental_info.get('max_abs_diff', 'n/a')}"
        )

    lines.append("")
    lines.append("SPLIT TABLE (camera optical-axis depth, meters)")
    header = f"{'id':>2} {'near':>8} {'far':>8} {'span':>7} {'samp':>6} {'median':>8} {'active':>6}"
    lines.append(header)
    lines.append("-" * len(header))
    for row in plan.rows:
        lines.append(
            f"{row.cascade_id:>2} {row.near_depth:8.4f} {row.far_depth:8.4f} {row.depth_span:7.4f} "
            f"{row.sample_count:6d} {row.median_sample_depth:8.4f} {'yes' if row.active else 'no':>6}"
        )
    lines.append("")
    lines.append("RESOLUTION ALLOCATION (minimum floor=%d, budget mode=%s)" % (
        config.cascades.min_resolution, allocation.budget_mode
    ))
    header = (
        f"{'id':>2} {'res':>5} {'used_px':>10} {'area%':>7} {'grad_rms':>9} "
        f"{'span':>7} {'texel':>9} {'err_px':>8} {'energy':>12}"
    )
    lines.append(header)
    lines.append("-" * len(header))
    for item in allocation.items:
        lines.append(
            f"{item.cascade_id:>2} {item.resolution:>5} {item.budget_used_pixels:>10d} "
            f"{item.screen_area_fraction * 100:6.2f}% {item.depth_gradient_rms:9.5f} "
            f"{item.light_span:7.3f} {item.texel_world:9.5f} {item.pixel_error_estimate:8.4f} "
            f"{item.error_energy:12.1f}"
        )
    lines.append(
        f"budget total={allocation.total_budget_pixels} used={allocation.used_budget_pixels} "
        f"remaining/recycled={allocation.recycled_budget_pixels}"
    )
    for note in allocation.notes:
        lines.append(f"  allocation note: {note}")

    lines.append("")
    lines.append("TRANSITION BANDS AND SEAM METRICS")
    header = (
        f"{'pair':>16} {'boundary':>9} {'width':>7} {'step_p95':>9} {'step_mean':>9} "
        f"{'stripe':>8} {'hot':>5} {'status':>8}"
    )
    lines.append(header)
    lines.append("-" * len(header))
    for metric in seam_report.metrics:
        status = "VIOLATION" if metric["exceeds_tolerance"] else "PASS"
        lines.append(
            f"{metric['pair_id']:>16} {metric['boundary_depth']:9.4f} "
            f"{metric['transition_width_effective']:7.3f} {metric['luminance_step']:9.5f} "
            f"{metric['luminance_step_mean']:9.5f} {metric['stripe_strength_rms']:8.5f} "
            f"{metric['hotspot_pixels']:5d} {status:>8}"
        )
    lines.append(
        f"tolerances: luminance_step<={config.seams.luminance_tolerance} "
        f"(percentile={config.cascades.metric_percentile}); "
        f"stripe_rms<={config.seams.stripe_tolerance}"
    )
    if seam_report.violations:
        lines.append("VIOLATING CASCADE PAIRS:")
        for violation in seam_report.violations:
            lines.append(
                f"  - {violation['pair_id']}: measured_luminance_step="
                f"{violation['luminance_step']:.6f}, threshold={violation['luminance_tolerance']:.6f}, "
                f"stripe={violation['stripe_strength_rms']:.6f}"
            )
    else:
        lines.append("VIOLATING CASCADE PAIRS: none")

    lines.append("")
    lines.append(
        f"COVERAGE GRID ({grids['cols']}x{grids['rows']}); digits are cascade IDs; "
        "'.' is no rendered geometry"
    )
    for item in allocation.items:
        lines.append(
            f"  legend {item.cascade_id}: {item.resolution}x{item.resolution} shadow map, "
            f"coverage={item.coverage_pixels} px, estimated_pixel_error={item.pixel_error_estimate:.4f}"
        )
    lines.append(grids["coverage_grid"])

    lines.append("")
    lines.append(
        f"SEAM GRID ({grids['cols']}x{grids['rows']}); '.' outside bands, "
        "'=' transition overlap, 'X' local step above luminance tolerance"
    )
    lines.append(grids["seam_grid"])
    if grids["hotspot_cells"]:
        lines.append("HOTSPOT CELLS (aggregated from the same per-pixel step maps):")
        for cell in grids["hotspot_cells"][:80]:
            step_key = next(key for key in cell if key.startswith("cell_step_p"))
            lines.append(
                f"  grid[row={cell['grid_row']:02d},col={cell['grid_col']:02d}] "
                f"{cell['pair_id']} {step_key}={cell[step_key]:.5f} "
                f"mean={cell['cell_step_mean']:.5f} pixels={cell['pixel_count']}"
            )
        if len(grids["hotspot_cells"]) > 80:
            lines.append(f"  ... {len(grids['hotspot_cells']) - 80} additional hotspot cells omitted")
    else:
        lines.append("HOTSPOT CELLS: none")
    lines.append("")
    lines.append("All grid symbols are aggregated from split rows, blend bands and seam step arrays.")
    return "\n".join(lines) + "\n"


def write_diagnostic_overlay(
    path: str | Path,
    depth_buffer: np.ndarray,
    weights: np.ndarray,
    seam_report: SeamReport,
    config: AppConfig,
) -> Path:
    height, width = depth_buffer.shape
    overlay = np.full((height, width, 3), 24, dtype=np.uint8)
    valid = np.isfinite(depth_buffer) & (depth_buffer > 0.0)
    dominant = np.argmax(weights, axis=0)
    for cascade_id in range(weights.shape[0]):
        mask = valid & (dominant == cascade_id)
        overlay[mask] = CASCADE_COLORS[cascade_id % len(CASCADE_COLORS)]
    for band_index, band in enumerate(seam_report.metrics):
        band_mask = valid & (
            depth_buffer >= band["overlap_near_depth"]
        ) & (depth_buffer <= band["overlap_far_depth"])
        overlay[band_mask] = (245, 205, 70)
    hotspot_mask = np.zeros((height, width), dtype=bool)
    for step_map in seam_report.step_maps:
        hotspot_mask |= step_map > float(config.seams.luminance_tolerance)
    overlay[hotspot_mask] = (235, 45, 45)
    return write_png(path, overlay)
