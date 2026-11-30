"""NumPy 实现的带 L2 正则加权逻辑回归 (IRLS / 加权牛顿法)。

目标函数 (含样本权重 w_i):
  L(w) = -sum_i w_i [ y_i log p_i + (1-y_i) log(1-p_i) ] + 0.5 * lambda * ||w||^2
迭代:
  z = X beta + (y - p) / (p (1-p))
  beta = (X^T W X + lambda I)^-1 X^T W z
截距项不正则; 特征在训练段标准化 (均值/方差随工件持久化)。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config
from .errors import ErrorCode, PipelineError


def build_feature_matrix(
    events: list[dict], feature_columns: list[str]
) -> np.ndarray:
    n = len(events)
    mat = np.empty((n, len(feature_columns)), dtype=float)
    for i, ev in enumerate(events):
        for j, col in enumerate(feature_columns):
            mat[i, j] = float(ev["extra"][col])
    return mat


def _sigmoid(x: np.ndarray) -> np.ndarray:
    out = np.empty_like(x)
    pos = x >= 0
    out[pos] = 1.0 / (1.0 + np.exp(-x[pos]))
    exp_x = np.exp(x[~pos])
    out[~pos] = exp_x / (1.0 + exp_x)
    return out


@dataclass
class LogisticModel:
    beta: np.ndarray
    mean: np.ndarray
    std: np.ndarray
    feature_columns: list[str]
    train_loss: float
    n_iter: int

    def _standardize(self, x: np.ndarray) -> np.ndarray:
        return (x - self.mean) / self.std

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        xs = self._standardize(x)
        return _sigmoid(xs @ self.beta[1:] + self.beta[0])

    def to_artifact(self) -> dict:
        return {
            "beta": self.beta.tolist(),
            "mean": self.mean.tolist(),
            "std": self.std.tolist(),
            "feature_columns": self.feature_columns,
            "train_loss": self.train_loss,
            "n_iter": self.n_iter,
        }

    @classmethod
    def from_artifact(cls, art: dict) -> "LogisticModel":
        return cls(
            beta=np.asarray(art["beta"], dtype=float),
            mean=np.asarray(art["mean"], dtype=float),
            std=np.asarray(art["std"], dtype=float),
            feature_columns=list(art["feature_columns"]),
            train_loss=float(art["train_loss"]),
            n_iter=int(art["n_iter"]),
        )


def fit_logistic(
    x: np.ndarray,
    y: np.ndarray,
    sample_weight: np.ndarray,
    config: Config,
) -> LogisticModel:
    y = np.asarray(y, dtype=float)
    sample_weight = np.asarray(sample_weight, dtype=float)
    if len(np.unique(y)) < 2:
        raise PipelineError(
            ErrorCode.E_BAD_RECORD,
            "训练标签只有单一类别, 无法拟合逻辑回归",
            {"label_values": np.unique(y).tolist()},
        )

    mean = x.mean(axis=0)
    std = x.std(axis=0)
    std[std < 1e-12] = 1.0
    xs = (x - mean) / std
    n, d = xs.shape
    design = np.column_stack([np.ones(n), xs])

    beta = np.zeros(d + 1)
    reg = config.l2_lambda * np.eye(d + 1)
    reg[0, 0] = 0.0  # 不正则截距
    prev_loss = np.inf

    for iteration in range(1, config.irls_max_iter + 1):
        logits = design @ beta
        p = _sigmoid(logits)
        # 加权负对数似然 + L2
        eps = 1e-12
        loss = float(
            -np.sum(
                sample_weight
                * (y * np.log(p + eps) + (1 - y) * np.log(1 - p + eps))
            )
            + 0.5 * config.l2_lambda * np.sum(beta[1:] ** 2)
        )
        hess_diag = np.clip(sample_weight * p * (1 - p), 1e-10, None)
        z = logits + (y - p) / np.clip(p * (1 - p), 1e-10, None)
        hess = design.T @ (design * hess_diag[:, None]) + reg
        grad_rhs = design.T @ (hess_diag * z)
        beta_new = np.linalg.solve(hess, grad_rhs)
        if np.max(np.abs(beta_new - beta)) < config.irls_tol:
            beta = beta_new
            break
        if abs(prev_loss - loss) < config.irls_tol and iteration > 1:
            beta = beta_new
            break
        beta = beta_new
        prev_loss = loss

    final_logits = design @ beta
    final_p = _sigmoid(final_logits)
    train_loss = float(
        -np.sum(
            sample_weight
            * (y * np.log(final_p + 1e-12) + (1 - y) * np.log(1 - final_p + 1e-12))
        )
        + 0.5 * config.l2_lambda * np.sum(beta[1:] ** 2)
    )
    return LogisticModel(
        beta=beta,
        mean=mean,
        std=std,
        feature_columns=list(config.feature_columns),
        train_loss=train_loss,
        n_iter=iteration,
    )


def fit_ctr(
    train_events: list[dict],
    keep_indices: np.ndarray,
    weights: np.ndarray,
    config: Config,
) -> tuple[LogisticModel, np.ndarray, np.ndarray]:
    x_all = build_feature_matrix(train_events, config.feature_columns)
    x_keep = x_all[keep_indices]
    y_keep = np.array([train_events[i]["clicked"] for i in keep_indices], dtype=float)
    # 默认保留 case-control 采样先验 (prior_correction="none"),
    # 原始概率因此系统性失校, 由独立校准集上的 PAV 单调校正;
    # 选择 "intercept" 时才把逆采样率权重用于截距先验补偿。
    fit_weights = (
        weights
        if config.prior_correction == "intercept"
        else np.ones_like(weights)
    )
    model = fit_logistic(x_keep, y_keep, fit_weights, config)
    raw_all = model.predict_proba(x_all)
    return model, raw_all, x_all


def fit_cvr(
    train_events: list[dict], config: Config
) -> tuple[LogisticModel | None, list[dict], dict]:
    """CVR 仅使用有点击且转化观测完整的曝光; 缺失观测单独统计。"""

    clicked = [e for e in train_events if e["clicked"] == 1]
    missing = [e for e in clicked if not e["conv_observed"]]
    usable = [e for e in clicked if e["conv_observed"]]
    positives = sum(1 for e in usable if e["converted"] == 1)
    info = {
        "clicked_samples": len(clicked),
        "missing_conv_observation": len(missing),
        "missing_request_ids": [e["request_id"] for e in missing],
        "usable_samples": len(usable),
        "positive_samples": positives,
        "min_samples_required": config.cvr_min_samples,
        "min_positives_required": config.cvr_min_positives,
    }
    if (
        len(usable) < config.cvr_min_samples
        or positives < config.cvr_min_positives
    ):
        info["skipped"] = True
        info["code"] = ErrorCode.E_CVR_TOO_FEW
        return None, usable, info

    x = build_feature_matrix(usable, config.feature_columns)
    y = np.array([e["converted"] for e in usable], dtype=float)
    w = np.ones(len(usable))
    model = fit_logistic(x, y, w, config)
    info["skipped"] = False
    return model, usable, info
