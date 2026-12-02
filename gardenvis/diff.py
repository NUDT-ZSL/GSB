"""逐视角可见性差异清单。

以生成器附带的独立解析参考（:mod:`gardenvis.reference`）为基准，逐实例比对
管线最终保留集合，输出三类差异：

- ``ref_visible_but_culled``：参考判定完全可见，却被管线剔除
  （视锥误删或金字塔误判完全遮挡）；
- ``ref_fully_occluded_but_retained``：参考判定完全遮挡，管线却保留
  （层级查询漏挡）；
- ``ref_partial_but_wholly_culled``：参考判定部分可见，管线却整体剔除
  （把跨越/部分遮挡球按整棵删掉）。

清单按 ``(视角序号, 差异类别固定顺序, 实例 id)`` 稳定排序，便于逐条核对。
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import (
    DIFF_CATEGORY_ORDER,
    DIFF_REF_OCCLUDED_RETAINED,
    DIFF_REF_PARTIAL_CULLED,
    DIFF_REF_VISIBLE_CULLED,
    FRUST_OUTSIDE,
    OCC_FULL,
    OCC_NAMES,
)
from .model import (
    REF_NAMES,
    REF_OCCLUDED,
    REF_PARTIAL,
    REF_VISIBLE,
    ReferenceView,
    Scene,
    ViewResult,
)

CSV_COLUMNS = [
    "view_index", "view_id", "instance_id", "category", "category_order",
    "ref_status", "pipeline_decision", "pipeline_frustum", "pipeline_occ",
    "species_id", "species_name", "material_id", "material_name",
    "root_x", "root_y", "root_z", "sphere_x", "sphere_y", "sphere_z",
    "zone", "role", "ref_blocked_fraction",
]


@dataclass
class DiffReport:
    records: list[dict[str, Any]] = field(default_factory=list)
    per_view: dict[str, dict[str, int]] = field(default_factory=dict)
    totals: dict[str, int] = field(default_factory=dict)
    n_views: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": "gardenvis-diff/1",
            "n_views": self.n_views,
            "totals": self.totals,
            "per_view": self.per_view,
            "records": self.records,
        }


def _pipeline_occ_by_instance(result: ViewResult) -> np.ndarray:
    """把候选顺序的遮挡标签展开为全实例数组（非候选为 -1）。"""
    n = result.frustum.labels.shape[0]
    occ = np.full(n, -1, dtype=np.int8)
    if result.occlusion is not None:
        occ[result.frustum.candidate_ids] = result.occlusion.labels
    return occ


def build_diff_for_view(
    scene: Scene, result: ViewResult, ref: ReferenceView
) -> list[dict[str, Any]]:
    inst = scene.instances
    n = len(inst)
    visible_set = set(int(i) for i in result.visible_ids)
    occ_by_inst = _pipeline_occ_by_instance(result)
    frust_labels = result.frustum.labels
    view = scene.get_view(result.view_id)
    records: list[dict[str, Any]] = []

    for iid in range(n):
        rs = int(ref.ref_status[iid])
        retained = iid in visible_set
        category: str | None = None
        if rs == REF_VISIBLE and not retained:
            category = DIFF_REF_VISIBLE_CULLED
        elif rs == REF_OCCLUDED and retained:
            category = DIFF_REF_OCCLUDED_RETAINED
        elif rs == REF_PARTIAL and not retained:
            category = DIFF_REF_PARTIAL_CULLED
        if category is None:
            continue

        if int(frust_labels[iid]) == FRUST_OUTSIDE:
            decision = "culled_frustum_outside"
        elif int(occ_by_inst[iid]) == OCC_FULL:
            decision = "culled_occlusion_full"
        elif retained:
            decision = "retained"
        else:
            decision = "culled_other"

        rec = {
            "view_index": int(view.index),
            "view_id": result.view_id,
            "instance_id": int(iid),
            "category": category,
            "category_order": DIFF_CATEGORY_ORDER[category],
            "ref_status": REF_NAMES[rs],
            "pipeline_decision": decision,
            "pipeline_frustum": str(frust_labels[iid]),
            "pipeline_occ": OCC_NAMES.get(int(occ_by_inst[iid]), "n/a")
            if int(occ_by_inst[iid]) >= 0 else "n/a",
            "species_id": int(inst.species_id[iid]),
            "species_name": scene.species_name(int(inst.species_id[iid])),
            "material_id": int(inst.material_id[iid]),
            "material_name": scene.material_name(int(inst.material_id[iid])),
            "root_x": round(float(inst.position[iid, 0]), 4),
            "root_y": round(float(inst.position[iid, 1]), 4),
            "root_z": round(float(inst.position[iid, 2]), 4),
            "sphere_x": round(float(inst.sphere_center[iid, 0]), 4),
            "sphere_y": round(float(inst.sphere_center[iid, 1]), 4),
            "sphere_z": round(float(inst.sphere_center[iid, 2]), 4),
            "zone": inst.zone_names[int(inst.zone_id[iid])],
            "role": inst.role_names[int(inst.role_id[iid])],
            "ref_blocked_fraction": round(float(ref.blocked_fraction[iid]), 4),
        }
        records.append(rec)

    records.sort(key=lambda r: (r["view_index"], r["category_order"], r["instance_id"]))
    return records


def build_diff_report(
    scene: Scene,
    results: dict[str, ViewResult],
    references: dict[str, ReferenceView] | None = None,
) -> DiffReport:
    refs = references if references is not None else scene.reference
    report = DiffReport(n_views=len(scene.views))
    cat_keys = [
        DIFF_REF_VISIBLE_CULLED,
        DIFF_REF_OCCLUDED_RETAINED,
        DIFF_REF_PARTIAL_CULLED,
    ]
    totals = {k: 0 for k in cat_keys}
    totals["total"] = 0
    for view in sorted(scene.views, key=lambda v: v.index):
        result = results[view.view_id]
        ref = refs[view.view_id]
        recs = build_diff_for_view(scene, result, ref)
        report.records.extend(recs)
        per = {k: 0 for k in cat_keys}
        for r in recs:
            per[r["category"]] += 1
            totals[r["category"]] += 1
        per["total"] = len(recs)
        report.per_view[view.view_id] = per
        totals["total"] += len(recs)
    report.totals = totals
    return report


def write_diff_csv(report: DiffReport, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for rec in report.records:
            writer.writerow(rec)
    return p


def write_diff_json(report: DiffReport, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def load_diff_csv(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))
