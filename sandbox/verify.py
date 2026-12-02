"""以关键连通区域真值为独立基准核验修复结果。"""

from __future__ import annotations

from .constants import INCOMPATIBLE_PAIRS, ROAD
from .graph import label_components


def _tile_of(row, col, block):
    br = min(row // block, 1)
    bc = min(col // block, 1)
    return f"S{br + 1}{bc + 1}"


def verify_topology(sample, repaired_cat, repair_summary, match_report):
    """逐项核验关键分量完整性与伪连接断开情况。"""
    labels, _ = label_components(repaired_cat)
    block = sample.width // 2
    checks = []

    # 1) 每个关键区域内部真值种子必须仍属同一分量（未被切断）。
    for region in sample.key_regions:
        comp_labels = {labels[r, c] for r, c in region.seeds}
        ok = len(comp_labels) == 1
        checks.append({
            "check": f"key_region_intact:{region.region_id}",
            "passed": ok,
            "expected_class": region.class_id,
            "seed_component_labels": sorted(comp_labels),
            "sections": sorted({
                _tile_of(r, c, block) for r, c in region.seeds
            }),
        })

    # 2) 真值中彼此独立的关键区域不得被错误合并。
    region_label = {
        region.region_id: labels[region.seeds[0]]
        for region in sample.key_regions
    }
    distinct_pairs = [
        ("water_main", "road_west"),
        ("water_main", "road_east"),
        ("road_west", "road_east"),
    ]
    for a, b in distinct_pairs:
        ok = region_label[a] != region_label[b]
        checks.append({
            "check": f"regions_kept_distinct:{a}!={b}",
            "passed": ok,
            "labels": [region_label[a], region_label[b]],
        })

    # 3) 人工注入的伪连接必须已断开：拼接缝附近不再有道路-水系直接相邻
    #    （河岸处的自然相邻不在缝上，属合法邻接，不应被误判）。
    incompatible_cells = []
    h, w = repaired_cat.shape
    seam_cols = {s.position for s in sample.seams if s.orientation == "vertical"}
    for r in range(h):
        for c in range(w):
            if repaired_cat[r, c] != ROAD:
                continue
            for dr, dc in ((0, 1), (1, 0)):
                rr, cc = r + dr, c + dc
                if rr < h and cc < w and tuple(
                    sorted((int(repaired_cat[r, c]),
                            int(repaired_cat[rr, cc])))
                ) in INCOMPATIBLE_PAIRS and any(
                    abs(cc - sc) <= 2 for sc in seam_cols
                ):
                    incompatible_cells.append((r, cc))
    pseudo_ok = not incompatible_cells
    pseudo_sections = sorted({_tile_of(r, c, block) for r, c in incompatible_cells})
    checks.append({
        "check": "pseudo_connections_removed",
        "passed": pseudo_ok,
        "remaining_incompatible_cells": [list(x) for x in incompatible_cells],
        "over_limit_sections": pseudo_sections,
    })

    # 4) 注入断裂必须已补回：水系真值种子重新同分量（已被检查 1 覆盖）。
    fracture_defect = next(
        d for d in sample.defects if d.kind == "fracture"
    )
    water_region = next(
        r for r in sample.key_regions if r.region_id == "water_main"
    )
    fracture_ok = len({labels[r, c] for r, c in water_region.seeds}) == 1
    checks.append({
        "check": "injected_fracture_healed",
        "passed": fracture_ok,
        "defect_id": fracture_defect.defect_id,
        "sections": sorted({
            _tile_of(r, c, block)
            for r in range(fracture_defect.bbox[0], fracture_defect.bbox[2])
            for c in range(fracture_defect.bbox[1], fracture_defect.bbox[3])
        }),
    })

    over_limit = []
    for check in checks:
        if not check["passed"]:
            over_limit.append(check["check"])

    report = {
        "residual_tolerance": 0.6,
        "injected_hit_rate": match_report["hit_rate"],
        "all_injected_hit": match_report["all_injected_hit"],
        "repair": repair_summary,
        "checks": checks,
        "over_limit_sections": over_limit,
        "all_passed": all(check["passed"] for check in checks)
        and match_report["all_injected_hit"],
    }
    return report
