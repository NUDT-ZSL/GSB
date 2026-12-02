"""暗场扣除 + 色卡最小二乘估计含增益与非对称泄漏的串扰矩阵。

估计模型（色卡补丁均值）::

    Y[P, C] = R[P, C] @ A[C, C].T + eps
    A[c, k] = gain_c * T[c, k]

先用 Lawson-Hanson 非负最小二乘逐通道求 A（满足非负约束），
再按行和分解出逐通道增益 ``g_est = rowSum(A)`` 与行和归一的
串扰矩阵 ``M_est = A / g_est``（与生成器真值 T 同口径、可逐元素比对）。
"""

from __future__ import annotations
from dataclasses import dataclass

import numpy as np

from .errors import EstimationError


@dataclass
class EstimationResult:
    matrix_raw: np.ndarray       # A = diag(g) @ M，NNLS 原始解
    matrix: np.ndarray           # M，行和归一、非负
    gains: np.ndarray            # g = 行和
    patch_means: np.ndarray     # Y，暗场扣除后的色卡补丁实测 (P,C)
    condition_raw: float
    condition_matrix: float
    nnls_iterations: list[int]
    nnls_residual: float
    offset_used: tuple[int, int]


def nnls(A: np.ndarray, b: np.ndarray, max_iter: int = 3000,
         tol: float = 1e-12) -> tuple[np.ndarray, bool, int]:
    """Lawson-Hanson 活动集 NNLS（纯 NumPy，确定性）。

    求解 ``min_x ||A x - b||_2`` s.t. ``x >= 0``。
    返回 ``(x, ok, iterations)``。
    """
    A = np.asarray(A, dtype=float)
    b = np.asarray(b, dtype=float)
    m, n = A.shape
    x = np.zeros(n, dtype=float)
    passive = np.zeros(n, dtype=bool)
    active = np.ones(n, dtype=bool)
    residual = b - A @ x
    w = A.T @ residual
    iterations = 0
    scale = max(1.0, float(np.abs(w).max()), float(np.abs(A).max()) * max(1.0, abs(b).max()))
    for iterations in range(1, max_iter + 1):
        if not active.any() or w[active].max() <= tol * scale:
            return x, True, iterations
        j = int(np.argmax(np.where(active, w, -np.inf)))
        passive[j] = True
        active[j] = False
        while passive.any():
            idx = np.where(passive)[0]
            try:
                s, *_ = np.linalg.lstsq(A[:, idx], b, rcond=None)
            except np.linalg.LinAlgError:
                return x, False, iterations
            if np.all(np.isfinite(s)) and np.all(s > tol):
                x[idx] = s
                break
            neg_pos = int(np.argmin(s))
            neg_idx = int(idx[neg_pos])
            x[neg_idx] = 0.0
            passive[neg_idx] = False
            active[neg_idx] = True
        residual = b - A @ x
        w = A.T @ residual
    return x, False, max_iter


def extract_patch_means(card_dark_corrected: np.ndarray,
                         bboxes: list[list[int]],
                         offset: tuple[int, int] = (0, 0)) -> np.ndarray:
    """按色卡补丁框提取各通道补丁均值；offset 为实测卡-扫描偏移，
    采样框随偏移平移以完成几何校正。"""
    dy, dx = offset
    c_count = card_dark_corrected.shape[0]
    means = np.zeros((len(bboxes), c_count), dtype=float)
    h, w = card_dark_corrected.shape[1:]
    for p, (y0, x0, y1, x1) in enumerate(bboxes):
        y0o, x0o = y0 + dy, x0 + dx
        y1o, x1o = y1 + dy, x1 + dx
        cy0, cy1 = max(0, y0o), min(h, y1o)
        cx0, cx1 = max(0, x0o), min(w, x1o)
        if cy1 <= cy0 or cx1 <= cx0:
            raise EstimationError(
                f"色卡补丁 {p} 经偏移 {offset} 校正后落在图像外",
                field=f"geometry.card_patch_bboxes[{p}]")
        for c in range(c_count):
            means[p, c] = card_dark_corrected[c, cy0:cy1, cx0:cx1].mean()
    return means


