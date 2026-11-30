"""温度软目标蒸馏的数值核心。

稳定性设计：
  - softmax / log-softmax 全部走 logsumexp 稳定路径；
  - 教师分布在低温度下出现极端峰值（大量下溢为零）时，
    KL 以 sum(p_t * (log_p_t - log_p_s)) 形式计算，
    log_p_t 由 logsumexp 直接得到（始终有限），p_t=0 的项贡献 0，
    因此损失始终有限，不产生 NaN / Inf；
  - 学习率、温度做参数校验，梯度做全局范数裁剪。
"""

import math

import numpy as np

from .errors import BizError, E_PARAM, E_TEMP_INVALID


def validate_temperature(temperature: float) -> float:
    t = float(temperature)
    if not math.isfinite(t) or t <= 0.0:
        raise BizError(E_TEMP_INVALID, f"温度必须为正有限数，收到 {temperature!r}")
    return t


def validate_lr(lr: float) -> float:
    lr = float(lr)
    if not math.isfinite(lr) or lr <= 0.0:
        raise BizError(E_PARAM, f"学习率必须为正有限数，收到 {lr!r}")
    return lr


def logsumexp(x: np.ndarray) -> float:
    m = float(np.max(x))
    return m + float(np.log(np.sum(np.exp(x - m))))


def softmax(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    lse = logsumexp(x)
    return np.exp(x - lse)


def log_softmax(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    return x - logsumexp(x)


def soften_teacher(teacher_logits: np.ndarray, temperature: float) -> np.ndarray:
    """教师 logits 按温度软化后的分布（稳定 softmax）。"""
    t = validate_temperature(temperature)
    return softmax(np.asarray(teacher_logits, dtype=np.float64) / t)


def kl_loss_and_grad(student_logits: np.ndarray, aligned_teacher_probs: np.ndarray,
                     temperature: float):
    """单个位置的 KL(teacher || student) 蒸馏损失与对学生 logits 的梯度。

    aligned_teacher_probs: 已按同一温度软化、并完成词表对齐的教师分布。
    返回 (loss, grad_logits)，loss 保证有限。
    """
    t = validate_temperature(temperature)
    z = np.asarray(student_logits, dtype=np.float64) / t
    log_p_s = log_softmax(z)
    p_s = np.exp(log_p_s)
    p_t = np.asarray(aligned_teacher_probs, dtype=np.float64)

    # 稳定路径：log p_t 只在 p_t > 0 处使用；p_t = 0 的项贡献 0
    mask = p_t > 0.0
    log_p_t = np.zeros_like(p_t)
    log_p_t[mask] = np.log(p_t[mask])
    loss = float(np.sum(p_t[mask] * (log_p_t[mask] - log_p_s[mask])))
    if not math.isfinite(loss):  # 防御性兜底，正常路径不应触发
        raise BizError(E_PARAM, "蒸馏损失出现非有限值，已中止该步")

    grad_logits = (p_s - p_t) / t
    return loss, grad_logits


def clip_grad_norm(grads, max_norm: float):
    """全局范数裁剪。grads 为同形状数组列表，返回 (clipped, total_norm)。"""
    total = 0.0
    for g in grads:
        total += float(np.sum(g * g))
    total_norm = math.sqrt(total)
    if not math.isfinite(total_norm):
        # 数值保护：梯度爆炸时以零梯度跳过该步，保证训练可继续
        return [np.zeros_like(g) for g in grads], total_norm
    if total_norm > max_norm:
        scale = max_norm / (total_norm + 1e-12)
        return [g * scale for g in grads], total_norm
    return grads, total_norm
