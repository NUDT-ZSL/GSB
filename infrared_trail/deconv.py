"""正则化非盲去卷积与逐轨迹局部恢复。

对每条轨迹在其活动窗口内，用该帧合成的 PSF 做 Tikhonov 正则化
非盲去卷积：

    min_x  ||K x - y||^2 + lambda ||L x||^2,  L 为一阶梯度

正则强度 lambda 随核支撑长度与该帧噪声等级自适应增大；
采用带步长归一的最速下降迭代，记录迭代次数、终止判据与残差能量。
多条轨迹的局部恢复用 Hann 窗加权融合，避免拼接缝。
"""

from dataclasses import dataclass

import numpy as np

from .config import THRESH


@dataclass
class DeconvMeta:
    frame: int
    iterations: int
    stop_reason: str
    residual_energy: float
    lambda_reg: float
    noise_level: float


def _pad_kernel(kernel: np.ndarray, shape):
    """把核零填充到目标尺寸并做 fftshift，使核中心位于原点。"""
    kh, kw = kernel.shape
    out = np.zeros(shape, dtype=np.float64)
    out[:kh, :kw] = kernel
    shift = np.roll
    out = shift(shift(out, -(kh // 2), axis=0), -(kw // 2), axis=1)
    return out


def _grad(x):
    gx = np.zeros_like(x)
    gy = np.zeros_like(x)
    gx[:, :-1] = x[:, 1:] - x[:, :-1]
    gy[:-1, :] = x[1:, :] - x[:-1, :]
    return gx, gy


def _grad_adj(gx, gy):
    out = np.zeros_like(gx)
    out[:, 1:] += gx[:, :-1] - gx[:, 1:]
    out[:, 0] += -gx[:, 0]
    out[1:, :] += gy[:-1, :] - gy[1:, :]
    out[0, :] += -gy[0, :]
    return out


def _conv_fft(x, kf):
    return np.real(np.fft.ifft2(np.fft.fft2(x) * kf))


def tikhonov_deconv(observed_patch: np.ndarray, kernel: np.ndarray,
                    lambda_reg: float, max_iter: int = THRESH.deconv_max_iter,
                    tol: float = THRESH.deconv_tol):
    """单个局部窗口的 Tikhonov 非盲去卷积。"""
    y = observed_patch.astype(np.float64)
    shape = y.shape
    kf = np.fft.fft2(_pad_kernel(kernel, shape))
    kfc = np.conj(kf)
    x = y.copy()
    # 算子范数平方：K*K 最大特征值约为 1，L*L 最大约为 8
    lip = 1.0 + lambda_reg * 8.0
    step = 1.7 / lip
    prev_obj = np.inf
    stop_reason = "max_iter"
    iterations = 0
    for it in range(1, max_iter + 1):
        kx = _conv_fft(x, kf)
        residual = kx - y
        gx, gy = _grad(x)
        grad = _conv_fft(residual, kfc) + lambda_reg * _grad_adj(gx, gy)
        x = x - step * grad
        x = np.clip(x, 0.0, 255.0)
        obj = float(residual.var() + lambda_reg *
                    (np.sum(gx ** 2) + np.sum(gy ** 2)) / x.size)
        iterations = it
        rel = abs(prev_obj - obj) / (prev_obj + 1e-12)
        if rel < tol and it > 5:
            stop_reason = f"relative_change<{tol}"
            break
        prev_obj = obj
    final_residual = _conv_fft(x, kf) - y
    residual_energy = float(np.sum(final_residual ** 2) / x.size)
    return x, DeconvMeta(
        frame=-1, iterations=iterations, stop_reason=stop_reason,
        residual_energy=residual_energy, lambda_reg=lambda_reg,
        noise_level=0.0), final_residual


def _hann_window(shape):
    h, w = shape
    wy = np.hanning(h) if h > 1 else np.ones(h)
    wx = np.hanning(w) if w > 1 else np.ones(w)
    win = np.outer(wy, wx)
    return np.clip(win, 0.08, 1.0)


def restore_frame(frame_img: np.ndarray, background: np.ndarray,
                  psf_items: list, noise_sigma: float, frame_idx: int,
                  margin: int = 26):
    """融合一帧上所有轨迹局部窗口的恢复结果。

    psf_items: [(psf_dict 项,)]，每项含 start/end/kernel/length。
    返回恢复帧、元数据列表与全帧残差。
    """
    h, w = frame_img.shape
    restored = frame_img.astype(np.float64).copy()
    weight = np.ones((h, w), dtype=np.float64)
    residual_full = np.zeros((h, w), dtype=np.float64)
    metas = []

    for item in psf_items:
        center = (item["start"] + item["end"]) / 2.0
        support = max(item["length"], np.max(item["kernel"].shape))
        half = int(np.ceil(support)) + margin
        x0 = max(0, int(center[0]) - half)
        x1 = min(w, int(center[0]) + half + 1)
        y0 = max(0, int(center[1]) - half)
        y1 = min(h, int(center[1]) + half + 1)
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        patch = frame_img[y0:y1, x0:x1]
        # 局部去背景，避免暗角被当成信号放大
        bg_patch = background[y0:y1, x0:x1]
        signal = np.clip(patch - bg_patch, 0, None)
        noise_level = noise_sigma / (signal.mean() + 1e-6)
        lambda_reg = (THRESH.lambda_floor +
                      THRESH.lambda_noise_k * noise_level *
                      (1.0 + support / 12.0))
        deconv, meta, res = tikhonov_deconv(signal, item["kernel"],
                                            lambda_reg)
        meta.frame = frame_idx
        meta.noise_level = float(noise_level)
        metas.append(meta)
        win = _hann_window(deconv.shape)
        restored[y0:y1, x0:x1] = (
            restored[y0:y1, x0:x1] * (1 - win) +
            (bg_patch + deconv) * win)
        weight[y0:y1, x0:x1] += win
        residual_full[y0:y1, x0:x1] += res * win
    restored = np.clip(restored, 0, 255).astype(np.float32)
    return restored, metas, residual_full


def restore_sequence(observed, background, psf_by_track, noise_sigma,
                     frames=None, base_restored=None, base_residuals=None):
    """恢复整段序列；frames 给定时只重算指定帧（局部重算入口）。

    提供 base_restored/base_residuals 时，未指定帧原样保留基线结果，
    保证局部重算与全量重算在未受影响帧上逐像素一致。
    """
    n = observed.shape[0]
    target_frames = sorted(frames) if frames is not None else list(range(n))
    restored = (base_restored.astype(np.float32).copy()
                if base_restored is not None
                else observed.astype(np.float32).copy())
    metas_by_frame = {}
    residuals = (base_residuals.copy() if base_residuals is not None
                 else np.zeros_like(observed, dtype=np.float64))
    for f in target_frames:
        items = []
        for est_id, psf_map in psf_by_track.items():
            if f in psf_map:
                items.append(psf_map[f])
        if not items:
            metas_by_frame[f] = []
            continue
        # 受影响帧从原始观测重新恢复，避免叠加旧结果
        restored[f] = observed[f].astype(np.float32)
        residuals[f] = 0.0
        restored[f], metas_by_frame[f], residuals[f] = restore_frame(
            observed[f], background, items, noise_sigma, f)
    return restored, metas_by_frame, residuals

