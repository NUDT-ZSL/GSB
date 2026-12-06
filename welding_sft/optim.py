"""优化器、学习率调度与全局范数裁剪（业务要求 3、6）。"""

import math

import numpy as np

from .model import PARAM_NAMES


def lr_at_step(schedule_cfg, base_lr, step, total_steps):
    """学习率只随优化步推进：线性预热加线性衰减到 min_lr_ratio。"""
    warmup = int(schedule_cfg["warmup_steps"])
    min_ratio = float(schedule_cfg["min_lr_ratio"])
    if total_steps <= 0:
        total_steps = 1
    if step < warmup:
        return base_lr * (step + 1) / warmup
    span = max(1, total_steps - warmup)
    progress = min(1.0, (step - warmup + 1) / span)
    return base_lr * (min_ratio + (1.0 - min_ratio) * (1.0 - progress))


class SgdMomentum:
    """动量 SGD；状态只在优化步边界被触碰。"""

    def __init__(self, params, momentum):
        self.momentum = float(momentum)
        self.velocity = {name: np.zeros_like(params[name]) for name in PARAM_NAMES}

    def step(self, params, grads, lr):
        for name in PARAM_NAMES:
            self.velocity[name] = self.momentum * self.velocity[name] + grads[name]
            params[name] = params[name] - lr * self.velocity[name]
        return params


def global_norm(grads):
    total = 0.0
    for name in PARAM_NAMES:
        total += float(np.sum(grads[name] ** 2))
    return math.sqrt(total)


def clip_grads(grads, max_norm):
    """返回 (裁剪后梯度, 裁剪前范数, 裁剪后范数, 是否触发裁剪)。"""
    pre = global_norm(grads)
    if pre > max_norm and pre > 0.0:
        scale = max_norm / pre
        clipped = {name: grads[name] * scale for name in PARAM_NAMES}
        return clipped, pre, global_norm(clipped), True
    return grads, pre, pre, False


def first_non_finite(grads):
    """返回第一个含非有限值的参数名；全部有限则返回 None。"""
    for name in PARAM_NAMES:
        if not np.all(np.isfinite(grads[name])):
            return name
    return None
