"""多性质高斯过程回归：空间核 + 属性核的复合核，留一法预测与不确定性区间。

核形式（标准化输入空间）：
    K(i,j) = amp_s^2 * exp(-0.5 * d_coord^2 / ell_s^2)
           + amp_a^2 * exp(-0.5 * d_attr^2  / ell_a^2)
    K_y    = K + (noise_var + jitter) * I

对每个采样点做留一法（LOO）GP 预测：用其余 n-1 个点拟合后预测该点，
得到预测均值与含观测噪声的预测方差，95% CI = mean ± z*sqrt(var)。
超参数通过对数边际似然的 L-BFGS-B 优化得到，固定、确定性；
拟合参数与全部标准化常数落盘，供独立 GP 实现复算。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy.linalg import cho_factor, cho_solve
from scipy.optimize import minimize

from .config import PROPERTIES
from .ledger_loader import ValidSample


PARAM_NAMES = ["amp_s", "ell_s", "amp_a", "ell_a", "noise_var"]
LOG_BOUNDS = [
    (np.log(0.05), np.log(6.0)),    # amp_s
    (np.log(0.05), np.log(6.0)),    # ell_s（坐标已按标准差标准化）
    (np.log(0.05), np.log(6.0)),    # amp_a
    (np.log(0.10), np.log(8.0)),    # ell_a（属性已标准化）
    (np.log(1e-5), np.log(1.5)),    # noise_var（标准化 y 空间）
]
STARTS = [
    np.array([np.log(1.0), np.log(0.9), np.log(1.0), np.log(1.2), np.log(0.08)]),
    np.array([np.log(0.5), np.log(0.4), np.log(0.5), np.log(0.6), np.log(0.20)]),
    np.array([np.log(2.0), np.log(2.0), np.log(2.0), np.log(3.0), np.log(0.02)]),
]


def _sqdist(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    return np.sum((left[:, None, :] - right[None, :, :]) ** 2, axis=2)


def composite_kernel(z_coord: np.ndarray, z_attr: np.ndarray,
                     params: dict[str, float]) -> np.ndarray:
    """空间 RBF 核 + 属性 RBF 核（返回不含噪声项的核矩阵）。"""
    d_coord = _sqdist(z_coord, z_coord)
    d_attr = _sqdist(z_attr, z_attr)
    k_spatial = params["amp_s"] ** 2 * np.exp(
        -0.5 * d_coord / max(params["ell_s"] ** 2, 1e-30))
    k_attribute = params["amp_a"] ** 2 * np.exp(
        -0.5 * d_attr / max(params["ell_a"] ** 2, 1e-30))
    return k_spatial + k_attribute


def kernel_cross(z_coord_star: np.ndarray, z_coord_train: np.ndarray,
                 z_attr_star: np.ndarray, z_attr_train: np.ndarray,
                 params: dict[str, float]) -> np.ndarray:
    """测试点与训练点之间的复合核（形状 n_star × n_train）。"""
    d_coord = _sqdist(z_coord_star, z_coord_train)
    d_attr = _sqdist(z_attr_star, z_attr_train)
    k_spatial = params["amp_s"] ** 2 * np.exp(
        -0.5 * d_coord / max(params["ell_s"] ** 2, 1e-30))
    k_attribute = params["amp_a"] ** 2 * np.exp(
        -0.5 * d_attr / max(params["ell_a"] ** 2, 1e-30))
    return k_spatial + k_attribute


@dataclass
class GPPropertyResult:
    property: str
    attr_features: list[str]
    params: dict[str, float]
    log_params: list[float]
    nll: float
    scalers: dict[str, list[float]]
    pred_mean: np.ndarray
    pred_var: np.ndarray
    pred_std: np.ndarray
    ci_low: np.ndarray
    ci_high: np.ndarray
    spike_mask: np.ndarray
    spike_records: list[dict[str, Any]] = field(default_factory=list)

    def params_json(self) -> str:
        return json.dumps(self.params, ensure_ascii=False, sort_keys=True)


def _standardize_fit(values: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    mean = values.mean(axis=0) if values.ndim == 2 else float(values.mean())
    std = values.std(axis=0, ddof=0) if values.ndim == 2 else float(values.std(ddof=0))
    std = np.where(np.asarray(std) < 1e-12, 1.0, std)
    return mean, std, (values - mean) / std


def fit_predict_property(prop: str, samples: list[ValidSample],
                         coords: np.ndarray, graph_degree: np.ndarray | None,
                         cfg: dict[str, Any]) -> GPPropertyResult:
    """拟合单个性质的复合核 GP，并输出全部点位的 LOO 预测。"""
    gcfg = cfg["gpr"]
    z_value = np.array([sample.measurements[prop] for sample in samples], dtype=float)
    attr_features = [name for name in PROPERTIES if name != prop]
    attr_raw = np.array([[sample.measurements[name] for name in attr_features]
                         for sample in samples], dtype=float)

    coord_mean, coord_std, z_coord = _standardize_fit(coords)
    attr_mean, attr_std, z_attr = _standardize_fit(attr_raw)
    y_mean, y_std, z_y = _standardize_fit(z_value)
    y_std = float(y_std)

    jitter = float(gcfg.get("jitter", 1e-10))
    maxiter = int(gcfg.get("maxiter", 400))
    n = len(samples)

    def unpack(log_theta: np.ndarray) -> dict[str, float]:
        return {name: float(np.exp(value)) for name, value in zip(PARAM_NAMES, log_theta)}

    def neg_log_marginal(log_theta: np.ndarray) -> float:
        params = unpack(log_theta)
        k_matrix = composite_kernel(z_coord, z_attr, params)
        k_y = k_matrix + (params["noise_var"] + jitter) * np.eye(n)
        try:
            cho = cho_factor(k_y, lower=True, check_finite=False)
            alpha = cho_solve(cho, z_y, check_finite=False)
        except np.linalg.LinAlgError:
            return 1e12
        logdet = 2.0 * float(np.sum(np.log(np.diag(cho[0]))))
        return float(0.5 * (z_y @ alpha + logdet + n * np.log(2.0 * np.pi)))

    best: tuple[float, np.ndarray] | None = None
    for start in STARTS:
        result = minimize(neg_log_marginal, start, method=str(gcfg.get("optimizer", "L-BFGS-B")),
                          bounds=LOG_BOUNDS,
                          options={"maxiter": maxiter, "ftol": 1e-12, "gtol": 1e-8})
        if best is None or result.fun < best[0]:
            best = (float(result.fun), np.asarray(result.x, dtype=float))
    assert best is not None
    nll, log_theta = best
    params = unpack(log_theta)
    effective_noise = params["noise_var"] + jitter

    # ---- 留一法预测（固定超参数与标准化常数） ----
    pred_mean_std = np.zeros(n)
    pred_var_std = np.zeros(n)
    all_kernel = composite_kernel(z_coord, z_attr, params)
    for i in range(n):
        train_mask = np.ones(n, dtype=bool)
        train_mask[i] = False
        k_train = all_kernel[np.ix_(train_mask, train_mask)] + effective_noise * np.eye(n - 1)
        k_cross = kernel_cross(z_coord[i:i + 1], z_coord[train_mask],
                               z_attr[i:i + 1], z_attr[train_mask], params)[0]
        k_self = float(params["amp_s"] ** 2 + params["amp_a"] ** 2)
        cho = cho_factor(k_train, lower=True, check_finite=False)
        alpha = cho_solve(cho, z_y[train_mask], check_finite=False)
        solved_cross = cho_solve(cho, k_cross, check_finite=False)
        mean_std = float(k_cross @ alpha)
        var_std = float(k_self + effective_noise - k_cross @ solved_cross)
        pred_mean_std[i] = mean_std
        pred_var_std[i] = max(var_std, 1e-12)

    pred_mean = float(y_mean) + y_std * pred_mean_std
    pred_var = y_std ** 2 * pred_var_std
    pred_std = np.sqrt(pred_var)
    z_ci = float(gcfg.get("ci_z", 1.959963984540054))
    ci_low = pred_mean - z_ci * pred_std
    ci_high = pred_mean + z_ci * pred_std

    # ---- 方差异常增大识别与诊断记录 ----
    ratio_threshold = float(gcfg.get("var_spike_ratio", 4.0))
    mad_z_threshold = float(gcfg.get("var_spike_mad_z", 8.0))
    var_median = float(np.median(pred_var))
    mad = float(np.median(np.abs(pred_var - var_median))) + 1e-30
    robust_z = 0.6745 * (pred_var - var_median) / mad
    spike_mask = (
        (pred_var >= var_median * ratio_threshold)
        | ((robust_z >= mad_z_threshold) & (pred_var >= var_median * 3.0))
    )

    spike_records: list[dict[str, Any]] = []
    for i in np.where(spike_mask)[0]:
        neighborhood_size = int(graph_degree[i]) if graph_degree is not None else -1
        spike_records.append({
            "sample_id": samples[i].sample_id,
            "property": prop,
            "pred_var": round(float(pred_var[i]), 6),
            "pred_std": round(float(pred_std[i]), 6),
            "ci_width": round(float(ci_high[i] - ci_low[i]), 6),
            "var_median": round(var_median, 6),
            "var_ratio_to_median": round(float(pred_var[i] / max(var_median, 1e-30)), 3),
            "robust_mad_z": round(float(robust_z[i]), 3),
            "kernel_params_json": json.dumps(params, ensure_ascii=False, sort_keys=True),
            "neighborhood_size": neighborhood_size,
            "loo_train_n": n - 1,
            "diagnosis": "LOO 预测方差相对全局中位显著增大，记录复合核参数与图邻域样本量",
        })

    scalers = {
        "coord_mean": [float(v) for v in np.atleast_1d(coord_mean)],
        "coord_std": [float(v) for v in np.atleast_1d(coord_std)],
        "attr_features": attr_features,
        "attr_mean": [float(v) for v in np.atleast_1d(attr_mean)],
        "attr_std": [float(v) for v in np.atleast_1d(attr_std)],
        "y_mean": float(y_mean),
        "y_std": y_std,
        "jitter": jitter,
        "ci_z": z_ci,
        "kernel_formula": cfg["gpr"].get("kernel_formula", ""),
    }
    return GPPropertyResult(
        property=prop, attr_features=attr_features, params=params,
        log_params=[float(v) for v in log_theta], nll=nll, scalers=scalers,
        pred_mean=pred_mean, pred_var=pred_var, pred_std=pred_std,
        ci_low=ci_low, ci_high=ci_high, spike_mask=spike_mask,
        spike_records=spike_records,
    )


def run_gpr(samples: list[ValidSample], coords: np.ndarray,
            graph_degree: np.ndarray | None, cfg: dict[str, Any]
            ) -> dict[str, GPPropertyResult]:
    """对全部性质分别拟合复合核 GP。"""
    return {
        prop: fit_predict_property(prop, samples, coords, graph_degree, cfg)
        for prop in PROPERTIES
    }


def predictions_long_rows(samples: list[ValidSample],
                          results: dict[str, GPPropertyResult]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i, sample in enumerate(samples):
        for prop in PROPERTIES:
            result = results[prop]
            rows.append({
                "sample_id": sample.sample_id,
                "property": prop,
                "observed": round(sample.measurements[prop], 6),
                "pred_mean": round(float(result.pred_mean[i]), 9),
                "pred_var": round(float(result.pred_var[i]), 9),
                "pred_std": round(float(result.pred_std[i]), 9),
                "ci_low_95": round(float(result.ci_low[i]), 9),
                "ci_high_95": round(float(result.ci_high[i]), 9),
                "ci_width_95": round(float(result.ci_high[i] - result.ci_low[i]), 9),
                "prediction_mode": "leave_one_out_composite_kernel_gp",
            })
    return rows
