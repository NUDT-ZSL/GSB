"""相机运动估计：2D-3D 对应点 PnP（DLT 初始化 + RANSAC + LM 精化）。

不依赖 OpenCV / scipy，仅使用 NumPy。匹配不足或几何退化时抛出
``BusinessError(E_POSE)``，调用方必须把该照片标记为配准失败，
不得用默认位姿顶替。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .codes import BusinessError, E_POSE
from .geometry import C_from_R_t, project_points

MIN_CORRESPONDENCES = 6
RANSAC_ITERS = 180
INLIER_THRESH_PX = 3.0
GEOMETRY_RATIO_MIN = 1e-3
# 协方差不确定度门限仅用于拦截灾难性/病态解；常规几何退化由匹配数、
# RANSAC 内点数与共线检查（_geometry_degenerate）负责。
POSE_ROT_STD_GATE_DEG = 1.5
POSE_T_STD_GATE_M = 0.20


@dataclass
class PoseResult:
    R: np.ndarray          # 世界→相机旋转 (3,3)
    t: np.ndarray          # 世界→相机平移 (3,)
    C: np.ndarray          # 相机中心（作品坐标系）
    rms_px: float
    inlier_mask: np.ndarray
    n_correspondences: int
    n_inliers: int
    seed: int

    def to_dict(self) -> dict:
        return {
            "R_wc": np.round(self.R, 9).tolist(),
            "t": np.round(self.t, 9).tolist(),
            "C": np.round(self.C, 6).tolist(),
            "rms_px": round(self.rms_px, 4),
            "n_correspondences": self.n_correspondences,
            "n_inliers": self.n_inliers,
            "inlier_ids": None,  # 由调用方按对应顺序填充
        }


def _rodrigues(rvec: np.ndarray) -> np.ndarray:
    theta = float(np.linalg.norm(rvec))
    if theta < 1e-12:
        return np.eye(3)
    k = rvec / theta
    Kx = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    return np.eye(3) + np.sin(theta) * Kx + (1.0 - np.cos(theta)) * (Kx @ Kx)


def _similarity_normalize_2d(p2: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Hartley 二维相似归一化，返回 (归一化点, 3x3 变换 T)。"""
    center = p2.mean(axis=0)
    dist = np.linalg.norm(p2 - center, axis=1)
    scale = np.sqrt(2.0) / max(float(dist.mean()), 1e-9)
    q = (p2 - center) * scale
    T = np.array([[scale, 0.0, -scale * center[0]],
                  [0.0, scale, -scale * center[1]],
                  [0.0, 0.0, 1.0]])
    return q, T


