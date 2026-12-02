"""逐视角管线编排与增量重算引擎。

每个视角的纯计算链：球面视锥分类 → 遮挡体深度光栅化 → 深度金字塔 →
层级遮挡查询 → 树种/材质批次组织。视角之间相互独立，因此增量更新只需
重算 :mod:`gardenvis.impact` 判定出的受影响视角，其余复用已提交结果。
"""
from __future__ import annotations

import time
from typing import Any

import numpy as np

from . import FRUST_INSIDE, FRUST_OUTSIDE, OCC_FULL
from .batches import plan_batches
from .camera import frustum_planes
from .config import Config
from .frustum import classify_spheres, signed_distances
from .impact import plan_affected_views
from .model import CameraView, Scene, ViewResult
from .occlusion import query_occlusion, query_occlusion_coarse_point
from .pyramid import DepthPyramid
from .rasterize import rasterize_scene


class PipelineEngine:
    def __init__(self, scene: Scene, cfg: Config, quality: str = "hierarchical"):
        self.scene = scene
        self.cfg = cfg
        self.quality = quality
        self.results: dict[str, ViewResult] = {}
        self.pyramids: dict[str, DepthPyramid] = {}
        self.occ_bounds: dict[str, tuple[np.ndarray, float]] = {
            occ.occ_id: occ.bounding_sphere() for occ in scene.occluders
        }
        self.last_impact: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    def _classify_naive_center(self, view: CameraView, centers: np.ndarray) -> "FrustumResult":
        """粗糙基线：只用球心点做视锥判定（不带半径、不做跨越保留）。"""
        from .model import FrustumResult

        planes = frustum_planes(view)
        dist = signed_distances(planes, centers)
        outside = np.any(dist < -float(self.cfg.eps), axis=1)
        labels = np.full(centers.shape[0], FRUST_INSIDE, dtype=np.int8)
        labels[outside] = FRUST_OUTSIDE
        return FrustumResult(labels=labels, signed_distances=dist,
                             plane_names=["center-point"] * 6)

    def compute_view(self, view_id: str) -> ViewResult:
        scene = self.scene
        cfg = self.cfg
        view = scene.get_view(view_id)
        inst = scene.instances
        centers = inst.sphere_center
        radii = inst.sphere_radius
        timing: dict[str, float] = {}

        t0 = time.perf_counter()
        if self.quality == "naive_center_frustum":
            frustum = self._classify_naive_center(view, centers)
        else:
            frustum = classify_spheres(view, centers, radii, eps=float(cfg.eps))
        timing["frustum_ms"] = (time.perf_counter() - t0) * 1000.0

        occ_result = None
        occ_contrib: list[str] = []
        if self.quality == "naive_center_frustum":
            # 粗糙基线：不做任何遮挡查询，锥内实例全部保留（用于对照差异）。
            candidate_ids = frustum.candidate_ids
            visible_ids = candidate_ids
            occluded_ids = np.empty(0, dtype=np.int64)
        else:
            t0 = time.perf_counter()
            depth_buf = rasterize_scene(
                view, scene.occluders, int(cfg.depth_width), int(cfg.depth_height)
            )
            timing["raster_ms"] = (time.perf_counter() - t0) * 1000.0
            occ_contrib = depth_buf.contrib_occluders

            t0 = time.perf_counter()
            pyramid = DepthPyramid(depth_buf.depth)
            timing["pyramid_ms"] = (time.perf_counter() - t0) * 1000.0
            self.pyramids[view_id] = pyramid

            candidate_ids = frustum.candidate_ids
            t0 = time.perf_counter()
            if self.quality == "coarse_point":
                occ_result = query_occlusion_coarse_point(
                    view, centers[candidate_ids], radii[candidate_ids], pyramid
                )
            else:
                occ_result = query_occlusion(
                    view, centers[candidate_ids], radii[candidate_ids], pyramid, cfg
                )
            timing["occlusion_ms"] = (time.perf_counter() - t0) * 1000.0

            visible_mask = occ_result.labels != OCC_FULL
            visible_ids = candidate_ids[visible_mask]
            occluded_ids = candidate_ids[~visible_mask]

        t0 = time.perf_counter()
        plan = plan_batches(
            view_id, inst, visible_ids,
            max_instances_per_batch=int(cfg.batch_max_instances),
        )
        timing["batch_ms"] = (time.perf_counter() - t0) * 1000.0

        result = ViewResult(
            view_id=view_id,
            view_index=int(view.index),
            frustum=frustum,
            occlusion=occ_result,
            visible_ids=np.asarray(visible_ids, dtype=np.int64),
            occluded_ids=np.asarray(occluded_ids, dtype=np.int64),
            batches=plan.batches,
            batch_assign=plan.batch_assign,
            occ_contrib=occ_contrib,
            occluder_version=scene.occluder_version,
            camera_signature=view.signature(),
            timing=timing,
            quality=self.quality,
        )
        return result

    def run_all(self) -> dict[str, ViewResult]:
        for view in sorted(self.scene.views, key=lambda v: v.index):
            self.results[view.view_id] = self.compute_view(view.view_id)
        self.occ_bounds = {
            occ.occ_id: occ.bounding_sphere() for occ in self.scene.occluders
        }
        return self.results

    # ------------------------------------------------------------------
    def apply_camera_change(self, view_id: str, **changes: Any) -> CameraView:
        view = self.scene.get_view(view_id)
        for key, value in changes.items():
            if key in ("eye", "target"):
                setattr(view, key, np.asarray(value, dtype=np.float64))
            else:
                setattr(view, key, float(value))
        self.scene.refresh_versions()
        return view

    def apply_occluder_transform(
        self, occ_id: str, translation: np.ndarray | None = None,
        yaw: float | None = None, scale: float | None = None,
    ) -> None:
        occ = self.scene.get_occluder(occ_id)
        if translation is not None:
            occ.translation = np.asarray(translation, dtype=np.float64)
        if yaw is not None:
            occ.yaw = float(yaw)
        if scale is not None:
            occ.scale = float(scale)
        self.scene.refresh_versions()

    def incremental_update(
        self,
        changed_camera_ids: list[str] | set[str] | None = None,
        changed_occ_ids: list[str] | set[str] | None = None,
    ):
        """按影响分析只重算受影响视角，其余复用 ``self.results``。"""
        changed_camera_ids = list(changed_camera_ids or [])
        changed_occ_ids = list(changed_occ_ids or [])
        plan = plan_affected_views(
            self.scene, self.results, changed_camera_ids, changed_occ_ids,
            last_occ_bounds=self.occ_bounds, eps=float(self.cfg.eps),
        )
        self.last_impact = plan
        for vid in plan.affected_views:
            self.results[vid] = self.compute_view(vid)
        for oid in changed_occ_ids:
            self.occ_bounds[oid] = self.scene.get_occluder(oid).bounding_sphere()
        return plan

    def ordered_results(self) -> list[ViewResult]:
        return [self.results[v.view_id] for v in sorted(self.scene.views, key=lambda v: v.index)
                if v.view_id in self.results]
