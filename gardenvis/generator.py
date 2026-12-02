"""固定种子确定性园林场景生成器。

产出三类剖面（profile）：

- ``garden``：汇报叙事场景——路径近景乔木群、人工坡地（带脊线与鞍部缺口）
  及其后方整片坡地灌木、远处背景林带，外加矮墙/亭/门三个构筑物遮挡体；
- ``massive``：单视角数万实例的规模场景（52,000 株、6 机位、宽视场）；
- ``nearfield``：大遮挡体近景样本——紧贴机位的 34m 大墙 + 墙后全遮挡/
  墙上露出/墙边半遮挡/近景乔木等带角色标记的探针实例。

所有随机量来自按种子派生的独立 ``Generator``，重复生成逐数组一致。
生成后调用 :mod:`gardenvis.reference` 按同一三角网格独立计算解析参考清单，
并把场景与参考写入 ``data/scenes/<profile>/`` 供视图应用与复核加载。
"""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .config import Config
from .model import (
    CameraView, Material, OccluderMesh, Scene, Species, VegetationInstances,
)
from .rng import derive_seed, make_rng

GENERATOR_VERSION = "gardenvis-generator/1"

SPECIES_CATALOG: list[Species] = [
    Species(0, "camphor", "香樟", "#2e7d32", crown_radius=2.6, crown_center_height=5.2),
    Species(1, "ginkgo", "银杏", "#c0ca33", crown_radius=2.4, crown_center_height=4.8),
    Species(2, "cedar", "雪松", "#1b5e20", crown_radius=2.2, crown_center_height=6.4),
    Species(3, "cherry", "樱花", "#ec407a", crown_radius=2.0, crown_center_height=3.8),
    Species(4, "shrub_holly", "冬青灌木", "#558b2f", crown_radius=0.95, crown_center_height=1.05),
    Species(5, "shrub_photinia", "红叶石楠", "#d84315", crown_radius=0.85, crown_center_height=0.95),
    Species(6, "shrub_pittosporum", "海桐灌木", "#689f38", crown_radius=1.0, crown_center_height=1.1),
    Species(7, "metasequoia", "水杉背景林", "#00695c", crown_radius=2.0, crown_center_height=8.2),
]

MATERIAL_CATALOG: list[Material] = [
    Material(0, "leaf_common", "常规叶材", "#4caf50"),
    Material(1, "leaf_dark", "深绿叶材", "#1b5e20"),
    Material(2, "leaf_autumn", "秋色叶材", "#f9a825"),
    Material(3, "flower_pink", "花材粉", "#f06292"),
    Material(4, "leaf_silver", "银绿叶材", "#90a4ae"),
]

ZONE_NAMES_GARDEN = [
    "foreground_path_trees", "slope_face_shrubs", "behind_berm_shrubs",
    "background_forest_belt", "lawn_scatter", "explicit_probes",
]
ROLE_NAMES_GARDEN = [
    "standard", "fg_crossing_crown_probe", "crossing_partial_probe",
]
ZONE_NAMES_NEAR = [
    "near_foreground_trees", "wall_behind_full", "wall_above_clear",
    "wall_above_edge", "wall_side_edge", "meadow_scatter", "explicit_probes",
]
ROLE_NAMES_NEAR = [
    "standard", "wall_behind_full", "wall_above_clear", "wall_above_edge",
    "wall_side_clear", "wall_side_partial", "foreground_near",
]


# ---------------------------------------------------------------------------
# 几何辅助
# ---------------------------------------------------------------------------

def garden_path_x(z: float | np.ndarray) -> np.ndarray | float:
    z = np.asarray(z, dtype=np.float64)
    return 4.0 * np.sin(z * 0.12) + 1.5 * np.sin(z * 0.031)


def garden_height(x: float | np.ndarray, z: float | np.ndarray) -> np.ndarray:
    """园林地形高度：起伏基底 + 路径走廊压平 + 跨径脊状坡地（含鞍部缺口）+ 坡后抬升。"""
    x = np.asarray(x, dtype=np.float64)
    z = np.asarray(z, dtype=np.float64)
    rolling = 0.5 * np.sin(x * 0.045) * np.cos(z * 0.038) \
        + 0.35 * np.sin((x + z) * 0.027)
    px = garden_path_x(z)
    corridor = np.exp(-((x - px) / 5.0) ** 2)
    path_window = np.clip((24.0 - z) / 8.0, 0.0, 1.0) * np.clip((z + 16.0) / 8.0, 0.0, 1.0)
    h = rolling * (1.0 - 0.95 * corridor * path_window)
    berm = 5.2 * np.exp(-((z - 30.0) / 4.2) ** 2) * (0.88 + 0.12 * np.cos(x * 0.07))
    notch = 2.8 * np.exp(-((x + 16.0) / 5.0) ** 2) * np.exp(-((z - 30.0) / 5.0) ** 2)
    slope = np.clip(z - 34.0, 0.0, None) * 0.16
    return h + berm - notch + slope


