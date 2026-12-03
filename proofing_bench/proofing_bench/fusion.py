"""两路可靠度估计、归一化权重与加权拼接融合。"""

import numpy as np

from . import config as cfg


def _rescale(values, floor=cfg.RELIABILITY_FLOOR, cap=cfg.RELIABILITY_CAP):
    """基于批次集合最小/最大值的确定性线性映射。"""
    values = np.asarray(values, dtype=np.float64)
    present = ~np.isnan(values)
    if present.sum() == 0:
        return np.full_like(values, np.nan)
    minimum = np.nanmin(values)
    maximum = np.nanmax(values)
    if maximum - minimum < 1e-12:
        mapped = np.full(values.shape, 0.5)
    else:
        mapped = (values - minimum) / (maximum - minimum)
    mapped = floor + mapped * (cap - floor)
    mapped[~present] = np.nan
    return mapped


class Standardizer:
    """带缺失掩码的标准化器：NaN 维度不参与均值/方差计算。"""

    def __init__(self):
        self.mean_ = None
        self.scale_ = None

    def fit(self, matrix):
        matrix = np.asarray(matrix, dtype=np.float64)
        self.mean_ = np.nanmean(matrix, axis=0)
        variance = np.nanvar(matrix, axis=0)
        self.scale_ = np.sqrt(variance)
        self.scale_[self.scale_ < 1e-12] = 1.0
        self.mean_ = np.where(np.isnan(self.mean_), 0.0, self.mean_)
        return self

    def transform(self, matrix):
        return (np.asarray(matrix, dtype=np.float64) - self.mean_) / self.scale_


def _block_compactness(matrix, block_slice):
    """无监督块紧致度：块内样本到最近邻平均距离的倒数。

    紧致度越高，说明该视图通道的几何结构越稳定、噪声维度越少。
    完全不需要真实阶段标签，可直接用于块级融合权重。
    """
    block = np.asarray(matrix, dtype=np.float64)[:, block_slice]
    valid_rows = ~np.all(np.isnan(block), axis=1)
    block = block[valid_rows]
    if len(block) < 2:
        return 1.0
    nearest = []
    for index in range(len(block)):
        distance = np.full(len(block), np.inf)
        for other in range(len(block)):
            if other == index:
                continue
            valid = ~(np.isnan(block[index]) | np.isnan(block[other]))
            if valid.sum() == 0:
                continue
            delta = block[index, valid] - block[other, valid]
            distance[other] = np.sqrt(np.dot(delta, delta) / valid.sum())
        nearest.append(np.min(distance))
    mean_nearest = float(np.mean(nearest))
    if mean_nearest <= 1e-12:
        return 1.0
    return 1.0 / mean_nearest


def _block_weights(standardized, temperature=cfg.BLOCK_WEIGHT_TEMPERATURE):
    """由两路无监督紧致度经 softmax 得到确定性块权重。"""
    texture_compactness = _block_compactness(
        standardized, cfg.TEXTURE_SLICE
    )
    thermal_compactness = _block_compactness(
        standardized, cfg.THERMAL_SLICE
    )
    logits = (
        np.log([texture_compactness, thermal_compactness]) / temperature
    )
    exp_logits = np.exp(logits - logits.max())
    weights = exp_logits / exp_logits.sum()
    return float(weights[0]), float(weights[1]), {
        "texture_compactness": texture_compactness,
        "thermal_compactness": thermal_compactness,
    }


