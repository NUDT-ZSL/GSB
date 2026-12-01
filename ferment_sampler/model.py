"""品质等级概率模型与不确定性分量（仅依赖 NumPy）。"""

import numpy as np

from .config import Config


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=1, keepdims=True)


class SoftmaxClassifier:
    """带 L2 正则、固定迭代次数的多项逻辑回归（梯度下降）。"""

    def __init__(self, config: Config):
        self.config = config
        self.weights: np.ndarray | None = None
        self.classes: np.ndarray | None = None

    def fit(self, x: np.ndarray, y: np.ndarray) -> "SoftmaxClassifier":
        classes = np.unique(y)
        self.classes = classes
        n_samples, n_features = x.shape
        n_classes = len(classes)
        design = np.column_stack([x, np.ones(n_samples)])
        one_hot = np.zeros((n_samples, n_classes))
        one_hot[np.arange(n_samples), np.searchsorted(classes, y)] = 1.0
        weights = np.zeros((n_features + 1, n_classes))

        for _ in range(self.config.gd_iterations):
            probs = _softmax(design @ weights)
            gradient = design.T @ (probs - one_hot) / n_samples
            gradient[:-1] += self.config.l2_penalty * weights[:-1]
            weights -= self.config.gd_learning_rate * gradient
        self.weights = weights
        return self

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        if self.weights is None or self.classes is None:
            raise RuntimeError("模型尚未训练")
        design = np.column_stack([x, np.ones(x.shape[0])])
        return _softmax(design @ self.weights)

    def predict(self, x: np.ndarray) -> np.ndarray:
        probs = self.predict_proba(x)
        return self.classes[np.argmax(probs, axis=1)]

    def score(self, x: np.ndarray, y: np.ndarray) -> float:
        return float(np.mean(self.predict(x) == y))


def stratified_folds(y: np.ndarray, n_folds: int, seed: int) -> list[np.ndarray]:
    """按批次等级分层切分，返回各折的验证集索引（划分由种子确定）。"""
    rng = np.random.default_rng(seed)
    fold_assign = np.empty(len(y), dtype=int)
    for cls in np.unique(y):
        idx = np.where(y == cls)[0]
        shuffled = rng.permutation(idx)
        fold_assign[shuffled] = np.arange(len(shuffled)) % n_folds
    return [np.where(fold_assign == fold)[0] for fold in range(n_folds)]


def normalized_entropy(probs: np.ndarray) -> np.ndarray:
    """以 log(K) 归一化到 [0,1] 的预测分布信息熵。"""
    n_classes = probs.shape[1]
    entropy = -(probs * np.log(np.clip(probs, 1e-12, 1.0))).sum(axis=1)
    return entropy / np.log(n_classes)


def average_total_variation(fold_probs: np.ndarray) -> np.ndarray:
    """各折预测分布之间的平均总变差距离。

    ``fold_probs`` 形状为 (n_folds, n_samples, n_classes)，
    TVD(p,q)=0.5*sum_k|p_k-q_k|，对折对取平均，取值落在 [0,1]。
    """
    n_folds = fold_probs.shape[0]
    scores = np.zeros(fold_probs.shape[1])
    pair_count = 0
    for a in range(n_folds):
        for b in range(a + 1, n_folds):
            scores += 0.5 * np.abs(fold_probs[a] - fold_probs[b]).sum(axis=1)
            pair_count += 1
    return scores / pair_count


def composite_score(entropy: np.ndarray, disagreement: np.ndarray,
                    config: Config) -> np.ndarray:
    """归一化熵与折间分歧按可配置权重合成查询分数。"""
    total = config.entropy_weight + config.disagreement_weight
    return (config.entropy_weight * entropy
            + config.disagreement_weight * disagreement) / total
