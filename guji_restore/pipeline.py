"""流水线：测量 -> 朝向 -> 顺序链 -> 冲突 -> 缺损匹配 -> 证据入库。"""

from __future__ import annotations

import os

from . import conflicts as conflicts_mod
from . import defects as defects_mod
from . import measure as measure_mod
from . import ordering as ordering_mod
from . import orientation as orientation_mod
from .config import ensure_writable_dir, load_config


def run_pipeline(sample_dir: str, db_path: str = None) -> dict:
    ensure_writable_dir(sample_dir)
    cfg = load_config(os.path.join(sample_dir, "config.json"))

    measures = measure_mod.measure_batch(sample_dir, cfg)
    orient = orientation_mod.group_pages(measures)
    order = ordering_mod.build_order(measures, orient["groups"]["binding_group"], cfg)
    conflict_records = conflicts_mod.check_conflicts(order, measures, cfg)
    defect_result = defects_mod.match_defects(measures, cfg)

    # 汇总每页结论
    chain_by_page = {e["page_id"]: e for e in order["chain"] if e.get("page_id")}
    pages_out, evidence = [], []
    for pm in measures:
        rec = orient["orientations"][pm.page_id]
        entry = chain_by_page.get(pm.page_id, {})
        geometry = None
        if pm.polygon is not None:
            geometry = {
                "polygon": pm.polygon,
                "fold_lines": pm.fold_lines,
                "block_rect": pm.block_rect,
                "px_per_mm": round(pm.px_per_mm, 4),
                "height_mm": round(pm.height_mm, 3),
                "defects": [{"contour_id": d.contour_id, "edge": d.edge,
                             "y_top": d.y_top, "y_bottom": d.y_bottom}
                            for d in pm.defects],
                "notes": pm.notes,
            }
        pages_out.append({
            "page_id": pm.page_id,
            "status": pm.status,
            "orientation": rec["orientation"],
            "orientation_evidence": rec["evidence"],
            "position": entry.get("position"),
            "edge_cost_in": entry.get("edge_cost_in"),
            "edge_fit_mm": entry.get("edge_fit_mm"),
            "geometry": geometry,
        })
        evidence.append({"subject_type": "page", "subject_id": pm.page_id, "seq": 1,
                         "evidence": {"kind": "orientation", "detail": rec["detail"],
                                      "evidence_used": rec["evidence"]}})
        evidence.append({"subject_type": "page", "subject_id": pm.page_id, "seq": 2,
                         "evidence": {"kind": "chain_position",
                                      "position": entry.get("position"),
                                      "edge_cost_in": entry.get("edge_cost_in"),
                                      "edge_fit_mm": entry.get("edge_fit_mm"),
                                      "status": pm.status}})

    # 缺页占位也写入证据（显式状态，不伪造几何）
    gap_idx = 0
    for e in order["chain"]:
        if e["status"] == "missing_page":
            gap_idx += 1
            evidence.append({"subject_type": "page",
                             "subject_id": "missing#%d@%s" % (gap_idx, ",".join(e["between"])),
                             "seq": 1,
                             "evidence": {"kind": "missing_page", "between": e["between"]}})

    evidence.append({"subject_type": "chain", "subject_id": "main", "seq": 1,
                     "evidence": {"kind": "direction",
                                  **order["direction_evidence"],
                                  "direction": order["direction"]}})

    for pair in defect_result["pairs"]:
        evidence.append({"subject_type": "defect_pair",
                         "subject_id": pair["pair_id"], "seq": 1,
                         "evidence": {"kind": "match",
                                      "similarity": pair["similarity"],
                                      "residual_mm": pair["residual_mm"],
                                      "margin": pair["margin"],
                                      "confidence": pair["confidence"],
                                      "tier": pair["tier"]}})
    for cid, alt in defect_result["contours"].items():
        evidence.append({"subject_type": "contour", "subject_id": cid, "seq": 1,
                         "evidence": {"kind": "alternates", "tier": alt["tier"],
                                      "candidates": alt["candidates"]}})

    result = {
        "config": cfg,
        "pages": pages_out,
        "chain": order["chain"],
        "direction": order["direction"],
        "direction_evidence": order["direction_evidence"],
        "conflicts": conflict_records,
        "defect_pairs": defect_result["pairs"],
        "contours": defect_result["contours"],
        "evidence": evidence,
        "groups": orient["groups"],
    }

    if db_path:
        from . import storage
        conn = storage.connect(db_path)
        try:
            status = storage.write_batch(conn, cfg, result)
        finally:
            conn.close()
        result["db_status"] = status
    return result
