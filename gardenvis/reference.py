"""独立解析参考可见性计算器。

与深度金字塔管线完全独立的一条计算路径：

- 视锥：直接对六个归一化平面做球面有符号距离判交（真值口径）；
- 遮挡：对每个候选球，从相机光心向球的中心截面圆盘发射确定性分层射线，
  用 Möller–Trumbore 解析求交计算每条射线与全部遮挡体三角网格的最近命中，
  并与射线-球入口参数比较，统计被遮挡射线比例，给出
  ``fully_visible / partially_visible / fully_occluded`` 三类参考状态。

该参考不使用光栅化深度或金字塔，因此可作为差异清单的独立依据。
"""
from __future__ import annotations

import numpy as np

from . import (
    FRUST_CROSSING, FRUST_INSIDE, FRUST_OUTSIDE,
)
from .camera import frustum_planes, normalize
from .config import Config
from .model import (
    REF_OCCLUDED, REF_OUTSIDE, REF_PARTIAL, REF_VISIBLE,
    CameraView, ReferenceView, Scene,
)
from .rng import derive_seed, make_rng

RAY_CHUNK_PAIRS = 1_500_000
T_EPS = 1e-6


def build_combined_mesh(scene: Scene) -> tuple[np.ndarray, np.ndarray]:
    """把所有遮挡体的世界顶点/三角形拼接为单一网格。"""
    verts_parts: list[np.ndarray] = []
    tris_parts: list[np.ndarray] = []
    offset = 0
    for occ in sorted(scene.occluders, key=lambda o: o.occ_id):
        wv = occ.world_vertices().astype(np.float64)
        tris = np.asarray(occ.triangles, dtype=np.int64) + offset
        verts_parts.append(wv)
        tris_parts.append(tris)
        offset += wv.shape[0]
    return np.vstack(verts_parts), np.vstack(tris_parts)


def reference_frustum_labels(cam: CameraView, centers: np.ndarray,
                            radii: np.ndarray, eps: float = 1e-9) -> np.ndarray:
    """参考口径的球面-视锥分类（与管线同一几何定义，但独立实现、严格比较）。"""
    planes = frustum_planes(cam)
    dist = centers @ planes[:, :3].T + planes[:, 3]
    radius = radii[:, None]
    outside = np.any(dist + radius < -eps, axis=1)
    inside = np.all(dist - radius >= -eps, axis=1)
    labels = np.full(centers.shape[0], FRUST_CROSSING, dtype=np.int8)
    labels[inside & ~outside] = FRUST_INSIDE
    labels[outside] = FRUST_OUTSIDE
    return labels


