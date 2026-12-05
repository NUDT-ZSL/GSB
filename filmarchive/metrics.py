"""逐像素误差、分块 PSNR/SSIM 与分区聚合指标。

SSIM 使用标准 Wang 等公式（C1=(0.01*255)^2, C2=(0.03*255)^2），
在亮度域以 ``BLOCK_SIZE`` 为窗口逐块计算；同时提供纯循环的朴素实现
用于交叉验证，保证与“独立实现”结果一致。
"""

import numpy as np

from . import config as C

LUMA_COEFFICIENTS = np.array([0.299, 0.587, 0.114], dtype=np.float64)
C1 = (0.01 * 255.0) ** 2
C2 = (0.03 * 255.0) ** 2


def to_luma(image):
    """RGB uint8/float 转 BT.601 亮度 float64。"""
    return np.asarray(image, dtype=np.float64) @ LUMA_COEFFICIENTS


def block_shape(image):
    height, width = image.shape[:2]
    return height // C.BLOCK_SIZE, width // C.BLOCK_SIZE


def block_psnr(reference, distorted):
    """逐块 PSNR，完全相等的块返回 +inf。"""
    ref = to_luma(reference)
    other = to_luma(distorted)
    rows, cols = block_shape(ref)
    block = C.BLOCK_SIZE
    result = np.full((rows, cols), np.inf, dtype=np.float64)
    for row in range(rows):
        for col in range(cols):
            part_ref = ref[row * block : (row + 1) * block, col * block : (col + 1) * block]
            part_other = other[
                row * block : (row + 1) * block, col * block : (col + 1) * block
            ]
            mse = np.mean((part_ref - part_other) ** 2)
            if mse > 0:
                result[row, col] = 10.0 * np.log10(255.0**2 / mse)
    return result


def block_psnr_naive(reference, distorted):
    """独立朴素参考实现：显式双重循环逐像素累加平方误差。"""
    ref = to_luma(reference)
    other = to_luma(distorted)
    rows, cols = block_shape(ref)
    block = C.BLOCK_SIZE
    result = np.full((rows, cols), np.inf, dtype=np.float64)
    for row in range(rows):
        for col in range(cols):
            square_sum = 0.0
            for i in range(block):
                for j in range(block):
                    diff = (
                        ref[row * block + i, col * block + j]
                        - other[row * block + i, col * block + j]
                    )
                    square_sum += diff * diff
            mse = square_sum / (block * block)
            if mse > 0:
                result[row, col] = 10.0 * np.log10(255.0**2 / mse)
    return result


def block_ssim(reference, distorted):
    """逐块 SSIM（朴素分块统计，与 :func:`block_ssim_naive` 同公式）。"""
    ref = to_luma(reference)
    other = to_luma(distorted)
    rows, cols = block_shape(ref)
    block = C.BLOCK_SIZE
    result = np.zeros((rows, cols), dtype=np.float64)
    for row in range(rows):
        for col in range(cols):
            part_ref = ref[row * block : (row + 1) * block, col * block : (col + 1) * block]
            part_other = other[
                row * block : (row + 1) * block, col * block : (col + 1) * block
            ]
            result[row, col] = _ssim_scalar(part_ref, part_other)
    return result


def _ssim_scalar(part_ref, part_other):
    mu_x = part_ref.mean()
    mu_y = part_other.mean()
    var_x = part_ref.var(ddof=0)
    var_y = part_other.var(ddof=0)
    cov_xy = np.mean((part_ref - mu_x) * (part_other - mu_y))
    numerator = (2.0 * mu_x * mu_y + C1) * (2.0 * cov_xy + C2)
    denominator = (mu_x**2 + mu_y**2 + C1) * (var_x + var_y + C2)
    return float(numerator / denominator)


def block_ssim_naive(reference, distorted):
    """独立朴素参考实现：不调用 :func:`_ssim_scalar`，显式循环求和。"""
    ref = to_luma(reference)
    other = to_luma(distorted)
    rows, cols = block_shape(ref)
    block = C.BLOCK_SIZE
    result = np.zeros((rows, cols), dtype=np.float64)
    for row in range(rows):
        for col in range(cols):
            sum_x = 0.0
            sum_y = 0.0
            n = block * block
            for i in range(block):
                for j in range(block):
                    sum_x += ref[row * block + i, col * block + j]
                    sum_y += other[row * block + i, col * block + j]
            mean_x = sum_x / n
            mean_y = sum_y / n
            var_x = 0.0
            var_y = 0.0
            cov_xy = 0.0
            for i in range(block):
                for j in range(block):
                    dx = ref[row * block + i, col * block + j] - mean_x
                    dy = other[row * block + i, col * block + j] - mean_y
                    var_x += dx * dx
                    var_y += dy * dy
                    cov_xy += dx * dy
            var_x /= n
            var_y /= n
            cov_xy /= n
            numerator = (2.0 * mean_x * mean_y + C1) * (2.0 * cov_xy + C2)
            denominator = (mean_x**2 + mean_y**2 + C1) * (var_x + var_y + C2)
            result[row, col] = numerator / denominator
    return result


def global_psnr(reference, distorted):
    ref = np.asarray(reference, dtype=np.float64)
    other = np.asarray(distorted, dtype=np.float64)
    mse = np.mean((ref - other) ** 2)
    if mse == 0:
        return np.inf
    return float(10.0 * np.log10(255.0**2 / mse))


def global_ssim(reference, distorted):
    ref = to_luma(reference)
    other = to_luma(distorted)
    return _ssim_scalar(ref, other)


def block_zone_map(mask):
    """按块内多数像素决定每个块所属分区，不足半数标记为 0。"""
    rows, cols = block_shape(mask)
    block = C.BLOCK_SIZE
    result = np.zeros((rows, cols), dtype=np.uint8)
    for row in range(rows):
        for col in range(cols):
            part = mask[row * block : (row + 1) * block, col * block : (col + 1) * block]
            values, counts = np.unique(part, return_counts=True)
            top = values[int(np.argmax(counts))]
            if counts.max() > block * block / 2:
                result[row, col] = top
    return result


def per_zone_scores(psnr_blocks, ssim_blocks, block_zones):
    """按分区聚合：PSNR 取最差块（min），SSIM 取均值，附块数。"""
    scores = {}
    for zone in C.GRADED_ZONES:
        selector = block_zones == zone
        count = int(selector.sum())
        if count == 0:
            scores[zone] = {"block_count": 0, "min_psnr": np.inf, "mean_ssim": 1.0}
            continue
        zone_psnr = psnr_blocks[selector]
        zone_ssim = ssim_blocks[selector]
        scores[zone] = {
            "block_count": count,
            "min_psnr": float(np.min(zone_psnr)),
            "mean_ssim": float(np.mean(zone_ssim)),
        }
    return scores


def per_pixel_error(reference, distorted):
    """RGB 逐像素有符号/绝对误差与通道 RMSE。"""
    ref = np.asarray(reference, dtype=np.float64)
    other = np.asarray(distorted, dtype=np.float64)
    signed = other - ref
    return {
        "signed": signed,
        "absolute": np.abs(signed),
        "mae": float(np.mean(np.abs(signed))),
        "rmse": float(np.sqrt(np.mean(signed**2))),
        "channel_rmse": [float(np.sqrt(np.mean(signed[:, :, c] ** 2))) for c in range(3)],
    }
