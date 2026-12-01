"""代价加权梯度提升树训练。

样本权重由代价矩阵按真实类别推导：某类被误判的平均代价越高，
该类样本权重越大，从而让高代价误判方向在 GBT 损失中被优先抑制。
scikit-learn 的 GradientBoostingClassifier 通过 sample_weight
接收逐样本权重（其本身不支持 class_weight 参数）。
"""

import pickle

import numpy as np
from sklearn.ensemble import GradientBoostingClassifier

from . import config


def class_weights_from_cost(cost_matrix):
    """按各类“非对角误判代价均值”推导类别权重，并归一化到均值 1。"""
    weights = np.zeros(config.N_CLASSES)
    for k in range(config.N_CLASSES):
        off_diag = np.delete(cost_matrix[k], k)
        weights[k] = float(off_diag.mean())
    weights = weights / weights.mean()
    return weights


def sample_weights(labels, class_weights):
    return class_weights[labels.astype(int)]


def train_gbt(x_train, y_train, sw_train, cost_matrix):
    """固定参数训练 GBT，返回 (模型, 训练配置 dict)。"""
    class_weights = class_weights_from_cost(cost_matrix)
    model = GradientBoostingClassifier(**config.GBT_PARAMS)
    model.fit(x_train, y_train, sample_weight=sw_train)
    cfg = {
        "estimator": "GradientBoostingClassifier",
        "params": dict(config.GBT_PARAMS),
        "cost_matrix": cost_matrix.tolist(),
        "class_order": list(config.CLASSES),
        "class_weights": class_weights.tolist(),
        "weight_rule": "类别权重=该类非对角误判代价均值，归一化到全局均值1",
        "n_train": int(len(y_train)),
    }
    return model, cfg, class_weights


def save_model_bundle(path, bundle):
    """模型包用 pickle 持久化，包含模型与配套编码器/选择器。"""
    with open(path, "wb") as handle:
        pickle.dump(bundle, handle)


def load_model_bundle(path):
    with open(path, "rb") as handle:
        return pickle.load(handle)
