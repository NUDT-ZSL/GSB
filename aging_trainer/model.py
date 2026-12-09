"""行级线性老化分类模型与掩码交叉熵。

模型对每条有效文本行做线性打分，页级损失为该页所有有效行
交叉熵的平均；补齐行通过 mask 完全排除，不进入任何求和或归一化。
参考实现与微批次实现共用同一套前向与损失，保证口径一致。
"""

from __future__ import annotations

import numpy as np
import torch

from .rng import SplitMix64


def init_parameters(seed: int, n_features: int, n_classes: int) -> torch.Tensor:
    """固定整数种子初始化参数，返回 [n_features, n_classes] 的 float64 权重。"""
    rng = SplitMix64(seed * 49_297 + 7)
    weight = np.empty((n_features, n_classes), dtype=np.float64)
    for i in range(n_features):
        for j in range(n_classes):
            weight[i, j] = rng.gaussian(0.0, 1.0) * 0.1
    return torch.from_numpy(weight.copy())


def line_logits(features: torch.Tensor, weight: torch.Tensor) -> torch.Tensor:
    """features: [..., n_features] -> logits: [..., n_classes]。"""
    return features.double() @ weight


def masked_line_ce(
    features: torch.Tensor,
    labels: torch.Tensor,
    valid_mask: torch.Tensor,
    weight: torch.Tensor,
) -> tuple[torch.Tensor, torch.Tensor]:
    """返回 (有效行数, 有效行交叉熵之和)。补齐行不参与。"""
    logits = line_logits(features, weight)
    log_probs = torch.log_softmax(logits, dim=-1)
    gathered = torch.gather(log_probs, -1, labels.unsqueeze(-1)).squeeze(-1)
    ce = -gathered
    ce = torch.where(valid_mask, ce, torch.zeros_like(ce))
    n_valid = valid_mask.sum().to(torch.float64)
    return n_valid, ce.sum()


def page_loss(
    page_features: np.ndarray,
    label: int,
    weight: torch.Tensor,
) -> float:
    """单页损失：页内全部为有效行，取行交叉熵均值。"""
    feats = torch.from_numpy(np.ascontiguousarray(page_features))
    labels = torch.full((feats.shape[0],), int(label), dtype=torch.long)
    mask = torch.ones(feats.shape[0], dtype=torch.bool)
    n_valid, ce_sum = masked_line_ce(feats, labels, mask, weight)
    return float((ce_sum / n_valid).item())


def batch_loss(
    features: torch.Tensor,
    labels: torch.Tensor,
    valid_mask: torch.Tensor,
    weight: torch.Tensor,
) -> float:
    """一个补齐微批次的平均有效行交叉熵（掩码后归一化）。"""
    n_valid, ce_sum = masked_line_ce(features, labels, valid_mask, weight)
    if int(n_valid.item()) == 0:
        return 0.0
    return float((ce_sum / n_valid).item())
