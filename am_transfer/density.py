"""需求 2：按批次与设备状态估计各维密度比，输出分布差异度量与偏移特征排序。

主流程采用确定性的共享分箱 + Laplace 平滑直方图估计单维密度比
r_j(x) = p_target,j(x) / p_reference,j(x)，并在箱中心对数比上线性插值，
供样本权重逐维分解与回看。独立对照实现使用 scipy KDE + 几何平均，见 independent.py。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import config as C
from .dataset import Dataset

N_BINS = 16
SMOOTH_ALPHA = 0.5


@dataclass
class DimRatio:
    feature: str
    bin_edges: np.ndarray
    bin_centers: np.ndarray
    ref_prop: np.ndarray
    tgt_prop: np.ndarray
    ratio: np.ndarray
    psi: float
    tv: float
    mean_diff_std: float
    ratio_slope_corr: float
    direction: int
    shifted: bool

    def log_ratio_at(self, x: np.ndarray) -> np.ndarray:
        """返回 x 处的对数密度比（线性插值，区间外取端点，再做数值护栏）。"""
        log_r = np.interp(np.asarray(x, dtype=float), self.bin_centers, np.log(self.ratio))
        lo, hi = np.log(C.DIM_RATIO_GUARD[0]), np.log(C.DIM_RATIO_GUARD[1])
        return np.clip(log_r, lo, hi)


def estimate_dim_ratio(x_ref: np.ndarray, x_tgt: np.ndarray, feature: str) -> DimRatio:
    x_ref = np.asarray(x_ref, dtype=float)
    x_tgt = np.asarray(x_tgt, dtype=float)
    lo = float(min(x_ref.min(), x_tgt.min()))
    hi = float(max(x_ref.max(), x_tgt.max()))
    pad = 0.05 * (hi - lo if hi > lo else 1.0)
    edges = np.linspace(lo - pad, hi + pad, N_BINS + 1)

    counts_ref, _ = np.histogram(x_ref, bins=edges)
    counts_tgt, _ = np.histogram(x_tgt, bins=edges)
    alpha = SMOOTH_ALPHA
    ref_prop = (counts_ref + alpha) / (counts_ref.sum() + alpha * N_BINS)
    tgt_prop = (counts_tgt + alpha) / (counts_tgt.sum() + alpha * N_BINS)
    ratio = tgt_prop / ref_prop
    centers = 0.5 * (edges[:-1] + edges[1:])

    psi = float(np.sum((tgt_prop - ref_prop) * np.log(tgt_prop / ref_prop)))
    tv = float(0.5 * np.sum(np.abs(tgt_prop - ref_prop)))
    ref_std = float(x_ref.std(ddof=0))
    mean_diff = float((x_tgt.mean() - x_ref.mean()) / max(ref_std, 1e-9))
    log_ratio_ref = np.interp(x_ref, centers, np.log(ratio))
    if x_ref.std() > 1e-9 and log_ratio_ref.std() > 1e-9:
        slope_corr = float(np.corrcoef(x_ref, log_ratio_ref)[0, 1])
    else:
        slope_corr = 0.0
    direction = int(np.sign(mean_diff)) if abs(mean_diff) >= C.SHIFT_MEAN_DIFF else 0
    shifted = bool(psi >= C.SHIFT_PSI_STRONG and abs(mean_diff) >= C.SHIFT_MEAN_DIFF)

    return DimRatio(
        feature=feature,
        bin_edges=edges,
        bin_centers=centers,
        ref_prop=ref_prop,
        tgt_prop=tgt_prop,
        ratio=ratio,
        psi=psi,
        tv=tv,
        mean_diff_std=mean_diff,
        ratio_slope_corr=slope_corr,
        direction=direction if shifted else 0,
        shifted=shifted,
    )


def rbf_mmd(X_ref: np.ndarray, X_tgt: np.ndarray, *, max_bandwidth_samples: int = 256,
            rng: np.random.Generator | None = None) -> float:
    """RBF 核最大均值差异（中位数启发带宽），作为批次整体分布差异度量。"""
    rng = rng or np.random.default_rng(C.SEED)
    pooled = np.vstack([X_ref, X_tgt])
    if pooled.shape[0] > max_bandwidth_samples:
        pick = rng.choice(pooled.shape[0], size=max_bandwidth_samples, replace=False)
        band_sample = pooled[pick]
    else:
        band_sample = pooled
    sq_dists = ((band_sample[:, None, :] - band_sample[None, :, :]) ** 2).sum(axis=2)
    median_sq = float(np.median(sq_dists[sq_dists > 0])) if np.any(sq_dists > 0) else 1.0
    gamma = 1.0 / max(median_sq, 1e-6)

    def kernel(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        d2 = ((a[:, None, :] - b[None, :, :]) ** 2).sum(axis=2)
        return np.exp(-gamma * d2)

    k_rr = kernel(X_ref, X_ref)
    k_tt = kernel(X_tgt, X_tgt)
    k_rt = kernel(X_ref, X_tgt)
    mmd2 = k_rr.mean() + k_tt.mean() - 2.0 * k_rt.mean()
    return float(np.sqrt(max(mmd2, 0.0)))


def compute_batch_density(ds: Dataset, target_batch: str) -> dict:
    """对一个当前批次计算全部维度的密度比与排序，并给出参考样本上的对数贡献矩阵。"""
    ref_pos = np.concatenate([ds.batch_index[b] for b in C.REFERENCE_BATCH_IDS])
    tgt_pos = ds.batch_index[target_batch]
    x_ref = ds.Xz[ref_pos]
    x_tgt = ds.Xz[tgt_pos]

    dims: list[DimRatio] = []
    log_contrib = np.zeros((ref_pos.size, C.N_FEATURES), dtype=float)
    for j, name in enumerate(ds.feature_names):
        dim = estimate_dim_ratio(x_ref[:, j], x_tgt[:, j], name)
        dims.append(dim)
        log_contrib[:, j] = dim.log_ratio_at(x_ref[:, j])

    ranking = sorted(dims, key=lambda d: (d.shifted, d.psi, abs(d.mean_diff_std)), reverse=True)
    mmd = rbf_mmd(x_ref, x_tgt)
    meta = next(m for m in ds.batch_meta if m["batch_id"] == target_batch)

    return {
        "target_batch": target_batch,
        "target_equipment": meta["equipment_state"],
        "target_powder": meta["powder_lot"],
        "role": meta["role"],
        "scenario": meta["shift_scenario"],
        "ref_batches": C.REFERENCE_BATCH_IDS,
        "ref_equipment": "EQ-STD",
        "ref_pos": ref_pos,
        "tgt_pos": tgt_pos,
        "dims": dims,
        "ranking": ranking,
        "log_contrib_ref": log_contrib,
        "mmd": mmd,
        "mean_psi": float(np.mean([d.psi for d in dims])),
        "max_psi": float(max(d.psi for d in dims)),
        "n_shifted": int(sum(d.shifted for d in dims)),
    }


def ranking_rows(result: dict) -> list[dict]:
    rows = []
    for rank, dim in enumerate(result["ranking"], start=1):
        rows.append({
            "target_batch": result["target_batch"],
            "equipment_state": result["target_equipment"],
            "rank": rank,
            "feature": dim.feature,
            "feature_cn": C.FEATURE_CN[dim.feature],
            "feature_group": C.FEATURE_GROUP[dim.feature],
            "process_factor": C.FEATURE_FACTOR[dim.feature],
            "psi": round(dim.psi, 5),
            "tv_distance": round(dim.tv, 5),
            "mean_diff_std": round(dim.mean_diff_std, 4),
            "inferred_direction": dim.direction,
            "ratio_slope_corr": round(dim.ratio_slope_corr, 4),
            "shifted_flag": int(dim.shifted),
            "severity": _severity(dim),
        })
    return rows


def ratio_curve_rows(result: dict) -> list[dict]:
    rows = []
    for dim in result["dims"]:
        for b in range(N_BINS):
            rows.append({
                "target_batch": result["target_batch"],
                "equipment_state": result["target_equipment"],
                "feature": dim.feature,
                "bin_index": b,
                "bin_left": round(float(dim.bin_edges[b]), 5),
                "bin_right": round(float(dim.bin_edges[b + 1]), 5),
                "bin_center": round(float(dim.bin_centers[b]), 5),
                "ref_prop": round(float(dim.ref_prop[b]), 6),
                "target_prop": round(float(dim.tgt_prop[b]), 6),
                "density_ratio": round(float(dim.ratio[b]), 5),
                "log_density_ratio": round(float(np.log(dim.ratio[b])), 5),
            })
    return rows


def batch_divergence_row(result: dict) -> dict:
    return {
        "target_batch": result["target_batch"],
        "role": result["role"],
        "equipment_state": result["target_equipment"],
        "powder_lot": result["target_powder"],
        "scenario": result["scenario"],
        "reference_batches": "+".join(result["ref_batches"]),
        "reference_equipment": result["ref_equipment"],
        "n_reference": int(result["ref_pos"].size),
        "n_target": int(result["tgt_pos"].size),
        "mmd_rbf": round(result["mmd"], 5),
        "mean_psi": round(result["mean_psi"], 5),
        "max_psi": round(result["max_psi"], 5),
        "n_shifted_features": result["n_shifted"],
    }


def _severity(dim: DimRatio) -> str:
    score = dim.psi + 0.5 * abs(dim.mean_diff_std)
    if dim.shifted and score >= 0.9:
        return "high"
    if dim.shifted:
        return "medium"
    if dim.psi >= C.SHIFT_PSI_STRONG:
        return "watch"
    return "stable"