def flat_height(x, z):
    return np.zeros_like(np.asarray(x, dtype=np.float64) + np.asarray(z, dtype=np.float64))


def terrain_mesh(
    occ_id: str, name: str, xmin: float, xmax: float, zmin: float, zmax: float,
    nx: int, nz: int, height_fn: Callable, color: str = "#7c8b6f",
) -> OccluderMesh:
    xs = np.linspace(xmin, xmax, nx + 1)
    zs = np.linspace(zmin, zmax, nz + 1)
    gx, gz = np.meshgrid(xs, zs, indexing="xy")  # shape (nz+1, nx+1)
    gy = height_fn(gx, gz)
    verts = np.stack([gx.ravel(), gy.ravel(), gz.ravel()], axis=1).astype(np.float64)
    tris: list[list[int]] = []
    row = nx + 1
    for iz in range(nz):
        for ix in range(nx):
            a = iz * row + ix
            b = a + 1
            c = a + row
            d = c + 1
            tris.append([a, c, b])
            tris.append([b, c, d])
    return OccluderMesh(
        occ_id=occ_id, name=name, kind="terrain", base_vertices=verts,
        triangles=np.asarray(tris, dtype=np.int64), color=color,
    )


class MeshBuilder:
    """在局部坐标中累加盒体三角面，最后生成一个以原点为中心的遮挡体网格。"""

    def __init__(self) -> None:
        self.verts: list[np.ndarray] = []
        self.tris: list[list[int]] = []
        self.offset = 0

    def add_box(self, center_local: tuple[float, float, float],
                size: tuple[float, float, float], yaw: float = 0.0) -> "MeshBuilder":
        cx, cy, cz = center_local
        sx, sy, sz = (v * 0.5 for v in size)
        local = np.array([
            [-sx, -sy, -sz], [sx, -sy, -sz], [sx, sy, -sz], [-sx, sy, -sz],
            [-sx, -sy, sz], [sx, -sy, sz], [sx, sy, sz], [-sx, sy, sz],
        ], dtype=np.float64)
        c, s = np.cos(yaw), np.sin(yaw)
        rot = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
        world_local = local @ rot.T + np.array([cx, cy, cz])
        self.verts.append(world_local)
        faces = [
            [0, 1, 2], [0, 2, 3],  # -z
            [4, 6, 5], [4, 7, 6],  # +z
            [0, 4, 5], [0, 5, 1],  # -y
            [3, 2, 6], [3, 6, 7],  # +y
            [0, 3, 7], [0, 7, 4],  # -x
            [1, 5, 6], [1, 6, 2],  # +x
        ]
        for f in faces:
            self.tris.append([self.offset + f[0], self.offset + f[1], self.offset + f[2]])
        self.offset += 8
        return self

    def build(self, occ_id: str, name: str, kind: str, center_world,
              color: str, yaw: float = 0.0, scale: float = 1.0) -> OccluderMesh:
        return OccluderMesh(
            occ_id=occ_id, name=name, kind=kind,
            base_vertices=np.vstack(self.verts),
            triangles=np.asarray(self.tris, dtype=np.int64),
            translation=np.asarray(center_world, dtype=np.float64),
            yaw=yaw, scale=scale, color=color,
        )


def box_occluder(occ_id: str, name: str, center, size, color: str,
                 yaw: float = 0.0, kind: str = "structure") -> OccluderMesh:
    return MeshBuilder().add_box((0.0, 0.0, 0.0), size).build(
        occ_id, name, kind, center, color, yaw=yaw)


# ---------------------------------------------------------------------------
# 实例累加器
# ---------------------------------------------------------------------------

