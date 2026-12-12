"""可达性判级模型：逻辑回归 + 温度缩放校准。"""
from __future__ import annotations

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .detect import FEATURES


def _expit(x):
    return 1.0 / (1.0 + np.exp(-x))


def train_model(df, seed=0):
    """训练判级模型并在检查点级留出划分上做温度缩放，返回 (model, temperature)。

    温度在检查点聚合特征 + 软标签（检查点内标签均值）上拟合，
    与最终逐检查点预测的输入形态一致，避免行级/检查点级噪声差异导致失准。
    温度为单参数，直接使用全部训练检查点拟合。
    """
    X = df[FEATURES].to_numpy()
    y = df["label"].to_numpy()
    model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000))
    model.fit(X, y)
    if "checkpoint_id" not in df.columns:
        return model, 1.0
    g = df.groupby("checkpoint_id")
    Xv = g[FEATURES].mean().to_numpy()
    yv = g["label"].mean().to_numpy()
    if len(Xv) < 10 or yv.min() == yv.max():
        return model, 1.0
    logits = model.decision_function(Xv)
    best_t, best_loss = 1.0, np.inf
    for t in np.linspace(0.4, 3.0, 40):
        p = np.clip(_expit(logits / t), 1e-6, 1 - 1e-6)
        loss = -np.mean(yv * np.log(p) + (1 - yv) * np.log(1 - p))
        if loss < best_loss:
            best_loss, best_t = loss, t
    return model, float(best_t)


def predict_proba(model, temperature, X):
    return _expit(model.decision_function(X) / temperature)
