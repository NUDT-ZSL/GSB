"""作品分区几何模型、材料容差记录与表面关键点（测量标靶）定义。

模型是维护员随巡检携带的合法输入（``model/artwork_model.json``），
包含：部件三角网格、材料分区及容差、表面关键点名义坐标/法线/标靶颜色。
生成器的真值文件另行写入本次巡检的实际坐标与位姿，内核运行期不读取真值。
"""
from __future__ import annotations
import colorsys
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .geometry import Mesh, box_mesh, cylinder_mesh, normalize, sphere_mesh, torus_arc_xy_mesh

ARTWORK_ID = "ART-WING-01"
ARTWORK_NAME = "风之翼（户外金属雕塑）"


@dataclass
class Zone:
    zone_id: str
    name: str
    tolerance_m: float
    material: str

    def to_dict(self) -> dict:
        return {
            "zone_id": self.zone_id,
            "name": self.name,
            "tolerance_m": self.tolerance_m,
            "material": self.material,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Zone":
        return cls(d["zone_id"], d["name"], float(d["tolerance_m"]), d.get("material", ""))


@dataclass
class Part:
    part_id: str
    name: str
    zone_id: str
    mesh: Mesh
    albedo: tuple[float, float, float]
    metalness: float = 0.85
    shininess: int = 60

    def to_dict(self) -> dict:
        return {
            "part_id": self.part_id,
            "name": self.name,
            "zone_id": self.zone_id,
            "albedo": list(self.albedo),
            "metalness": self.metalness,
            "shininess": self.shininess,
            "mesh": self.mesh.to_dict(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Part":
        return cls(
            part_id=d["part_id"],
            name=d["name"],
            zone_id=d["zone_id"],
            mesh=Mesh.from_dict(d["mesh"]),
            albedo=tuple(d.get("albedo", [0.6, 0.6, 0.6])),
            metalness=float(d.get("metalness", 0.85)),
            shininess=int(d.get("shininess", 60)),
        )


@dataclass
class SurveyPoint:
    kp_id: str
    part_id: str
    zone_id: str
    xyz: np.ndarray
    normal: np.ndarray
    color: tuple[int, int, int]
    radius: float = 0.085

    def to_dict(self) -> dict:
        return {
            "kp_id": self.kp_id,
            "part_id": self.part_id,
            "zone_id": self.zone_id,
            "xyz": self.xyz.tolist(),
            "normal": self.normal.tolist(),
            "color": list(self.color),
            "radius": self.radius,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SurveyPoint":
        return cls(
            kp_id=d["kp_id"],
            part_id=d["part_id"],
            zone_id=d["zone_id"],
            xyz=np.array(d["xyz"], dtype=np.float64),
            normal=np.array(d["normal"], dtype=np.float64),
            color=tuple(int(c) for c in d["color"]),
            radius=float(d.get("radius", 0.06)),
        )


def marker_palette(n: int = 36) -> list[tuple[int, int, int]]:
    """高饱和度、均匀色相分布且相互远离的标靶颜色（避开低饱和背景色）。"""
    colors = []
    for i in range(n):
        h = i / n
        r, g, b = colorsys.hsv_to_rgb(h, 0.95, 1.0)
        colors.append((int(round(r * 255)), int(round(g * 255)), int(round(b * 255))))
    return colors


def _cylinder_frame(p0, p1):
    p0 = np.asarray(p0, dtype=np.float64)
    p1 = np.asarray(p1, dtype=np.float64)
    w = normalize(p1 - p0)
    helper = np.array([0.0, 1.0, 0.0]) if abs(w[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = normalize(np.cross(w, helper))
    v = np.cross(w, u)
    return p0, p1, w, u, v


def cylinder_surface_point(p0, p1, r0: float, r1: float, t: float, angle: float):
    """圆台表面参数点与外法线，与 ``cylinder_mesh`` 的帧一致。"""
    p0, p1, w, u, v = _cylinder_frame(p0, p1)
    center = p0 + (p1 - p0) * t
    radius = r0 + (r1 - r0) * t
    radial = np.cos(angle) * u + np.sin(angle) * v
    dr_dt = (r1 - r0)
    # 法线 = radial - (dr/dlength) * axis_w（长度归一近似）
    length = float(np.linalg.norm(p1 - p0))
    n = normalize(radial - (dr_dt / max(length, 1e-9)) * w)
    return center + radius * radial, n


class ArtworkModel:
    def __init__(
        self,
        artwork_id: str,
        name: str,
        zones: dict[str, Zone],
        parts: list[Part],
        points: list[SurveyPoint],
    ) -> None:
        self.artwork_id = artwork_id
        self.name = name
        self.zones = zones
        self.parts = parts
        self.points = points
        self._part_by_id = {p.part_id: p for p in parts}
        self._point_by_id = {k.kp_id: k for k in points}

    # -- 查询 --------------------------------------------------------------
    def part(self, part_id: str) -> Part:
        if part_id not in self._part_by_id:
            raise KeyError(part_id)
        return self._part_by_id[part_id]

    def point(self, kp_id: str) -> SurveyPoint:
        if kp_id not in self._point_by_id:
            raise KeyError(kp_id)
        return self._point_by_id[kp_id]

    def points_of_part(self, part_id: str) -> list[SurveyPoint]:
        return [k for k in self.points if k.part_id == part_id]

    def tolerance(self, zone_id: str) -> float:
        return self.zones[zone_id].tolerance_m

    def part_index(self, part_id: str) -> int:
        return [p.part_id for p in self.parts].index(part_id)

    def sculpture_meshes(self) -> list[Mesh]:
        return [p.mesh for p in self.parts]

    # -- 序列化 ------------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "format": "artguard-artwork-model",
            "format_version": 1,
            "artwork_id": self.artwork_id,
            "name": self.name,
            "units": "meter",
            "up_axis": "Y",
            "zones": [z.to_dict() for z in self.zones.values()],
            "parts": [p.to_dict() for p in self.parts],
            "survey_points": [k.to_dict() for k in self.points],
        }

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return path

    @classmethod
    def from_dict(cls, d: dict) -> "ArtworkModel":
        if d.get("format") != "artguard-artwork-model":
            raise ValueError("不是 artguard 作品模型文件")
        zones = {z["zone_id"]: Zone.from_dict(z) for z in d["zones"]}
        parts = [Part.from_dict(p) for p in d["parts"]]
        points = [SurveyPoint.from_dict(k) for k in d["survey_points"]]
        return cls(d["artwork_id"], d.get("name", ""), zones, parts, points)

    @classmethod
    def load(cls, path: str | Path) -> "ArtworkModel":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(data)


def build_canonical_model() -> ArtworkModel:
    """构建固定的分区几何模型与 35 个表面关键点（确定性）。"""
    zones = {
        "Z_STEEL": Zone("Z_STEEL", "不锈钢饰面分区", 0.008, "316L 拉丝不锈钢"),
        "Z_ALLOY": Zone("Z_ALLOY", "铝合金弧件分区", 0.010, "6061 阳极氧化铝合金"),
        "Z_BRONZE": Zone("Z_BRONZE", "青铜构件分区", 0.012, "锡青铜铸造"),
    }

    parts: list[Part] = []
    points: list[SurveyPoint] = []
    palette = marker_palette(35)
    color_iter = iter(palette)

    def add_point(kp_id: str, part_id: str, xyz, normal) -> None:
        color = next(color_iter)
        points.append(
            SurveyPoint(
                kp_id=kp_id,
                part_id=part_id,
                zone_id=parts_by_id[part_id].zone_id,
                xyz=np.asarray(xyz, dtype=np.float64),
                normal=normalize(np.asarray(normal, dtype=np.float64)),
                color=color,
            )
        )

    # P01 底座（不锈钢）
    v, f, n = box_mesh((0.0, 0.25, 0.0), (2.6, 0.5, 2.6), grid=18)
    parts.append(Part("P01", "底座", "Z_STEEL", Mesh(v, f, n, "P01"), (0.62, 0.64, 0.66), 0.9, 80))
    parts_by_id = {p.part_id: p for p in parts}
    base_pts = [
        ((-0.85, 0.502, -0.85), (0, 1, 0)),
        ((0.85, 0.502, -0.85), (0, 1, 0)),
        ((-0.85, 0.502, 0.85), (0, 1, 0)),
        ((0.85, 0.502, 0.85), (0, 1, 0)),
        ((0.0, 0.502, 0.95), (0, 1, 0)),
        ((-0.75, 0.30, 1.302), (0, 0, 1)),
        ((0.75, 0.30, 1.302), (0, 0, 1)),
        ((1.302, 0.30, -0.55), (1, 0, 0)),
    ]
    for i, (xyz, nrm) in enumerate(base_pts, 1):
        add_point(f"KP-{len(points) + 1:03d}", "P01", xyz, nrm)

    # P02 主立柱（不锈钢，微锥）
    mast_p0 = (0.0, 0.5, 0.0)
    mast_p1 = (0.0, 4.2, 0.0)
    v, f, n = cylinder_mesh(mast_p0, mast_p1, 0.32, 0.20, segments=28, length_segments=18)
    parts.append(Part("P02", "主立柱", "Z_STEEL", Mesh(v, f, n, "P02"), (0.70, 0.72, 0.74), 0.95, 110))
    parts_by_id = {p.part_id: p for p in parts}
    mast_specs = [
        (1.10, np.pi / 2), (0.95, 0.0), (2.30, 3 * np.pi / 2), (2.90, np.pi),
        (3.50, np.pi / 2), (2.00, np.pi / 4), (3.10, 3 * np.pi / 4), (1.45, 5 * np.pi / 4),
    ]
    for y, ang in mast_specs:
        t = (y - 0.5) / (4.2 - 0.5)
        r = 0.32 + (0.20 - 0.32) * t
        radial = np.array([np.cos(ang), 0.0, np.sin(ang)])
        xyz = np.array([r * np.cos(ang), y, r * np.sin(ang)])
        nrm = normalize(radial - ((0.20 - 0.32) / (4.2 - 0.5)) * np.array([0.0, 1.0, 0.0]))
        add_point(f"KP-{len(points) + 1:03d}", "P02", xyz, nrm)

    # P03 主拱弧（铝合金）
    arch_center = (0.0, 3.20, 0.0)
    arch_R, arch_tube = 1.50, 0.15
    v, f, n = torus_arc_xy_mesh(arch_center, arch_R, arch_tube, 0.0, np.pi, seg_u=44, seg_v=14)
    parts.append(Part("P03", "主拱弧", "Z_ALLOY", Mesh(v, f, n, "P03"), (0.55, 0.66, 0.78), 0.9, 90))
    parts_by_id = {p.part_id: p for p in parts}
    arch_specs = [
        (np.radians(30), np.radians(90)),
        (np.radians(58), np.radians(18)),
        (np.radians(90), np.radians(90)),
        (np.radians(90), np.radians(270)),
        (np.radians(122), np.radians(160)),
        (np.radians(150), np.radians(90)),
    ]
    for a, b in arch_specs:
        radial = np.array([np.cos(a), np.sin(a), 0.0])
        tube_dir = np.array([0.0, 0.0, 1.0])
        xyz = (
            np.asarray(arch_center)
            + (arch_R + arch_tube * np.cos(b)) * radial
            + arch_tube * np.sin(b) * tube_dir
        )
        nrm = normalize(np.cos(b) * radial + np.sin(b) * tube_dir)
        add_point(f"KP-{len(points) + 1:03d}", "P03", xyz, nrm)

    # P04 / P05 左右斜撑（青铜）
    brace_specs = [
        ("P04", "左斜撑", (0.0, 3.55, 0.0), (-1.50, 3.20, 0.0)),
        ("P05", "右斜撑", (0.0, 3.55, 0.0), (1.50, 3.20, 0.0)),
    ]
    for part_id, name, p0, p1 in brace_specs:
        v, f, n = cylinder_mesh(p0, p1, 0.11, 0.09, segments=20, length_segments=10)
        parts.append(Part(part_id, name, "Z_BRONZE", Mesh(v, f, n, part_id), (0.55, 0.34, 0.16), 0.85, 50))
        parts_by_id = {p.part_id: p for p in parts}
        for t, ang in [(0.35, np.radians(40)), (0.7, np.radians(200))]:
            xyz, nrm = cylinder_surface_point(p0, p1, 0.11, 0.09, t, ang)
            add_point(f"KP-{len(points) + 1:03d}", part_id, xyz, nrm)

    # P06 顶球（青铜）
    sphere_center = (0.0, 5.62, 0.0)
    sphere_r = 0.30
    v, f, n = sphere_mesh(sphere_center, sphere_r, seg_u=26, seg_v=16)
    parts.append(Part("P06", "顶球", "Z_BRONZE", Mesh(v, f, n, "P06"), (0.62, 0.40, 0.18), 0.9, 70))
    parts_by_id = {p.part_id: p for p in parts}
    sphere_dirs = [
        (0.72, 0.28, 0.63), (0.0, 0.18, 0.98), (1.0, 0.0, 0.0), (-0.55, 0.32, 0.77),
    ]
    for d in sphere_dirs:
        nrm = normalize(np.array(d))
        xyz = np.asarray(sphere_center) + sphere_r * nrm
        add_point(f"KP-{len(points) + 1:03d}", "P06", xyz, nrm)

    # P07 侧翼板（不锈钢）
    plate_center = (0.27, 2.10, 0.0)
    plate_size = (0.08, 1.70, 1.00)
    v, f, n = box_mesh(plate_center, plate_size, grid=16)
    parts.append(Part("P07", "侧翼板", "Z_STEEL", Mesh(v, f, n, "P07"), (0.66, 0.68, 0.70), 0.95, 100))
    parts_by_id = {p.part_id: p for p in parts}
    plate_pts = [
        ((0.27, 1.60, 0.502), (0, 0, 1)),
        ((0.27, 2.10, 0.502), (0, 0, 1)),
        ((0.27, 2.60, 0.502), (0, 0, 1)),
        ((0.312, 2.00, 0.30), (1, 0, 0)),
        ((0.312, 2.30, -0.30), (1, 0, 0)),
    ]
    for xyz, nrm in plate_pts:
        add_point(f"KP-{len(points) + 1:03d}", "P07", xyz, nrm)

    return ArtworkModel(ARTWORK_ID, ARTWORK_NAME, zones, parts, points)