def estimate_crosstalk(sample, cfg: dict) -> EstimationResult:
    """从色卡实测值与暗场读数估计 A/M/g，并执行条件数闸门。"""
    est_cfg = cfg["estimation"]
    c_count = len(sample.channel_ids)
    dark = sample.dark.astype(float)
    card_dc = sample.card.astype(float) - dark[:, None, None]
    bboxes = sample.manifest["geometry"]["card_patch_bboxes"]
    offset = sample.offset_measured

    y_patch = extract_patch_means(card_dc, bboxes, offset)
    reference = sample.card_ref.astype(float)
    if reference.shape != y_patch.shape:
        raise EstimationError(
            f"色卡参考值形状 {reference.shape} 与补丁实测形状 {y_patch.shape} 不一致",
            field="card_ref")

    matrix_raw = np.zeros((c_count, c_count), dtype=float)
    iterations = []
    for c in range(c_count):
        a_c, ok, iters = nnls(
            reference, y_patch[:, c],
            max_iter=int(est_cfg["nnls_max_iter"]),
            tol=float(est_cfg["nnls_tol"]))
        iterations.append(iters)
        if not ok or not np.all(np.isfinite(a_c)):
            raise EstimationError(
                f"通道 '{sample.channel_ids[c]}' 的 NNLS 最小二乘求解失败"
                f"（ok={ok}, iterations={iters}）",
                field=f"estimate.A[{c}]")
        matrix_raw[c] = a_c

    gains = matrix_raw.sum(axis=1)
    for c, gain_c in enumerate(gains):
        if not np.isfinite(gain_c) or gain_c <= 1e-6:
            raise EstimationError(
                f"通道 '{sample.channel_ids[c]}' 估计行和（增益）退化: {gain_c}",
                field=f"estimate.gains[{c}]",
                details={"row_sum": float(gain_c)})

    matrix = matrix_raw / gains[:, None]
    if np.any(matrix < -1e-9) or not np.all(np.isfinite(matrix)):
        raise EstimationError("行和归一后的串扰矩阵含负值或非有限值",
                             field="estimate.matrix")
    matrix = np.maximum(matrix, 0.0)
    row_sums = matrix.sum(axis=1)
    if not np.allclose(row_sums, 1.0, atol=1e-10):
        raise EstimationError(
            f"矩阵行和归一失败，行和={row_sums.tolist()}", field="estimate.matrix")

    try:
        cond_raw = float(np.linalg.cond(matrix_raw))
        cond_matrix = float(np.linalg.cond(matrix))
    except np.linalg.LinAlgError as exc:
        raise EstimationError(f"条件数计算失败: {exc}", field="estimate.condition") from exc
    if not np.isfinite(cond_raw):
        raise EstimationError("估计矩阵条件数非有限（矩阵奇异）",
                             field="estimate.condition_number")

    limit = float(est_cfg["condition_limit"])
    if cond_raw > limit:
        raise EstimationError(
            f"估计串扰矩阵条件数实测 {cond_raw:.3f} 超过配置上限 {limit:.3f}，"
            f"估计结果不可靠（condition_number={cond_raw:.6f}）",
            field="estimation.condition_limit",
            details={"condition_number": cond_raw, "condition_limit": limit,
                     "condition_matrix": cond_matrix})

    residual = float(np.linalg.norm(reference @ matrix_raw.T - y_patch)
                     / max(1.0, np.linalg.norm(y_patch)))
    return EstimationResult(
        matrix_raw=matrix_raw,
        matrix=matrix,
        gains=gains,
        patch_means=y_patch,
        condition_raw=cond_raw,
        condition_matrix=cond_matrix,
        nnls_iterations=iterations,
        nnls_residual=residual,
        offset_used=offset,
    )


def matrix_element_comparison(matrix_est: np.ndarray,
                             matrix_true: np.ndarray,
                             channel_ids: list[str]) -> list[dict]:
    """估计矩阵与生成器真值按通道逐元素比对。"""
    rows = []
    c_count = matrix_est.shape[0]
    for c in range(c_count):
        for k in range(c_count):
            true_value = float(matrix_true[c, k])
            est_value = float(matrix_est[c, k])
            abs_err = abs(est_value - true_value)
            rel_err = abs_err / max(abs(true_value), 1e-12)
            rows.append({
                "row_channel": channel_ids[c],
                "col_source": channel_ids[k],
                "row_index": c,
                "col_index": k,
                "true": round(true_value, 8),
                "estimated": round(est_value, 8),
                "abs_error": abs_err,
                "rel_error": rel_err,
                "is_diagonal": c == k,
            })
    return rows