class InstanceBuilder:
    def __init__(self, zone_names: list[str], role_names: list[str]) -> None:
        self.zone_names = zone_names
        self.role_names = role_names
        self.position: list[np.ndarray] = []
        self.sphere_center: list[np.ndarray] = []
        self.sphere_radius: list[float] = []
        self.species_id: list[int] = []
        self.material_id: list[int] = []
        self.yaw: list[float] = []
        self.scale: list[float] = []
        self.zone_id: list[int] = []
        self.role_id: list[int] = []

    def add(self, position, species_id: int, material_id: int, *,
            scale: float = 1.0, yaw: float | None = None,
            sphere_center=None, sphere_radius=None, zone: int = 0, role: int = 0,
            species_catalog: list[Species] = SPECIES_CATALOG) -> None:
        pos = np.asarray(position, dtype=np.float64)
        sp = species_catalog[int(species_id)]
        if sphere_center is None:
            center = pos + np.array([0.0, sp.crown_center_height * scale, 0.0])
        else:
            center = np.asarray(sphere_center, dtype=np.float64)
        if sphere_radius is None:
            radius = sp.crown_radius * scale
        else:
            radius = float(sphere_radius)
        self.position.append(pos)
        self.sphere_center.append(center)
        self.sphere_radius.append(float(radius))
        self.species_id.append(int(species_id))
        self.material_id.append(int(material_id))
        self.yaw.append(float(yaw if yaw is not None else 0.0))
        self.scale.append(float(scale))
        self.zone_id.append(int(zone))
        self.role_id.append(int(role))

    def build(self) -> VegetationInstances:
        n = len(self.position)
        return VegetationInstances(
            ids=np.arange(n, dtype=np.int64),
            position=np.asarray(self.position, dtype=np.float64),
            sphere_center=np.asarray(self.sphere_center, dtype=np.float64),
            sphere_radius=np.asarray(self.sphere_radius, dtype=np.float64),
            species_id=np.asarray(self.species_id, dtype=np.int32),
            material_id=np.asarray(self.material_id, dtype=np.int32),
            yaw=np.asarray(self.yaw, dtype=np.float64),
            scale=np.asarray(self.scale, dtype=np.float64),
            zone_id=np.asarray(self.zone_id, dtype=np.int32),
            zone_names=list(self.zone_names),
            role_id=np.asarray(self.role_id, dtype=np.int32),
            role_names=list(self.role_names),
        )


def _material_for_species(rng: np.random.Generator, species_id: int) -> int:
    if species_id == 3:  # 樱花 → 花材
        return int(rng.choice([3, 0], p=[0.8, 0.2]))
    if species_id in (4, 5, 6):  # 灌木叶材
        return int(rng.choice([0, 1, 2], p=[0.55, 0.3, 0.15]))
    if species_id == 1:  # 银杏秋色
        return int(rng.choice([2, 0], p=[0.7, 0.3]))
    return int(rng.choice([0, 1, 4], p=[0.6, 0.3, 0.1]))


# ---------------------------------------------------------------------------
# 相机路径
# ---------------------------------------------------------------------------

def garden_views() -> list[CameraView]:
    views: list[CameraView] = []
    zs = np.linspace(-12.0, 18.0, 10)
    for i, z in enumerate(zs):
        z = float(z)
        x = float(garden_path_x(z))
        z_t = min(z + 14.0, 34.0)
        x_t = float(garden_path_x(z_t)) * 0.85
        views.append(CameraView(
            view_id=f"g_v{i:02d}", index=i,
            eye=np.array([x, 1.7, z]),
            target=np.array([x_t, 1.25 + 0.15 * np.sin(i), z_t]),
            fovy_deg=55.0, aspect=16.0 / 9.0, near=0.25, far=520.0,
            note="游览路径机位",
        ))
    return views


def massive_views() -> list[CameraView]:
    views: list[CameraView] = []
    zs = np.linspace(-14.0, 20.0, 6)
    for i, z in enumerate(zs):
        z = float(z)
        x = float(garden_path_x(z))
        wide = (i == 0)
        views.append(CameraView(
            view_id=f"m_v{i:02d}", index=i,
            eye=np.array([x, 1.8, z]),
            target=np.array([float(garden_path_x(z + 16.0)) * 0.9, 1.6, z + 16.0]),
            fovy_deg=72.0 if wide else 58.0,
            aspect=16.0 / 9.0, near=0.3, far=650.0,
            note="宽视角规模全景" if wide else "路径机位",
        ))
    return views


def nearfield_views() -> list[CameraView]:
    return [
        CameraView("n_v0", 0, np.array([0.0, 1.7, 0.0]), np.array([0.0, 1.7, 40.0]),
                   fovy_deg=60.0, near=0.15, far=300.0, note="正对大墙（基准核对机位）"),
        CameraView("n_v1", 1, np.array([8.0, 1.7, 3.0]), np.array([0.0, 2.2, 26.0]),
                   fovy_deg=58.0, near=0.15, far=300.0, note="右侧斜看"),
        CameraView("n_v2", 2, np.array([-8.0, 1.7, 3.0]), np.array([0.0, 2.2, 26.0]),
                   fovy_deg=58.0, near=0.15, far=300.0, note="左侧斜看"),
        CameraView("n_v3", 3, np.array([0.0, 1.7, 8.0]), np.array([0.0, 2.0, 40.0]),
                   fovy_deg=62.0, near=0.12, far=300.0, note="贴近大墙的近景机位"),
    ]


# ---------------------------------------------------------------------------
# 场景构建
# ---------------------------------------------------------------------------