def stratified_disk_rays(
    centers: np.ndarray, radii: np.ndarray, eye: np.ndarray, k: int, seed: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """为每个球生成 K 条穿过其中心截面圆盘的射线。

    返回 ``(dirs, ray_sphere, t_entry)``：
    dirs ``(M*K,3)`` 单位方向；ray_sphere ``(M*K,)`` 对应球局部序号；
    t_entry ``(M*K,)`` 射线与球的最近入口参数。
    """
    m = centers.shape[0]
    rng = make_rng(seed, "ref-disk")
    # 确定性分层抖动网格：在 g×g 格点内取圆盘样本
    g = int(np.ceil(np.sqrt(k)))
    cell = 2.0 / g
    coords = (np.arange(g) + 0.5) * cell - 1.0
    gx, gy = np.meshgrid(coords, coords, indexing="xy")
    jx = rng.uniform(-0.35, 0.35, size=gx.shape) * cell
    jy = rng.uniform(-0.35, 0.35, size=gy.shape) * cell
    u_grid = gx + jx
    v_grid = gy + jy
    disk = np.stack([u_grid.ravel(), v_grid.ravel()], axis=1)
    disk = disk[np.sum(disk * disk, axis=1) <= 1.0]
    if disk.shape[0] < k:
        extra = rng.normal(size=(k - disk.shape[0], 2))
        extra /= np.linalg.norm(extra, axis=1, keepdims=True)
        extra *= np.sqrt(rng.uniform(0, 1, size=(extra.shape[0], 1)))
        disk = np.vstack([disk, extra])
    disk = disk[:k]

    helper = np.array([0.0, 1.0, 0.0])
    if abs(float(np.dot(normalize(centers[0] - eye), helper))) > 0.9:
        helper = np.array([1.0, 0.0, 0.0])

    dirs = np.empty((m * k, 3), dtype=np.float64)
    ray_sphere = np.empty(m * k, dtype=np.int64)
    t_entry = np.empty(m * k, dtype=np.float64)
    eye_v = np.asarray(eye, dtype=np.float64)
    for i in range(m):
        c = centers[i]
        r = float(radii[i])
        cdir = normalize(c - eye_v)
        t1 = normalize(np.cross(cdir, helper))
        t2 = np.cross(cdir, t1)
        targets = c[None, :] + disk[:, 0:1] * (t1[None, :] * r) \
            + disk[:, 1:2] * (t2[None, :] * r)
        ray_dir = targets - eye_v[None, :]
        lengths = np.linalg.norm(ray_dir, axis=1)
        dirs[i * k:(i + 1) * k] = ray_dir / lengths[:, None]
        ray_sphere[i * k:(i + 1) * k] = i
        oc = eye_v - c
        dvec = dirs[i * k:(i + 1) * k]
        # 射线 E + t*d（|d|=1）与球 |P-C|=r 的交点：
        # t^2 + 2(oc·d) t + (|oc|^2 - r^2) = 0，oc = E - C。
        half_b = np.sum(oc[None, :] * dvec, axis=1)
        cc = float(np.dot(oc, oc)) - r * r
        disc = half_b * half_b - cc
        disc = np.maximum(disc, 0.0)
        t_enter = -half_b - np.sqrt(disc)
        t_entry[i * k:(i + 1) * k] = np.maximum(t_enter, 1e-9)
    return dirs, ray_sphere, t_entry


def nearest_triangle_hits(
    origins: np.ndarray, dirs: np.ndarray, verts: np.ndarray, tris: np.ndarray
) -> np.ndarray:
    """对每条射线求最近三角网格命中参数，返回 ``(R,)``（无命中为 inf）。"""
    r_count = dirs.shape[0]
    t_count = tris.shape[0]
    nearest = np.full(r_count, np.inf, dtype=np.float64)
    if t_count == 0:
        return nearest
    v0 = verts[tris[:, 0]]
    v1 = verts[tris[:, 1]]
    v2 = verts[tris[:, 2]]
    e1 = v1 - v0
    e2 = v2 - v0
    origin = np.asarray(origins, dtype=np.float64)
    ray_chunk = max(1, int(RAY_CHUNK_PAIRS // max(t_count, 1)))
    ray_chunk = min(ray_chunk, 512)
    for s in range(0, r_count, ray_chunk):
        e = min(s + ray_chunk, r_count)
        d = dirs[s:e]
        rc = e - s
        pvec = np.cross(d[:, None, :], e2[None, :, :])
        det = np.sum(e1[None, :, :] * pvec, axis=2)
        inv_det = 1.0 / np.where(np.abs(det) < 1e-12, 1e-12, det)
        origin_c = origin[s:e]
        tvec = origin_c[:, None, :] - v0[None, :, :]
        u = np.sum(tvec * pvec, axis=2) * inv_det
        qvec = np.cross(tvec, e1[None, :, :])
        vv = np.sum(d[:, None, :] * qvec, axis=2) * inv_det
        t_hit = np.sum(e2[None, :, :] * qvec, axis=2) * inv_det
        # Möller–Trumbore 重心坐标：权重为 (1-u-v, u, v)，三角形内要求
        # u>=0、v>=0、u+v<=1（不能分别限制 u,v<=1，否则会接受平行四边形外延）。
        hit = (u >= -1e-9) & (vv >= -1e-9) & ((u + vv) <= 1.0 + 1e-9) \
            & (t_hit > 1e-7) & (np.abs(det) > 1e-12)
        t_candidate = np.where(hit, t_hit, np.inf)
        chunk_min = t_candidate.min(axis=1)
        nearest[s:e] = np.minimum(nearest[s:e], chunk_min)
    return nearest


def ray_heightfield_hit(
    origins: np.ndarray,
    dirs: np.ndarray,
    height_fn,
    t_max: float = 320.0,
    march_steps: int = 160,
    bisect_iters: int = 18,
    chunk: int = 8192,
) -> np.ndarray:
    """射线与解析地形高度场 ``y = height_fn(x, z)`` 的最近交点参数。

    分块处理射线：先在 ``[0, t_max]`` 上以细步长均匀步进，寻找第一个
    ``g = ray_y - h(x,z)`` 由非负变负的区间（细步长保证不会“穿过”
    脊线等薄特征而漏检），再二分细化。地形三角网格正是该高度函数的
    规则剖分，因此这里是“同一几何”的解析口径，与金字塔光栅化路径独立。
    无交点返回 ``inf``。
    """
    r_count = dirs.shape[0]
    o = np.asarray(origins, dtype=np.float64)
    d = np.asarray(dirs, dtype=np.float64)
    ts = np.linspace(0.0, t_max, march_steps + 1)
    root = np.full(r_count, np.inf, dtype=np.float64)
    for s in range(0, r_count, chunk):
        e = min(s + chunk, r_count)
        oc, dc = o[s:e], d[s:e]
        rc = e - s
        tt = ts[:, None] * np.ones((1, rc), dtype=np.float64)
        px = oc[None, :, 0] + dc[None, :, 0] * tt
        py = oc[None, :, 1] + dc[None, :, 1] * tt
        pz = oc[None, :, 2] + dc[None, :, 2] * tt
        h = np.asarray(height_fn(px.ravel(), pz.ravel()), dtype=np.float64).reshape(tt.shape)
        g = py - h
        crossing = (g[:-1] >= 0.0) & (g[1:] < 0.0)
        has = np.any(crossing, axis=0)
        if not np.any(has):
            start_below = g[0] < 0.0
            root[s:e][start_below] = 0.0
            continue
        first = np.argmax(crossing, axis=0)
        lo = ts[first].copy()
        hi = ts[first + 1].copy()
        active = has
        for _ in range(bisect_iters):
            mid = (lo + hi) * 0.5
            mx = oc[:, 0] + dc[:, 0] * mid
            my = oc[:, 1] + dc[:, 1] * mid
            mz = oc[:, 2] + dc[:, 2] * mid
            gm = my - np.asarray(height_fn(mx, mz), dtype=np.float64)
            go_down = gm < 0.0
            hi = np.where(go_down, mid, hi)
            lo = np.where(go_down, lo, mid)
        roots = (lo + hi) * 0.5
        root[s:e] = np.where(active, roots, np.inf)
        start_below = g[0] < 0.0
        root[s:e][start_below] = 0.0
    return root


def build_structure_mesh(scene: Scene) -> tuple[np.ndarray, np.ndarray]:
    """拼接非地形（构筑物）遮挡体的世界网格。"""
    return build_mesh_for_kinds(scene, kinds={"structure"})


def build_mesh_for_kinds(scene: Scene, kinds: set[str]) -> tuple[np.ndarray, np.ndarray]:
    verts_parts: list[np.ndarray] = []
    tris_parts: list[np.ndarray] = []
    offset = 0
    for occ in sorted(scene.occluders, key=lambda o: o.occ_id):
        if occ.kind not in kinds:
            continue
        wv = occ.world_vertices().astype(np.float64)
        tris = np.asarray(occ.triangles, dtype=np.int64) + offset
        verts_parts.append(wv)
        tris_parts.append(tris)
        offset += wv.shape[0]
    if not verts_parts:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64)
    return np.vstack(verts_parts), np.vstack(tris_parts)


def terrain_height_for_profile(profile: str):
    """延迟导入生成器中的地形高度函数，避免循环导入。"""
    from .generator import flat_height, garden_height

    if profile == "nearfield":
        return flat_height
    return garden_height


def compute_view_reference(
    scene: Scene, view: CameraView, cfg: Config, k: int | None = None
) -> ReferenceView:
    inst = scene.instances
    n = len(inst)
    if k is None:
        k = cfg.reference_samples_massive if scene.profile == "massive" else cfg.reference_samples
    k = int(k)
    centers = inst.sphere_center
    radii = inst.sphere_radius
    frust_labels = reference_frustum_labels(view, centers, radii, eps=float(cfg.eps))
    candidate_idx = np.flatnonzero(frust_labels != FRUST_OUTSIDE)

    ref_status = np.full(n, REF_OUTSIDE, dtype=np.int8)
    blocked_frac = np.zeros(n, dtype=np.float64)

    if candidate_idx.size > 0:
        eye = np.asarray(view.eye, dtype=np.float64)
        dirs, ray_sphere, t_entry = stratified_disk_rays(
            centers[candidate_idx], radii[candidate_idx], eye, k,
            derive_seed(scene.seed, "reference", scene.profile, view.view_id),
        )
        origins = np.repeat(eye[None, :], dirs.shape[0], axis=0)
        # 混合解析求交：地形用高度场射线求根（与地形网格同一曲面），
        # 构筑物用精确 Möller–Trumbore 射线-三角形求交。
        t_occ_parts = []
        try:
            height_fn = terrain_height_for_profile(scene.profile)
            t_terrain = ray_heightfield_hit(origins, dirs, height_fn)
            t_occ_parts.append(t_terrain)
        except Exception:
            t_terrain = None
        s_verts, s_tris = build_structure_mesh(scene)
        if s_tris.shape[0] > 0:
            t_struct = nearest_triangle_hits(origins, dirs, s_verts, s_tris)
            t_occ_parts.append(t_struct)
        if t_occ_parts:
            t_occ = np.minimum.reduce(t_occ_parts)
        else:
            verts, tris = build_combined_mesh(scene)
            t_occ = nearest_triangle_hits(origins, dirs, verts, tris)
        blocked = t_occ < (t_entry - T_EPS)
        blocked_per_ray = blocked.astype(np.float64)
        # 聚合回候选球
        agg_blocked = np.zeros(candidate_idx.shape[0], dtype=np.int64)
        np.add.at(agg_blocked, ray_sphere, blocked.astype(np.int64))
        frac = agg_blocked / float(k)
        blocked_frac[candidate_idx] = frac
        status = np.full(candidate_idx.shape[0], REF_PARTIAL, dtype=np.int8)
        status[agg_blocked == 0] = REF_VISIBLE
        status[agg_blocked == k] = REF_OCCLUDED
        ref_status[candidate_idx] = status

    visible_ids = np.flatnonzero(
        (ref_status == REF_VISIBLE) | (ref_status == REF_PARTIAL)
    )
    return ReferenceView(
        view_id=view.view_id,
        ref_status=ref_status,
        blocked_fraction=blocked_frac,
        visible_ids=visible_ids,
    )


def compute_scene_reference(scene: Scene, cfg: Config) -> dict[str, ReferenceView]:
    result: dict[str, ReferenceView] = {}
    for view in scene.views:
        result[view.view_id] = compute_view_reference(scene, view, cfg)
    scene.reference = result
    return result
