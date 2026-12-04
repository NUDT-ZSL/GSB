"""确定性构件样本生成器（统一绕序/UV 约定版）。

统一约定（保证干净三角形切线基行列式恒为 +1，只有植入缺陷改变符号）:

* 网格参数 ``(u, v)`` 与顶点索引表 ``idx[i,j]`` 对应 ``uk[i]``、``vk[j]``;
* 三角形绕序固定为 ``(a,b,d)`` 与 ``(b,c,d)``，其中
  ``a=idx[i,j], b=idx[i+1,j], d=idx[i,j+1], c=idx[i+1,j+1]``，
  几何法线方向为 ``cross(P_u, P_v)``，解析参考法线按此精确求导;
* 逐顶点 UV 与参数同向（UV.x 随 u、UV.y 随 v）;
* 周期方向（柱/斗/拱/梁的环向）使用含端点 2π 的重复列表示 UV 接缝，
  不做索引环绕，因此 UV 连续、无跳变。

植入缺陷（ground_truth 记录精确索引，诊断流水线不读取该文件）:
    T1 雕花板下接缝整条边带 UV.u 镜像 -> 切线基行列式 -1（翻转清单+光照异常带）;
    T2 雕花板顶部一小片 UV 坐标塌缩 -> 差分奇异标记，无 NaN;
    G1 雕花板顶部接缝附近测绘顶点粗差（v2 重测移除）-> 参考法线误差+突变;
    X1 雕花挂落法线贴图 G 通道取反（v2 换图修复）-> 贴图光照异常;
    J1/J2 柱斗、挂落-上枋为真实装配夹角，法线准确。
"""
from __future__ import annotations

from typing import Callable

import numpy as np

from . import config, normalmap as nm
from .meshutil import build_edge_map, face_normals, normalize_rows
from .model import Camera, Component, Scene

# ---------------------------------------------------------------------------
# 布局常量（米；Z 向上，雕花正面朝 +Y）
# ---------------------------------------------------------------------------
YP = 0.26                    # 雕花板基准平面 y（与两根枋 θ=0 正面 y 一致）
PANEL_X_R, PANEL_X_L = 1.05, -1.05   # u=0 对应 +X 端（u 增大物理 x 减小）
PANEL_W = PANEL_X_R - PANEL_X_L      # 2.10
PANEL_Z0 = 2.34              # 下接缝 SEAM-01 标高（下枋 θ=0 中心高）
PANEL_Z1 = 3.04              # 上接缝 SEAM-02 标高（上枋 θ=0 中心高）
PANEL_H = PANEL_Z1 - PANEL_Z0        # 0.70
PANEL_NU = 96
AMP_PANEL_MAIN = 0.010
MAP_STRENGTH_PANEL = 1.8

YF = 0.285                   # 挂落基准 y（略凸出上枋正面）
FRIEZE_X_R, FRIEZE_X_L = 0.72, -0.72
FRIEZE_W = FRIEZE_X_R - FRIEZE_X_L
FRIEZE_Z0, FRIEZE_Z1 = 3.06, 3.30
FRIEZE_H = FRIEZE_Z1 - FRIEZE_Z0
AMP_FRIEZE = 0.008
MAP_STRENGTH_FRIEZE = 1.0

COLUMN_H = 1.70
COLUMN_R = 0.15
COLUMN_NT = 48
DOU_Z0, DOU_Z1 = 1.66, 2.02
DOU_A0, DOU_A1 = 0.16, 0.27
DOU_NEXP = 5.0
DOU_NT = 48

LOW_BEAM = dict(cid="beam", name="下枋", zc=2.34, hy=0.26, hz=0.16,
                n=4.0, x_half=1.30, nx=96, nt=36, albedo=(0.55, 0.34, 0.17))
TOP_BEAM = dict(cid="beam_top", name="上枋", zc=3.04, hy=0.26, hz=0.15,
                n=4.0, x_half=1.15, nx=96, nt=36, albedo=(0.58, 0.36, 0.18))

G_U_CENTER, G_U_HALF = 0.28, 0.06
G_I_RANGE = range(18, 39)
G_J_MIN = 5
G_SPIKE_I, G_SPIKE_J = 28, 8
T2_CELL_I, T2_CELL_J = 54, 7


def panel_x(u: float | np.ndarray) -> np.ndarray:
    """面板参数 u -> 世界 x（u=0 在 +X 端，保证 W2 绕序法线朝 +Y）。"""
    return PANEL_X_R - PANEL_W * np.asarray(u, dtype=np.float64)


def spow(x, p: float):
    x = np.asarray(x, dtype=np.float64)
    return np.sign(x) * np.abs(x) ** p


def theta_for_z(spec: dict, z_target: float, front_top: bool = True) -> float:
    """由超椭圆截面目标 z 反求 θ（θ=0 为 +Y 正面中部，θ 增大朝 +Z）。"""
    zp = z_target - spec["zc"]
    ratio = min(abs(zp) / spec["hz"], 1.0)
    sin_t = ratio ** (spec["n"] / 2.0)
    theta = float(np.arcsin(np.clip(sin_t, -1.0, 1.0)))
    if (zp < 0) != front_top:
        theta = 2.0 * np.pi - theta
    return theta