def _build_garden(rng: np.random.Generator, seed: int, n_scale: float = 1.0) -> Scene:
    builder = InstanceBuilder(ZONE_NAMES_GARDEN, ROLE_NAMES_GARDEN)
    views = garden_views()

    # 1) 路径近景乔木群（含刻意跨越视锥边界的大树冠探针）
    n_fg = int(30 * n_scale)
    for _ in range(n_fg):
        z = rng.uniform(-10.0, 8.0)
        side = rng.choice([-1.0, 1.0])
        off = rng.uniform(3.4, 7.6)
        x = float(garden_path_x(z)) + side * off
        y = float(garden_height(x, z))
        sp = int(rng.choice([0, 1, 2], p=[0.5, 0.3, 0.2]))
        scale = rng.uniform(0.9, 1.45)
        builder.add((x, y, z), sp, _material_for_species(rng, sp),
                    scale=scale, yaw=rng.uniform(0, 2 * np.pi), zone=0, role=0)

    # 显式近景树冠探针：球心偏出 top/near 平面但树冠进入画面且无遮挡
    fg_probes = [
        (float(garden_path_x(-9.0)) + 6.2, -9.0, 0, 1.55, 2),
        (float(garden_path_x(-7.0)) - 6.8, -7.0, 2, 1.7, 0),
        (float(garden_path_x(-5.0)) + 5.6, -5.0, 0, 1.6, 1),
        (float(garden_path_x(-3.0)) - 5.9, -3.0, 1, 1.5, 0),
        (float(garden_path_x(-1.0)) + 6.4, -1.0, 2, 1.65, 0),
        (float(garden_path_x(1.0)) - 5.4, 1.0, 0, 1.45, 1),
    ]
    for x, z, sp, scale, mat in fg_probes:
        y = float(garden_height(x, z))
        builder.add((x, y, z), sp, mat, scale=scale,
                    yaw=float(rng.uniform(0, 6.28)), zone=5, role=1)

    # 2) 坡地迎坡面灌木（脊线之前，部分可见）
    n_face = int(900 * n_scale)
    for _ in range(n_face):
        z = rng.uniform(19.0, 27.5)
        x = rng.uniform(-68.0, 68.0)
        y = float(garden_height(x, z))
        sp = int(rng.choice([4, 5, 6], p=[0.4, 0.3, 0.3]))
        builder.add((x, y, z), sp, _material_for_species(rng, sp),
                    scale=rng.uniform(0.8, 1.3), yaw=rng.uniform(0, 6.28), zone=1, role=0)

    # 3) 脊后整片坡地灌木（被坡地/脊线完全遮挡为主，缺口附近例外）
    n_behind = int(3600 * n_scale)
    for _ in range(n_behind):
        z = rng.uniform(35.0, 68.0)
        x = rng.uniform(-70.0, 70.0)
        y = float(garden_height(x, z))
        sp = int(rng.choice([4, 5, 6], p=[0.45, 0.25, 0.3]))
        builder.add((x, y, z), sp, _material_for_species(rng, sp),
                    scale=rng.uniform(0.85, 1.4), yaw=rng.uniform(0, 6.28), zone=2, role=0)

    # 4) 远处背景林带（高乔木，树冠多露出脊线）
    n_bg = int(4200 * n_scale)
    for _ in range(n_bg):
        z = rng.uniform(72.0, 100.0)
        x = rng.uniform(-80.0, 80.0)
        y = float(garden_height(x, z))
        sp = int(rng.choice([7, 0, 2, 1], p=[0.4, 0.3, 0.2, 0.1]))
        builder.add((x, y, z), sp, _material_for_species(rng, sp),
                    scale=rng.uniform(0.9, 1.6), yaw=rng.uniform(0, 6.28), zone=3, role=0)

    # 5) 草坪散植（避开路径走廊）
    n_lawn = int(2600 * n_scale)
    placed = 0
    attempts = 0
    while placed < n_lawn and attempts < n_lawn * 20:
        attempts += 1
        z = rng.uniform(-6.0, 42.0)
        x = rng.uniform(-60.0, 60.0)
        if abs(x - float(garden_path_x(z))) < 4.6:
            continue
        if 26.0 < z < 34.0:  # 不压脊线
            continue
        y = float(garden_height(x, z))
        if rng.random() < 0.55:
            sp = int(rng.choice([4, 5, 6]))
            scale = rng.uniform(0.7, 1.2)
        else:
            sp = int(rng.choice([0, 1, 3]))
            scale = rng.uniform(0.8, 1.3)
        builder.add((x, y, z), sp, _material_for_species(rng, sp),
                    scale=scale, yaw=rng.uniform(0, 6.28), zone=4, role=0)
        placed += 1

    # 6) 跨越 + 部分遮挡探针：位于亭/墙边缘与视锥边界附近
    cross_probes = [
        (-11.5, 4.0, 3, 1.2, 3),
        (-18.6, 7.5, 0, 1.3, 1),
        (path_x_safe(11.0) + 3.0, 11.0, 1, 1.25, 2),
        (path_x_safe(13.5) - 3.2, 13.5, 3, 1.15, 3),
    ]
    for x, z, sp, scale, mat in cross_probes:
        y = float(garden_height(x, z))
        builder.add((x, y, z), sp, mat, scale=scale,
                    yaw=float(rng.uniform(0, 6.28)), zone=5, role=2)

    instances = builder.build()

    occluders = [
        terrain_mesh("terrain", "园林地形（含坡地脊线）", -85, 85, -35, 105,
                     60, 50, garden_height, color="#7c8b6f"),
    ]
    # 矮墙（增量演示的移动目标）：沿路径东侧延伸
    wall_x = float(garden_path_x(10.0)) + 3.1
    occluders.append(box_occluder(
        "low_wall", "路径东侧矮墙", (wall_x, 0.55, 10.0), (0.5, 1.1, 13.0),
        "#b3a184", yaw=0.0))
    # 亭（多盒体合并）
    pavilion = (MeshBuilder()
                 .add_box((0, 0.25, 0), (7.0, 0.5, 7.0))
                 .add_box((-2.6, 1.9, -2.6), (0.35, 3.0, 0.35))
                 .add_box((2.6, 1.9, -2.6), (0.35, 3.0, 0.35))
                 .add_box((-2.6, 1.9, 2.6), (0.35, 3.0, 0.35))
                 .add_box((2.6, 1.9, 2.6), (0.35, 3.0, 0.35))
                 .add_box((0, 3.55, 0), (8.0, 0.5, 8.0))
                 .add_box((0, 4.1, 0), (5.0, 0.6, 5.0))
                 .build("pavilion", "路径旁亭子", "structure", (-15.0, 0.0, 4.0),
                        "#8a7355"))
    occluders.append(pavilion)
    # 入口门
    gate_x = float(garden_path_x(20.0))
    gate = (MeshBuilder()
            .add_box((-2.7, 2.0, 0), (0.8, 4.0, 0.9))
            .add_box((2.7, 2.0, 0), (0.8, 4.0, 0.9))
            .add_box((0, 4.2, 0), (6.2, 0.7, 1.0))
            .build("gate", "路径末端门楼", "structure", (gate_x, 0.0, 20.0),
                   "#9c6b5a"))
    occluders.append(gate)

    scene = Scene(
        profile="garden", seed=seed, species_catalog=list(SPECIES_CATALOG),
        material_catalog=list(MATERIAL_CATALOG), instances=instances,
        views=views, occluders=occluders, view_set_id="", occluder_version="",
        scene_id="", meta={"n_scale": n_scale, "description": "汇报叙事主场景"},
    )
    scene.refresh_versions()
    return scene


