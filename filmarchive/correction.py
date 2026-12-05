"""色温增益与径向暗角的估计、补偿及解析真值残差分解。"""

import json
from pathlib import Path

import numpy as np
from PIL import Image

from . import config as C
from .errors import E_MISSING_GAIN_TRUTH, E_SHAPE_MISMATCH, PipelineError


def _block_means(scan, neutral_mask):
    """对每个连通中性灰块返回像素均值与质心。"""
    labeled = _label_components(neutral_mask)
    means = []
    for label in range(1, labeled.max() + 1):
        block = labeled == label
        ys, xs = np.nonzero(block)
        means.append(
            {
                "value": scan[block].mean(axis=0),
                "count": int(block.sum()),
                "center_y": float(ys.mean()),
                "center_x": float(xs.mean()),
            }
        )
    return means


def _label_components(mask):
    """纯 numpy 的 4-邻接连通域标记（样本只有少量矩形块）。"""
    labeled = np.zeros(mask.shape, dtype=np.int32)
    next_label = 1
    height, width = mask.shape
    for y in range(height):
        for x in range(width):
            if not mask[y, x]:
                continue
            up = labeled[y - 1, x] if y > 0 else 0
            left = labeled[y, x - 1] if x > 0 else 0
            if up == 0 and left == 0:
                labeled[y, x] = next_label
                next_label += 1
            elif up and left == 0:
                labeled[y, x] = up
            elif left and up == 0:
                labeled[y, x] = left
            elif up == left:
                labeled[y, x] = up
            else:
                labeled[labeled == left] = up
                labeled[y, x] = up
    # 合并后重新编号
    unique = [label for label in np.unique(labeled) if label > 0]
    remapped = np.zeros_like(labeled)
    for new_label, old_label in enumerate(unique, start=1):
        remapped[labeled == old_label] = new_label
    return remapped


def estimate_gains_and_vignette(scan, neutral_mask, center):
    """在中性灰块上联合拟合通道增益（G 归一为 1）与暗角二次系数。

    块模型 observed_{b,c} = gray_b * g_c * (1-k*r_b^2) + 噪声，
    对 k 做确定性网格搜索，每个 k 下闭式解各通道增益，取总 SSE 最小者。
    """
    means = _block_means(scan, neutral_mask)
    if len(means) < 2:
        raise PipelineError(E_MISSING_GAIN_TRUTH, "中性灰块数量不足，无法估计色温增益")
    height, width = scan.shape[:2]
    max_radius_sq = center[0] ** 2 + center[1] ** 2
    records = []
    for block in means:
        r_sq = (
            (block["center_y"] - center[0]) ** 2
            + (block["center_x"] - center[1]) ** 2
        ) / max_radius_sq
        records.append((r_sq, block["value"]))

    def fit(candidate_k):
        # 给定 k：所有中性灰块是同一中性灰级 L（共享参数）。
        # 先做暗角修正 w_b = observed_b/(1-k r_b^2) = L*g_c + 噪声，
        # 共享灰级 L 取 G 通道块均值，再以过原点最小二乘解各通道增益。
        weights = np.array(
            [value / (1.0 - candidate_k * r_sq) for r_sq, value in records]
        )
        gains = np.ones(3, dtype=np.float64)
        shared_gray = float(weights[:, 1].mean())
        for channel in range(3):
            gains[channel] = float(
                np.dot(weights[:, channel], np.full(len(weights), shared_gray))
                / max(
                    np.dot(
                        np.full(len(weights), shared_gray),
                        np.full(len(weights), shared_gray),
                    ),
                    1e-9,
                )
            )
        gains[1] = 1.0
        sse = 0.0
        for r_sq, value in records:
            prediction = shared_gray * gains * (1.0 - candidate_k * r_sq)
            sse += float(np.sum((value - prediction) ** 2))
        return gains, sse

    coarse = np.linspace(0.0, 0.6, 241)
    scored = [(sse, k, gains) for k in coarse for gains, sse in [fit(k)]]
    _, best_k, _ = min(scored, key=lambda item: item[0])
    fine = np.linspace(max(0.0, best_k - 0.0025), best_k + 0.0025, 101)
    _, best_k, gains = min(
        ((sse, k, gains) for k in fine for gains, sse in [fit(k)]),
        key=lambda item: item[0],
    )
    return gains, float(best_k)


def correct_scan(scan, truth):
    """估计并应用色温/暗角校正，返回校正图与估计参数。"""
    if scan.shape != (int(truth["image_height"]), int(truth["image_width"]), 3):
        raise PipelineError(E_SHAPE_MISMATCH, "扫描图形状与真值尺寸不匹配: %s" % (scan.shape,))
    if "gains" not in truth:
        raise PipelineError(E_MISSING_GAIN_TRUTH, "色温增益真值缺失，无法校正")

    neutral_mask = truth["neutral_mask"]
    center = tuple(float(value) for value in truth["center"])
    estimated_gains, estimated_k = estimate_gains_and_vignette(
        scan, neutral_mask, center
    )

    height, width = scan.shape[:2]
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float64)
    max_radius_sq = center[0] ** 2 + center[1] ** 2
    radius_sq = ((ys - center[0]) ** 2 + (xs - center[1]) ** 2) / max_radius_sq
    compensation = 1.0 / np.clip(1.0 - estimated_k * radius_sq, 1e-3, None)

    corrected = scan.astype(np.float64) / estimated_gains[None, None, :]
    corrected = corrected * compensation[:, :, None]
    corrected_u8 = np.clip(np.rint(corrected), 0, 255).astype(np.uint8)
    return corrected_u8, corrected, {
        "estimated_gains": estimated_gains,
        "estimated_vignette_k": estimated_k,
        "radius_sq": radius_sq,
        "compensation_map": compensation,
    }


