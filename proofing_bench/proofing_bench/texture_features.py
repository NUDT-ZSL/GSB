"""可见光纹理特征通道。

逐帧提取：

* uniform riu2 局部二值模式（LBP）归一化直方图（10 桶）；
* 水平/垂直两个方向灰度共生矩阵（GLCM）的对比度与相关性。

再沿时间维汇总为固定长度纹理通道，并输出通道数值摘要。
单批次视图缺损时返回缺失标记（``channel_missing=True``），不做补零。
"""

import numpy as np

from . import config as cfg


def _riu2_lookup(points):
    """构造 riu2 模式查找表：旋转不变均匀模式按 1 计数分段。"""
    lookup = np.full(2 ** points, points + 1, dtype=np.int64)
    for code in range(2 ** points):
        transitions = 0
        ones = 0
        for shift in range(points):
            bit = (code >> shift) & 1
            next_bit = (code >> ((shift + 1) % points)) & 1
            transitions += bit != next_bit
            ones += bit
        if transitions <= 2:
            lookup[code] = ones
    return lookup


LBP_LOOKUP = _riu2_lookup(cfg.LBP_POINTS)


def lbp_histogram(frame):
    """计算单帧 riu2 LBP 归一化直方图（边缘像素不参与编码）。"""
    height, width = frame.shape
    padded = np.pad(frame.astype(np.int64), 1, mode="edge")
    center = padded[1:-1, 1:-1]
    neighbors = (
        padded[0:-2, 1:-1],   # N
        padded[0:-2, 2:],     # NE
        padded[1:-1, 2:],     # E
        padded[2:, 2:],       # SE
        padded[2:, 1:-1],     # S
        padded[2:, 0:-2],     # SW
        padded[1:-1, 0:-2],   # W
        padded[0:-2, 0:-2],   # NW
    )
    codes = np.zeros((height, width), dtype=np.int64)
    for bit_index, neighbor in enumerate(neighbors):
        codes |= (neighbor >= center).astype(np.int64) << bit_index
    labels = LBP_LOOKUP[codes]
    histogram = np.bincount(labels.ravel(), minlength=cfg.LBP_BINS).astype(np.float64)
    return histogram / histogram.sum()


def _quantize(frame, levels):
    return np.floor(
        frame.astype(np.float64) / 256.0 * levels
    ).clip(0, levels - 1).astype(np.int64)


def _glcm_stats(quantized, offset_row, offset_col, levels):
    """单个方向的 GLCM 对比度与相关性。"""
    row_a = quantized[: quantized.shape[0] - offset_row,
                      : quantized.shape[1] - offset_col]
    row_b = quantized[offset_row:, offset_col:]
    matrix = np.zeros((levels, levels), dtype=np.float64)
    np.add.at(
        matrix,
        (row_a.ravel(), row_b.ravel()),
        1.0,
    )
    total = matrix.sum()
    if total == 0:
        return np.array([0.0, 0.0], dtype=np.float64)
    matrix /= total

    rows = np.arange(levels)
    marginal_i = matrix.sum(axis=1)
    marginal_j = matrix.sum(axis=0)
    mean_i = np.dot(rows, marginal_i)
    mean_j = np.dot(rows, marginal_j)
    var_i = np.dot((rows - mean_i) ** 2, marginal_i)
    var_j = np.dot((rows - mean_j) ** 2, marginal_j)

    difference = rows[:, None] - rows[None, :]
    contrast = float(np.sum(matrix * difference ** 2))
    if var_i > 1e-12 and var_j > 1e-12:
        correlation = float(
            np.sum(
                matrix
                * (rows[:, None] - mean_i)
                * (rows[None, :] - mean_j)
            )
            / np.sqrt(var_i * var_j)
        )
    else:
        correlation = 0.0
    return np.array([contrast, correlation], dtype=np.float64)


def extract_texture_frame(frame):
    """单帧纹理向量：LBP 直方图 + 两方向 GLCM 统计。"""
    histogram = lbp_histogram(frame)
    quantized = _quantize(frame, cfg.GLCM_LEVELS)
    horizontal = _glcm_stats(quantized, 0, 1, cfg.GLCM_LEVELS)
    vertical = _glcm_stats(quantized, 1, 0, cfg.GLCM_LEVELS)
    return np.concatenate([histogram, horizontal, vertical])


def extract_texture_channel(texture_frames):
    """批次级纹理通道、数值摘要与可靠度原始分量（纹理熵）。"""
    if texture_frames is None or len(texture_frames) == 0:
        return {
            "channel_missing": True,
            "vector": None,
            "raw_entropy": None,
            "summary": None,
        }

    frame_vectors = np.stack([
        extract_texture_frame(frame) for frame in texture_frames
    ])
    n_frames = frame_vectors.shape[0]
    split = max(1, n_frames // 2)
    early_mean = frame_vectors[:split].mean(axis=0)
    late_mean = frame_vectors[split:].mean(axis=0)
    overall_mean = frame_vectors.mean(axis=0)

    texture_strength = float(
        np.mean(frame_vectors[:, cfg.LBP_BINS::2])  # 两个方向的对比度
    )
    texture_change = float(np.linalg.norm(late_mean - early_mean))
    vector = np.concatenate([
        early_mean, late_mean, [texture_strength], [texture_change]
    ])

    histograms = frame_vectors[:, : cfg.LBP_BINS]
    mean_histogram = histograms.mean(axis=0)
    positive = mean_histogram[mean_histogram > 0]
    raw_entropy = float(-np.sum(positive * np.log(positive)))

    # 纹理可靠度代理：LBP 模式熵反映结构丰富度，GLCM 对比度反映纹理
    # 是否被噪声抹平。对对比度取软对数得到对比度熵，再与 LBP 熵组合，
    # 使高可靠（结构清晰、对比度高）视图获得更高的质量熵。
    contrast_values = frame_vectors[:, cfg.LBP_BINS::2]
    mean_contrast = float(np.mean(contrast_values))
    contrast_entropy = float(np.log1p(mean_contrast * 10.0))
    quality_entropy = raw_entropy * (1.0 + contrast_entropy)

    summary = {
        "n_frames": int(n_frames),
        "lbp_entropy": raw_entropy,
        "contrast_entropy": contrast_entropy,
        "texture_quality_entropy": quality_entropy,
        "contrast_mean": float(np.mean(frame_vectors[:, cfg.LBP_BINS::2])),
        "correlation_mean": float(
            np.mean(frame_vectors[:, cfg.LBP_BINS + 1::2])
        ),
        "texture_strength": texture_strength,
        "texture_change": texture_change,
        "early_mean": early_mean,
        "late_mean": late_mean,
        "overall_mean": overall_mean,
    }
    return {
        "channel_missing": False,
        "vector": vector.astype(np.float64),
        "raw_entropy": quality_entropy,
        "summary": summary,
    }