def path_x_safe(z: float) -> float:
    return float(garden_path_x(z))


def _build_massive(rng: np.random.Generator, seed: int) -> Scene:
    builder = InstanceBuilder(ZONE_NAMES_GARDEN, ROLE_NAMES_GARDEN)
    views = massive_views()
    total = 52000
    # 分区比例与 garden 一致但密度更高
    zones = [
        (0, 1800, "fg"),
        (1, 5200, "face"),
        (2, 15000, "behind"),
        (3, 17000, "bg"),
        (4, 13000, "lawn"),
    ]
    for zone_id, count, kind in zones:
        made = 0
        attempts = 0
        while made < count and attempts < count * 20:
            attempts += 1
            if kind == "fg":
                z = rng.uniform(-12.0, 10.0)
                x = float(garden_path_x(z)) + rng.choice([-1, 1]) * rng.uniform(3.4, 8.0)
                sp = int(rng.choice([0, 1, 2]))
                scale = rng.uniform(0.9, 1.5)
            elif kind == "face":
                z = rng.uniform(19.0, 27.5)
                x = rng.uniform(-75.0, 75.0)
                sp = int(rng.choice([4, 5, 6]))
                scale = rng.uniform(0.8, 1.3)
            elif kind == "behind":
                z = rng.uniform(35.0, 70.0)
                x = rng.uniform(-78.0, 78.0)
                sp = int(rng.choice([4, 5, 6]))
                scale = rng.uniform(0.85, 1.45)
            elif kind == "bg":
                z = rng.uniform(72.0, 104.0)
                x = rng.uniform(-85.0, 85.0)
                sp = int(rng.choice([7, 0, 2, 1], p=[0.4, 0.3, 0.2, 0.1]))
                scale = rng.uniform(0.9, 1.7)
            else:
                z = rng.uniform(-8.0, 44.0)
                x = rng.uniform(-65.0, 65.0)
                if abs(x - float(garden_path_x(z))) < 4.6 or (26 < z < 34):
                    continue
                if rng.random() < 0.55:
                    sp = int(rng.choice([4, 5, 6])); scale = rng.uniform(0.7, 1.2)
                else:
                    sp = int(rng.choice([0, 1, 3])); scale = rng.uniform(0.8, 1.3)
            y = float(garden_height(x, z))
            builder.add((x, y, z), sp, _material_for_species(rng, sp),
                        scale=scale, yaw=rng.uniform(0, 6.28), zone=zone_id, role=0)
            made += 1

    instances = builder.build()
    occluders = [
        terrain_mesh("terrain", "园林地形（规模场景）", -90, 90, -40, 110,
                     64, 44, garden_height, color="#7c8b6f"),
        box_occluder("low_wall", "路径东侧矮墙",
                     (float(garden_path_x(10.0)) + 3.1, 0.55, 10.0),
                     (0.5, 1.1, 13.0), "#b3a184"),
        box_occluder("pavilion", "路径旁亭子", (-15.0, 1.8, 4.0),
                     (8.0, 3.6, 8.0), "#8a7355"),
    ]
    scene = Scene(
        profile="massive", seed=seed, species_catalog=list(SPECIES_CATALOG),
        material_catalog=list(MATERIAL_CATALOG), instances=instances,
        views=views, occluders=occluders, view_set_id="", occluder_version="",
        scene_id="", meta={"target_instances": total, "description": "单视角数万实例规模场景"},
    )
    scene.refresh_versions()
    return scene


