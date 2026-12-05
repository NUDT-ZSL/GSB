from __future__ import annotations

from typing import Any

import numpy as np

from .config import AnalysisConfig
from .morphology import bbox_polygon, connected_components
from .types import ReviewItem


CATEGORY_ORDER = {"热斑": 0, "阴影残留": 1, "探测器残差": 2}


def temperature_metrics(component_map_mk: np.ndarray, config: AnalysisConfig) -> dict[str, float]:
    values = np.asarray(component_map_mk, dtype=np.float64).ravel()
    mean_mk = float(values.mean())
    std_mk = float(values.std(ddof=0))
    minimum_mk = float(values.min())
    maximum_mk = float(values.max())
    range_mk = maximum_mk - minimum_mk
    if std_mk > 1.0e-9:
        skew = float(np.mean(((values - mean_mk) / std_mk) ** 3))
    else:
        skew = 0.0
    breached: list[str] = []
    ratios: list[float] = []
    if std_mk > config.std_review_mk:
        breached.append("std")
        ratios.append(std_mk / config.std_review_mk)
    if range_mk > config.range_review_mk:
        breached.append("range")
        ratios.append(range_mk / config.range_review_mk)
    if abs(skew) > config.skew_review_abs:
        breached.append("skew_abs")
        ratios.append(abs(skew) / config.skew_review_abs)
    severity = max(ratios) if ratios else 0.0
    if severity >= 1.5:
        level = "urgent"
    elif severity > 0.0:
        level = "warning"
    else:
        level = "normal"
    return {
        "mean_c": mean_mk / 1000.0,
        "std_mk": std_mk,
        "std_c": std_mk / 1000.0,
        "min_mk": minimum_mk,
        "max_mk": maximum_mk,
        "range_mk": range_mk,
        "range_c": range_mk / 1000.0,
        "skew": skew,
        "severity": severity,
        "level": level,
        "breached": breached,
    }


def _touches_border(points: np.ndarray, width: int, height: int, margin: int = 3) -> bool:
    return bool(
        points[:, 0].min() <= margin
        or points[:, 1].min() <= margin
        or points[:, 0].max() >= height - 1 - margin
        or points[:, 1].max() >= width - 1 - margin
    )


def build_review_items(
    component_id: str,
    component_map_mk: np.ndarray,
    metrics: dict[str, Any],
    *,
    config: AnalysisConfig,
    fallback_frames: int,
) -> list[ReviewItem]:
    values = np.asarray(component_map_mk, dtype=np.float64)
    height, width = values.shape
    mean_value = float(values.mean())
    std_value = float(values.std(ddof=0))
    breached = list(metrics.get("breached", []))
    severity = float(metrics.get("severity", 0.0))
    level = str(metrics.get("level", "normal"))
    if severity <= 0.0 or not breached:
        return []

    sigma_floor_mk = 600.0
    high_limit = mean_value + max(
        float(config.hot_region_sigma) * std_value,
        sigma_floor_mk,
    )
    low_limit = mean_value - max(
        float(config.hot_region_sigma) * std_value,
        sigma_floor_mk,
    )
    items: list[ReviewItem] = []
    used_categories: set[str] = set()

    for category, mask, extremum in (
        ("热斑", values >= high_limit, float(values.max())),
        ("阴影残留", values <= low_limit, float(values.min())),
    ):
        components = connected_components(mask)
        for points in components:
            if len(points) < int(config.min_region_pixels):
                continue
            real_category = category
            if category == "阴影残留":
                if fallback_frames > 0 or _touches_border(points, width, height):
                    real_category = "探测器残差"
            if real_category in used_categories:
                continue
            used_categories.add(real_category)
            polygon = bbox_polygon(points, width, height)
            if category == "热斑":
                detail = f"高温区域 {len(points)} 像素，峰值 {extremum / 1000.0:.2f} C"
            else:
                detail = f"低温区域 {len(points)} 像素，谷值 {extremum / 1000.0:.2f} C"
            items.append(
                ReviewItem(
                    component_id=component_id,
                    category=real_category,
                    polygon=polygon,
                    metrics_breached=breached,
                    severity=severity,
                    level=level,
                    region_pixels=int(len(points)),
                    detail=detail,
                )
            )
            break

    if not items:
        if float(metrics.get("skew", 0.0)) >= 0.0:
            category = "热斑"
        else:
            category = "阴影残留"
        polygon = [(0, 0), (width - 1, 0), (width - 1, height - 1), (0, height - 1)]
        items.append(
            ReviewItem(
                component_id=component_id,
                category=category,
                polygon=polygon,
                metrics_breached=breached,
                severity=severity,
                level=level,
                region_pixels=int(values.size),
                detail="指标超限但未形成孤立区域，建议复核整块组件",
            )
        )

    return items


def sort_review_items(items: list[ReviewItem]) -> list[ReviewItem]:
    return sorted(
        items,
        key=lambda item: (
            -float(item.severity),
            CATEGORY_ORDER.get(item.category, 99),
            item.component_id,
        ),
    )
