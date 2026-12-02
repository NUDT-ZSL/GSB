"""把逻辑作业编译为多个物理候选计划并做静态代价估计。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, asdict

from . import config
from .parser import QueryPredicates


@dataclass
class CatalogStats:
    total_tiles: int
    version_cache_rows: dict[int, int]


@dataclass
class PhysicalPlan:
    name: str
    description: str
    scan_bounds: dict
    est_scan_rows: int
    est_intermediate_rows: int
    est_cost: float

    def to_dict(self):
        return asdict(self)


def load_catalog(conn: sqlite3.Connection) -> CatalogStats:
    total = conn.execute("SELECT COUNT(*) FROM tiles").fetchone()[0]
    rows = conn.execute(
        "SELECT version_id, COUNT(*) FROM version_cache GROUP BY version_id"
    ).fetchall()
    return CatalogStats(total_tiles=total, version_cache_rows=dict(rows))


def compile_plans(pred: QueryPredicates, catalog: CatalogStats,
                  static_assumptions: dict):
    """产出空间优先与版本聚簇优先两个候选，并按静态代价升序排列。"""
    x_span = pred.x1 - pred.x0 + 1
    y_span = pred.y1 - pred.y0 + 1
    box_tiles = x_span * y_span
    n_version = catalog.version_cache_rows.get(pred.version_id, 0)
    s_space = float(static_assumptions["static_spatial_selectivity"])
    s_ver = float(static_assumptions["static_version_selectivity"])

    # 计划 S：先按空间范围扫描 tiles，再用版本索引探测 version_cache。
    # 扫描 box_tiles 行，每行一次版本探测，命中规模按版本选择率估算。
    s_scan_bounds = {
        "driving_table": "tiles",
        "tile_id_range": [pred.tile_lo, pred.tile_hi],
        "x_range": [pred.x0, pred.x1],
        "y_range": [pred.y0, pred.y1],
        "version_index_probe": pred.version_id,
    }
    s_est_scan = box_tiles
    s_est_inter = int(round(box_tiles * s_ver))
    s_cost = (
        box_tiles * config.COST_TILE_ROW
        + box_tiles * config.COST_FILTER
        + box_tiles * config.COST_PROBE
    )
    plan_spatial = PhysicalPlan(
        name="spatial_first",
        description="先按空间范围裁剪 tiles，再以版本键探测 version_cache",
        scan_bounds=s_scan_bounds,
        est_scan_rows=s_est_scan,
        est_intermediate_rows=s_est_inter,
        est_cost=round(s_cost, 4),
    )

    # 计划 V：先按版本键聚簇扫描 version_cache，再按空间范围过滤。
    # 扫描 n_version 行缓存，空间过滤后命中规模按空间选择率估算。
    v_scan_bounds = {
        "driving_table": "version_cache",
        "version_id": pred.version_id,
        "cache_row_count": n_version,
        "tile_id_filter_range": [pred.tile_lo, pred.tile_hi],
        "x_range": [pred.x0, pred.x1],
        "y_range": [pred.y0, pred.y1],
    }
    v_est_scan = n_version
    v_est_inter = int(round(n_version * s_space))
    v_cost = (
        n_version * config.COST_CACHE_ROW
        + n_version * config.COST_FILTER
        + v_est_inter * config.COST_PROBE
    )
    plan_version = PhysicalPlan(
        name="version_first",
        description="先按版本键聚簇裁剪 version_cache，再做空间范围过滤",
        scan_bounds=v_scan_bounds,
        est_scan_rows=v_est_scan,
        est_intermediate_rows=v_est_inter,
        est_cost=round(v_cost, 4),
    )

    ranked = sorted([plan_spatial, plan_version], key=lambda p: p.est_cost)
    return ranked


def plan_by_name(plans: list[PhysicalPlan], name: str) -> PhysicalPlan:
    for plan in plans:
        if plan.name == name:
            return plan
    raise KeyError(name)


def other_plan(plans: list[PhysicalPlan], current: str) -> PhysicalPlan:
    return plan_by_name(plans, "spatial_first" if current == "version_first"
                        else "version_first")
