"""端到端处理流水线与控制点修订后的局部重算。

全量与局部重算共用同一套确定性函数；局部模式只重新校正受影响的沙盘区段，
随后在统一网格上重算邻接图、候选与修复，保证与全量结果逐像素一致。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .detection import detect_candidates, match_ground_truth
from .generator import generate_sample
from .graph import build_region_graph
from .rectification import correct_tile, rectify_all, rectify_partial
from .repair import apply_repairs
from .verify import verify_topology


@dataclass
class PipelineResult:
    sample: object
    cat_grid: np.ndarray
    elev_grid: np.ndarray
    corrections: list
    seam_report: dict
    labels: np.ndarray
    component_table: list
    edge_table: list
    candidates: list
    match_report: dict
    repaired_cat: np.ndarray
    repair_records: list
    repair_summary: dict
    verify_report: dict
    rerun_sections: list = field(default_factory=list)


def run_pipeline(seed: int = 20240517, cp_overrides: dict | None = None,
                 rerun_sections: list | None = None):
    sample = generate_sample(seed=seed)
    cat_grid, elev_grid, corrections, seam_report = rectify_all(
        sample, cp_overrides
    )
    return _assemble(sample, cat_grid, elev_grid, corrections, seam_report,
                     rerun_sections)


def _assemble(sample, cat_grid, elev_grid, corrections, seam_report,
              rerun_sections):
    """校正之后的邻接图、候选、修复与核验（全量/局部共用）。"""
    labels, component_table, edge_table = build_region_graph(
        cat_grid, sample.seams
    )
    candidates = detect_candidates(cat_grid, elev_grid, sample.seams)
    match_report = match_ground_truth(candidates, sample.defects)
    repaired_cat, repair_records, repair_summary = apply_repairs(
        cat_grid, elev_grid, candidates
    )
    verify_report = verify_topology(
        sample, repaired_cat, repair_summary, match_report
    )
    return PipelineResult(
        sample=sample, cat_grid=cat_grid, elev_grid=elev_grid,
        corrections=corrections, seam_report=seam_report, labels=labels,
        component_table=component_table, edge_table=edge_table,
        candidates=candidates, match_report=match_report,
        repaired_cat=repaired_cat, repair_records=repair_records,
        repair_summary=repair_summary, verify_report=verify_report,
        rerun_sections=rerun_sections or [],
    )


def run_pipeline_partial(seed, cp_overrides, rerun_sections, cache):
    """控制点修订后仅重算受影响区段，再更新邻接图与修复结果。"""
    sample = generate_sample(seed=seed)
    cat_grid, elev_grid, corrections, seam_report, new_cache = rectify_partial(
        sample, cp_overrides, cache, rerun_sections
    )
    result = _assemble(sample, cat_grid, elev_grid, corrections, seam_report,
                       rerun_sections)
    return result, new_cache


def revise_control_points(sample, tile_id: str, offset=(0.15, -0.1)):
    """对个别分块控制点施加确定性修订，返回新的 cp_overrides。"""
    overrides = {}
    for tile in sample.tiles:
        if tile.tile_id == tile_id:
            shift = np.array(offset, dtype=np.float64)
            overrides[tile.tile_id] = tile.cp_local + shift
    return overrides


def run_incremental(seed: int = 20240517, revised_tile: str = "S11",
                    offset=(0.15, -0.1)):
    """控制点修订后的局部重算，并与全量重算做一致性核验。

    返回三元组：
    ``revised_result`` 修订后仅重算受影响区段再更新图/修复的结果；
    ``full_equiv`` 用相同修订输入做的全量重算结果（一致性基准）；
    ``overrides`` 本次控制点修订。
    """
    full_sample = generate_sample(seed=seed)
    overrides = revise_control_points(full_sample, revised_tile, offset)
    affected = [revised_tile]
    # 先用未修订输入构造各分块重采样缓存（cat/elev/correction 三元组）。
    base_sample = generate_sample(seed=seed)
    cache = {}
    for tile in base_sample.tiles:
        cat_block, elev_block, correction = correct_tile(tile)
        cache[tile.tile_id] = (cat_block, elev_block, correction)

    # 仅对修订分块重新解算，其余分块复用缓存。
    revised_result, _ = run_pipeline_partial(
        seed, overrides, affected, cache
    )
    full_equiv = run_pipeline(seed=seed, cp_overrides=overrides)
    return revised_result, full_equiv, overrides


def compare_results(local_result, full_result) -> dict:
    """比较局部重算与全量重算在关键产物上的一致性。"""
    return {
        "component_table_equal":
            local_result.component_table == full_result.component_table,
        "edge_table_equal":
            local_result.edge_table == full_result.edge_table,
        "category_grid_equal":
            bool(np.array_equal(local_result.cat_grid, full_result.cat_grid)),
        "repaired_grid_equal":
            bool(np.array_equal(local_result.repaired_cat,
                                full_result.repaired_cat)),
        "candidate_equal":
            [c.to_dict() for c in local_result.candidates]
            == [c.to_dict() for c in full_result.candidates],
    }
