"""整窗亮度分布汇总与异常色片待复核清单（业务要求 7）。"""

from __future__ import annotations

import numpy as np

from .compensation import CompensationReport
from .models import (
    OWNER_GAP,
    OWNER_LEAD,
    ReviewItem,
    SRC_LEAD,
    SRC_MIXED,
    SRC_OVERLAP,
    ViewResult,
)
from .topology import TopologyResult


def build_review_list(
    topology: TopologyResult,
    compensation: CompensationReport,
    neighborhood_threshold: float,
    flux_loss_threshold: float,
) -> list[ReviewItem]:
    """按邻域亮度偏差与叠压/铅条通量损失标定待复核色片。"""
    accounts = compensation.accounts
    luminance = {pid: accounts[pid].intrinsic_luminance for pid in accounts}
    review: list[ReviewItem] = []

    for pid in sorted(accounts):
        neighbors = sorted(topology.adjacency.get(pid, set()))
        if neighbors:
            neighbor_mean = sum(luminance[n] for n in neighbors) / len(neighbors)
            deviation = (
                abs(luminance[pid] - neighbor_mean) / neighbor_mean
                if neighbor_mean > 1e-12
                else 0.0
            )
        else:
            deviation = 0.0
        account = accounts[pid]
        material_area = max(account.raster_area, 1e-12)
        overlap_loss = account.overlapped_area / material_area
        lead_loss = account.lead_area / material_area
        flux_loss = (account.flux_pre - account.flux_post) / max(account.flux_pre, 1e-12)

        flagged = False
        if deviation > neighborhood_threshold:
            flagged = True
        if flux_loss > flux_loss_threshold:
            flagged = True
        if not flagged:
            continue

        if overlap_loss > lead_loss and overlap_loss > 0.0:
            source = SRC_OVERLAP
        elif lead_loss > overlap_loss and lead_loss > 0.0:
            source = SRC_LEAD
        elif overlap_loss > 0.0 and lead_loss > 0.0:
            source = SRC_MIXED
        else:
            source = SRC_MIXED
        review.append(
            ReviewItem(
                piece_id=pid,
                source=source,
                deviation=round(float(deviation), 9),
                view_id="ALL",
                detail=(
                    f"邻域亮度偏差={deviation:.4f}; 叠压损失={overlap_loss:.4f}; "
                    f"铅条损失={lead_loss:.4f}; 通量损失={flux_loss:.4f}"
                ),
            )
        )
    review.sort(key=lambda item: (item.piece_id, item.source))
    return review


def deviation_heatmap(
    view_result: ViewResult,
    topology: TopologyResult,
    compensation: CompensationReport,
) -> ViewResult:
    """生成视点像素亮度相对所属色片本征亮度的偏差热力。"""
    heat = np.zeros_like(view_result.brightness, dtype=np.float64)
    height, width = view_result.owner.shape
    id_order = sorted(topology.pieces)
    for r in range(height):
        for c in range(width):
            owner_idx = int(view_result.owner[r, c])
            if owner_idx in (OWNER_GAP, OWNER_LEAD):
                continue
            pid = id_order[owner_idx]
            intrinsic = compensation.accounts[pid].intrinsic_luminance
            rendered = view_result.brightness[r, c]
            denom = max(intrinsic, 1e-12)
            heat[r, c] = abs(rendered - intrinsic) / denom
    view_result.deviation_heat = heat
    return view_result


def window_distribution(compensation: CompensationReport) -> dict:
    """整窗透射亮度分布汇总统计。"""
    values = np.asarray(
        [accounts.flux_post for accounts in compensation.accounts.values()],
        dtype=np.float64,
    )
    if values.size == 0:
        return {"count": 0}
    return {
        "count": int(values.size),
        "total_flux": float(values.sum()),
        "mean_flux": float(values.mean()),
        "std_flux": float(values.std(ddof=0)),
        "min_flux": float(values.min()),
        "max_flux": float(values.max()),
        "median_flux": float(np.median(values)),
    }


def view_review_items(
    view_result: ViewResult,
    topology: TopologyResult,
    compensation: CompensationReport,
    rendered_threshold: float,
) -> list[ReviewItem]:
    """按视点偏差热力为偏差超限色片生成视点级复核条目。"""
    id_order = sorted(topology.pieces)
    items: list[ReviewItem] = []
    for owner_idx, pid in enumerate(id_order):
        selector = view_result.owner == owner_idx
        visibility = view_result.visibility.get(pid)
        if not np.any(selector):
            if visibility is not None and visibility.state in ("occluded", "partial"):
                items.append(
                    ReviewItem(
                        piece_id=pid,
                        source=SRC_OVERLAP,
                        deviation=round(1.0 - visibility.visible_ratio, 9),
                        view_id=view_result.spec.view_id,
                        detail=f"可见占比={visibility.visible_ratio:.4f}，状态={visibility.state}",
                    )
                )
            continue
        mean_heat = float(view_result.deviation_heat[selector].mean())
        visibility_flagged = (
            visibility is not None and visibility.state in ("occluded", "partial")
        )
        if mean_heat <= rendered_threshold and not visibility_flagged:
            continue
        deviation_value = max(mean_heat, 1.0 - visibility.visible_ratio if visibility else 0.0)
        account = compensation.accounts[pid]
        if account.overlapped_area >= account.lead_area and account.overlapped_area > 0.0:
            source = SRC_OVERLAP
        elif account.lead_area > 0.0:
            source = SRC_LEAD
        else:
            source = SRC_MIXED
        items.append(
            ReviewItem(
                piece_id=pid,
                source=source,
                deviation=round(float(deviation_value), 9),
                view_id=view_result.spec.view_id,
                detail=(
                    f"视点渲染平均偏差={mean_heat:.4f}; "
                    f"可见占比={visibility.visible_ratio if visibility else 1.0:.4f}"
                ),
            )
        )
    items.sort(key=lambda item: (item.piece_id, item.view_id))
    return items
