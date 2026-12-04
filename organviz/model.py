"""器官网格数据模型：层级校验、器官树、包围盒与顶点法线."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

import numpy as np

E_HIER = "E_HIER"


@dataclass
class Organ:
    oid: int
    name: str
    parent: int | None
    color: tuple[float, float, float]
    vertices: np.ndarray  # (N,3)
    faces: np.ndarray  # (M,3) int
    bbox_min: np.ndarray = field(default=None)
    bbox_max: np.ndarray = field(default=None)
    face_normals: np.ndarray = field(default=None)
    vertex_normals: np.ndarray = field(default=None)

    def compute_derived(self) -> None:
        self.bbox_min = self.vertices.min(axis=0)
        self.bbox_max = self.vertices.max(axis=0)
        v0 = self.vertices[self.faces[:, 0]]
        v1 = self.vertices[self.faces[:, 1]]
        v2 = self.vertices[self.faces[:, 2]]
        n = np.cross(v1 - v0, v2 - v0)
        norm = np.linalg.norm(n, axis=1)
        norm[norm == 0.0] = 1.0
        self.face_normals = n / norm[:, None]
        # 面积加权顶点法线
        vn = np.zeros_like(self.vertices)
        for k in range(3):
            np.add.at(vn, self.faces[:, k], n)
        vnorm = np.linalg.norm(vn, axis=1)
        vnorm[vnorm == 0.0] = 1.0
        self.vertex_normals = vn / vnorm[:, None]


@dataclass
class HierError:
    code: str
    organ: int
    reason: str


@dataclass
class Sample:
    organs: dict[int, Organ]
    plane_normal: np.ndarray
    plane_offset: float
    light_dir: np.ndarray
    cameras: list[dict]
    steps: list[dict]
    resolution: int
    seed: int


def validate_hierarchy(organs: dict[int, Organ]) -> list[HierError]:
    """校验父引用合法性、编号唯一性(加载时保证)与成环，返回 E_HIER 错误列表."""
    errors: list[HierError] = []
    for oid, organ in sorted(organs.items()):
        p = organ.parent
        if p is None:
            continue
        if p == oid:
            errors.append(HierError(E_HIER, oid, f"器官 {oid} 的父引用指向自身"))
            continue
        if p not in organs:
            errors.append(HierError(E_HIER, oid, f"器官 {oid} 的父引用 {p} 不存在"))
            continue
    # 成环检测（沿父链走，带访问集合）
    for oid in sorted(organs):
        seen: set[int] = set()
        cur = oid
        while cur is not None and cur in organs:
            if cur in seen:
                errors.append(HierError(E_HIER, oid, f"器官 {oid} 的祖先链存在环"))
                break
            seen.add(cur)
            cur = organs[cur].parent
    return errors


def children_map(organs: dict[int, Organ]) -> dict[int, list[int]]:
    children: dict[int, list[int]] = {oid: [] for oid in organs}
    for oid, organ in organs.items():
        if organ.parent in organs and organ.parent != oid:
            children[organ.parent].append(oid)
    return children


def ancestors(organs: dict[int, Organ], oid: int) -> list[int] | None:
    """返回祖先链（不含自身）；链上存在非法引用或环时返回 None."""
    chain: list[int] = []
    seen = {oid}
    cur = organs[oid].parent
    while cur is not None:
        if cur not in organs or cur in seen:
            return None
        chain.append(cur)
        seen.add(cur)
        cur = organs[cur].parent
    return chain


def descendants(organs: dict[int, Organ], oid: int) -> list[int]:
    kids = children_map(organs)
    out: list[int] = []
    stack = list(kids.get(oid, []))
    while stack:
        cur = stack.pop()
        out.append(cur)
        stack.extend(kids.get(cur, []))
    return out


def load_sample(data_dir: str) -> Sample:
    with open(os.path.join(data_dir, "config.json"), encoding="utf-8") as fh:
        cfg = json.load(fh)
    meshes = np.load(os.path.join(data_dir, "meshes.npz"))
    organs: dict[int, Organ] = {}
    seen_ids: set[int] = set()
    for oc in cfg["organs"]:
        oid = int(oc["id"])
        if oid in seen_ids:
            raise ValueError(f"{E_HIER}: 器官编号 {oid} 重复")
        seen_ids.add(oid)
        organ = Organ(
            oid=oid,
            name=oc["name"],
            parent=oc.get("parent"),
            color=tuple(oc["color"]),
            vertices=meshes[f"organ_{oid}_v"].astype(np.float64),
            faces=meshes[f"organ_{oid}_f"].astype(np.int64),
        )
        organ.compute_derived()
        organs[oid] = organ
    return Sample(
        organs=organs,
        plane_normal=np.array(cfg["plane"]["normal"], dtype=np.float64),
        plane_offset=float(cfg["plane"]["offset"]),
        light_dir=np.array(cfg["light_dir"], dtype=np.float64),
        cameras=cfg["cameras"],
        steps=cfg["steps"],
        resolution=int(cfg["resolution"]),
        seed=int(cfg["seed"]),
    )
