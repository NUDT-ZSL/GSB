"""Resolution-budget allocation driven by screen coverage and depth rate."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .cascade import SplitPlan
from .config import CascadeConfig, RenderConfig

DEPTH_RATE_REFERENCE = 0.01
DEPTH_RATE_GAIN = 1.0


@dataclass
class ScreenStatistics:
    coverage_pixels: list[int]
    screen_area_fraction: list[float]
    depth_gradient_rms: list[float]
    median_depth: list[float]
    detail_sample_counts: list[int] = field(default_factory=list)


@dataclass
class AllocationItem:
    cascade_id: int
    resolution_width: int
    resolution_height: int
    resolution: int
    budget_cap_pixels: int | None
    budget_used_pixels: int
    coverage_pixels: int
    screen_area_fraction: float
    depth_gradient_rms: float
    median_depth: float
    light_span: float
    texel_world: float
    screen_pixel_world: float
    footprint_ratio: float
    depth_rate_factor: float
    error_coefficient: float
    pixel_error_estimate: float
    error_energy: float
    detail_sample_count: int = 0
    detail_density_per_meter: float = 0.0
    detail_factor: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class AllocationResult:
    items: list[AllocationItem]
    budget_mode: str
    total_budget_pixels: int
    used_budget_pixels: int
    remaining_budget_pixels: int
    recycled_budget_pixels: int
    notes: list[str] = field(default_factory=list)

    def table_rows(self) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.items]

    def resolution_map(self) -> dict[int, int]:
        return {item.cascade_id: item.resolution for item in self.items}


def compute_screen_statistics(
    depth_buffer: np.ndarray,
    plan: SplitPlan,
    detail_depths: np.ndarray | None = None,
) -> ScreenStatistics:
    depth = np.asarray(depth_buffer, dtype=np.float64)
    valid = np.isfinite(depth) & (depth > 0.0) & (depth < 1e6)
    depth_safe = np.where(valid, depth, 0.0)
    boundaries = plan.boundaries
    hard = np.digitize(depth, boundaries[1:-1])
    hard = np.clip(hard, 0, len(plan.rows) - 1)
    horizontal_diff = np.abs(depth_safe[:, 1:] - depth_safe[:, :-1])
    horizontal_pair = valid[:, 1:] & valid[:, :-1] & (hard[:, 1:] == hard[:, :-1])
    vertical_diff = np.abs(depth_safe[1:, :] - depth_safe[:-1, :])
    vertical_pair = valid[1:, :] & valid[:-1, :] & (hard[1:, :] == hard[:-1, :])

    coverage: list[int] = []
    fractions: list[float] = []
    rates: list[float] = []
    medians: list[float] = []
    detail_counts = [0 for _ in plan.rows]
    if detail_depths is not None and detail_depths.size:
        detail_hard = np.digitize(np.asarray(detail_depths, dtype=np.float64), boundaries[1:-1])
        detail_hard = np.clip(detail_hard, 0, len(plan.rows) - 1)
        for cascade_id in range(len(plan.rows)):
            detail_counts[cascade_id] = int(np.count_nonzero(detail_hard == cascade_id))
    total_pixels = int(depth.size)
    for row in plan.rows:
        mask = valid & (hard == row.cascade_id)
        count = int(np.count_nonzero(mask))
        coverage.append(count)
        fractions.append(count / max(1, total_pixels))
        if count > 0:
            gradient_parts = []
            h_values = horizontal_diff[horizontal_pair & (hard[:, 1:] == row.cascade_id)]
            v_values = vertical_diff[vertical_pair & (hard[1:, :] == row.cascade_id)]
            if h_values.size:
                gradient_parts.append(h_values)
            if v_values.size:
                gradient_parts.append(v_values)
            gradient_values = np.concatenate(gradient_parts) if gradient_parts else np.array([0.0])
            cap = float(np.percentile(gradient_values, 99)) if gradient_values.size else 0.0
            clipped = np.minimum(gradient_values, cap)
            rates.append(float(np.sqrt(np.mean(clipped * clipped))))
            medians.append(float(np.median(depth[mask])))
        else:
            rates.append(0.0)
            medians.append(row.median_sample_depth)
    return ScreenStatistics(coverage, fractions, rates, medians, detail_counts)


def _screen_pixel_world(median_depth: float, render_config: RenderConfig) -> float:
    tan_half_fov = float(np.tan(np.radians(render_config.fov_y_deg) / 2.0))
    return float(2.0 * max(median_depth, 1e-6) * tan_half_fov / max(1, render_config.height))


def _depth_rate_factor(rate: float) -> float:
    return 1.0 + DEPTH_RATE_GAIN * min(max(rate, 0.0) / DEPTH_RATE_REFERENCE, 4.0)


def _error_energy(
    resolution: int,
    coverage_pixels: int,
    light_span: float,
    screen_pixel_world: float,
    depth_factor: float,
) -> float:
    if resolution <= 0:
        return float("inf")
    per_pixel = (light_span / resolution) / max(screen_pixel_world, 1e-9) * depth_factor
    return float(coverage_pixels * per_pixel)


def _largest_resolution(cap_pixels: int | None, config: CascadeConfig) -> int:
    minimum = int(config.min_resolution)
    maximum = int(config.max_resolution)
    if cap_pixels is None:
        return maximum
    upper = min(maximum, int(np.floor(np.sqrt(max(0, cap_pixels)))))
    if upper < minimum:
        raise ValueError(
            f"Resolution budget {cap_pixels} px cannot satisfy min resolution {minimum}: "
            f"minimum requires {minimum * minimum} texels"
        )
    step = max(1, int(config.resolution_step))
    return minimum + int(np.floor((upper - minimum) / step)) * step


def allocate_budgets(
    plan: SplitPlan,
    screen_stats: ScreenStatistics,
    light_spans: list[float],
    render_config: RenderConfig,
    cascade_config: CascadeConfig,
    detail_depths: np.ndarray | None = None,
) -> AllocationResult:
    count = len(plan.rows)
    if len(light_spans) != count:
        raise ValueError("Light span count does not match active cascade count")
    level_caps = cascade_config.level_budget_pixels
    if level_caps is not None and len(level_caps) != count:
        raise ValueError("level_budget_pixels length must equal cascade count")

    minimum = int(cascade_config.min_resolution)
    maximum = int(cascade_config.max_resolution)
    step = max(1, int(cascade_config.resolution_step))
    upper: list[int] = []
    for index in range(count):
        cap = int(level_caps[index]) if level_caps is not None else None
        cap_upper = min(maximum, int(np.floor(np.sqrt(cap))) if cap is not None else maximum)
        if cap_upper < minimum:
            raise ValueError(
                f"Cascade {index} budget {cap} is below min resolution {minimum} "
                f"({minimum * minimum} texels)"
            )
        upper.append(cap_upper)

    screen_world = [
        _screen_pixel_world(screen_stats.median_depth[i], render_config) for i in range(count)
    ]
    depth_factors = [_depth_rate_factor(screen_stats.depth_gradient_rms[i]) for i in range(count)]
    detail_counts = list(screen_stats.detail_sample_counts)
    if detail_depths is not None and detail_depths.size and not detail_counts:
        detail_hard = np.clip(
            np.digitize(np.asarray(detail_depths, dtype=np.float64), plan.boundaries[1:-1]),
            0,
            count - 1,
        )
        detail_counts = [int(np.count_nonzero(detail_hard == i)) for i in range(count)]
    detail_density = [
        detail_counts[i] / max(plan.rows[i].depth_span, 1e-6) for i in range(count)
    ]
    max_detail_density = max(detail_density) if detail_density else 0.0
    detail_factors = [
        1.0 + 1.25 * (density / max_detail_density if max_detail_density > 0 else 0.0)
        for density in detail_density
    ]
    error_factors = [depth_factors[i] * detail_factors[i] for i in range(count)]

    resolutions = [minimum for _ in range(count)]
    if cascade_config.budget_mode == "per_level":
        if level_caps is None:
            raise ValueError("budget_mode='per_level' requires level_budget_pixels")
        for index in range(count):
            resolutions[index] = _largest_resolution(int(level_caps[index]), cascade_config)
        total_budget = int(sum(int(cap) for cap in level_caps))
        used = int(sum(r * r for r in resolutions))
        remaining = total_budget - used
        recycled = max(0, remaining)
        notes = [
            "Per-level budgets are independent; each level uses the largest feasible resolution.",
            f"Unused per-level texel residues total {recycled} and remain as designer reserve.",
        ]
    else:
        total_budget = int(cascade_config.budget_pixels)
        used = int(sum(r * r for r in resolutions))
        if used > total_budget:
            raise ValueError(
                f"Minimum resolutions require {used} texels but shared budget is {total_budget}"
            )
        while True:
            best_choice: tuple[float, int, int, int] | None = None
            for index in range(count):
                next_resolution = resolutions[index] + step
                if next_resolution > upper[index]:
                    continue
                added_pixels = next_resolution * next_resolution - resolutions[index] * resolutions[index]
                if used + added_pixels > total_budget:
                    continue
                current_error = _error_energy(
                    resolutions[index],
                    screen_stats.coverage_pixels[index],
                    light_spans[index],
                    screen_world[index],
                    error_factors[index],
                )
                next_error = _error_energy(
                    next_resolution,
                    screen_stats.coverage_pixels[index],
                    light_spans[index],
                    screen_world[index],
                    error_factors[index],
                )
                benefit = current_error - next_error
                ratio = benefit / max(added_pixels, 1)
                if best_choice is None or ratio > best_choice[0]:
                    best_choice = (ratio, index, next_resolution, added_pixels)
            if best_choice is None:
                break
            _, index, next_resolution, added_pixels = best_choice
            resolutions[index] = next_resolution
            used += added_pixels
        remaining = total_budget - used
        capped = [i for i, r in enumerate(resolutions) if r >= upper[i]]
        notes = [
            "Shared pool allocated by greedy marginal error reduction per added shadow texel.",
            f"Budget={total_budget} texels; used={used}; unassigned reserve={remaining}.",
            "The reserve is recycled to the next parameter round rather than forced into blur.",
        ]
        if capped:
            notes.append("Cascades at cap/max resolution: " + ", ".join(map(str, capped)))
        recycled = remaining

    items: list[AllocationItem] = []
    for index, resolution in enumerate(resolutions):
        texel_world = light_spans[index] / resolution
        footprint = texel_world / max(screen_world[index], 1e-9)
        coefficient = (
            screen_stats.coverage_pixels[index]
            * light_spans[index]
            * error_factors[index]
            / max(screen_world[index], 1e-9)
        )
        pixel_error = (
            (light_spans[index] / resolution)
            / max(screen_world[index], 1e-9)
            * error_factors[index]
        )
        error_energy = coefficient / resolution
        cap = int(level_caps[index]) if level_caps is not None else None
        items.append(
            AllocationItem(
                cascade_id=index,
                resolution_width=resolution,
                resolution_height=resolution,
                resolution=resolution,
                budget_cap_pixels=cap,
                budget_used_pixels=resolution * resolution,
                coverage_pixels=screen_stats.coverage_pixels[index],
                screen_area_fraction=screen_stats.screen_area_fraction[index],
                depth_gradient_rms=screen_stats.depth_gradient_rms[index],
                median_depth=screen_stats.median_depth[index],
                light_span=light_spans[index],
                texel_world=texel_world,
                screen_pixel_world=screen_world[index],
                footprint_ratio=footprint,
                depth_rate_factor=depth_factors[index],
                error_coefficient=coefficient,
                pixel_error_estimate=float(pixel_error),
                error_energy=float(error_energy),
                detail_sample_count=detail_counts[index],
                detail_density_per_meter=detail_density[index],
                detail_factor=detail_factors[index],
            )
        )

    return AllocationResult(
        items=items,
        budget_mode=cascade_config.budget_mode,
        total_budget_pixels=total_budget,
        used_budget_pixels=sum(item.budget_used_pixels for item in items),
        remaining_budget_pixels=int(remaining),
        recycled_budget_pixels=int(recycled),
        notes=notes,
    )