# SEAM-01 与 SEAM-02 都取对应梁的 θ=0 正面环：坐标精确重合且法线≈+Y
S1_Y = float(LOW_BEAM["hy"])
S1_Z = float(LOW_BEAM["zc"])
S2_Y = float(TOP_BEAM["hy"])
S2_Z = float(TOP_BEAM["zc"])
# SEAM-03：挂落下沿 z=3.06 与上枋前侧环的交点（略高于中心、靠近正面）
THETA_S3 = theta_for_z(TOP_BEAM, FRIEZE_Z0, front_top=True)
S3_Y = float(TOP_BEAM["hy"] * spow(np.cos(THETA_S3), 2.0 / TOP_BEAM["n"]))
S3_Z = FRIEZE_Z0


# ---------------------------------------------------------------------------
# 构件累积构建器
# ---------------------------------------------------------------------------
class MeshBuilder:
    def __init__(self, cid: str, name: str, material: str, albedo) -> None:
        self.cid = cid
        self.name = name
        self.material = material
        self.albedo = np.asarray(albedo, dtype=np.float64)
        self.V: list[np.ndarray] = []
        self.F: list[tuple[int, int, int]] = []
        self.UV: list[np.ndarray] = []
        self.Nref: list[np.ndarray] = []
        self.region: list[str] = []

    def _add_vertex(self, p, uv, nref, region) -> int:
        idx = len(self.V)
        self.V.append(np.asarray(p, dtype=np.float64))
        self.UV.append(np.asarray(uv, dtype=np.float64))
        self.Nref.append(normalize_rows(
            np.asarray(nref, dtype=np.float64).reshape(1, 3))[0])
        self.region.append(str(region))
        return idx

    def add_grid_patch(self, uk, vk, pos_fn: Callable, uv_fn: Callable,
                       nref_fn: Callable, region_fn: Callable
                       ) -> tuple[np.ndarray, int, int]:
        """添加规则参数网格。固定 W2 绕序，几何法线 = cross(P_u, P_v)。"""
        uk = np.asarray(uk, dtype=np.float64)
        vk = np.asarray(vk, dtype=np.float64)
        nu, nv = len(uk), len(vk)
        idx = np.full((nu, nv), -1, dtype=np.int64)
        for i, u in enumerate(uk):
            for j, v in enumerate(vk):
                idx[i, j] = self._add_vertex(
                    pos_fn(u, v), uv_fn(u, v), nref_fn(u, v), region_fn(u, v))
        face_start = len(self.F)
        for i in range(nu - 1):
            for j in range(nv - 1):
                a = int(idx[i, j])
                b = int(idx[i + 1, j])
                c = int(idx[i + 1, j + 1])
                d = int(idx[i, j + 1])
                self.F.append((a, b, d))
                self.F.append((b, c, d))
        return idx, face_start, len(self.F)

    def add_cap(self, ring_positions: np.ndarray, center: np.ndarray,
                normal: np.ndarray, region: str) -> None:
        """三角扇封盖；盖顶顶点为独立岛，UV 为盖面平面投影，避免退化。"""
        n = normalize_rows(np.asarray(normal, dtype=np.float64).reshape(1, 3))[0]
        ref = np.array([1.0, 0.0, 0.0]) if abs(n[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        e1 = normalize_rows(np.cross(n, ref).reshape(1, 3))[0]
        e2 = np.cross(n, e1)
        ring_positions = np.asarray(ring_positions, dtype=np.float64)
        center_arr = np.asarray(center, dtype=np.float64)
        scale = max(float(np.max(np.linalg.norm(ring_positions - center_arr, axis=1))), 1e-6)
        center_idx = self._add_vertex(center_arr, (0.5, 0.5), n, region)
        ring_idx = []
        for p in ring_positions:
            rel = p - center_arr
            uv = (0.5 + 0.45 * float(np.dot(rel, e1)) / scale,
                  0.5 + 0.45 * float(np.dot(rel, e2)) / scale)
            ring_idx.append(self._add_vertex(p, uv, n, region))
        r = len(ring_idx)
        probe = np.array([self.V[ring_idx[0]], self.V[ring_idx[1 % r]],
                          self.V[center_idx]])
        fn = np.cross(probe[1] - probe[0], probe[2] - probe[0])
        flip = float(np.dot(fn, n)) < 0.0
        for k in range(r):
            a = ring_idx[k]
            b = ring_idx[(k + 1) % r]
            if flip:
                self.F.append((center_idx, b, a))
            else:
                self.F.append((center_idx, a, b))

    def build(self, normal_map: np.ndarray | None = None,
              texture_defect: str = "") -> Component:
        return Component(
            cid=self.cid, name=self.name, material=self.material,
            V=np.vstack(self.V), F=np.asarray(self.F, dtype=np.int64),
            UV=np.vstack(self.UV), Nref=np.vstack(self.Nref),
            region=np.asarray(self.region, dtype=object),
            albedo=self.albedo, normal_map=normal_map,
            texture_defect=texture_defect)


def tris_of_vertex(F: np.ndarray, vid: int) -> list[int]:
    return [int(t) for t, tri in enumerate(F) if vid in tri]


def edge_key(e) -> tuple[int, int]:
    a, b = int(e[0]), int(e[1])
    return (a, b) if a < b else (b, a)


# ---------------------------------------------------------------------------
# 雕花板（含 T1 镜像带 / T2 UV 塌陷 / G1 粗差）
# ---------------------------------------------------------------------------
def _panel_relief(u, v):
    return nm.panel_full_relief(u, v, main_amplitude=AMP_PANEL_MAIN)


def _panel_pos(u, v):
    h = _panel_relief(u, v)[0]
    return (float(panel_x(u)), YP + float(h), PANEL_Z0 + PANEL_H * float(v))


def _panel_nref(u, v):
    _, h_u, h_v = _panel_relief(u, v)
    # P_u = (-PANEL_W, h_u, 0); P_v = (0, h_v, PANEL_H); N = cross(P_u, P_v)
    n = np.array([PANEL_H * h_u, PANEL_W * PANEL_H, -PANEL_W * h_v], dtype=np.float64)
    return normalize_rows(n.reshape(1, 3))[0]


def _panel_region(u, v) -> str:
    r = np.sqrt(((u - 0.5) / 0.22) ** 2 + ((v - 0.52) / 0.24) ** 2)
    if r < 1.0:
        return "雕花区域/莲花主纹"
    if u < 0.08 or u > 0.92 or v < 0.12 or v > 0.90:
        return "雕花区域/边框卷草"
    return "雕花区域/缠枝波浪"


def build_panel(retest_fix: bool) -> tuple[Component, dict]:
    b = MeshBuilder("carved_panel", "雕花板", "楠木雕刻构件", (0.64, 0.40, 0.21))
    uk = np.linspace(0.0, 1.0, PANEL_NU + 1)
    vk_bottom = np.linspace(0.0, 0.14, 12)
    vk_main = np.linspace(0.14, 0.86, 57)
    vk_top = np.linspace(0.86, 1.0, 9)

    # T1：下接缝边带整条 UV.u 镜像（朝向反转缺陷）
    h_bottom, f0, f1 = b.add_grid_patch(
        uk, vk_bottom, _panel_pos,
        lambda u, v: (1.0 - u, v), _panel_nref, _panel_region)
    bottom_row = h_bottom[:, 0].copy()
    mirror_tri_ids = list(range(f0, f1))

    b.add_grid_patch(uk, vk_main, _panel_pos,
                     lambda u, v: (u, v), _panel_nref, _panel_region)
    h_top, _, _ = b.add_grid_patch(
        uk, vk_top, _panel_pos, lambda u, v: (u, v),
        _panel_nref, _panel_region)
    top_row = h_top[:, -1].copy()

    # T2：顶部条带一小片 UV 塌缩（4 角点 UV 相同）
    collapse_verts = [int(h_top[T2_CELL_I, T2_CELL_J]),
                      int(h_top[T2_CELL_I + 1, T2_CELL_J]),
                      int(h_top[T2_CELL_I, T2_CELL_J + 1]),
                      int(h_top[T2_CELL_I + 1, T2_CELL_J + 1])]
    for vid in collapse_verts:
        b.UV[vid] = np.array([0.5, 0.92])

    # G1：顶部接缝附近测绘粗差；重测版本不注入
    perturbed: list[int] = []
    if not retest_fix:
        for i in G_I_RANGE:
            u = float(uk[i])
            bump_u = np.exp(-((u - G_U_CENTER) / G_U_HALF) ** 2)
            for j in range(G_J_MIN, len(vk_top)):
                v = float(vk_top[j])
                w_v = ((v - 0.86) / 0.14) ** 2
                vid = int(h_top[i, j])
                b.V[vid] = b.V[vid] + np.array(
                    [0.0, 0.020 * bump_u * w_v, -0.010 * bump_u * w_v])
                perturbed.append(vid)
        spike = int(h_top[G_SPIKE_I, G_SPIKE_J])
        b.V[spike] = b.V[spike] + np.array([0.0, 0.030, -0.018])
        if spike not in perturbed:
            perturbed.append(spike)

    nmap = nm.relief_normal_map_field(
        nm.panel_full_relief, 512, 384, PANEL_W, PANEL_H,
        strength=MAP_STRENGTH_PANEL)
    comp = b.build(normal_map=nmap)
    edge_map = build_edge_map(comp.F)
    collapse_tris = sorted({t for vid in collapse_verts for t in tris_of_vertex(comp.F, vid)})
    g_tris = sorted({t for vid in sorted(set(perturbed)) for t in tris_of_vertex(comp.F, vid)})
    return comp, {
        "bottom_row": bottom_row, "top_row": top_row,
        "mirror_tri_ids": mirror_tri_ids,
        "collapse_verts": collapse_verts, "collapse_tris": collapse_tris,
        "perturbed_verts": sorted(set(perturbed)), "perturbed_tris": g_tris,
        "edge_map": edge_map,
    }


# ---------------------------------------------------------------------------
# 雕花挂落（X1 贴图 G 通道翻转）
# ---------------------------------------------------------------------------
def _frieze_relief(u, v):
    env, env_u, env_v = nm.envelope(u, v)
    pat, pat_u, pat_v = nm.frieze_pattern(u, v)
    h = AMP_FRIEZE * env * pat
    h_u = AMP_FRIEZE * (env_u * pat + env * pat_u)
    h_v = AMP_FRIEZE * (env_v * pat + env * pat_v)
    return h, h_u, h_v


def _frieze_x(u):
    return FRIEZE_X_R - FRIEZE_W * np.asarray(u, dtype=np.float64)


def build_frieze(texture_fix: bool) -> tuple[Component, dict]:
    b = MeshBuilder("carved_frieze", "雕花挂落", "楠木挂落构件", (0.58, 0.32, 0.17))
    uk = np.linspace(0.0, 1.0, 73)
    vk = np.linspace(0.0, 1.0, 33)

    def pos(u, v):
        return (float(_frieze_x(u)), YF + float(_frieze_relief(u, v)[0]),
                FRIEZE_Z0 + FRIEZE_H * float(v))

    def nref(u, v):
        _, h_u, h_v = _frieze_relief(u, v)
        n = np.array([FRIEZE_H * h_u, FRIEZE_W * FRIEZE_H, -FRIEZE_W * h_v])
        return normalize_rows(n.reshape(1, 3))[0]

    idx, fs, fe = b.add_grid_patch(
        uk, vk, pos, lambda u, v: (u, v), nref,
        lambda u, v: "雕花区域/挂落卷草")
    if texture_fix:
        defect = ""
        map_strength = MAP_STRENGTH_FRIEZE
    else:
        # v1 坏贴图：G(V) 通道朝向错误且法线强度过冲（典型错误导出）
        defect = "flip_y"
        map_strength = 2.6
    nmap = nm.relief_normal_map(
        nm.frieze_pattern, 512, 128, FRIEZE_W, FRIEZE_H,
        amplitude=AMP_FRIEZE, strength=map_strength,
        channel_defect=defect)
    comp = b.build(normal_map=nmap, texture_defect=defect)
    return comp, {"bottom_row": idx[:, 0].copy(), "all_tris": list(range(fs, fe)),
                  "edge_map": build_edge_map(comp.F)}


# ---------------------------------------------------------------------------
# 檐柱（u=环向 θ，v=轴向 z）
# ---------------------------------------------------------------------------
def build_column() -> tuple[Component, dict]:
    b = MeshBuilder("column", "檐柱", "木柱（杉木）", (0.40, 0.24, 0.12))
    tk = np.linspace(0.0, 2.0 * np.pi, COLUMN_NT + 1)   # 含 2π 重复列
    tk_base = tk[:-1]
    zk = np.linspace(0.0, COLUMN_H, 15)
    entasis = 0.03

    def radius(z):
        return COLUMN_R * (1.0 + entasis * np.sin(np.pi * z / COLUMN_H))

    def radius_dz(z):
        return COLUMN_R * entasis * np.pi / COLUMN_H * np.cos(np.pi * z / COLUMN_H)

    def pos(th, z):
        r = radius(z)
        return (r * np.cos(th), r * np.sin(th), z)

    def nref(th, z):
        rp = radius_dz(z)
        # P_u=P_θ, P_v=P_z; cross(P_θ,P_z) = (r cosθ, r sinθ, -r r') 向外
        return normalize_rows(np.array([[np.cos(th), np.sin(th), -rp]]))[0]

    idx, _, _ = b.add_grid_patch(
        tk, zk, pos, lambda th, z: (th / (2 * np.pi), z / COLUMN_H),
        nref, lambda th, z: "结构构件/檐柱")
    b.add_cap(np.array([pos(th, COLUMN_H) for th in tk_base]),
              (0.0, 0.0, COLUMN_H), (0, 0, 1), "结构构件/檐柱")
    b.add_cap(np.array([pos(th, 0.0) for th in tk_base]),
              (0.0, 0.0, 0.0), (0, 0, -1), "结构构件/檐柱")
    comp = b.build(normal_map=_wood_map())
    return comp, {"seam_row": idx[:, -1].copy(), "n_segments": COLUMN_NT,
                   "theta_base": tk_base, "edge_map": build_edge_map(comp.F)}


# ---------------------------------------------------------------------------
# 坐斗（圆角方台扩口；u=环向 θ，v=z）
# ---------------------------------------------------------------------------
def build_dou() -> tuple[Component, dict]:
    b = MeshBuilder("dou_block", "坐斗", "木斗（楠木）", (0.50, 0.30, 0.14))
    tk = np.linspace(0.0, 2.0 * np.pi, DOU_NT + 1)
    tk_base = tk[:-1]
    zk = np.linspace(DOU_Z0, DOU_Z1, 13)
    ap = (DOU_A1 - DOU_A0) / (DOU_Z1 - DOU_Z0)

    def half(z):
        return DOU_A0 + (DOU_A1 - DOU_A0) * (z - DOU_Z0) / (DOU_Z1 - DOU_Z0)

    def pos(th, z):
        a = half(z)
        return (a * spow(np.cos(th), 2.0 / DOU_NEXP),
                a * spow(np.sin(th), 2.0 / DOU_NEXP), z)

    def nref(th, z):
        a = half(z)
        x = a * spow(np.cos(th), 2.0 / DOU_NEXP)
        y = a * spow(np.sin(th), 2.0 / DOU_NEXP)
        gx = DOU_NEXP * np.sign(x) * np.abs(x / a) ** (DOU_NEXP - 1) / a if x != 0 else 0.0
        gy = DOU_NEXP * np.sign(y) * np.abs(y / a) ** (DOU_NEXP - 1) / a if y != 0 else 0.0
        gz = -DOU_NEXP * ap / a
        return normalize_rows(np.array([[gx, gy, gz]]))[0]

    idx, _, _ = b.add_grid_patch(
        tk, zk, pos,
        lambda th, z: (th / (2 * np.pi), (z - DOU_Z0) / (DOU_Z1 - DOU_Z0)),
        nref, lambda th, z: "结构构件/坐斗")
    b.add_cap(np.array([pos(th, DOU_Z1) for th in tk_base]),
              (0, 0, DOU_Z1), (0, 0, 1), "结构构件/坐斗")
    b.add_cap(np.array([pos(th, DOU_Z0) for th in tk_base]),
              (0, 0, DOU_Z0), (0, 0, -1), "结构构件/坐斗")
    comp = b.build(normal_map=_wood_map())
    return comp, {"seam_row": idx[:, 0].copy(), "n_segments": DOU_NT,
                  "theta_base": tk_base, "edge_map": build_edge_map(comp.F)}


# ---------------------------------------------------------------------------
# 拱臂（沿 X 弧线扫掠椭圆截面；u=环向 θ，v=x）
# ---------------------------------------------------------------------------
def build_arch() -> tuple[Component, dict]:
    b = MeshBuilder("arch_arm", "拱臂", "木拱（杉木）", (0.45, 0.27, 0.13))
    xk = np.linspace(-0.98, 0.98, 57)
    nt = 48
    tk = np.linspace(0.0, 2.0 * np.pi, nt + 1)
    tk_base = tk[:-1]
    ry, rz = 0.080, 0.065

    def zc(x):
        return 2.04 + 0.18 * (x / 0.98) ** 2

    def zc_d(x):
        return 0.36 * x / (0.98 ** 2)

    def zc_dd(x):
        return 0.36 / (0.98 ** 2)

    def frame_q(x):
        k = zc_d(x)
        s = np.sqrt(1.0 + k * k)
        return np.array([-k / s, 0.0, 1.0 / s])

    def pos(th, x):
        q = frame_q(x)
        return np.array([x, 0.0, zc(x)]) \
            + ry * np.cos(th) * np.array([0.0, 1.0, 0.0]) \
            + rz * np.sin(th) * q

    def nref(th, x):
        k = zc_d(x)
        kp = zc_dd(x)
        s = np.sqrt(1.0 + k * k)
        q = np.array([-k / s, 0.0, 1.0 / s])
        qp = np.array([-kp / s ** 3, 0.0, -k * kp / s ** 3])
        px = np.array([1.0, 0.0, k]) + rz * np.sin(th) * qp
        pth = np.array([0.0, -ry * np.sin(th), 0.0]) + rz * np.cos(th) * q
        # 新绕序 N = cross(P_u=P_θ, P_v=P_x)
        return normalize_rows(np.cross(pth, px).reshape(1, 3))[0]

    b.add_grid_patch(
        tk, xk, pos, lambda th, x: (th / (2 * np.pi), (x + 0.98) / 1.96),
        nref, lambda th, x: "结构构件/拱臂")
    for xend, sign in ((-0.98, -1.0), (0.98, 1.0)):
        ring = np.array([pos(th, xend) for th in tk_base])
        tangent = normalize_rows(np.array([[1.0, 0.0, zc_d(xend)]]))[0] * sign
        b.add_cap(ring, np.array([xend, 0.0, zc(xend)]), tangent, "结构构件/拱臂")
    comp = b.build(normal_map=_wood_map())
    return comp, {"edge_map": build_edge_map(comp.F)}


# ---------------------------------------------------------------------------
# 枋（沿 X 的超椭圆扫掠；u=环向 θ，v=x）
# ---------------------------------------------------------------------------
def build_beam(spec: dict, extra_thetas: list[float]) -> tuple[Component, dict]:
    cid = spec["cid"]
    b = MeshBuilder(cid, spec["name"], "木枋（杉木）", spec["albedo"])
    xk = np.linspace(-spec["x_half"], spec["x_half"], spec["nx"] + 1)
    tk_base = np.linspace(0.0, 2.0 * np.pi, spec["nt"] + 1)  # 含 2π
    extras = [float(t) for t in extra_thetas if 1e-6 < t < 2 * np.pi - 1e-6]
    tk = np.array(sorted(set([round(float(t), 12) for t in list(tk_base) + extras])))

    def pos(th, x):
        return (x,
                spec["hy"] * spow(np.cos(th), 2.0 / spec["n"]),
                spec["zc"] + spec["hz"] * spow(np.sin(th), 2.0 / spec["n"]))

    def nref(th, x):
        y = spec["hy"] * spow(np.cos(th), 2.0 / spec["n"])
        zp = spec["hz"] * spow(np.sin(th), 2.0 / spec["n"])
        gy = np.sign(y) * np.abs(y / spec["hy"]) ** (spec["n"] - 1) / spec["hy"] if y != 0 else 0.0
        gz = np.sign(zp) * np.abs(zp / spec["hz"]) ** (spec["n"] - 1) / spec["hz"] if zp != 0 else 0.0
        return normalize_rows(np.array([[0.0, gy, gz]]))[0]

    idx, _, _ = b.add_grid_patch(
        tk, xk, pos,
        lambda th, x: (th / (2 * np.pi), (x + spec["x_half"]) / (2 * spec["x_half"])),
        nref, lambda th, x: f"结构构件/{spec['name']}")
    cap_t = tk[tk < 2 * np.pi - 1e-9]
    for xend, sign in ((-spec["x_half"], -1.0), (spec["x_half"], 1.0)):
        ring = np.array([pos(th, xend) for th in cap_t])
        b.add_cap(ring, (xend, 0.0, spec["zc"]), (sign, 0, 0),
                  f"结构构件/{spec['name']}")
    comp = b.build(normal_map=_wood_map())
    ring_rows = {}
    for th in [0.0] + extras:
        k = int(np.argmin(np.abs(tk - th)))
        ring_rows[float(tk[k])] = idx[k, :].copy()   # 固定 θ 列，沿 x 的顶点行
    return comp, {"ring_rows": ring_rows, "theta_knots": tk,
                  "x_knots": xk, "edge_map": build_edge_map(comp.F)}


_WOOD_MAP_CACHE: np.ndarray | None = None


def _wood_map() -> np.ndarray:
    global _WOOD_MAP_CACHE
    if _WOOD_MAP_CACHE is None:
        _WOOD_MAP_CACHE = nm.relief_normal_map(
            nm.wood_grain_pattern, 256, 256, physical_w=2.6, physical_h=1.2,
            amplitude=0.0012, strength=1.0)
    return _WOOD_MAP_CACHE.copy()


# ---------------------------------------------------------------------------
# 接缝标记
# ---------------------------------------------------------------------------
def _edge_midpoint(comp: Component, e) -> np.ndarray:
    return 0.5 * (comp.V[e[0]] + comp.V[e[1]])


def _make_record(seam_id, title, region, comp_a, ea, tri_a,
                 comp_b, eb, tri_b, param, issue) -> dict:
    mid = 0.5 * (_edge_midpoint(comp_a, ea) + _edge_midpoint(comp_b, eb))
    length = float(np.linalg.norm(comp_a.V[ea[0]] - comp_a.V[ea[1]]))
    return {
        "seam_id": seam_id, "title": title, "region": region,
        "component_a": comp_a.cid, "edge_a": [int(ea[0]), int(ea[1])],
        "triangle_a": int(tri_a),
        "component_b": comp_b.cid, "edge_b": [int(eb[0]), int(eb[1])],
        "triangle_b": int(tri_b),
        "pair_param": float(param), "edge_length_m": length,
        "midpoint": [float(mid[0]), float(mid[1]), float(mid[2])],
        "ground_truth_issue": issue,
    }


def _pick_tri(comp, edge, edge_map, prefer_n=None):
    tris = edge_map[edge_key(edge)]
    if len(tris) == 1 or prefer_n is None:
        return int(tris[0])
    fns = normalize_rows(face_normals(comp.V, comp.F[np.asarray(tris)]))
    return int(tris[int(np.argmax(fns @ prefer_n))])


def _nearest_x_edge(row_b, comp_b, ma_x):
    best_j, best_d = 0, 1e9
    for j in range(len(row_b) - 1):
        eb = (int(row_b[j]), int(row_b[j + 1]))
        mb = _edge_midpoint(comp_b, eb)
        d = abs(mb[0] - ma_x)
        if d < best_d:
            best_d, best_j = d, j
    return (int(row_b[best_j]), int(row_b[best_j + 1]))


def _build_seams_panel_beams(panel, ph, beam_low, lh, beam_top, th):
    seams = []
    n_front = np.array([0.0, 1.0, 0.0])

    # SEAM-01：雕花板下沿 ↔ 下枋 θ=0 正面环（T1 镜像带）
    row_a = ph["bottom_row"]
    row_b = lh["ring_rows"][float(min(lh["ring_rows"], key=lambda k: abs(k - 0.0)))]
    for i in range(len(row_a) - 1):
        ea = (int(row_a[i]), int(row_a[i + 1]))
        ma = _edge_midpoint(panel, ea)
        eb = _nearest_x_edge(row_b, beam_low, ma[0])
        seams.append(_make_record(
            "SEAM-01", "雕花板-下枋接缝（下沿）", "雕花区域/下接缝",
            panel, ea, _pick_tri(panel, ea, ph["edge_map"]),
            beam_low, eb, _pick_tri(beam_low, eb, lh["edge_map"], n_front),
            (i + 0.5) / (len(row_a) - 1), "uv_mirror_band"))

    # SEAM-02：雕花板上沿 ↔ 上枋 θ=0 正面环（G1 粗差段 + T2 塌陷段）
    row_a = ph["top_row"]
    row_b = th["ring_rows"][float(min(th["ring_rows"], key=lambda k: abs(k - 0.0)))]
    for i in range(len(row_a) - 1):
        ea = (int(row_a[i]), int(row_a[i + 1]))
        ma = _edge_midpoint(panel, ea)
        eb = _nearest_x_edge(row_b, beam_top, ma[0])
        u_mid = (i + 0.5) / PANEL_NU
        if G_U_CENTER - G_U_HALF - 0.02 <= u_mid <= G_U_CENTER + G_U_HALF + 0.02:
            issue = "geometry_blunder"
        elif T2_CELL_I - 1 <= i <= T2_CELL_I + 1:
            issue = "uv_collapse"
        else:
            issue = "clean_coplanar"
        seams.append(_make_record(
            "SEAM-02", "雕花板-上枋接缝（上沿）", "雕花区域/上接缝",
            panel, ea, _pick_tri(panel, ea, ph["edge_map"]),
            beam_top, eb, _pick_tri(beam_top, eb, th["edge_map"], n_front),
            (i + 0.5) / (len(row_a) - 1), issue))
    return seams


def _build_seam_03(frieze, fh, beam_top, th):
    seams = []
    row_a = fh["bottom_row"]
    key3 = float(min(th["ring_rows"], key=lambda k: abs(k - THETA_S3)))
    row_b = th["ring_rows"][key3]
    n_front = np.array([0.0, 1.0, 0.0])
    for i in range(len(row_a) - 1):
        ea = (int(row_a[i]), int(row_a[i + 1]))
        ma = _edge_midpoint(frieze, ea)
        eb = _nearest_x_edge(row_b, beam_top, ma[0])
        seams.append(_make_record(
            "SEAM-03", "雕花挂落-上枋装配缝", "雕花区域/挂落接缝",
            frieze, ea, fh["edge_map"][edge_key(ea)][0],
            beam_top, eb, _pick_tri(beam_top, eb, th["edge_map"], n_front),
            (i + 0.5) / (len(row_a) - 1), "real_mounting_angle"))
    return seams


def _build_seam_cd(column, ch, dou, dh):
    seams = []
    row_a = ch["seam_row"]     # 49 个 θ 列（含 2π 重复）
    row_b = dh["seam_row"]
    nseg = ch["n_segments"]
    for k in range(nseg):
        ea = (int(row_a[k]), int(row_a[k + 1]))
        eb = (int(row_b[k]), int(row_b[k + 1]))
        th_k = float(ch["theta_base"][k])
        n_rad = np.array([np.cos(th_k), np.sin(th_k), 0.0])
        tri_a = ch["edge_map"][edge_key(ea)][0]
        tri_b = _pick_tri(dou, eb, dh["edge_map"], n_rad)
        seams.append(_make_record(
            "SEAM-CD", "檐柱-坐斗接缝", "结构构件/柱斗接缝",
            column, ea, int(tri_a), dou, eb, int(tri_b),
            k / nseg, "real_joint"))
    return seams


# ---------------------------------------------------------------------------
# 巡检相机位姿
# ---------------------------------------------------------------------------
def build_cameras() -> list[Camera]:
    w, h = config.DEFAULT_RENDER_SIZE
    cw, chh = config.CLOSEUP_RENDER_SIZE
    gx = float(panel_x(G_U_CENTER))
    uv_x = float(panel_x((T2_CELL_I + 0.5) / PANEL_NU))
    return [
        Camera("cam_overview_3q", (2.45, 3.55, 2.95), (0.0, 0.12, 2.30),
               42, w, h, purpose="整体三分视角修缮预览"),
        Camera("cam_front", (0.0, 4.30, 2.72), (0.0, 0.18, 2.62),
               40, w, h, purpose="正面对称巡检视角"),
        Camera("cam_left_3q", (-2.85, 3.05, 2.70), (0.0, 0.10, 2.35),
               42, w, h, purpose="左侧 3/4 巡检"),
        Camera("cam_right_3q", (2.95, 2.55, 2.50), (0.0, 0.10, 2.25),
               42, w, h, purpose="右侧 3/4 巡检"),
        Camera("cam_back", (0.0, -3.60, 2.60), (0.0, 0.05, 2.40),
               42, w, h, purpose="背面巡检（双面对照）"),
        Camera("cam_seam_L1", (0.15, 1.50, 2.52), (0.0, S1_Y, S1_Z),
               31, cw, chh, purpose="SEAM-01 下接缝 UV 翻转带特写"),
        Camera("cam_seam_L2_G", (0.55, 1.05, 3.12), (gx, S2_Y, S2_Z),
               28, cw, chh, purpose="SEAM-02 G1 测量粗差区特写"),
        Camera("cam_seam_L2_uv", (-0.10, 1.02, 3.12), (uv_x, S2_Y, S2_Z),
               26, cw, chh, purpose="SEAM-02 T2 UV 塌陷区特写"),
        Camera("cam_frieze", (0.0, 1.08, 3.18), (0.0, YF, 3.18),
               34, 900, 560, purpose="雕花挂落贴图缺陷特写"),
        Camera("cam_column_dou", (1.75, 1.75, 1.30), (0.0, 0.0, 1.35),
               40, w, h, purpose="柱-斗接缝巡检"),
    ]


# ---------------------------------------------------------------------------
# 总装
# ---------------------------------------------------------------------------
def build_scene(seed: int = config.SEED, retest_fix: bool = False,
                texture_fix: bool = False, version: str = "sample_v1") -> Scene:
    panel, ph = build_panel(retest_fix=retest_fix)
    frieze, fh = build_frieze(texture_fix=texture_fix)
    column, ch = build_column()
    dou, dh = build_dou()
    arch, ah = build_arch()
    beam_low, lh = build_beam(LOW_BEAM, [])
    beam_top, th = build_beam(TOP_BEAM, [THETA_S3])

    seams = _build_seams_panel_beams(panel, ph, beam_low, lh, beam_top, th)
    seams += _build_seam_03(frieze, fh, beam_top, th)
    seams += _build_seam_cd(column, ch, dou, dh)
    cameras = build_cameras()

    gt = {
        "seed": seed, "version": version,
        "note": "生成器植入缺陷的精确索引；诊断流水线不读取本文件，仅验收与报告引用。",
        "layout": {"YP": YP, "S1_Y": S1_Y, "S1_Z": S1_Z, "S2_Y": S2_Y, "S2_Z": S2_Z,
                   "S3_Y": S3_Y, "S3_Z": S3_Z, "YF": YF,
                   "PANEL_W": PANEL_W, "PANEL_H": PANEL_H,
                   "G_x_center": float(panel_x(G_U_CENTER)),
                   "T2_x_center": float(panel_x((T2_CELL_I + 0.5) / PANEL_NU))},
        "defects": [
            {"id": "T1", "type": "uv_mirror_band", "component": "carved_panel",
             "seam": "SEAM-01", "tri_ids": ph["mirror_tri_ids"],
             "description": "下接缝整条边带 UV.u 镜像，切线基行列式为负"},
            {"id": "T2", "type": "uv_collapse", "component": "carved_panel",
             "seam": "SEAM-02", "vertex_ids": ph["collapse_verts"],
             "tri_ids": ph["collapse_tris"],
             "description": "顶部一小片 UV 坐标塌缩，差分奇异"},
            {"id": "G1", "type": "geometry_survey_blunder",
             "component": "carved_panel", "seam": "SEAM-02",
             "vertex_ids": ph["perturbed_verts"], "tri_ids": ph["perturbed_tris"],
             "u_center": G_U_CENTER, "x_center": float(panel_x(G_U_CENTER)),
             "retest_fixed": retest_fix,
             "description": "顶部接缝附近测绘顶点位置粗差（重测版本已修正）"},
            {"id": "X1", "type": "normal_map_channel_flip_y",
             "component": "carved_frieze", "seam": "SEAM-03",
             "tri_ids": fh["all_tris"], "texture_fixed": texture_fix,
             "description": "挂落法线贴图 G(V) 通道被错误取反（更换贴图版本已修复）"},
            {"id": "J1", "type": "real_joint_angle", "seam": "SEAM-CD",
             "description": "圆桩与方斗扩口的真实装配夹角"},
            {"id": "J2", "type": "real_mounting_angle", "seam": "SEAM-03",
             "description": "挂落凸出安装与上枋正面的装配缝（几何夹角小，问题在贴图）"},
        ],
        "expectations": {
            "flip_seams": ["SEAM-01"],
            "jump_seams_baseline": ["SEAM-CD", "SEAM-02"],
            "ref_error_component_baseline": "carved_panel",
            "snapshot_affected_component_retest": "carved_panel",
            "texture_fix_component": "carved_frieze",
        },
    }
    return Scene(version=version, seed=seed,
                 components=[column, dou, arch, beam_low, beam_top, panel, frieze],
                 seams=seams, cameras=cameras, ground_truth=gt)