def _similarity_normalize_3d(p3: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """三维相似归一化，返回 (归一化点, 4x4 齐次变换 T_world)。"""
    center = p3.mean(axis=0)
    dist = np.linalg.norm(p3 - center, axis=1)
    scale = np.sqrt(3.0) / max(float(dist.mean()), 1e-9)
    q = (p3 - center) * scale
    T = np.eye(4)
    T[:3, :3] = np.eye(3) * scale
    T[:3, 3] = -scale * center
    return q, T


def _dlt_pnp(p2n: np.ndarray, p3: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """K 归一化坐标下的 Hartley 归一化 DLT，返回 (R_wc, t)。

    输入 ``p2n`` 为 ``K^{-1}[u,v,1]`` 的前两列（单位内参相机平面坐标），
    输出位姿满足 ``Xc = R X_world + t`` 且 ``p2n = Xc.xy / Xc.z``。
    """
    n = len(p3)
    q2, T2 = _similarity_normalize_2d(p2n)
    q3, T3 = _similarity_normalize_3d(p3)
    Xh = np.hstack([q3, np.ones((n, 1))])
    A = np.zeros((2 * n, 12), dtype=np.float64)
    for i in range(n):
        x, y = q2[i]
        A[2 * i, 0:4] = Xh[i]
        A[2 * i, 8:12] = -x * Xh[i]
        A[2 * i + 1, 4:8] = Xh[i]
        A[2 * i + 1, 8:12] = -y * Xh[i]
    try:
        _, _, vt = np.linalg.svd(A)
    except np.linalg.LinAlgError as exc:
        raise BusinessError(E_POSE, "PnP 方程求解失败（几何配置退化）", {"reason": "solver_failed"}) from exc
    Pn = vt[-1].reshape(3, 4)
    # 撤销归一化：q2_h = T2 p2n_h；q3_h = T3 X_h；P0 = T2^{-1} Pn T3
    P0 = np.linalg.inv(T2) @ Pn @ T3

    best: tuple[float, np.ndarray, np.ndarray] | None = None
    for sign in (1.0, -1.0):
        P_cand = sign * P0
        Rr, tr = P_cand[:, :3], P_cand[:, 3]
        scale = float(np.mean(np.linalg.norm(Rr, axis=1)))
        if scale < 1e-9:
            continue
        R0, t0 = Rr / scale, tr / scale
        try:
            U, _, Vt = np.linalg.svd(R0)
        except np.linalg.LinAlgError:
            continue
        det = np.linalg.det(U @ Vt)
        R = U @ np.diag([1.0, 1.0, 1.0 if det >= 0 else -1.0]) @ Vt
        cam = (R @ p3.T).T + t0
        front_ratio = float(np.mean(cam[:, 2] > 0.05))
        pred_x = cam[:, 0] / np.maximum(cam[:, 2], 1e-9)
        pred_y = cam[:, 1] / np.maximum(cam[:, 2], 1e-9)
        rms = float(np.sqrt(np.mean((pred_x - p2n[:, 0]) ** 2 + (pred_y - p2n[:, 1]) ** 2)))
        score = (front_ratio, -rms)
        if best is None or score > best[0]:
            best = (score, R, t0)
    if best is None:
        raise BusinessError(E_POSE, "PnP 无法得到有效位姿（几何配置退化）", {"reason": "degenerate_geometry"})
    return best[1], best[2]


def reprojection_errors_px(
    R: np.ndarray, t: np.ndarray, K: np.ndarray, p2d: np.ndarray, p3d: np.ndarray
) -> np.ndarray:
    uv_pred, _ = project_points(p3d, K, R_wc=R, t=t)
    return np.linalg.norm(uv_pred - np.asarray(p2d, dtype=np.float64), axis=1)


def _refine_lm(
    R0: np.ndarray,
    t0: np.ndarray,
    K: np.ndarray,
    p2d: np.ndarray,
    p3d: np.ndarray,
    iterations: int = 40,
) -> tuple[np.ndarray, np.ndarray]:
    rvec0 = _rotation_to_rvec(R0)
    params = np.concatenate([rvec0, t0])
    obs = p2d.reshape(-1)

    def residuals(par: np.ndarray) -> np.ndarray:
        R = _rodrigues(par[:3])
        t = par[3:]
        uv, _ = project_points(p3d, K, R_wc=R, t=t)
        return (uv - p2d).reshape(-1)

    cost = float(np.sum(residuals(params) ** 2))
    lam = 1e-3
    eps = 1e-6
    for _ in range(iterations):
        r = residuals(params)
        J = np.zeros((2 * len(p3d), 6))
        for j in range(6):
            step = eps * (1.0 + abs(params[j]))
            tp = params.copy()
            tm = params.copy()
            tp[j] += step
            tm[j] -= step
            J[:, j] = (residuals(tp) - residuals(tm)) / (2.0 * step)
        JtJ = J.T @ J
        Jtr = J.T @ r
        diag = np.diag(np.diag(JtJ)) + 1e-8 * np.eye(6)
        accepted = False
        for _try in range(12):
            try:
                delta = np.linalg.solve(JtJ + lam * diag, -Jtr)
            except np.linalg.LinAlgError:
                lam *= 4.0
                continue
            new_params = params + delta
            new_cost = float(np.sum(residuals(new_params) ** 2))
            if new_cost < cost:
                params = new_params
                cost = new_cost
                lam = max(lam * 0.3, 1e-10)
                accepted = True
                break
            lam *= 3.0
        if not accepted:
            break
    R = _rodrigues(params[:3])
    return R, params[3:]


def _rotation_to_rvec(R: np.ndarray) -> np.ndarray:
    cos_theta = np.clip((np.trace(R) - 1.0) / 2.0, -1.0, 1.0)
    theta = np.arccos(cos_theta)
    if theta < 1e-9:
        return np.zeros(3)
    if np.pi - theta < 1e-6:
        # 180 度附近：从反对称分量取轴
        Kx = (R - R.T) / 2.0
        axis = normalize_safe(np.array([Kx[2, 1], Kx[0, 2], Kx[1, 0]]))
        return axis * theta
    Kx = (R - R.T) / (2.0 * np.sin(theta))
    axis = np.array([Kx[2, 1], Kx[0, 2], Kx[1, 0]])
    return axis * theta


def normalize_safe(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else np.array([1.0, 0.0, 0.0])


def _geometry_degenerate(p3d: np.ndarray) -> bool:
    if len(p3d) < 4:
        return True
    centered = p3d - p3d.mean(axis=0)
    cov = centered.T @ centered / max(len(p3d) - 1, 1)
    eig = np.linalg.eigvalsh(cov)
    eig = np.maximum(eig, 0.0)
    # 仅当点集近似共线（两个最小特征值都接近 0）才视为退化；
    # 共面配置对 PnP 仍然有效。
    ratio = float(eig[1] / max(eig[-1], 1e-12)) if len(eig) >= 3 else 0.0
    return ratio < GEOMETRY_RATIO_MIN


def _pose_uncertainty(
    R: np.ndarray, t: np.ndarray, K: np.ndarray, p2d: np.ndarray, p3d: np.ndarray
) -> tuple[float, float]:
    """由重投影残差雅可比估计位姿参数标准差，返回 ``(最大旋转标准差deg, 最大平移标准差m)``。"""
    rvec = _rotation_to_rvec(R)
    params = np.concatenate([rvec, t])

    def residuals(par: np.ndarray) -> np.ndarray:
        RR = _rodrigues(par[:3])
        tt = par[3:]
        uv, _ = project_points(p3d, K, R_wc=RR, t=tt)
        return (uv - p2d).reshape(-1)

    r = residuals(params)
    J = np.zeros((2 * len(p3d), 6))
    for j in range(6):
        step = 1e-6 * (1.0 + abs(params[j]))
        tp, tm = params.copy(), params.copy()
        tp[j] += step
        tm[j] -= step
        J[:, j] = (residuals(tp) - residuals(tm)) / (2.0 * step)
    dof = max(2 * len(p3d) - 6, 1)
    sigma2 = float(r @ r) / dof
    try:
        cov = sigma2 * np.linalg.inv(J.T @ J + 1e-12 * np.eye(6))
    except np.linalg.LinAlgError:
        return float("inf"), float("inf")
    std = np.sqrt(np.maximum(np.diag(cov), 0.0))
    return float(np.max(np.degrees(std[:3]))), float(np.max(std[3:]))


def estimate_pose(
    points2d: np.ndarray,
    points3d: np.ndarray,
    K: np.ndarray,
    seed: int = 0,
    min_correspondences: int = MIN_CORRESPONDENCES,
    inlier_thresh_px: float = INLIER_THRESH_PX,
) -> PoseResult:
    """估计单张照片相对作品坐标系的位姿。失败抛 ``BusinessError(E_POSE)``。"""
    p2d = np.asarray(points2d, dtype=np.float64).reshape(-1, 2)
    p3d = np.asarray(points3d, dtype=np.float64).reshape(-1, 3)
    n = len(p2d)
    if n != len(p3d):
        raise BusinessError(E_POSE, "2D/3D 对应点数量不一致", {"reason": "bad_correspondences"})
    if n < min_correspondences:
        raise BusinessError(
            E_POSE,
            f"配准失败：有效匹配点仅 {n} 个，少于最少 {min_correspondences} 个，无法估计相机位姿",
            {"reason": "insufficient_matches", "match_count": n, "min_required": min_correspondences},
            http_status=422,
        )

    Kinv = np.linalg.inv(K)
    homog = np.concatenate([p2d, np.ones((n, 1))], axis=1)
    p2n = (Kinv @ homog.T).T[:, :2]

    rng = np.random.default_rng(seed)
    best_inliers: np.ndarray | None = None
    best_count = 0
    best_rms = float("inf")
    best_R = best_t = None
    degenerate_samples = 0

    for _ in range(RANSAC_ITERS):
        sample = rng.choice(n, size=6, replace=False)
        if _geometry_degenerate(p3d[sample]):
            degenerate_samples += 1
            continue
        try:
            R_s, t_s = _dlt_pnp(p2n[sample], p3d[sample])
            # 少点 DLT 代数初值可能偏差较大，先在样本上做短 LM 精化再评估共识
            R_s, t_s = _refine_lm(R_s, t_s, K, p2d[sample], p3d[sample], iterations=10)
        except BusinessError:
            continue
        errors = reprojection_errors_px(R_s, t_s, K, p2d, p3d)
        inl = errors < inlier_thresh_px
        count = int(inl.sum())
        rms = float(np.sqrt(np.mean(errors[inl] ** 2))) if count else float("inf")
        if count > best_count or (count == best_count and rms < best_rms):
            best_count = count
            best_rms = rms
            best_inliers = inl
            best_R, best_t = R_s, t_s

    if best_inliers is None or best_count < min_correspondences or best_R is None:
        if degenerate_samples >= RANSAC_ITERS:
            raise BusinessError(
                E_POSE,
                "配准失败：候选对应点几何配置退化（近似共线），无法唯一确定相机位姿",
                {"reason": "degenerate_geometry"},
                http_status=422,
            )
        raise BusinessError(
            E_POSE,
            f"配准失败：RANSAC 后内点仅 {best_count} 个（要求不少于 {min_correspondences}），"
            "可能存在严重遮挡或特征误匹配",
            {"reason": "insufficient_matches", "inlier_count": best_count, "min_required": min_correspondences},
            http_status=422,
        )

    inlier_idx = np.where(best_inliers)[0]
    if _geometry_degenerate(p3d[inlier_idx]):
        raise BusinessError(
            E_POSE,
            "配准失败：内点 3D 配置退化（关键点近似共线/共点），无法唯一确定相机位姿",
            {"reason": "degenerate_geometry", "inlier_count": int(best_count)},
            http_status=422,
        )

    # 用全部内点做 LM 精化，再按阈值更新一次内点
    R_ref, t_ref = _refine_lm(best_R, best_t, K, p2d[inlier_idx], p3d[inlier_idx])
    errors_all = reprojection_errors_px(R_ref, t_ref, K, p2d, p3d)
    refined_inliers = errors_all < inlier_thresh_px
    inlier_idx2 = np.where(refined_inliers)[0]
    if len(inlier_idx2) >= min_correspondences and not _geometry_degenerate(p3d[inlier_idx2]):
        R_ref, t_ref = _refine_lm(R_ref, t_ref, K, p2d[inlier_idx2], p3d[inlier_idx2])
        errors_all = reprojection_errors_px(R_ref, t_ref, K, p2d, p3d)
        refined_inliers = errors_all < inlier_thresh_px
        inlier_idx2 = np.where(refined_inliers)[0]

    # 紧阈值内点再精化一次，压低损伤标靶/边缘检测对最终位姿的影响
    tight_mask = errors_all < 1.8
    if int(tight_mask.sum()) >= min_correspondences and not _geometry_degenerate(p3d[tight_mask]):
        R_ref, t_ref = _refine_lm(R_ref, t_ref, K, p2d[tight_mask], p3d[tight_mask], iterations=30)
        errors_all = reprojection_errors_px(R_ref, t_ref, K, p2d, p3d)
        refined_inliers = errors_all < inlier_thresh_px

    final_rms = float(np.sqrt(np.mean(errors_all[refined_inliers] ** 2)))
    rot_std_deg, t_std_m = _pose_uncertainty(
        R_ref, t_ref, K, p2d[refined_inliers], p3d[refined_inliers]
    )
    if rot_std_deg > POSE_ROT_STD_GATE_DEG or t_std_m > POSE_T_STD_GATE_M:
        raise BusinessError(
            E_POSE,
            "配准失败：对应点几何配置退化（视角内关键点聚集/近共面，位姿参数不确定度过大），"
            "无法可靠估计相机运动",
            {
                "reason": "degenerate_geometry",
                "rot_std_deg": round(rot_std_deg, 3),
                "t_std_m": round(t_std_m, 4),
                "gate_rot_deg": POSE_ROT_STD_GATE_DEG,
                "gate_t_m": POSE_T_STD_GATE_M,
                "inlier_count": int(refined_inliers.sum()),
            },
            http_status=422,
        )
    C = C_from_R_t(R_ref, t_ref)
    return PoseResult(
        R=R_ref,
        t=t_ref,
        C=C,
        rms_px=final_rms,
        inlier_mask=refined_inliers,
        n_correspondences=n,
        n_inliers=int(refined_inliers.sum()),
        seed=seed,
    )
