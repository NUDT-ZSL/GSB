"""作品坐标系、相机投影约定与三角网格几何工具。

坐标约定（渲染、位姿估计、验收核算共用同一套定义，验收脚本另写独立投影）：
- 作品坐标系：Y 轴竖直向上，原点在雕塑底座底面中心，单位米。
- 相机采用 OpenCV 约定：相机坐标 x 向右、y 向下、z 沿光轴向前。
- ``R_wc`` 为世界→相机旋转（3x3，行向量为相机三轴在世界系中的表达），
  相机中心为 ``C``，则 ``X_cam = R_wc @ (X_world - C)``，
  等价地 ``X_cam = R @ X_world + t``，其中 ``t = -R_wc @ C``。
- 针孔投影：``u = cx + fx * Xc_x / Xc_z``，``v = cy + fy * Xc_y / Xc_z``。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

EPS = 1e-12


# ---------------------------------------------------------------------------
# 向量与相机
# ---------------------------------------------------------------------------


def normalize(v: np.ndarray, axis: int = -1, eps: float = 1e-12) -> np.ndarray:
    arr = np.asarray(v, dtype=np.float64)
    norms = np.linalg.norm(arr, axis=axis, keepdims=True)
    return arr / np.maximum(norms, eps)


def look_at_R_wc(center: np.ndarray, target: np.ndarray, up: np.ndarray | None = None) -> np.ndarray:
    """由相机中心与注视点构造世界→相机旋转矩阵 ``R_wc``。"""
    if up is None:
        up = np.array([0.0, 1.0, 0.0])
    center = np.asarray(center, dtype=np.float64)
    target = np.asarray(target, dtype=np.float64)
    forward = normalize(target - center)          # 相机 z 轴（向前）
    right = normalize(np.cross(forward, up))      # 相机 x 轴（向右）
    down = np.cross(forward, right)               # 相机 y 轴（向下）
    return np.stack([right, down, forward], axis=0)


def pose_from_center_target(center, target, up=None) -> tuple[np.ndarray, np.ndarray]:
    """返回 ``(R_wc, C)``。"""
    c = np.asarray(center, dtype=np.float64)
    return look_at_R_wc(c, target, up), c


def t_from_R_C(R_wc: np.ndarray, C: np.ndarray) -> np.ndarray:
    return -R_wc @ np.asarray(C, dtype=np.float64)


def C_from_R_t(R_wc: np.ndarray, t: np.ndarray) -> np.ndarray:
    return -R_wc.T @ np.asarray(t, dtype=np.float64)


def project_points(
    X_world: np.ndarray,
    K: np.ndarray,
    R_wc: np.ndarray | None = None,
    C: np.ndarray | None = None,
    t: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """把世界系 3D 点投影到像素坐标。

    可传 ``R_wc+C`` 或 ``R_wc+t``。返回 ``(uv (N,2), zcam (N,))``。
    """
    X = np.asarray(X_world, dtype=np.float64).reshape(-1, 3)
    if R_wc is None:
        raise ValueError("project_points 需要 R_wc")
    if t is None:
        if C is None:
            raise ValueError("需要 C 或 t")
        t = t_from_R_C(R_wc, C)
    Xc = (R_wc @ X.T).T + np.asarray(t, dtype=np.float64)
    z = Xc[:, 2]
    safe_z = np.where(np.abs(z) < EPS, EPS, z)
    u = K[0, 0] * Xc[:, 0] / safe_z + K[0, 2]
    v = K[1, 1] * Xc[:, 1] / safe_z + K[1, 2]
    return np.stack([u, v], axis=1), z


def rotation_angle_deg(R_a: np.ndarray, R_b: np.ndarray) -> float:
    """两个旋转矩阵之间的夹角（度）。"""
    rel = R_a @ R_b.T
    cos_angle = (np.trace(rel) - 1.0) / 2.0
    return float(np.degrees(np.arccos(np.clip(cos_angle, -1.0, 1.0))))


# ---------------------------------------------------------------------------
# 网格
# ---------------------------------------------------------------------------


@dataclass
class Mesh:
    """三角网格。``vertices`` 为 (V,3)，``faces`` 为 (F,3) 索引，
    ``vertex_normals`` 为 (V,3) 平滑法线。"""

    vertices: np.ndarray
    faces: np.ndarray
    vertex_normals: np.ndarray
    name: str = ""

    def __post_init__(self) -> None:
        self.vertices = np.asarray(self.vertices, dtype=np.float64)
        self.faces = np.asarray(self.faces, dtype=np.int64)
        self.vertex_normals = np.asarray(self.vertex_normals, dtype=np.float64)
        if self.vertex_normals.shape != self.vertices.shape:
            self.vertex_normals = compute_vertex_normals(self.vertices, self.faces)

    def face_normals(self) -> np.ndarray:
        v0 = self.vertices[self.faces[:, 0]]
        v1 = self.vertices[self.faces[:, 1]]
        v2 = self.vertices[self.faces[:, 2]]
        n = np.cross(v1 - v0, v2 - v0)
        return normalize(n)

    def bounds(self) -> tuple[np.ndarray, np.ndarray]:
        return self.vertices.min(axis=0), self.vertices.max(axis=0)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "vertices": self.vertices.tolist(),
            "faces": self.faces.tolist(),
            "vertex_normals": self.vertex_normals.tolist(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Mesh":
        return cls(
            vertices=np.array(d["vertices"], dtype=np.float64),
            faces=np.array(d["faces"], dtype=np.int64),
            vertex_normals=np.array(d.get("vertex_normals", []), dtype=np.float64)
            if d.get("vertex_normals")
            else np.zeros((0, 3)),
            name=d.get("name", ""),
        )


def compute_vertex_normals(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    normals = np.zeros_like(vertices)
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    face_n = np.cross(v1 - v0, v2 - v0)
    for k in range(3):
        np.add.at(normals, faces[:, k], face_n)
    return normalize(normals)


class MeshBuilder:
    """累积多个基础体素并合并为一个 Mesh。"""

    def __init__(self) -> None:
        self.verts: list[np.ndarray] = []
        self.faces: list[np.ndarray] = []
        self.normals: list[np.ndarray] = []
        self.offset = 0

    def add(self, verts: np.ndarray, faces: np.ndarray, normals: np.ndarray | None = None) -> "MeshBuilder":
        verts = np.asarray(verts, dtype=np.float64)
        faces = np.asarray(faces, dtype=np.int64) + self.offset
        if normals is None:
            normals = compute_vertex_normals(verts, faces - self.offset)
        self.verts.append(verts)
        self.faces.append(faces)
        self.normals.append(np.asarray(normals, dtype=np.float64))
        self.offset += len(verts)
        return self

    def build(self, name: str = "") -> Mesh:
        vertices = np.vstack(self.verts) if self.verts else np.zeros((0, 3))
        faces = np.vstack(self.faces) if self.faces else np.zeros((0, 3), dtype=np.int64)
        normals = np.vstack(self.normals) if self.normals else np.zeros((0, 3))
        return Mesh(vertices, faces, normals, name=name)


# ---------------------------------------------------------------------------
# 基础体素
# ---------------------------------------------------------------------------


def box_mesh(center, size, grid: int = 1) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """轴对齐盒子；``grid`` 为每个面的细分段数（>1 时提供变形所需顶点）。"""
    cx, cy, cz = center
    sx, sy, sz = (np.asarray(size, dtype=np.float64) / 2.0)
    if grid <= 1:
        verts = np.array(
            [
                [cx - sx, cy - sy, cz - sz],
                [cx + sx, cy - sy, cz - sz],
                [cx + sx, cy + sy, cz - sz],
                [cx - sx, cy + sy, cz - sz],
                [cx - sx, cy - sy, cz + sz],
                [cx + sx, cy - sy, cz + sz],
                [cx + sx, cy + sy, cz + sz],
                [cx - sx, cy + sy, cz + sz],
            ]
        )
        faces = np.array(
            [
                [0, 1, 2], [0, 2, 3],
                [4, 6, 5], [4, 7, 6],
                [0, 4, 5], [0, 5, 1],
                [3, 2, 6], [3, 6, 7],
                [0, 3, 7], [0, 7, 4],
                [1, 5, 6], [1, 6, 2],
            ],
            dtype=np.int64,
        )
        normals = compute_vertex_normals(verts, faces)
        return verts, faces, normals

    # 六个面各自建网格，面顶点独立以保持硬边法线
    face_defs = [
        # (固定轴, 固定值, u轴, v轴, 法线)
        (2, cz - sz, 0, 1, np.array([0.0, 0.0, -1.0])),   # -Z
        (2, cz + sz, 0, 1, np.array([0.0, 0.0, 1.0])),    # +Z
        (1, cy - sy, 0, 2, np.array([0.0, -1.0, 0.0])),   # -Y
        (1, cy + sy, 0, 2, np.array([0.0, 1.0, 0.0])),    # +Y
        (0, cx - sx, 1, 2, np.array([-1.0, 0.0, 0.0])),   # -X
        (0, cx + sx, 1, 2, np.array([1.0, 0.0, 0.0])),    # +X
    ]
    half = np.array([sx, sy, sz])
    center_arr = np.array([cx, cy, cz])
    verts_list: list[np.ndarray] = []
    faces_list: list[np.ndarray] = []
    normals_list: list[np.ndarray] = []
    offset = 0
    g = grid
    for fixed_axis, fixed_val, u_axis, v_axis, normal in face_defs:
        grid_verts = []
        for iv in range(g + 1):
            tv = -1.0 + 2.0 * iv / g
            for iu in range(g + 1):
                tu = -1.0 + 2.0 * iu / g
                p = center_arr.copy()
                p[fixed_axis] = fixed_val
                p[u_axis] = center_arr[u_axis] + tu * half[u_axis]
                p[v_axis] = center_arr[v_axis] + tv * half[v_axis]
                grid_verts.append(p)
        grid_verts = np.array(grid_verts)
        verts_list.append(grid_verts)
        normals_list.append(np.tile(normal, (len(grid_verts), 1)))
        for iv in range(g):
            for iu in range(g):
                a = iv * (g + 1) + iu
                b = a + 1
                c = a + (g + 1) + 1
                d = a + (g + 1)
                faces_list.append([offset + a, offset + b, offset + c])
                faces_list.append([offset + a, offset + c, offset + d])
        offset += len(grid_verts)
    verts = np.vstack(verts_list)
    faces = np.array(faces_list, dtype=np.int64)
    normals = np.vstack(normals_list)
    return verts, faces, normals


def cylinder_mesh(
    p0,
    p1,
    r0: float,
    r1: float | None = None,
    segments: int = 24,
    cap: bool = True,
    length_segments: int = 1,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """沿 p0→p1 的圆台/圆柱，半径 r0（p0 端）、r1（p1 端）。"""
    if r1 is None:
        r1 = r0
    p0 = np.asarray(p0, dtype=np.float64)
    p1 = np.asarray(p1, dtype=np.float64)
    axis = p1 - p0
    length = np.linalg.norm(axis)
    w = axis / max(length, EPS)
    helper = np.array([0.0, 1.0, 0.0]) if abs(w[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = normalize(np.cross(w, helper))
    v = np.cross(w, u)
    angles = np.linspace(0.0, 2.0 * np.pi, segments, endpoint=False)
    n_rings = max(1, int(length_segments)) + 1
    rings = []
    for ir in range(n_rings):
        t = ir / (n_rings - 1)
        center = p0 + axis * t
        radius = r0 + (r1 - r0) * t
        ring = center + radius * (np.cos(angles)[:, None] * u + np.sin(angles)[:, None] * v)
        rings.append(ring)
    verts = np.vstack(rings)
    faces: list[list[int]] = []
    for ir in range(n_rings - 1):
        base0 = ir * segments
        base1 = (ir + 1) * segments
        for i in range(segments):
            j = (i + 1) % segments
            faces.append([base0 + i, base0 + j, base1 + j])
            faces.append([base0 + i, base1 + j, base1 + i])
    if cap:
        c0 = len(verts)
        verts = np.vstack([verts, p0[None, :]])
        c1 = len(verts)
        verts = np.vstack([verts, p1[None, :]])
        for i in range(segments):
            j = (i + 1) % segments
            faces.append([c0, j, i])
            faces.append([c1, (n_rings - 1) * segments + i, (n_rings - 1) * segments + j])
    faces_arr = np.array(faces, dtype=np.int64)
    normals = compute_vertex_normals(verts, faces_arr)
    return verts, faces_arr, normals


def sphere_mesh(center, radius: float, seg_u: int = 24, seg_v: int = 14) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    center = np.asarray(center, dtype=np.float64)
    verts = [center + np.array([0.0, radius, 0.0])]  # 北极
    for iv in range(1, seg_v):
        phi = np.pi * iv / seg_v
        for iu in range(seg_u):
            theta = 2.0 * np.pi * iu / seg_u
            verts.append(
                center
                + radius * np.array(
                    [np.sin(phi) * np.cos(theta), np.cos(phi), np.sin(phi) * np.sin(theta)]
                )
            )
    south_index = len(verts)
    verts.append(center + np.array([0.0, -radius, 0.0]))
    verts = np.array(verts)
    faces: list[list[int]] = []
    first_ring = 1
    for iu in range(seg_u):
        j = (iu + 1) % seg_u
        faces.append([0, first_ring + j, first_ring + iu])
    for iv in range(seg_v - 2):
        r0 = 1 + iv * seg_u
        r1 = r0 + seg_u
        for iu in range(seg_u):
            j = (iu + 1) % seg_u
            faces.append([r0 + iu, r0 + j, r1 + j])
            faces.append([r0 + iu, r1 + j, r1 + iu])
    last_ring = 1 + (seg_v - 2) * seg_u
    for iu in range(seg_u):
        j = (iu + 1) % seg_u
        faces.append([south_index, last_ring + iu, last_ring + j])
    faces_arr = np.array(faces, dtype=np.int64)
    normals = normalize(verts - center[None, :])
    return verts, faces_arr, normals


def torus_arc_xy_mesh(
    center,
    major_radius: float,
    tube_radius: float,
    angle0: float = 0.0,
    angle1: float = np.pi,
    seg_u: int = 40,
    seg_v: int = 12,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """位于 X-Y 竖直平面（z=0）内的圆环弧，管截面沿径向与 Z 方向。"""
    center = np.asarray(center, dtype=np.float64)
    verts = []
    for iu in range(seg_u + 1):
        a = angle0 + (angle1 - angle0) * iu / seg_u
        radial = np.array([np.cos(a), np.sin(a), 0.0])
        ring_center = center + major_radius * radial
        for iv in range(seg_v):
            b = 2.0 * np.pi * iv / seg_v
            p = ring_center + tube_radius * (np.cos(b) * radial + np.sin(b) * np.array([0.0, 0.0, 1.0]))
            verts.append(p)
    verts = np.array(verts)
    faces: list[list[int]] = []
    for iu in range(seg_u):
        for iv in range(seg_v):
            jv = (iv + 1) % seg_v
            a = iu * seg_v + iv
            b = iu * seg_v + jv
            c = (iu + 1) * seg_v + jv
            d = (iu + 1) * seg_v + iv
            faces.append([a, b, c])
            faces.append([a, c, d])
    faces_arr = np.array(faces, dtype=np.int64)
    normals = compute_vertex_normals(verts, faces_arr)
    return verts, faces_arr, normals


def disc_mesh(center, normal, radius: float, segments: int = 28) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """面向给定法线的圆形贴片（用于测量标靶）。"""
    center = np.asarray(center, dtype=np.float64)
    n = normalize(np.asarray(normal, dtype=np.float64))
    helper = np.array([0.0, 1.0, 0.0]) if abs(n[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = normalize(np.cross(n, helper))
    v = np.cross(n, u)
    angles = np.linspace(0.0, 2.0 * np.pi, segments, endpoint=False)
    ring = center + radius * (np.cos(angles)[:, None] * u + np.sin(angles)[:, None] * v)
    verts = np.vstack([center[None, :], ring])
    normals = np.tile(n, (segments + 1, 1))
    faces = []
    for i in range(segments):
        j = (i + 1) % segments
        faces.append([0, 1 + i, 1 + j])
    return verts, np.array(faces, dtype=np.int64), normals


# ---------------------------------------------------------------------------
# 变形（模拟凹陷 / 剥落）
# ---------------------------------------------------------------------------


def deform_point(p: np.ndarray, damages: list[dict]) -> np.ndarray:
    """对单个表面点应用与网格一致的平滑局部变形。

    damage: ``{"center":xyz, "normal":n, "radius":r, "displacement":d}``，
    ``d`` 为沿法线方向的位移（负=凹陷，正=凸起/剥落翻起）。
    """
    p = np.asarray(p, dtype=np.float64)
    out = p.copy()
    for dmg in damages:
        delta = p - np.asarray(dmg["center"], dtype=np.float64)
        dist = float(np.linalg.norm(delta))
        radius = float(dmg["radius"])
        if dist < radius:
            t = 1.0 - dist / radius
            weight = t * t * (3.0 - 2.0 * t)  # smoothstep
            out = out + np.asarray(dmg["normal"], dtype=np.float64) * float(dmg["displacement"]) * weight
    return out


def deform_mesh(mesh: Mesh, damages: list[dict]) -> Mesh:
    if not damages:
        return mesh
    verts = np.array([deform_point(v, damages) for v in mesh.vertices])
    normals = compute_vertex_normals(verts, mesh.faces)
    return Mesh(vertices=verts, faces=mesh.faces.copy(), vertex_normals=normals, name=mesh.name)


# ---------------------------------------------------------------------------
# 射线求交（单视角反投影兜底）
# ---------------------------------------------------------------------------


def ray_triangle(
    origin: np.ndarray, direction: np.ndarray, v0: np.ndarray, v1: np.ndarray, v2: np.ndarray
) -> tuple[float, np.ndarray] | None:
    """Möller–Trumbore，返回 ``(t, hit_normal)`` 或 None。"""
    edge1 = v1 - v0
    edge2 = v2 - v0
    pvec = np.cross(direction, edge2)
    det = float(edge1 @ pvec)
    if abs(det) < 1e-12:
        return None
    inv_det = 1.0 / det
    tvec = origin - v0
    u = float(tvec @ pvec) * inv_det
    if u < 0.0 or u > 1.0:
        return None
    qvec = np.cross(tvec, edge1)
    v = float(direction @ qvec) * inv_det
    if v < 0.0 or u + v > 1.0:
        return None
    t = float(edge2 @ qvec) * inv_det
    if t <= 1e-6:
        return None
    n = normalize(np.cross(edge1, edge2))
    return t, n


def ray_intersect_meshes(
    origin: np.ndarray, direction: np.ndarray, meshes: list[Mesh]
) -> tuple[float, np.ndarray, np.ndarray, int] | None:
    """返回最近交点 ``(t, point, normal, mesh_index)``。"""
    origin = np.asarray(origin, dtype=np.float64)
    direction = normalize(np.asarray(direction, dtype=np.float64))
    best: tuple[float, np.ndarray, np.ndarray, int] | None = None
    for mi, mesh in enumerate(meshes):
        for fi in range(len(mesh.faces)):
            f = mesh.faces[fi]
            hit = ray_triangle(
                origin,
                direction,
                mesh.vertices[f[0]],
                mesh.vertices[f[1]],
                mesh.vertices[f[2]],
            )
            if hit is None:
                continue
            t, n = hit
            if best is None or t < best[0]:
                best = (t, origin + direction * t, n, mi)
    return best


def pixel_ray_world(u: float, v: float, K: np.ndarray, R_wc: np.ndarray, C: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """像素对应世界系射线 ``(origin=C, direction)``。"""
    ray_cam = np.array([(u - K[0, 2]) / K[0, 0], (v - K[1, 2]) / K[1, 1], 1.0])
    R_cw = R_wc.T
    direction = normalize(R_cw @ ray_cam)
    return np.asarray(C, dtype=np.float64).copy(), direction
