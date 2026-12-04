"""场景数据模型与样本磁盘格式。

磁盘布局（由生成器写出、由分析流水线读回）::

    <sample_dir>/
        manifest.json            # 样本版本、种子、生成器版本、文件校验
        seam_markers.json        # 接缝边标记（成对边 + 相邻三角形）
        camera_poses.json        # 巡检相机位姿
        ground_truth.json        # 生成器植入的确定性缺陷（仅验收/报告引用）
        components/<cid>.npz     # V/F/UV/Nref/region/albedo
        normalmaps/<cid>.png     # 各构件材质切线空间法线贴图
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import pngio


@dataclass
class Component:
    cid: str
    name: str
    material: str
    V: np.ndarray            # (n,3) 测绘顶点位置（世界坐标，米）
    F: np.ndarray            # (m,3) 三角形顶点索引（构件内局部索引）
    UV: np.ndarray           # (n,2) 逐顶点 UV
    Nref: np.ndarray         # (n,3) 解析参考法线（单位化）
    region: np.ndarray       # (n,) 每个顶点所属雕花/结构区域标签
    albedo: np.ndarray       # (3,) 基础反照率（0..1）
    normal_map: np.ndarray | None = None   # (h,w,3) 切线空间法线
    normal_map_file: str = ""
    texture_defect: str = ""

    def __post_init__(self) -> None:
        self.V = np.asarray(self.V, dtype=np.float64)
        self.F = np.asarray(self.F, dtype=np.int64)
        self.UV = np.asarray(self.UV, dtype=np.float64)
        self.Nref = np.asarray(self.Nref, dtype=np.float64)
        self.albedo = np.asarray(self.albedo, dtype=np.float64)
        norms = np.linalg.norm(self.Nref, axis=1, keepdims=True)
        self.Nref = self.Nref / np.maximum(norms, 1e-12)


@dataclass
class Camera:
    name: str
    position: tuple[float, float, float]
    target: tuple[float, float, float]
    fov_deg: float = 40.0
    width: int = 720
    height: int = 540
    up: tuple[float, float, float] = (0.0, 0.0, 1.0)
    purpose: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dict(name=self.name, position=list(self.position),
                    target=list(self.target), fov_deg=self.fov_deg,
                    width=self.width, height=self.height, up=list(self.up),
                    purpose=self.purpose)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Camera":
        return cls(name=d["name"], position=tuple(d["position"]),
                   target=tuple(d["target"]), fov_deg=float(d.get("fov_deg", 40)),
                   width=int(d.get("width", 720)), height=int(d.get("height", 540)),
                   up=tuple(d.get("up", (0.0, 0.0, 1.0))),
                   purpose=d.get("purpose", ""))


@dataclass
class Scene:
    version: str
    seed: int
    components: list[Component] = field(default_factory=list)
    seams: list[dict[str, Any]] = field(default_factory=list)
    cameras: list[Camera] = field(default_factory=list)
    ground_truth: dict[str, Any] = field(default_factory=dict)

    def component(self, cid: str) -> Component:
        for comp in self.components:
            if comp.cid == cid:
                return comp
        raise KeyError(f"未知构件: {cid}")

    def global_mesh(self) -> tuple[np.ndarray, np.ndarray, np.ndarray,
                                   np.ndarray, np.ndarray]:
        """拼接为全局网格，返回 Vg, Fg(全局索引), UVg, 顶点->构件序号, 面->构件序号。"""
        v_parts, f_parts, uv_parts, vcomp, fcomp = [], [], [], [], []
        offset = 0
        for ci, comp in enumerate(self.components):
            v_parts.append(comp.V)
            f_parts.append(comp.F + offset)
            uv_parts.append(comp.UV)
            vcomp.append(np.full(len(comp.V), ci, dtype=np.int64))
            fcomp.append(np.full(len(comp.F), ci, dtype=np.int64))
            offset += len(comp.V)
        return (np.vstack(v_parts), np.vstack(f_parts), np.vstack(uv_parts),
                np.concatenate(vcomp), np.concatenate(fcomp))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def save_scene(scene: Scene, sample_dir: str | Path,
               write_maps: bool = True) -> dict[str, Any]:
    """把场景写成题目约定的本地样本文件，返回 manifest 字典。"""
    root = Path(sample_dir)
    comp_dir = root / "components"
    map_dir = root / "normalmaps"
    comp_dir.mkdir(parents=True, exist_ok=True)
    map_dir.mkdir(parents=True, exist_ok=True)

    comp_manifest = []
    for comp in scene.components:
        comp_path = comp_dir / f"{comp.cid}.npz"
        np.savez_compressed(
            comp_path,
            V=comp.V, F=comp.F, UV=comp.UV, Nref=comp.Nref,
            region=comp.region.astype(str), albedo=comp.albedo,
        )
        map_rel = ""
        if write_maps and comp.normal_map is not None:
            map_name = f"{comp.cid}_normal.png"
            pngio.encode_normal_map_png(comp.normal_map, map_dir / map_name)
            map_rel = f"normalmaps/{map_name}"
            comp.normal_map_file = map_rel
        comp_manifest.append({
            "cid": comp.cid, "name": comp.name, "material": comp.material,
            "vertices": int(len(comp.V)), "triangles": int(len(comp.F)),
            "component_file": f"components/{comp.cid}.npz",
            "component_sha256": _sha256_file(comp_path),
            "normal_map_file": map_rel,
            "normal_map_sha256": (_sha256_file(map_dir / Path(map_rel).name)
                                  if map_rel else ""),
            "texture_defect": comp.texture_defect,
        })

    (root / "seam_markers.json").write_text(
        json.dumps(scene.seams, ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "camera_poses.json").write_text(
        json.dumps([c.to_dict() for c in scene.cameras], ensure_ascii=False, indent=2),
        encoding="utf-8")
    (root / "ground_truth.json").write_text(
        json.dumps(scene.ground_truth, ensure_ascii=False, indent=2), encoding="utf-8")

    manifest = {
        "sample_version": scene.version,
        "seed": scene.seed,
        "generator_version": "dougong-sample-1.0",
        "components": comp_manifest,
        "seam_count": len(scene.seams),
        "camera_count": len(scene.cameras),
    }
    (root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def load_scene(sample_dir: str | Path, load_maps: bool = True) -> Scene:
    """从磁盘读回样本场景（法线贴图从 PNG 解码）。"""
    root = Path(sample_dir)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    scene = Scene(version=manifest["sample_version"], seed=int(manifest["seed"]))
    for info in manifest["components"]:
        data = np.load(root / info["component_file"])
        region = data["region"].astype(str)
        comp = Component(
            cid=info["cid"], name=info["name"], material=info["material"],
            V=data["V"], F=data["F"], UV=data["UV"], Nref=data["Nref"],
            region=region, albedo=data["albedo"],
            normal_map_file=info.get("normal_map_file", ""),
            texture_defect=info.get("texture_defect", ""),
        )
        if load_maps and comp.normal_map_file:
            comp.normal_map = pngio.decode_normal_map_png(
                root / comp.normal_map_file)
        scene.components.append(comp)
    scene.seams = json.loads((root / "seam_markers.json").read_text(encoding="utf-8"))
    scene.cameras = [Camera.from_dict(d)
                     for d in json.loads((root / "camera_poses.json").read_text(encoding="utf-8"))]
    gt_path = root / "ground_truth.json"
    if gt_path.exists():
        scene.ground_truth = json.loads(gt_path.read_text(encoding="utf-8"))
    return scene
