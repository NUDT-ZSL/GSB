"""逐页逐条顺序累积训练参考实现。

参考实现不使用桶补齐、不使用乱序投递，而是按页标识顺序逐条处理：
  - 每条页用自身有效行计算页级损失与梯度（页内对有效行取均值）；
  - 在一个累积窗口内对各页梯度取等权平均；
  - 窗口结束执行一次 SGD 更新并记录更新后的参数快照。

它是“应有口径”的独立基准，微批次实现必须复现它的逐页损失、
逐更新步参数轨迹与批级平均损失。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import torch

from .corpus import Corpus
from .model import init_parameters, masked_line_ce


@dataclass
class ReferenceRun:
    page_losses: np.ndarray          # float64，每条页的页级损失（更新前参数）
    step_snapshots: np.ndarray       # float64 [n_steps, n_features, n_classes]
    window_of_page: np.ndarray       # int64，每条页所属更新步
    batch_mean_loss: float
    n_steps: int


def run_reference(corpus: Corpus) -> ReferenceRun:
    cfg = corpus.config
    weight = init_parameters(cfg.seed, cfg.n_features, cfg.n_classes)
    n = corpus.n_pages
    page_losses = np.zeros(n, dtype=np.float64)
    window_of_page = np.full(n, -1, dtype=np.int64)
    snapshots: list[torch.Tensor] = []

    if n == 0:
        return ReferenceRun(
            page_losses=page_losses,
            step_snapshots=weight.detach().clone().unsqueeze(0).numpy()[:0],
            window_of_page=window_of_page,
            batch_mean_loss=0.0,
            n_steps=0,
        )

    step = 0
    window_start = 0
    while window_start < n:
        window_end = min(n, window_start + cfg.accum_pages)
        grad_sum = torch.zeros_like(weight)
        for page_index in range(window_start, window_end):
            window_of_page[page_index] = step
            feats_np = corpus.pages.page_features(page_index)
            feats = torch.from_numpy(np.ascontiguousarray(feats_np))
            n_lines = feats.shape[0]
            labels = torch.full(
                (n_lines,), int(corpus.pages.labels[page_index]), dtype=torch.long
            )
            mask = torch.ones(n_lines, dtype=torch.bool)

            weight_var = weight.detach().clone().requires_grad_(True)
            n_valid, ce_sum = masked_line_ce(feats, labels, mask, weight_var)
            loss = ce_sum / n_valid
            page_losses[page_index] = float(loss.item())
            grad = torch.autograd.grad(loss, weight_var)[0]
            grad_sum += grad.detach()

        window_size = window_end - window_start
        avg_grad = grad_sum / window_size
        with torch.no_grad():
            weight -= cfg.learning_rate * avg_grad
        snapshots.append(weight.detach().clone())

        step += 1
        window_start = window_end

    snapshots_arr = (
        torch.stack(snapshots, dim=0).numpy() if snapshots else np.empty(
            (0, cfg.n_features, cfg.n_classes), dtype=np.float64
        )
    )
    return ReferenceRun(
        page_losses=page_losses,
        step_snapshots=snapshots_arr,
        window_of_page=window_of_page,
        batch_mean_loss=float(page_losses.mean()),
        n_steps=step,
    )