def _build_nearfield(rng: np.random.Generator, seed: int) -> Scene:
    builder = InstanceBuilder(ZONE_NAMES_NEAR, ROLE_NAMES_NEAR)
    views = nearfield_views()

    # 地面
    occluders = [
        terrain_mesh("nf_ground", "近景样本地面", -120, 120, -60, 120, 16, 16,
                     flat_height, color="#9aa38f"),
        # 大遮挡体近景：44m 宽、10m 高、1m 厚的巨墙，中心 (0,5,20)，
        # 墙顶 y=10、墙平面 z=20。基准机位 n_v0=(0,1.7,0) 视场 60°，
        # 墙顶仰角约 22.5° 完整入画；墙后探针高度按墙顶视线公式布置。
        box_occluder("nf_near_wall", "近景大遮挡墙", (0.0, 5.0, 20.0),
                     (44.0, 10.0, 1.0), "#8f8f8f"),
        box_occluder("nf_side_block", "侧方构筑物", (-27.0, 4.5, 22.0),
                     (9.0, 9.0, 9.0), "#7d7d7d", yaw=0.15),
    ]

    def wall_sight_y(z: float, eye_y: float = 1.7, eye_z: float = 0.0,
                     top_y: float = 10.0, wall_z: float = 20.0) -> float:
        """基准机位越过墙顶 (top_y, wall_z) 的视线在 z 处的高度。"""
        return eye_y + (top_y - eye_y) * (z - eye_z) / (wall_z - eye_z)

    # 墙后完全遮挡簇（角色 1）
    for _ in range(260):
        x = rng.uniform(-16.0, 16.0)
        z = rng.uniform(22.0, 30.0)
        sp = int(rng.choice([4, 5, 6]))
        scale = rng.uniform(0.9, 1.4)
        builder.add((x, 0.0, z), sp, _material_for_species(rng, sp),
                    scale=scale, yaw=rng.uniform(0, 6.28), zone=1, role=1)

    # 墙顶以上清晰可见探针（角色 2）：球底高于墙顶视线并留裕量，球心在视场内
    for _ in range(24):
        x = rng.uniform(-9.0, 9.0)
        z = rng.uniform(24.0, 33.0)
        radius = rng.uniform(1.3, 1.9)
        center_y = wall_sight_y(z) + radius + rng.uniform(1.0, 1.8)
        builder.add((x, 0.0, z), 7, 1, scale=1.0,
                    sphere_center=(x, center_y, z),
                    sphere_radius=radius, zone=2, role=2)

    # 墙顶边缘半遮挡探针（角色 3）
    for _ in range(12):
        x = rng.uniform(-10.0, 10.0)
        z = rng.uniform(24.0, 32.0)
        radius = rng.uniform(1.4, 2.0)
        center_y = wall_sight_y(z) + rng.uniform(-0.6, 0.6)
        builder.add((x, 0.0, z), 0, 0,
                    sphere_center=(x, center_y, z),
                    sphere_radius=radius, zone=3, role=3)

    # 墙侧之外清晰可见（角色 4，墙半宽 22）与墙边半遮挡（角色 5）
    for _ in range(24):
        side = rng.choice([-1, 1])
        x = side * rng.uniform(23.5, 27.0)
        z = rng.uniform(22.0, 32.0)
        sp = int(rng.choice([4, 6]))
        builder.add((x, 0.0, z), sp, _material_for_species(rng, sp),
                    scale=rng.uniform(0.9, 1.3), zone=4, role=4)
    for _ in range(16):
        side = rng.choice([-1, 1])
        x = side * rng.uniform(20.2, 22.6)
        z = rng.uniform(22.0, 30.0)
        builder.add((x, 0.0, z), 4, 0, scale=1.0,
                    sphere_center=(x, 1.1, z), sphere_radius=rng.uniform(1.1, 1.5),
                    zone=4, role=5)

    # 近景乔木群（墙前 z<20，无墙遮挡；部分跨越视锥边界）
    for _ in range(46):
        x = rng.uniform(-9.0, 9.0)
        z = rng.uniform(4.0, 16.0)
        sp = int(rng.choice([0, 1, 2]))
        scale = rng.uniform(1.0, 1.7)
        builder.add((x, 0.0, z), sp, _material_for_species(rng, sp),
                    scale=scale, yaw=rng.uniform(0, 6.28), zone=0, role=6)

    # 大片散植：只放在几何关系明确的两个清洁区——墙前开阔区（无墙遮挡）
    # 与墙后深处中央区（被大墙完全遮挡，留足视线裕量），避免脊线/墙边 grazing 噪声。
    n_front_scatter = 760
    for _ in range(n_front_scatter):
        x = rng.uniform(-55.0, 55.0)
        z = rng.uniform(-10.0, 17.0)
        if rng.random() < 0.6:
            sp = int(rng.choice([4, 5, 6])); scale = rng.uniform(0.7, 1.3)
        else:
            sp = int(rng.choice([0, 1, 7])); scale = rng.uniform(0.9, 1.5)
        builder.add((x, 0.0, z), sp, _material_for_species(rng, sp),
                    scale=scale, yaw=rng.uniform(0, 6.28), zone=5, role=0)
    n_deep_scatter = 340
    for _ in range(n_deep_scatter):
        x = rng.uniform(-16.0, 16.0)
        z = rng.uniform(34.0, 58.0)
        sp = int(rng.choice([4, 5, 6])); scale = rng.uniform(0.8, 1.4)
        builder.add((x, 0.0, z), sp, _material_for_species(rng, sp),
                    scale=scale, yaw=rng.uniform(0, 6.28), zone=5, role=0)

    instances = builder.build()
    scene = Scene(
        profile="nearfield", seed=seed, species_catalog=list(SPECIES_CATALOG),
        material_catalog=list(MATERIAL_CATALOG), instances=instances,
        views=views, occluders=occluders, view_set_id="", occluder_version="",
        scene_id="", meta={"description": "大遮挡体近景层级遮挡核对样本"},
    )
    scene.refresh_versions()
    return scene


