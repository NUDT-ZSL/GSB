"""表面关键点的作品坐标系恢复与偏差核验。

- 多视角：用估计位姿与同一关键点的跨视角检测做 DLT 三角化 + LM 精化；
- 单视角：像素射线与作品几何模型求交；
- 偏差：与上次巡检持久化的基准坐标做欧氏距离，按材料分区容差判定超差。
配准失败照片不参与任何关键点测量。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .codes import BusinessError, E_KEYPOINT
from .geometry import ray_intersect_meshes, pixel_ray_world, project_points

TRI_REPROJ_REJECT_PX = 3.5
TRI_QUALITY_RMS_PX = 2.0


@dataclass
class CameraPose:
    view_index: int
    R: np.ndarray
    t: np.ndarray
    C: np.ndarray
    K: np.ndarray


def triangulate_dlt(uv_list: list[np.ndarray], poses: list[CameraPose]) -> np.ndarray:
    """多视 DLT 三角化，返回齐次归一化后的 3D 点。"""
    A = []
    for uv, pose in zip(uv_list, poses):
        P = pose.K @ np.hstack([pose.R, pose.t[:, None]])  # (3,4)
        u, v = float(uv[0]), float(uv[1])
        A.append(u * P[2] - P[0])
        A.append(v * P[2] - P[1])
    A = np.array(A)
    _, _, vt = np.linalg.svd(A)
    X = vt[-1]
    if abs(X[3]) < 1e-12:
        return X[:3]
    return X[:3] / X[3]


def _refine_triangulation(X0: np.ndarray, uv_list, poses, iterations: int = 25) -> tuple[np.ndarray, float]:
    X = X0.copy()

    def residuals(x: np.ndarray) -> np.ndarray:
        res = []
        for uv, pose in zip(uv_list, poses):
            pred, _ = project_points(x[None, :], pose.K, R_wc=pose.R, t=pose.t)
            res.append(pred[0] - np.asarray(uv))
        return np.concatenate(res)

    cost = float(np.sum(residuals(X) ** 2))
    lam = 1e-3
    for _ in range(iterations):
        r = residuals(X)
        J = np.zeros((2 * len(uv_list), 3))
        for j in range(3):
            step = 1e-6 * (1.0 + abs(X[j]))
            tp, tm = X.copy(), X.copy()
            tp[j] += step
            tm[j] -= step
            J[:, j] = (residuals(tp) - residuals(tm)) / (2 * step)
        JtJ = J.T @ J
        try:
            delta = np.linalg.solve(JtJ + lam * np.eye(3) * np.diag(np.diag(JtJ) + 1e-8), -J.T @ r)
        except np.linalg.LinAlgError:
            break
        new_X = X + delta
        new_cost = float(np.sum(residuals(new_X) ** 2))
        if new_cost < cost:
            X, cost = new_X, new_cost
            lam *= 0.3
        else:
            lam *= 3.0
    # residuals 为每视 (dx,dy) 共 2m 项，按 2m 归一化为像素 RMS
    rms = float(np.sqrt(cost / max(2 * len(uv_list), 1)))
    return X, rms


def measure_keypoint(
    kp_id: str,
    detections_by_view: dict[int, tuple[float, float]],
    poses_by_view: dict[int, CameraPose],
    model,
) -> dict:
    """测量单个关键点的作品坐标。

    返回 ``{xyz, rms_px, views_used, method, rejected_views}``。
    """
    usable = {vi: uv for vi, uv in detections_by_view.items() if vi in poses_by_view}
    if not usable:
        return {"xyz": None, "rms_px": None, "views_used": [], "method": "none", "rejected_views": []}

    view_items = sorted(usable.items())
    uv_list = [np.array(uv, dtype=np.float64) for _, uv in view_items]
    pose_list = [poses_by_view[vi] for vi, _ in view_items]

    if len(uv_list) >= 2:
        keep_uv = list(uv_list)
        keep_pose = list(pose_list)
        keep_vi = [vi for vi, _ in view_items]
        rejected: list[int] = []
        X, rms = _refine_triangulation(triangulate_dlt(keep_uv, keep_pose), keep_uv, keep_pose)
        # 迭代剔除重投影残差最大的异常视角（至少保留 2 个视角）
        while len(keep_uv) > 2:
            errs = []
            for uv, pose in zip(keep_uv, keep_pose):
                pred, _ = project_points(X[None, :], pose.K, R_wc=pose.R, t=pose.t)
                errs.append(float(np.linalg.norm(pred[0] - uv)))
            worst = int(np.argmax(errs))
            if errs[worst] <= TRI_REPROJ_REJECT_PX:
                break
            rejected.append(keep_vi[worst])
            del keep_uv[worst]
            del keep_pose[worst]
            del keep_vi[worst]
            X, rms = _refine_triangulation(
                triangulate_dlt(keep_uv, keep_pose), keep_uv, keep_pose
            )
        return {
            "xyz": X,
            "rms_px": rms,
            "views_used": keep_vi,
            "method": "triangulation",
            "rejected_views": rejected,
        }

    # 单视：射线与名义几何求交
    vi, uv = view_items[0]
    pose = pose_list[0]
    origin, direction = pixel_ray_world(uv[0], uv[1], pose.K, pose.R, pose.C)
    hit = ray_intersect_meshes(origin, direction, model.sculpture_meshes())
    if hit is None:
        return {"xyz": None, "rms_px": None, "views_used": [vi], "method": "ray_miss", "rejected_views": []}
    _, point, _n, _mi = hit
    return {"xyz": point, "rms_px": None, "views_used": [vi], "method": "ray_mesh", "rejected_views": []}


def compute_deviation(measured_xyz: np.ndarray, baseline_xyz: np.ndarray, tolerance_m: float) -> dict:
    """计算偏差量级、三轴分量与超差标记/倍数。"""
    delta_vec = np.asarray(measured_xyz, dtype=np.float64) - np.asarray(baseline_xyz, dtype=np.float64)
    delta_m = float(np.linalg.norm(delta_vec))
    exceed = bool(delta_m > tolerance_m)
    ratio = float(delta_m / tolerance_m) if tolerance_m > 0 else float("inf")
    return {
        "delta_xyz": [round(float(v), 6) for v in delta_vec],
        "delta_m": round(delta_m, 6),
        "tolerance_m": tolerance_m,
        "exceed": exceed,
        "exceed_ratio": round(ratio, 4),
    }


def validate_kp_selection(model, keypoint_ids: list[str] | None, part_ids: list[str] | None) -> list[str]:
    """把关键点子集/部件范围展开为有序关键点 id 列表，并校验越界。"""
    selected: list[str] = []
    if keypoint_ids:
        for kid in keypoint_ids:
            kid = kid.strip()
            if kid not in model._point_by_id:
                raise BusinessError(
                    E_KEYPOINT,
                    f"关键点 {kid} 不在作品几何模型中（关键点编号越界）",
                    {"requested": kid, "valid_ids": [k.kp_id for k in model.points]},
                    http_status=422,
                )
            if kid not in selected:
                selected.append(kid)
    if part_ids:
        for pid in part_ids:
            pid = pid.strip()
            if pid not in model._part_by_id:
                raise BusinessError(
                    E_KEYPOINT,
                    f"部件 {pid} 不在作品分区几何模型中（部件编号越界）",
                    {"requested": pid, "valid_parts": [p.part_id for p in model.parts]},
                    http_status=422,
                )
            for kp in model.points_of_part(pid):
                if kp.kp_id not in selected:
                    selected.append(kp.kp_id)
    if not selected:
        raise BusinessError(
            E_KEYPOINT,
            "局部重算未指定任何关键点子集或部件范围",
            http_status=400,
        )
    # 按模型顺序排序，保证确定性
    order = {k.kp_id: i for i, k in enumerate(model.points)}
    return sorted(selected, key=lambda k: order[k])
