"""纹理—波段受限两两交叉组合。

规则：交叉只允许“纹理/颜色编码特征 × 多光谱波段”成对，
纹理之间、波段之间一律不允许组合。每个候选用单层决策树桩
（以训练样本权重加权）计算基尼增益，再做相关性去重，
保留增益最高的前 K 个，并记录每个组合的增益与淘汰依据。
"""

import numpy as np

from . import config
from .errors import E2001_CROSS_REJECTED, ErrorLog
from .table import Table


def _weighted_gini_gain(x, y, sample_weight):
    """一维单层树桩的最大加权基尼增益（numpy 实现，不依赖额外模型）。"""
    order = np.argsort(x)
    x_sorted = x[order]
    y_sorted = y[order]
    w_sorted = sample_weight[order]
    n = len(x)

    total_w = w_sorted.sum()
    classes = np.arange(config.N_CLASSES)

    def gini(counts_w):
        total = counts_w.sum()
        if total <= 0:
            return 0.0
        p = counts_w / total
        return float(1.0 - np.sum(p * p))

    full_counts = np.array([
        w_sorted[y_sorted == k].sum() for k in classes
    ])
    base_gini = gini(full_counts)

    left_counts = np.zeros(config.N_CLASSES)
    best_gain = 0.0
    left_w = 0.0
    for i in range(n - 1):
        left_counts[y_sorted[i]] += w_sorted[i]
        left_w += w_sorted[i]
        if x_sorted[i + 1] <= x_sorted[i] + 1e-12:
            continue
        right_counts = full_counts - left_counts
        right_w = total_w - left_w
        gain = base_gini - (
            left_w / total_w * gini(left_counts)
            + right_w / total_w * gini(right_counts)
        )
        if gain > best_gain:
            best_gain = gain
    return float(best_gain)


def build_cross_features(encoded_train: Table, sample_weight, error_log: ErrorLog):
    """拟合交叉特征筛选，返回 CrossSelector。"""
    texture_z_cols = [c for c in encoded_train.columns if c.endswith("__z")]
    band_cols = list(config.BAND_COLS)
    y = encoded_train.col(config.LABEL_COL).astype(int)

    candidates = []
    matrices = {}
    for t_col in texture_z_cols:
        for b_col in band_cols:
            name = f"x::{t_col}*{b_col}"
            values = encoded_train.col(t_col) * encoded_train.col(b_col)
            gain = _weighted_gini_gain(values, y, sample_weight)
            candidates.append(
                {"name": name, "texture": t_col, "band": b_col, "gain": gain}
            )
            matrices[name] = values

    candidates.sort(key=lambda c: c["gain"], reverse=True)

    selected = []
    selected_matrices = []
    for cand in candidates:
        name = cand["name"]
        reason = None
        if cand["gain"] <= 0.0:
            reason = "增益非正，无区分度"
        elif len(selected) >= config.CROSS_TOP_K:
            reason = f"已达保留上限 TOP_K={config.CROSS_TOP_K}"
        else:
            values = matrices[name]
            dup = False
            for kept_values in selected_matrices:
                if np.std(values) < 1e-12 or np.std(kept_values) < 1e-12:
                    corr = 0.0
                else:
                    corr = float(np.corrcoef(values, kept_values)[0, 1])
                if abs(corr) >= config.CROSS_CORR_LIMIT:
                    reason = f"与已保留组合相关系数 {corr:.3f} 超过 {config.CROSS_CORR_LIMIT}"
                    dup = True
                    break
            if not dup:
                selected.append(name)
                selected_matrices.append(values)
                continue
        error_log.add(
            E2001_CROSS_REJECTED,
            "cross",
            f"{name} 被淘汰：{reason}（增益={cand['gain']:.6f}）",
        )
        cand["rejected_reason"] = reason

    for cand in candidates:
        cand.setdefault("rejected_reason", "" if cand["name"] in selected else "未入选")

    return CrossSelector(selected, candidates, texture_z_cols, band_cols)


class CrossSelector:
    """保存保留清单，并对新数据生成同样的交叉列。"""

    def __init__(self, selected, candidates, texture_z_cols, band_cols):
        self.selected = selected
        self.candidates = candidates
        self.texture_z_cols = texture_z_cols
        self.band_cols = band_cols

    def add_columns(self, encoded: Table):
        for name in self.selected:
            t_col, b_col = name.replace("x::", "").split("*")
            encoded.set_col(
                name,
                encoded.col(t_col) * encoded.col(b_col),
            )
        return encoded

    def retention_record(self):
        return {
            "rule": "仅允许纹理/颜色特征与多光谱波段成对，纹理间与波段间禁止组合",
            "top_k": config.CROSS_TOP_K,
            "corr_limit": config.CROSS_CORR_LIMIT,
            "retained": self.selected,
            "candidates": self.candidates,
        }