def decompose_residuals(truth, corrected_float, estimates):
    """把校正残差分解为色温偏色残留与暗角补偿不足两类。

    真值退化模型 D = latent * g * V；一阶乘性分解：
      色偏残留 = -C_hat*(g_hat-g)/g；暗角残留 = -C_hat*(V_hat-V)/V_hat；
      剩余不可建模项（颗粒+量化）单列，不计入两类来源，三项之和等于总残差。
    """
    latent = truth["latent_pos"].astype(np.float64)
    true_gains = truth["gains"].astype(np.float64)
    true_v = truth["vignette_map"].astype(np.float64)
    degraded = latent * true_gains[None, None, :] * true_v[:, :, None]
    total_residual = corrected_float - degraded

    estimated_gains = estimates["estimated_gains"]
    estimated_k = estimates["estimated_vignette_k"]
    radius_sq = estimates["radius_sq"]
    estimated_v = 1.0 - estimated_k * radius_sq

    gain_error = (estimated_gains - true_gains) / true_gains
    color_residual = -corrected_float * gain_error[None, None, :]
    vignette_error = (estimated_v - true_v) / np.maximum(estimated_v, 1e-6)
    vignette_residual = -corrected_float * vignette_error[:, :, None]

    # 颗粒与量化等不可建模噪声单列，避免污染两类可归因残差
    unmodeled_residual = total_residual - color_residual - vignette_residual
    return color_residual, vignette_residual, total_residual, degraded, unmodeled_residual


def _rmse_map(array):
    return float(np.sqrt(np.mean(array.astype(np.float64) ** 2)))


def run_correction(sample_name, truth, scan, out_dir):
    """执行校正、残差分解并写出图像与摘要。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    corrected_u8, corrected_float, estimates = correct_scan(scan, truth)
    (
        color_residual,
        vignette_residual,
        total_residual,
        degraded,
        unmodeled_residual,
    ) = decompose_residuals(
        truth, corrected_float, estimates
    )

    Image.fromarray(corrected_u8, mode="RGB").save(
        out_dir / (sample_name + "_corrected.png"), format="PNG"
    )
    _save_residual_image(color_residual, out_dir / (sample_name + "_residual_color.png"))
    _save_residual_image(
        vignette_residual, out_dir / (sample_name + "_residual_vignette.png")
    )
    _save_residual_image(total_residual, out_dir / (sample_name + "_residual_total.png"))
    _save_residual_image(
        unmodeled_residual, out_dir / (sample_name + "_residual_unmodeled.png")
    )

    mask = truth["mask"]
    zone_rmse = {}
    for zone in C.GRADED_ZONES:
        selector = mask == zone
        zone_rmse[C.ZONE_NAMES[zone]] = {
            "color_rmse": _rmse_map(color_residual[selector]),
            "vignette_rmse": _rmse_map(vignette_residual[selector]),
            "unmodeled_rmse": _rmse_map(unmodeled_residual[selector]),
            "total_rmse": _rmse_map(total_residual[selector]),
        }

    np.savez_compressed(
        out_dir / (sample_name + "_residual.npz"),
        color_residual=color_residual.astype(np.float32),
        vignette_residual=vignette_residual.astype(np.float32),
        total_residual=total_residual.astype(np.float32),
        unmodeled_residual=unmodeled_residual.astype(np.float32),
        corrected=corrected_u8,
    )

    summary = {
        "sample": sample_name,
        "true_gains": [float(v) for v in truth["gains"]],
        "estimated_gains": [float(v) for v in estimates["estimated_gains"]],
        "gain_abs_error": [
            float(abs(a - b)) for a, b in zip(truth["gains"], estimates["estimated_gains"])
        ],
        "true_vignette_k": float(truth["vignette_k"]),
        "estimated_vignette_k": float(estimates["estimated_vignette_k"]),
        "vignette_k_abs_error": abs(
            float(truth["vignette_k"]) - estimates["estimated_vignette_k"]
        ),
        "global_rmse": {
            "color_rmse": _rmse_map(color_residual),
            "vignette_rmse": _rmse_map(vignette_residual),
            "unmodeled_rmse": _rmse_map(unmodeled_residual),
            "total_rmse": _rmse_map(total_residual),
            "decomposition_conservation_max_abs": float(
                np.max(
                    np.abs(
                        total_residual
                        - color_residual
                        - vignette_residual
                        - unmodeled_residual
                    )
                )
            ),
        },
        "zone_rmse": zone_rmse,
    }
    with open(out_dir / (sample_name + "_correction.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)
    return corrected_u8, estimates, summary


def _save_residual_image(residual, path):
    """以 128 为零残差点保存可视化残差图。"""
    visual = np.clip(np.rint(128.0 + residual * 4.0), 0, 255).astype(np.uint8)
    Image.fromarray(visual, mode="RGB").save(path, format="PNG")
