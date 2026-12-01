"""高斯混合模型（NumPy 实现）。

特性：
- 多起点 k-means++ 初始化，按收敛对数似然择优；
- 对数空间 EM + log-sum-exp，协方差正则化保证正定收敛；
- 在声明的成分数候选区间内按 BIC（主）/AIC 选择成分数；
- 成分按均值向量字典序做规范排序，便于与独立参考实现逐成分对齐。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config
from .rng import derive_seed


def logsumexp(a: np.ndarray, axis: int | None = None, keepdims: bool = False) -> np.ndarray:
    a = np.asarray(a, dtype=float)
    a_max = np.max(a, axis=axis, keepdims=True)
    a_max = np.where(np.isfinite(a_max), a_max, 0.0)
    out = np.log(np.sum(np.exp(a - a_max), axis=axis, keepdims=True)) + a_max
    if not keepdims:
        out = np.squeeze(out, axis=axis)
    return out


def _log_gaussian_pdf(x: np.ndarray, mean: np.ndarray, cov: np.ndarray) -> np.ndarray:
    d = x.shape[1]
    sign, logdet = np.linalg.slogdet(cov)
    if sign <= 0:
        raise ValueError("协方差矩阵非正定，无法计算对数密度")
    lower = np.linalg.cholesky(cov)
    diff = x - mean
    sol = np.linalg.solve(lower, diff.T)
    mahal = np.sum(sol * sol, axis=0)
    return -0.5 * (d * np.log(2.0 * np.pi) + logdet + mahal)


def _kmeans_pp_init(x: np.ndarray, k: int, rng: np.random.Generator):
    n = x.shape[0]
    centers = np.empty((k, x.shape[1]))
    first = int(rng.integers(n))
    centers[0] = x[first]
    closest = np.sum((x - centers[0]) ** 2, axis=1)
    for c in range(1, k):
        probs = closest / closest.sum() if closest.sum() > 0 else np.full(n, 1.0 / n)
        idx = int(rng.choice(n, p=probs))
        centers[c] = x[idx]
        dist = np.sum((x - centers[c]) ** 2, axis=1)
        closest = np.minimum(closest, dist)
    labels = np.argmin(np.linalg.norm(x[:, None, :] - centers[None, :, :], axis=2), axis=1)
    return centers, labels


@dataclass
class GaussianMixture:
    weights: np.ndarray      # (k,)
    means: np.ndarray        # (k, d)
    covariances: np.ndarray  # (k, d, d)
    reg_covar: float
    n_iter: int
    log_likelihood: float

    def log_component_prob(self, x: np.ndarray) -> np.ndarray:
        """每个样本对每个成分的对数联合密度 log(pi_k * N)。"""
        k = self.means.shape[0]
        out = np.empty((x.shape[0], k))
        for c in range(k):
            out[:, c] = np.log(self.weights[c]) + _log_gaussian_pdf(
                x, self.means[c], self.covariances[c])
        return out

    def log_resp(self, x: np.ndarray) -> np.ndarray:
        log_joint = self.log_component_prob(x)
        norm = logsumexp(log_joint, axis=1, keepdims=True)
        return log_joint - norm

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        proba = np.exp(self.log_resp(x))
        # 显式归一，保证按浮点容差求和为 1。
        proba = proba / proba.sum(axis=1, keepdims=True)
        return proba

    def predict(self, x: np.ndarray) -> np.ndarray:
        return np.argmax(self.predict_proba(x), axis=1)

    def canonical_order(self) -> "GaussianMixture":
        order = np.lexsort([self.means[:, j] for j in reversed(range(self.means.shape[1]))])
        return GaussianMixture(
            weights=self.weights[order],
            means=self.means[order],
            covariances=self.covariances[order],
            reg_covar=self.reg_covar,
            n_iter=self.n_iter,
            log_likelihood=self.log_likelihood,
        )

    def to_dict(self) -> dict:
        return {
            "weights": self.weights.tolist(),
            "means": self.means.tolist(),
            "covariances": self.covariances.tolist(),
            "reg_covar": self.reg_covar,
            "n_iter": int(self.n_iter),
            "log_likelihood": float(self.log_likelihood),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "GaussianMixture":
        return cls(
            weights=np.asarray(data["weights"], dtype=float),
            means=np.asarray(data["means"], dtype=float),
            covariances=np.asarray(data["covariances"], dtype=float),
            reg_covar=float(data["reg_covar"]),
            n_iter=int(data["n_iter"]),
            log_likelihood=float(data["log_likelihood"]),
        )


def _fit_single(x: np.ndarray, k: int, reg_covar: float, max_iter: int,
                tol: float, rng: np.random.Generator) -> GaussianMixture:
    n, d = x.shape
    centers, labels = _kmeans_pp_init(x, k, rng)
    global_cov = np.cov(x, rowvar=False)
    if global_cov.ndim == 0:
        global_cov = np.array([[float(global_cov)]])
    means = centers.copy()
    covariances = np.stack([
        global_cov + reg_covar * np.eye(d) for _ in range(k)
    ])
    weights = np.full(k, 1.0 / k)

    prev_ll = -np.inf
    n_iter = 0
    for n_iter in range(1, max_iter + 1):
        # E 步。
        log_joint = np.empty((n, k))
        for c in range(k):
            log_joint[:, c] = np.log(weights[c]) + _log_gaussian_pdf(
                x, means[c], covariances[c])
        ll_per_sample = logsumexp(log_joint, axis=1)
        log_resp = log_joint - ll_per_sample[:, None]
        resp = np.exp(log_resp)
        total_ll = float(ll_per_sample.sum())

        # M 步。
        nk = resp.sum(axis=0) + 1e-300
        weights = nk / n
        means = (resp.T @ x) / nk[:, None]
        for c in range(k):
            diff = x - means[c]
            cov = (resp[:, c][:, None] * diff).T @ diff / nk[c]
            covariances[c] = cov + reg_covar * np.eye(d)

        if abs(total_ll - prev_ll) < tol:
            break
        prev_ll = total_ll

    return GaussianMixture(
        weights=weights, means=means, covariances=covariances,
        reg_covar=reg_covar, n_iter=n_iter, log_likelihood=total_ll,
    )


def fit_gmm(x: np.ndarray, k: int, cfg: Config, master_seed: int) -> GaussianMixture:
    g = cfg.get("gmm")
    reg_covar = float(g["reg_covar"])
    max_iter = int(g["max_iter"])
    tol = float(g["tol"])
    n_init = int(g["n_init"])
    best: GaussianMixture | None = None
    for init in range(n_init):
        rng = np.random.default_rng(derive_seed(master_seed, "gmm_init", k, init))
        candidate = _fit_single(x, k, reg_covar, max_iter, tol, rng)
        if best is None or candidate.log_likelihood > best.log_likelihood:
            best = candidate
    assert best is not None
    return best.canonical_order()


def information_criteria(model: GaussianMixture, x: np.ndarray) -> tuple[float, float]:
    n, d = x.shape
    k = model.means.shape[0]
    # 自由参数：权重 (k-1) + 均值 k*d + 协方差 k*d*(d+1)/2。
    n_params = (k - 1) + k * d + k * d * (d + 1) // 2
    ll = model.log_likelihood
    bic = n_params * np.log(n) - 2.0 * ll
    aic = 2.0 * n_params - 2.0 * ll
    return float(bic), float(aic)


@dataclass
class ComponentSelection:
    curve: list[dict]
    selected_k: int
    criterion: str
    models: dict[int, GaussianMixture]


def select_components(x: np.ndarray, cfg: Config, master_seed: int,
                      criterion: str = "bic") -> ComponentSelection:
    g = cfg.get("gmm")
    curve: list[dict] = []
    models: dict[int, GaussianMixture] = {}
    for k in range(int(g["k_min"]), int(g["k_max"]) + 1):
        model = fit_gmm(x, k, cfg, master_seed)
        bic, aic = information_criteria(model, x)
        models[k] = model
        curve.append({
            "k": k,
            "bic": bic,
            "aic": aic,
            "log_likelihood": model.log_likelihood,
            "n_iter": model.n_iter,
        })
    values = np.asarray([row[criterion] for row in curve], dtype=float)
    selected_k = int(curve[int(np.argmin(values))]["k"])
    return ComponentSelection(
        curve=curve, selected_k=selected_k,
        criterion=criterion, models=models,
    )
