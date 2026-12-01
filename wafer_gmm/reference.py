"""独立高斯混合参考计算器。

与主实现 (gmm.py) 物理隔离：不导入其任何拟合函数，内部以逐样本显式循环
重新实现初始化、EM、对数高斯密度与信息准则，仅共享同一套确定性种子
派生规则与规范成分排序，从而可以对同一批特征做真正的独立复核。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config
from .gmm import _log_gaussian_pdf
from .rng import derive_seed


def _ref_logsumexp(values: list[float]) -> float:
    m = max(values)
    if not np.isfinite(m):
        m = 0.0
    s = 0.0
    for v in values:
        s += np.exp(v - m)
    return m + np.log(s)


def _ref_log_pdf(x_row: np.ndarray, mean: np.ndarray, cov: np.ndarray) -> float:
    d = x_row.shape[0]
    sign, logdet = np.linalg.slogdet(cov)
    if sign <= 0:
        raise ValueError("参考实现遇到非正定协方差")
    lower = np.linalg.cholesky(cov)
    diff = (x_row - mean).reshape(-1, 1)
    sol = np.linalg.solve(lower, diff)
    mahal = float(np.sum(sol * sol))
    return -0.5 * (d * np.log(2.0 * np.pi) + logdet + mahal)


def _ref_kmeans_pp(x: np.ndarray, k: int, rng: np.random.Generator):
    n = x.shape[0]
    centers = np.zeros((k, x.shape[1]))
    centers[0] = x[int(rng.integers(n))]
    closest = np.array([np.sum((x[i] - centers[0]) ** 2) for i in range(n)])
    for c in range(1, k):
        total = closest.sum()
        probs = closest / total if total > 0 else np.full(n, 1.0 / n)
        idx = int(rng.choice(n, p=probs))
        centers[c] = x[idx]
        for i in range(n):
            d2 = np.sum((x[i] - centers[c]) ** 2)
            if d2 < closest[i]:
                closest[i] = d2
    labels = np.zeros(n, dtype=int)
    for i in range(n):
        best_c, best_d = 0, np.inf
        for c in range(k):
            d2 = np.sum((x[i] - centers[c]) ** 2)
            if d2 < best_d:
                best_d, best_c = d2, c
        labels[i] = best_c
    return centers, labels


@dataclass
class RefGMM:
    weights: np.ndarray
    means: np.ndarray
    covariances: np.ndarray
    n_iter: int
    log_likelihood: float

    def log_resp(self, x: np.ndarray) -> np.ndarray:
        n, k = x.shape[0], self.means.shape[0]
        out = np.zeros((n, k))
        for i in range(n):
            logs = []
            for c in range(k):
                logs.append(np.log(self.weights[c])
                            + _ref_log_pdf(x[i], self.means[c], self.covariances[c]))
            norm = _ref_logsumexp(logs)
            for c in range(k):
                out[i, c] = logs[c] - norm
        return out

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        proba = np.exp(self.log_resp(x))
        for i in range(proba.shape[0]):
            proba[i] /= proba[i].sum()
        return proba


def _fit_ref_single(x: np.ndarray, k: int, reg_covar: float,
                    max_iter: int, tol: float, rng: np.random.Generator) -> RefGMM:
    n, d = x.shape
    centers, _ = _ref_kmeans_pp(x, k, rng)
    means = centers.copy()
    global_cov = np.cov(x, rowvar=False)
    if global_cov.ndim == 0:
        global_cov = np.array([[float(global_cov)]])
    covariances = np.stack([global_cov + reg_covar * np.eye(d) for _ in range(k)])
    weights = np.full(k, 1.0 / k)
    prev_ll, total_ll, n_iter = -np.inf, -np.inf, 0

    for n_iter in range(1, max_iter + 1):
        # E 步：逐样本、逐成分显式计算。
        resp = np.zeros((n, k))
        ll_sum = 0.0
        for i in range(n):
            logs = [
                np.log(weights[c]) + _ref_log_pdf(x[i], means[c], covariances[c])
                for c in range(k)
            ]
            norm = _ref_logsumexp(logs)
            ll_sum += norm
            for c in range(k):
                resp[i, c] = np.exp(logs[c] - norm)
        total_ll = ll_sum

        # M 步。
        nk = resp.sum(axis=0) + 1e-300
        weights = nk / n
        for c in range(k):
            new_mean = np.zeros(d)
            for i in range(n):
                new_mean += resp[i, c] * x[i]
            means[c] = new_mean / nk[c]
            cov = np.zeros((d, d))
            for i in range(n):
                diff = (x[i] - means[c]).reshape(-1, 1)
                cov += resp[i, c] * (diff @ diff.T)
            covariances[c] = cov / nk[c] + reg_covar * np.eye(d)

        if abs(total_ll - prev_ll) < tol:
            break
        prev_ll = total_ll
    return RefGMM(weights=weights, means=means, covariances=covariances,
                  n_iter=n_iter, log_likelihood=total_ll)


def _canonical_order(model: RefGMM) -> RefGMM:
    order = np.lexsort([model.means[:, j]
                        for j in reversed(range(model.means.shape[1]))])
    return RefGMM(
        weights=model.weights[order],
        means=model.means[order],
        covariances=model.covariances[order],
        n_iter=model.n_iter,
        log_likelihood=model.log_likelihood,
    )


def fit_reference_gmm(x: np.ndarray, k: int, cfg: Config,
                      master_seed: int) -> RefGMM:
    g = cfg.get("gmm")
    n_init = int(g["n_init"])
    best: RefGMM | None = None
    for init in range(n_init):
        rng = np.random.default_rng(derive_seed(master_seed, "gmm_init", k, init))
        cand = _fit_ref_single(
            x, k, float(g["reg_covar"]),
            int(g["max_iter"]), float(g["tol"]), rng,
        )
        if best is None or cand.log_likelihood > best.log_likelihood:
            best = cand
    assert best is not None
    return _canonical_order(best)


def reference_bic(model: RefGMM, x: np.ndarray) -> float:
    n, d = x.shape
    k = model.means.shape[0]
    n_params = (k - 1) + k * d + k * d * (d + 1) // 2
    return float(n_params * np.log(n) - 2.0 * model.log_likelihood)


def reference_select_k(x: np.ndarray, cfg: Config, master_seed: int,
                       criterion: str = "bic") -> dict:
    g = cfg.get("gmm")
    curve = []
    models: dict[int, RefGMM] = {}
    for k in range(int(g["k_min"]), int(g["k_max"]) + 1):
        model = fit_reference_gmm(x, k, cfg, master_seed)
        bic = reference_bic(model, x)
        models[k] = model
        curve.append({"k": k, criterion: bic, "log_likelihood": model.log_likelihood})
    values = np.asarray([row[criterion] for row in curve])
    selected = int(curve[int(np.argmin(values))]["k"])
    return {"curve": curve, "selected_k": selected, "models": models}


@dataclass
class Mismatch:
    wafer_index: int
    wafer_id: str
    dimension: str
    detail: str


def _first_array_mismatch(a: np.ndarray, b: np.ndarray, tol: float,
                          dimension: str) -> str | None:
    if a.shape != b.shape:
        return f"{dimension}: 形状不一致 {a.shape} vs {b.shape}"
    flat_a, flat_b = np.asarray(a).reshape(-1), np.asarray(b).reshape(-1)
    for idx in range(flat_a.shape[0]):
        if abs(float(flat_a[idx]) - float(flat_b[idx])) > tol:
            return (f"{dimension}: 扁平索引 {idx} 处 |主实现={flat_a[idx]:.12g} "
                    f"参考={flat_b[idx]:.12g}| 超容差 {tol:g}")
    return None


def cross_check(main_model, x: np.ndarray, wafer_ids: list[str],
                cfg: Config, master_seed: int,
                tol: float = 1e-7) -> dict:
    """逐片复核成分参数与归属后验，返回首个不一致位置及总体结论。"""
    k = main_model.means.shape[0]
    ref_model = fit_reference_gmm(x, k, cfg, master_seed)
    mismatches: list[Mismatch] = []

    parameter_checks = [
        ("weights", main_model.weights, ref_model.weights),
        ("means", main_model.means, ref_model.means),
        ("covariances", main_model.covariances, ref_model.covariances),
    ]
    for dimension, a, b in parameter_checks:
        detail = _first_array_mismatch(np.asarray(a), np.asarray(b), tol, dimension)
        if detail is not None:
            mismatches.append(Mismatch(-1, "<component-params>", dimension, detail))
            break

    main_proba = main_model.predict_proba(x)
    ref_proba = ref_model.predict_proba(x)
    first_wafer_mismatch: Mismatch | None = None
    for i in range(x.shape[0]):
        detail = _first_array_mismatch(main_proba[i], ref_proba[i], tol, "posterior")
        if detail is not None:
            first_wafer_mismatch = Mismatch(i, wafer_ids[i], "posterior", detail)
            mismatches.append(first_wafer_mismatch)
            break

    main_assign = np.argmax(main_proba, axis=1)
    ref_assign = np.argmax(ref_proba, axis=1)
    if first_wafer_mismatch is None and not np.array_equal(main_assign, ref_assign):
        idx = int(np.argmax(main_assign != ref_assign))
        mismatches.append(Mismatch(
            idx, wafer_ids[idx], "assignment",
            f"主实现成分 {main_assign[idx]} vs 参考成分 {ref_assign[idx]}",
        ))

    return {
        "consistent": len(mismatches) == 0,
        "tolerance": tol,
        "mismatches": [m.__dict__ for m in mismatches],
        "main_log_likelihood": float(main_model.log_likelihood),
        "reference_log_likelihood": float(ref_model.log_likelihood),
        "ref_model": ref_model,
    }


def make_synthetic_wafers(center_vectors: dict[str, np.ndarray],
                          transition_pair: tuple[str, str],
                          cfg: Config, master_seed: int,
                          n_repeat: int = 6,
                          covariances: dict[str, np.ndarray] | None = None) -> dict:
    """人工构造单一模式晶圆与过渡模式晶圆（标准化特征空间）。

    单一晶圆围绕各成分中心加小幅噪声；过渡晶圆放置在两成分高斯的等对数
    密度边界（决策边界）附近，使两个成分的后验接近、后验差距小，专门用于
    复核过渡形态判定逻辑。若未提供协方差则退化为连线中点。
    """
    rng = np.random.default_rng(derive_seed(master_seed, "synthetic_reference"))
    rows, labels, kinds = [], [], []
    for label, center in center_vectors.items():
        for r in range(n_repeat):
            rows.append(center + rng.normal(0.0, 0.1, size=center.shape))
            labels.append(f"SYN-{label}-{r}")
            kinds.append("single")
    a, b = transition_pair
    center_a, center_b = center_vectors[a], center_vectors[b]
    if covariances is not None and a in covariances and b in covariances:
        boundary_alpha = _equal_density_alpha(
            center_a, center_b, covariances[a], covariances[b])
    else:
        boundary_alpha = 0.5
    for r in range(n_repeat):
        boundary = center_a + boundary_alpha * (center_b - center_a)
        rows.append(boundary + rng.normal(0.0, 0.03, size=center_a.shape))
        labels.append(f"SYN-TRANSITION({a}+{b})-boundary-{r}")
        kinds.append("transition")
    return {"x": np.vstack(rows), "labels": labels, "kinds": kinds}


def _equal_density_alpha(mean_a: np.ndarray, mean_b: np.ndarray,
                         cov_a: np.ndarray, cov_b: np.ndarray) -> float:
    """在两中心连线上搜索等对数密度点的凸组合系数 alpha。"""
    alphas = np.linspace(0.0, 1.0, 4001)
    best_alpha, best_diff = 0.5, np.inf
    for alpha in alphas:
        point = mean_a + alpha * (mean_b - mean_a)
        log_a = _log_gaussian_pdf(point.reshape(1, -1), mean_a, cov_a)[0]
        log_b = _log_gaussian_pdf(point.reshape(1, -1), mean_b, cov_b)[0]
        diff = abs(float(log_a) - float(log_b))
        if diff < best_diff:
            best_diff, best_alpha = diff, alpha
    return float(best_alpha)


def softest_boundary_pair(model) -> tuple[int, int]:
    """返回等密边界上两成分后验差距最小的成分对。"""
    k = model.means.shape[0]
    if k < 2:
        raise ValueError("至少需要两个成分才能构造边界过渡晶圆")
    best_pair, best_gap = (0, 1), np.inf
    for i in range(k):
        for j in range(i + 1, k):
            alpha = _equal_density_alpha(
                model.means[i], model.means[j],
                model.covariances[i], model.covariances[j])
            point = (model.means[i]
                     + alpha * (model.means[j] - model.means[i])).reshape(1, -1)
            proba = model.predict_proba(point)[0]
            ordered = np.sort(proba)
            gap = float(ordered[-1] - ordered[-2])
            if gap < best_gap:
                best_gap, best_pair = gap, (i, j)
    return best_pair