PROFILE_BUILDERS: dict[str, Callable[[np.random.Generator, int], Scene]] = {
    "garden": lambda rng, seed: _build_garden(rng, seed, n_scale=1.0),
    "massive": _build_massive,
    "nearfield": _build_nearfield,
}


def generate_scene(
    profile: str,
    cfg: Config | None = None,
    seed: int | None = None,
    compute_reference: bool = True,
    write: bool = True,
    n_scale: float = 1.0,
) -> Scene:
    """生成指定剖面场景；默认计算解析参考并写出到 ``cfg.data_dir/<profile>``。"""
    cfg = cfg or Config()
    master_seed = int(seed if seed is not None else cfg.seed)
    if profile == "garden" and n_scale != 1.0:
        rng = make_rng(master_seed, "scene", profile, n_scale)
        scene = _build_garden(rng, master_seed, n_scale=n_scale)
    else:
        rng = make_rng(master_seed, "scene", profile)
        scene = PROFILE_BUILDERS[profile](rng, master_seed)
    scene.meta["generator_version"] = GENERATOR_VERSION
    scene.meta["n_scale"] = n_scale
    if compute_reference:
        from .reference import compute_scene_reference

        compute_scene_reference(scene, cfg)
    if write:
        write_scene(scene, cfg.data_path(profile))
    return scene


# ---------------------------------------------------------------------------
# 持久化
# ---------------------------------------------------------------------------

def _catalog_dicts(catalog) -> list[dict[str, Any]]:
    return [asdict(item) for item in catalog]


