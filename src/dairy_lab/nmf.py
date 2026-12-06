"""基于标称本底参考谱基的锚定非负矩阵分解分离。

方法（对应业务要求 2）：
1. 对标称设备本底噪声参考片段的幅度谱做 NMF，得到噪声谱基 ``W_noise``
   （频率槽 × K_noise，列已 L1 归一化）；
2. 对每批每通道观测幅度谱 ``V``，固定噪声字典拟合噪声激活 ``H_noise``
   （固定字典乘性更新，等价于非负最小二乘），得到干扰重建
   ``V_interf = W_noise H_noise``——即参考谱基能够解释的设备本底能量；
3. 对残差 ``R = max(V - V_interf, 0)`` 再做一次秩 ``K_signal`` 的 NMF，
   得到信号/异常成分重建 ``V_signal = W_signal H_signal``；
4. 生成帧格对齐掩码 ``M_interf = V_interf/(V_interf+V_signal)``、
   ``M_signal = V_signal/(V_interf+V_signal)`` 与每通道干扰能量占比
   ``rho_interf = sum(V_interf^2)/sum(V^2)``。

两阶段锚定避免了自由信号字典把本底噪声也吸收到“信号”侧的归因退化，
使掩码与干扰占比对分析员有明确的物理含义。
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass

import numpy as np


EPS = 1e-10


@dataclass
class SeparationResult:
    channel: str
    noise_basis: np.ndarray          # (F, K_noise)
    signal_basis: np.ndarray         # (F, K_signal)
    noise_activation: np.ndarray      # (K_noise, T)
    signal_activation: np.ndarray    # (K_signal, T)
    v_interf: np.ndarray              # (F, T) 干扰重建幅度
    v_signal: np.ndarray              # (F, T) 信号重建幅度
    mask_interf: np.ndarray           # (F, T) 干扰掩码 [0,1]
    mask_signal: np.ndarray            # (F, T) 信号掩码 [0,1]
    interference_ratio: float
    mask_mean: float
    reconstruction_error: float
    iterations: int
    converged: bool


def _normalize_columns(weight: np.ndarray, activation: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    norms = weight.sum(axis=0, keepdims=True)
    norms = np.maximum(norms, EPS)
    return weight / norms, activation * norms.T


def nmf_basis(spectrum: np.ndarray, rank: int, *, seed: int,
               max_iter: int = 220, tol: float = 1e-5) -> np.ndarray:
    """对参考谱做 NMF，返回 L1 列归一化的谱基 W (F, rank)。"""

    rng = np.random.default_rng(int(seed))
    freq_count, frame_count = spectrum.shape
    scale = float(spectrum.mean()) + EPS
    weight = rng.random((freq_count, rank)) * scale + 0.01
    activation = rng.random((rank, frame_count)) * scale + 0.01
    previous_error = np.inf
    for iteration in range(max_iter):
        reconstruction = weight @ activation
        weight *= (spectrum @ activation.T) / (reconstruction @ activation.T + EPS)
        reconstruction = weight @ activation
        activation *= (weight.T @ spectrum) / (weight.T @ reconstruction + EPS)
        if iteration % 10 == 0 or iteration == max_iter - 1:
            error = float(np.linalg.norm(spectrum - weight @ activation)
                          / (np.linalg.norm(spectrum) + EPS))
            if abs(previous_error - error) < tol:
                break
            previous_error = error
    weight, _ = _normalize_columns(weight, activation)
    return weight


def _fit_fixed_dictionary(v: np.ndarray, w_fixed: np.ndarray, rng: np.random.Generator,
                           max_iter: int, tol: float) -> tuple[np.ndarray, int, bool]:
    """固定字典 W，仅更新激活 H 的乘性更新。"""

    rank = w_fixed.shape[1]
    frame_count = v.shape[1]
    scale = float(v.mean()) + EPS
    h = rng.random((rank, frame_count)) * scale + 0.01
    target_norm = float(np.linalg.norm(v)) + EPS
    previous_error = np.inf
    used = max_iter
    converged = False
    for iteration in range(max_iter):
        reconstruction = w_fixed @ h
        h *= (w_fixed.T @ v) / (w_fixed.T @ reconstruction + EPS)
        if iteration % 10 == 0 or iteration == max_iter - 1:
            error = float(np.linalg.norm(v - w_fixed @ h) / target_norm)
            if iteration > 0 and abs(previous_error - error) < tol:
                used = iteration + 1
                converged = True
                break
            previous_error = error
    return h, used, converged


def _nmf_residual(r: np.ndarray, rank: int, rng: np.random.Generator,
                  max_iter: int, tol: float) -> tuple[np.ndarray, np.ndarray, int, bool]:
    """对残差谱做自由 NMF，返回 W, H, 迭代数, 是否收敛。"""

    freq_count, frame_count = r.shape
    scale = float(r.mean()) + EPS
    w = rng.random((freq_count, rank)) * scale + 0.01
    h = rng.random((rank, frame_count)) * scale + 0.01
    target_norm = float(np.linalg.norm(r)) + EPS
    previous_error = np.inf
    used = max_iter
    converged = False
    for iteration in range(max_iter):
        reconstruction = w @ h
        w *= (r @ h.T) / (reconstruction @ h.T + EPS)
        reconstruction = w @ h
        h *= (w.T @ r) / (w.T @ reconstruction + EPS)
        if iteration % 10 == 0 or iteration == max_iter - 1:
            error = float(np.linalg.norm(r - w @ h) / target_norm)
            if iteration > 0 and abs(previous_error - error) < tol:
                used = iteration + 1
                converged = True
                break
            previous_error = error
    return w, h, used, converged


def _channel_seed(channel: str) -> int:
    return zlib.crc32(channel.encode("utf-8")) & 0xFFFF


def separate_spectrum(
    spectrum: np.ndarray,
    noise_basis: np.ndarray,
    channel: str,
    *,
    signal_rank: int = 8,
    max_iter: int = 260,
    tol: float = 1e-5,
    seed: int = 20261207,
) -> SeparationResult:
    """噪声谱基锚定的两阶段 NMF 分离。"""

    rng = np.random.default_rng(int(seed) + _channel_seed(channel))
    v = np.maximum(np.asarray(spectrum, dtype=np.float64), 0.0)
    w_noise = np.asarray(noise_basis, dtype=np.float64).copy()

    # 阶段 1：固定噪声字典拟合观测谱中的本底干扰能量。
    h_noise, noise_iters, noise_converged = _fit_fixed_dictionary(
        v, w_noise, rng, max_iter=max_iter, tol=tol)
    v_interf = w_noise @ h_noise

    # 阶段 2：残差（信号/异常成分）自由 NMF。
    residual = np.maximum(v - v_interf, 0.0)
    w_signal, h_signal, signal_iters, signal_converged = _nmf_residual(
        residual, int(signal_rank), rng, max_iter=max_iter, tol=tol)
    v_signal = w_signal @ h_signal

    total = v_interf + v_signal + EPS
    mask_interf = v_interf / total
    mask_signal = v_signal / total
    interference_ratio = float(np.sum(v_interf ** 2) / (np.sum(v ** 2) + EPS))
    reconstruction_error = float(
        np.linalg.norm(v - (v_interf + v_signal)) / (np.linalg.norm(v) + EPS))
    return SeparationResult(
        channel=channel,
        noise_basis=w_noise,
        signal_basis=w_signal,
        noise_activation=h_noise,
        signal_activation=h_signal,
        v_interf=v_interf,
        v_signal=v_signal,
        mask_interf=mask_interf,
        mask_signal=mask_signal,
        interference_ratio=min(max(interference_ratio, 0.0), 1.0),
        mask_mean=float(mask_interf.mean()),
        reconstruction_error=reconstruction_error,
        iterations=noise_iters + signal_iters,
        converged=bool(noise_converged and signal_converged),
    )


def frame_interference_envelope(result: SeparationResult) -> np.ndarray:
    """每帧干扰能量占比，形状 (T,)，用于曲线域对齐与事件引导。"""

    interf_energy = np.sum(result.v_interf ** 2, axis=0)
    total_energy = np.sum((result.v_interf + result.v_signal) ** 2, axis=0) + EPS
    return interf_energy / total_energy
