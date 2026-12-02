"""场景与结果数据结构（NumPy 数组 + 轻量 dataclass）。"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .rng import hash_json


REF_OUTSIDE = 0
REF_VISIBLE = 1
REF_PARTIAL = 2
REF_OCCLUDED = 3
REF_NAMES = {
    REF_OUTSIDE: "outside_frustum",
    REF_VISIBLE: "fully_visible",
    REF_PARTIAL: "partially_visible",
    REF_OCCLUDED: "fully_occluded",
}


@dataclass(frozen=True)
class Species:
    species_id: int
    code: str
    name_cn: str
    color: str
    crown_radius: float
    crown_center_height: float


@dataclass(frozen=True)
class Material:
    material_id: int
    code: str
    name_cn: str
    color: str


@dataclass
class CameraView:
    view_id: str
    index: int
    eye: np.ndarray
    target: np.ndarray
    fovy_deg: float = 55.0
    aspect: float = 16.0 / 9.0
    near: float = 0.3
    far: float = 420.0
    note: str = ""

    def canonical(self) -> dict[str, Any]:
        return {
            "view_id": self.view_id,
            "index": int(self.index),
            "eye": [float(x) for x in np.asarray(self.eye, dtype=float)],
            "target": [float(x) for x in np.asarray(self.target, dtype=float)],
            "fovy_deg": float(self.fovy_deg),
            "aspect": float(self.aspect),
            "near": float(self.near),
            "far": float(self.far),
        }

    def signature(self) -> str:
        return hash_json(self.canonical())


def yaw_rotation(yaw: float) -> np.ndarray:
    c, s = float(np.cos(yaw)), float(np.sin(yaw))
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=np.float64)


@dataclass
class OccluderMesh:
    """遮挡体三角网格。

    ``base_vertices`` 为局部/基准坐标顶点；世界坐标顶点由
    ``world = (R_y(yaw) @ base.T).T * scale + translation`` 得到。
    地形网格初始即放在世界坐标（transform 为恒等）。
    """

    occ_id: str
    name: str
    kind: str
    base_vertices: np.ndarray
    triangles: np.ndarray
    translation: np.ndarray = field(default_factory=lambda: np.zeros(3))
    yaw: float = 0.0
    scale: float = 1.0
    color: str = "#8d8d8d"

    def world_vertices(self) -> np.ndarray:
        rot = yaw_rotation(self.yaw)
        verts = np.asarray(self.base_vertices, dtype=np.float64)
        return (verts @ rot.T) * float(self.scale) + np.asarray(self.translation, dtype=np.float64)

    def bounding_sphere(self) -> tuple[np.ndarray, float]:
        verts = self.world_vertices()
        center = (verts.min(axis=0) + verts.max(axis=0)) * 0.5
        radius = float(np.max(np.linalg.norm(verts - center, axis=1)))
        return center, radius

    def transform_canonical(self) -> dict[str, Any]:
        return {
            "translation": [float(x) for x in self.translation],
            "yaw": float(self.yaw),
            "scale": float(self.scale),
        }


def compute_occluder_version(occluders: list[OccluderMesh]) -> str:
    h = hashlib.sha256()
    for occ in sorted(occluders, key=lambda o: o.occ_id):
        wv = np.ascontiguousarray(occ.world_vertices(), dtype=np.float64)
        tr = np.ascontiguousarray(occ.triangles, dtype=np.int64)
        h.update(occ.occ_id.encode("utf-8"))
        h.update(wv.shape.__repr__().encode())
        h.update(wv.tobytes())
        h.update(tr.tobytes())
        import json

        h.update(json.dumps(occ.transform_canonical(), sort_keys=True,
                            separators=(",", ":")).encode("utf-8"))
    return h.hexdigest()[:16]


def compute_view_set_id(views: list[CameraView]) -> str:
    return hash_json([v.canonical() for v in sorted(views, key=lambda v: v.index)])


@dataclass
class VegetationInstances:
    ids: np.ndarray
    position: np.ndarray
    sphere_center: np.ndarray
    sphere_radius: np.ndarray
    species_id: np.ndarray
    material_id: np.ndarray
    yaw: np.ndarray
    scale: np.ndarray
    zone_id: np.ndarray
    zone_names: list[str]
    role_id: np.ndarray
    role_names: list[str]

    def __len__(self) -> int:
        return int(self.ids.shape[0])

    def transforms_7(self, idx: np.ndarray) -> np.ndarray:
        """返回 ``[x, y, z, yaw, sx, sy, sz]`` 实例变换数组。"""
        pos = self.position[idx]
        yaw = self.yaw[idx]
        scl = self.scale[idx]
        return np.column_stack([
            pos[:, 0], pos[:, 1], pos[:, 2],
            yaw, scl, scl, scl,
        ]).astype(np.float64)


@dataclass
class ReferenceView:
    view_id: str
    ref_status: np.ndarray
    blocked_fraction: np.ndarray
    visible_ids: np.ndarray


@dataclass
class Scene:
    profile: str
    seed: int
    species_catalog: list[Species]
    material_catalog: list[Material]
    instances: VegetationInstances
    views: list[CameraView]
    occluders: list[OccluderMesh]
    view_set_id: str
    occluder_version: str
    scene_id: str
    meta: dict[str, Any] = field(default_factory=dict)
    reference: dict[str, ReferenceView] = field(default_factory=dict)

    def species_name(self, species_id: int) -> str:
        return self.species_catalog[int(species_id)].name_cn

    def material_name(self, material_id: int) -> str:
        return self.material_catalog[int(material_id)].name_cn

    def get_view(self, view_id: str) -> CameraView:
        for v in self.views:
            if v.view_id == view_id:
                return v
        raise KeyError(f"未知视角: {view_id}")

    def get_occluder(self, occ_id: str) -> OccluderMesh:
        for o in self.occluders:
            if o.occ_id == occ_id:
                return o
        raise KeyError(f"未知遮挡体: {occ_id}")

    def refresh_versions(self) -> None:
        self.occluder_version = compute_occluder_version(self.occluders)
        self.view_set_id = compute_view_set_id(self.views)
        self.scene_id = f"{self.profile}-seed{self.seed}-{self.occluder_version}-{self.view_set_id[:8]}"


@dataclass
class FrustumResult:
    labels: np.ndarray
    signed_distances: np.ndarray
    plane_names: list[str]

    @property
    def outside_ids(self) -> np.ndarray:
        return np.flatnonzero(self.labels == 0)

    @property
    def inside_ids(self) -> np.ndarray:
        return np.flatnonzero(self.labels == 1)

    @property
    def crossing_ids(self) -> np.ndarray:
        return np.flatnonzero(self.labels == 2)

    @property
    def candidate_ids(self) -> np.ndarray:
        return np.flatnonzero(self.labels != 0)

    def counts(self) -> dict[str, int]:
        return {
            "n_total": int(self.labels.shape[0]),
            "n_outside": int(np.count_nonzero(self.labels == 0)),
            "n_inside": int(np.count_nonzero(self.labels == 1)),
            "n_crossing": int(np.count_nonzero(self.labels == 2)),
            "n_candidate": int(np.count_nonzero(self.labels != 0)),
        }


@dataclass
class OcclusionResult:
    labels: np.ndarray
    blocked_fraction: np.ndarray
    term_level: np.ndarray
    samples_blocked: np.ndarray
    samples_total: int
    n_levels: int
    coarse_full_ids: np.ndarray
    stats: dict[str, int]

    def counts(self) -> dict[str, int]:
        return {
            "n_full": int(np.count_nonzero(self.labels == 0)),
            "n_partial": int(np.count_nonzero(self.labels == 1)),
            "n_none": int(np.count_nonzero(self.labels == 2)),
            "n_coarse_early_terminated": int(self.stats.get("coarse_early", 0)),
            "n_drilled_to_base": int(self.stats.get("drilled_base", 0)),
        }


@dataclass
class Batch:
    batch_id: str
    view_id: str
    species_id: int
    material_id: int
    chunk_index: int
    instance_ids: np.ndarray
    transforms: np.ndarray

    def to_meta(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "view_id": self.view_id,
            "species_id": int(self.species_id),
            "material_id": int(self.material_id),
            "chunk_index": int(self.chunk_index),
            "count": int(self.instance_ids.shape[0]),
            "instance_ids": [int(i) for i in self.instance_ids],
        }


@dataclass
class ViewResult:
    view_id: str
    view_index: int
    frustum: FrustumResult
    occlusion: OcclusionResult | None
    visible_ids: np.ndarray
    occluded_ids: np.ndarray
    batches: list[Batch]
    batch_assign: np.ndarray
    occ_contrib: list[str]
    occluder_version: str
    camera_signature: str
    timing: dict[str, float] = field(default_factory=dict)
    quality: str = "hierarchical"

    def batch_stats(self) -> dict[str, Any]:
        sizes = [len(b.instance_ids) for b in self.batches]
        return {
            "view_id": self.view_id,
            "view_index": self.view_index,
            "n_batches": len(self.batches),
            "batch_sizes": sizes,
            "batch_keys": [
                {"batch_id": b.batch_id, "species_id": b.species_id,
                 "material_id": b.material_id, "count": len(b.instance_ids),
                 "chunk_index": b.chunk_index}
                for b in self.batches
            ],
            "n_draw_instances": int(self.visible_ids.shape[0]),
        }

    def summary(self) -> dict[str, Any]:
        fc = self.frustum.counts()
        oc = self.occlusion.counts() if self.occlusion is not None else {
            "n_full": 0, "n_partial": 0, "n_none": 0,
            "n_coarse_early_terminated": 0, "n_drilled_to_base": 0,
        }
        return {
            "view_id": self.view_id,
            "view_index": self.view_index,
            "quality": self.quality,
            "occluder_version": self.occluder_version,
            "camera_signature": self.camera_signature,
            **fc,
            **oc,
            "n_visible": int(self.visible_ids.shape[0]),
            "n_occluded_culled": int(self.occluded_ids.shape[0]),
            "n_batches": len(self.batches),
            "batch_sizes": [len(b.instance_ids) for b in self.batches],
            "occ_contrib": list(self.occ_contrib),
            "timing": {k: round(v, 4) for k, v in self.timing.items()},
        }
