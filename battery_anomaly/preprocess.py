"""稳健标准化、近零方差回退与低相关冗余剔除。

固定回退规则（按 config.FEATURE_NAMES 的固定顺序执行，保证输出稳定）：
1. RobustScaler 使用中位数与四分位距（IQR）；
2. 某特征 IQR 接近零（<= NEAR_ZERO_IQR）时，缩放值整体置 0，并记录 near_zero_variance；
3. 在标准化矩阵上按固定顺序扫描特征对，|Pearson 相关| > CORR_THRESHOLD 时
   剔除名称排序中靠后的特征（保留先出现者），结果顺序保持原始特征顺序。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import config


@dataclass
class PreprocessResult:
    matrix: np.ndarray
    kept_features: list[str]
    medians: dict[str, float]
    iqrs: dict[str, float]
    near_zero: list[str]
    dropped_pairs: list[dict] = field(default_factory=list)

    def to_records(self) -> list[dict]:
        return [
            {"feature": name,
             "median": self.medians[name],
             "iqr": self.iqrs[name],
             "near_zero_variance": int(name in self.near_zero),
             "kept": int(name in self.kept_features),
             "kept_order": (self.kept_features.index(name) + 1
                            if name in self.kept_features else 0)}
            for name in config.FEATURE_NAMES
        ]


def robust_standardize(frame: pd.DataFrame) -> tuple[np.ndarray, dict[str, float],
                                                      dict[str, float], list[str]]:
    n = frame.shape[0]
    scaled = np.zeros((n, len(config.FEATURE_NAMES)), dtype=np.float64)
    medians, iqrs, near_zero = {}, {}, []
    for j, name in enumerate(config.FEATURE_NAMES):
        col = frame[name].to_numpy(dtype=np.float64)
        median = float(np.median(col))
        q1, q3 = np.quantile(col, [0.25, 0.75])
        iqr = float(q3 - q1)
        medians[name] = median
        iqrs[name] = iqr
        if iqr <= config.NEAR_ZERO_IQR:
            near_zero.append(name)
            scaled[:, j] = 0.0
        else:
            scaled[:, j] = (col - median) / iqr
    return scaled, medians, iqrs, near_zero


def remove_redundant(scaled: np.ndarray) -> tuple[list[str], list[dict]]:
    names = list(config.FEATURE_NAMES)
    kept = list(names)
    dropped: list[dict] = []
    for i, name_i in enumerate(names):
        if name_i not in kept:
            continue
        for name_j in names[i + 1:]:
            if name_j not in kept:
                continue
            xi, xj = scaled[:, i], scaled[:, names.index(name_j)]
            if np.std(xi) <= config.NEAR_ZERO_IQR or np.std(xj) <= config.NEAR_ZERO_IQR:
                corr = 0.0
            else:
                corr = float(np.corrcoef(xi, xj)[0, 1])
            if abs(corr) > config.CORR_THRESHOLD:
                kept.remove(name_j)
                dropped.append({"kept_feature": name_i, "dropped_feature": name_j,
                                "abs_corr": abs(corr)})
    return kept, dropped


def fit_transform(frame: pd.DataFrame) -> tuple[np.ndarray, PreprocessResult]:
    scaled, medians, iqrs, near_zero = robust_standardize(frame)
    kept, dropped_pairs = remove_redundant(scaled)
    idx = [config.FEATURE_NAMES.index(name) for name in kept]
    matrix = scaled[:, idx]
    result = PreprocessResult(
        matrix=matrix, kept_features=kept, medians=medians, iqrs=iqrs,
        near_zero=near_zero, dropped_pairs=dropped_pairs,
    )
    return matrix, result
