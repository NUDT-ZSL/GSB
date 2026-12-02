"""增量重算的受影响视角判定。

判定准则（保证增量结果与全量重算逐视角一致）：

- 相机参数改变的视角：其视锥/投影全部变化，必然重算；
- 遮挡体几何改变：对每个未改相机的视角 ``v``，若改动遮挡体 ``o``
  1) 在上一轮该视角的深度缓冲中实际写入过深度（``occ_contrib``），或
  2) 改动前/后的包围球与该视角六视锥平面相交（即整网格不可能完全在锥外），
  则该视角的深度金字塔/遮挡结果可能变化，纳入重算；
- 其余视角的全部输入（相机、实例、与该视角相关的遮挡体贡献）均未变，
  直接复用已提交结果。

该规则宁可在边界上多算少数视角（包围球判交为保守上界），也不会漏掉
任何可能变化的视角；同时用“实际深度贡献 + 新旧包围球”把影响面收敛到
真正相关的机位，避免每个遮挡体改动都触发全路径重算。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .camera import frustum_planes
from .frustum import sphere_fully_outside
from .model import Scene, ViewResult


@dataclass
class ImpactPlan:
    affected_views: list[str] = field(default_factory=list)
    reasons: dict[str, list[str]] = field(default_factory=dict)
    changed_camera_views: list[str] = field(default_factory=list)
    changed_occluders: list[str] = field(default_factory=list)
    added_views: list[str] = field(default_factory=list)
    removed_views: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "affected_views": self.affected_views,
            "reasons": self.reasons,
            "changed_camera_views": self.changed_camera_views,
            "changed_occluders": self.changed_occluders,
            "added_views": self.added_views,
            "removed_views": self.removed_views,
        }


def camera_view_changed(old_view, new_view) -> bool:
    return old_view.signature() != new_view.signature()


def plan_affected_views(
    scene_new: Scene,
    committed: dict[str, ViewResult],
    changed_camera_ids: list[str] | set[str],
    changed_occ_ids: list[str] | set[str],
    last_occ_bounds: dict[str, tuple[np.ndarray, float]] | None = None,
    eps: float = 1e-8,
) -> ImpactPlan:
    plan = ImpactPlan(
        changed_camera_views=list(changed_camera_ids),
        changed_occluders=list(changed_occ_ids),
    )
    last_occ_bounds = last_occ_bounds or {}
    new_ids = {v.view_id for v in scene_new.views}
    committed_ids = set(committed.keys())
    plan.added_views = sorted(new_ids - committed_ids)
    plan.removed_views = sorted(committed_ids - new_ids)

    for view in sorted(scene_new.views, key=lambda v: v.index):
        vid = view.view_id
        reasons: list[str] = []
        if vid in changed_camera_ids or vid in plan.added_views:
            reasons.append("camera_changed" if vid in changed_camera_ids else "new_view")
            plan.reasons[vid] = reasons
            plan.affected_views.append(vid)
            continue

        result = committed.get(vid)
        if result is None:
            reasons.append("no_committed_result")
            plan.reasons[vid] = reasons
            plan.affected_views.append(vid)
            continue

        planes = frustum_planes(view)
        contrib = set(result.occ_contrib)
        for oid in changed_occ_ids:
            if oid in contrib:
                reasons.append(f"occluder_{oid}_had_depth_contribution")
                continue
            occ = scene_new.get_occluder(oid)
            new_center, new_radius = occ.bounding_sphere()
            if not sphere_fully_outside(planes, new_center, new_radius, eps):
                reasons.append(f"occluder_{oid}_new_bounds_intersect_frustum")
                continue
            old_bound = last_occ_bounds.get(oid)
            if old_bound is not None:
                old_center, old_radius = old_bound
                if not sphere_fully_outside(planes, old_center, old_radius, eps):
                    reasons.append(f"occluder_{oid}_old_bounds_intersect_frustum")
        if reasons:
            plan.reasons[vid] = reasons
            plan.affected_views.append(vid)
    return plan