def fuse_channels(channel_records, alignment_records):
    """执行可靠度加权拼接，返回融合矩阵与每批次融合台账。

    参数中的 ``channel_records`` 为纹理/温度通道提取结果列表，
    ``alignment_records`` 为时间戳对齐结果列表。
    """
    batch_count = len(channel_records)
    block_dim = cfg.TEXTURE_BLOCK_DIM + cfg.THERMAL_BLOCK_DIM

    raw_texture = np.array([
        record["texture"]["raw_entropy"] if record["texture"]["raw_entropy"] is not None
        else np.nan
        for record in channel_records
    ])
    raw_thermal = np.array([
        record["thermal"]["raw_gradient"] if record["thermal"]["raw_gradient"] is not None
        else np.nan
        for record in channel_records
    ])
    texture_reliability = _rescale(raw_texture)
    thermal_reliability = _rescale(raw_thermal)

    raw_matrix = np.full((batch_count, block_dim), np.nan)
    ledger = []
    for index, (channels, alignment) in enumerate(
        zip(channel_records, alignment_records)
    ):
        texture = channels["texture"]
        thermal = channels["thermal"]
        texture_ok = not texture["channel_missing"]
        thermal_ok = not thermal["channel_missing"]
        if texture_ok:
            raw_matrix[index, cfg.TEXTURE_SLICE] = texture["vector"]
        if thermal_ok:
            raw_matrix[index, cfg.THERMAL_SLICE] = thermal["vector"]

        tex_rel = (
            float(texture_reliability[index])
            if texture_ok else np.nan
        )
        therm_rel = (
            float(thermal_reliability[index])
            if thermal_ok else np.nan
        )

        available = [value for value in (tex_rel, therm_rel) if not np.isnan(value)]
        if not available:
            texture_weight = np.nan
            thermal_weight = np.nan
        else:
            # 权重温度压缩：可靠度仍然决定相对权重，但向 0.5 收缩，
            # 避免单路视图因归一化权重极端而完全主导统一表示。
            gamma = cfg.RELIABILITY_WEIGHT_GAMMA
            softened = [0.5 + gamma * (value - 0.5) for value in available]
            total = sum(softened)
            weights = [value / total for value in softened]
            if texture_ok and thermal_ok:
                texture_weight, thermal_weight = weights
            elif texture_ok:
                texture_weight, thermal_weight = 1.0, 0.0
            else:
                texture_weight, thermal_weight = 0.0, 1.0

        ledger.append({
            "batch_id": channels["batch_id"],
            "texture_present": texture_ok,
            "thermal_present": thermal_ok,
            "alignable": bool(alignment["aligned"]),
            "align_reason": alignment["reason"],
            "raw_texture_entropy": (
                float(raw_texture[index]) if texture_ok else None
            ),
            "raw_thermal_gradient": (
                float(raw_thermal[index]) if thermal_ok else None
            ),
            "texture_reliability": tex_rel if texture_ok else None,
            "thermal_reliability": therm_rel if thermal_ok else None,
            "texture_weight": (
                float(texture_weight) if texture_ok else None
            ),
            "thermal_weight": (
                float(thermal_weight) if thermal_ok else None
            ),
        })

    standardizer = Standardizer().fit(raw_matrix)
    standardized = standardizer.transform(raw_matrix)
    # 块级融合权重：由两路无监督紧致度推导，维度多但噪声大的纹理块
    # 不会因维度数而在欧氏距离中平方累积主导聚类几何。
    texture_block_weight, thermal_block_weight, block_diagnostics = _block_weights(
        standardized
    )
    block_scaled = standardized.copy()
    block_scaled[:, cfg.TEXTURE_SLICE] *= texture_block_weight
    block_scaled[:, cfg.THERMAL_SLICE] *= thermal_block_weight

    fused = np.full(
        (batch_count, cfg.FUSION_DIM), np.nan, dtype=np.float64
    )
    for index, entry in enumerate(ledger):
        if entry["texture_present"]:
            fused[index, cfg.TEXTURE_SLICE] = (
                block_scaled[index, cfg.TEXTURE_SLICE]
                * entry["texture_weight"]
            )
        if entry["thermal_present"]:
            fused[index, cfg.THERMAL_SLICE] = (
                block_scaled[index, cfg.THERMAL_SLICE]
                * entry["thermal_weight"]
            )
        fused[index, cfg.AVAIL_OFFSET] = float(entry["texture_present"])
        fused[index, cfg.AVAIL_OFFSET + 1] = float(entry["thermal_present"])

    return {
        "fused": fused,
        "raw_matrix": raw_matrix,
        "standardized": standardized,
        "block_scaled": block_scaled,
        "standardizer": standardizer,
        "block_weights": {
            "texture": texture_block_weight,
            "thermal": thermal_block_weight,
            **block_diagnostics,
        },
        "ledger": ledger,
    }