def write_scene(scene: Scene, directory: str | Path) -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    inst = scene.instances
    arrays: dict[str, np.ndarray] = {
        "instance_ids": inst.ids,
        "position": inst.position,
        "sphere_center": inst.sphere_center,
        "sphere_radius": inst.sphere_radius,
        "species_id": inst.species_id,
        "material_id": inst.material_id,
        "yaw": inst.yaw,
        "scale": inst.scale,
        "zone_id": inst.zone_id,
        "role_id": inst.role_id,
    }
    meta: dict[str, Any] = {
        "format": GENERATOR_VERSION,
        "profile": scene.profile,
        "seed": scene.seed,
        "scene_id": scene.scene_id,
        "view_set_id": scene.view_set_id,
        "occluder_version": scene.occluder_version,
        "species_catalog": _catalog_dicts(scene.species_catalog),
        "material_catalog": _catalog_dicts(scene.material_catalog),
        "zone_names": inst.zone_names,
        "role_names": inst.role_names,
        "views": [v.canonical() for v in sorted(scene.views, key=lambda v: v.index)],
        "occluders": [],
        "meta": scene.meta,
    }
    for occ in scene.occluders:
        key = f"occ_{occ.occ_id}".replace("-", "_")
        arrays[f"{key}_base_vertices"] = occ.base_vertices
        arrays[f"{key}_triangles"] = occ.triangles
        meta["occluders"].append({
            "occ_id": occ.occ_id, "name": occ.name, "kind": occ.kind,
            "color": occ.color, "n_vertices": int(occ.base_vertices.shape[0]),
            "n_triangles": int(occ.triangles.shape[0]),
            "transform": occ.transform_canonical(),
        })
    np.savez_compressed(directory / "scene_arrays.npz", **arrays)
    (directory / "scene_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    if scene.reference:
        ref_arrays: dict[str, np.ndarray] = {}
        ref_summary: dict[str, Any] = {}
        for vid, rv in scene.reference.items():
            ref_arrays[f"status__{vid}"] = rv.ref_status
            ref_arrays[f"frac__{vid}"] = rv.blocked_fraction
            ref_arrays[f"visible__{vid}"] = rv.visible_ids
            ref_summary[vid] = {
                "n_visible": int(rv.visible_ids.shape[0]),
                "n_fully_visible": int(np.count_nonzero(rv.ref_status == 1)),
                "n_partial": int(np.count_nonzero(rv.ref_status == 2)),
                "n_fully_occluded": int(np.count_nonzero(rv.ref_status == 3)),
                "n_outside": int(np.count_nonzero(rv.ref_status == 0)),
            }
        np.savez_compressed(directory / "reference.npz", **ref_arrays)
        (directory / "reference.json").write_text(
            json.dumps({"format": "gardenvis-reference/1", "views": ref_summary},
                       ensure_ascii=False, indent=2), encoding="utf-8")
    return directory


def load_scene(directory: str | Path, cfg: Config | None = None,
               load_reference: bool = True) -> Scene:
    directory = Path(directory)
    meta = json.loads((directory / "scene_meta.json").read_text(encoding="utf-8"))
    data = np.load(directory / "scene_arrays.npz")
    species_catalog = [Species(**s) for s in meta["species_catalog"]]
    material_catalog = [Material(**m) for m in meta["material_catalog"]]
    inst = VegetationInstances(
        ids=data["instance_ids"], position=data["position"],
        sphere_center=data["sphere_center"], sphere_radius=data["sphere_radius"],
        species_id=data["species_id"], material_id=data["material_id"],
        yaw=data["yaw"], scale=data["scale"], zone_id=data["zone_id"],
        zone_names=meta["zone_names"], role_id=data["role_id"],
        role_names=meta["role_names"],
    )
    views = [CameraView(
        view_id=v["view_id"], index=v["index"], eye=np.array(v["eye"]),
        target=np.array(v["target"]), fovy_deg=v["fovy_deg"], aspect=v["aspect"],
        near=v["near"], far=v["far"],
    ) for v in meta["views"]]
    occluders: list[OccluderMesh] = []
    for om in meta["occluders"]:
        key = f"occ_{om['occ_id']}".replace("-", "_")
        tr = om["transform"]
        occluders.append(OccluderMesh(
            occ_id=om["occ_id"], name=om["name"], kind=om["kind"],
            base_vertices=data[f"{key}_base_vertices"],
            triangles=data[f"{key}_triangles"],
            translation=np.array(tr["translation"]), yaw=tr["yaw"],
            scale=tr["scale"], color=om.get("color", "#8d8d8d"),
        ))
    scene = Scene(
        profile=meta["profile"], seed=meta["seed"], species_catalog=species_catalog,
        material_catalog=material_catalog, instances=inst, views=views,
        occluders=occluders, view_set_id=meta["view_set_id"],
        occluder_version=meta["occluder_version"], scene_id=meta["scene_id"],
        meta=meta.get("meta", {}),
    )
    if load_reference and (directory / "reference.npz").exists():
        from .model import ReferenceView

        ref_data = np.load(directory / "reference.npz")
        for v in views:
            vid = v.view_id
            scene.reference[vid] = ReferenceView(
                view_id=vid, ref_status=ref_data[f"status__{vid}"],
                blocked_fraction=ref_data[f"frac__{vid}"],
                visible_ids=ref_data[f"visible__{vid}"],
            )
    return scene
