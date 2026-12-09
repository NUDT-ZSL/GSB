"""桶式微批次 + 梯度累积训练实现与按页计权账目。

正确性口径（与逐页顺序参考完全对齐）：
  - 投递流仅决定到达顺序与重复投递；重复副本计权 0 且不参与训练；
  - 累积窗口按页标识顺序划分（页标识 // accum_pages），可逐条复算；
  - 一个窗口的所有唯一页收齐后，才在“该窗口当前参数”上计算梯度，
    因此与乱序到达顺序无关，和参考在同一参数点求导；
  - 窗口内按微批次切分、按桶补齐，掩码排除补齐行；每个微批次对各页
    页损失取等权平均反传，再按微批次页数加权、按窗口页数归一，
    数学上等于“窗口内各页页梯度的等权平均”；
  - 每个窗口执行一次 SGD 并记录更新后参数快照。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import torch

from .corpus import Corpus
from .model import init_parameters


@dataclass
class LedgerEntry:
    page_id: int
    window_index: int
    step_index: int
    declared_weight: float
    applied_weight: float
    n_valid_lines: int
    padded_length: int
    valid_ratio: float
    bucket_index: int
    page_loss: float
    is_duplicate: bool
    first_delivery_position: int


@dataclass
class TrainRun:
    ledger: list[LedgerEntry] = field(default_factory=list)
    duplicate_page_ids: list[int] = field(default_factory=list)
    never_counted_page_ids: list[int] = field(default_factory=list)
    dropped_page_ids: list[int] = field(default_factory=list)
    page_losses: np.ndarray = field(default_factory=lambda: np.empty(0, np.float64))
    step_snapshots: np.ndarray = field(default_factory=lambda: np.empty(0, np.float64))
    window_of_page: np.ndarray = field(default_factory=lambda: np.empty(0, np.int64))
    batch_mean_loss: float = 0.0
    n_steps: int = 0
    n_microbatches: int = 0


def run_microbatch_training(corpus: Corpus) -> TrainRun:
    cfg = corpus.config
    weight = init_parameters(cfg.seed, cfg.n_features, cfg.n_classes)
    n = corpus.n_pages
    run = TrainRun()
    run.page_losses = np.full(n, np.nan, dtype=np.float64)
    run.window_of_page = np.full(n, -1, dtype=np.int64)

    seen = np.zeros(n, dtype=bool)
    window_index_by_page = np.arange(n, dtype=np.int64) // max(cfg.accum_pages, 1)
    window_pages: dict[int, list[int]] = {}
    snapshots: list[torch.Tensor] = []
    step = 0

    def duplicate_entry(page_index: int) -> LedgerEntry:
        return LedgerEntry(
            page_id=page_index, window_index=-1, step_index=-1,
            declared_weight=0.0, applied_weight=0.0,
            n_valid_lines=corpus.pages.page_length(page_index),
            padded_length=corpus.padded_length_of(page_index),
            valid_ratio=corpus.valid_ratio_of(page_index),
            bucket_index=int(corpus.bucket_of_page[page_index]),
            page_loss=np.nan, is_duplicate=True,
            first_delivery_position=int(corpus.first_seen[page_index]),
        )

    def train_window(window_id: int, pages: list[int], current_step: int) -> None:
        # 保持窗口内页标识顺序，便于与参考逐条对照；微批次只改变分组。
        pages = sorted(pages)
        grad_window = torch.zeros_like(weight)
        total_pages = 0
        mb_count = 0
        for start in range(0, len(pages), cfg.microbatch_size):
            micro = pages[start:start + cfg.microbatch_size]
            mb_count += 1
            bucket_groups: dict[int, list[int]] = {}
            for page_index in micro:
                bucket_groups.setdefault(
                    int(corpus.bucket_of_page[page_index]), []
                ).append(page_index)

            grad_micro = torch.zeros_like(weight)
            for members in bucket_groups.values():
                padded_len = int(
                    corpus.bucket_max_len[int(corpus.bucket_of_page[members[0]])]
                )
                feats = np.zeros(
                    (len(members), padded_len, cfg.n_features), dtype=np.float64
                )
                labels = np.zeros((len(members), padded_len), dtype=np.int64)
                mask = np.zeros((len(members), padded_len), dtype=bool)
                for row, page_index in enumerate(members):
                    page_feats = corpus.pages.page_features(page_index)
                    n_lines = page_feats.shape[0]
                    feats[row, :n_lines] = page_feats
                    labels[row, :n_lines] = int(corpus.pages.labels[page_index])
                    mask[row, :n_lines] = True

                feats_t = torch.from_numpy(feats)
                labels_t = torch.from_numpy(labels)
                mask_t = torch.from_numpy(mask)
                weight_var = weight.detach().clone().requires_grad_(True)
                # 单次前向：log-softmax 后按掩码取行交叉熵，补齐行被掩码清零。
                log_probs = torch.log_softmax(feats_t @ weight_var, dim=-1)
                line_ce = torch.where(
                    mask_t,
                    -torch.gather(
                        log_probs, -1, labels_t.unsqueeze(-1)
                    ).squeeze(-1),
                    torch.zeros_like(feats_t[:, :, 0]),
                )
                per_page_loss = (
                    line_ce.sum(dim=1) / mask_t.sum(dim=1).to(torch.float64)
                )
                bucket_loss = per_page_loss.mean()
                bucket_grad = torch.autograd.grad(
                    bucket_loss, weight_var
                )[0].detach()
                # 桶内各页页梯度的等权平均；微批次内各桶再按页数加权。
                grad_micro += bucket_grad * len(members)
                for row, page_index in enumerate(members):
                    run.page_losses[page_index] = float(
                        per_page_loss[row].item()
                    )
            # 微批次梯度（逐页梯度和）并入窗口，最后按窗口总页数归一。
            grad_window += grad_micro
            total_pages += len(micro)
            run.n_microbatches += 1

        avg_grad = grad_window / total_pages
        with torch.no_grad():
            weight.copy_(weight - cfg.learning_rate * avg_grad)
        snapshots.append(weight.detach().clone())

        for page_index in pages:
            run.window_of_page[page_index] = current_step
            run.ledger.append(LedgerEntry(
                page_id=int(page_index),
                window_index=int(window_id),
                step_index=current_step,
                declared_weight=1.0,
                applied_weight=1.0,
                n_valid_lines=corpus.pages.page_length(page_index),
                padded_length=corpus.padded_length_of(page_index),
                valid_ratio=corpus.valid_ratio_of(page_index),
                bucket_index=int(corpus.bucket_of_page[page_index]),
                page_loss=float(run.page_losses[page_index]),
                is_duplicate=False,
                first_delivery_position=int(corpus.first_seen[page_index]),
            ))

    for delivered in corpus.deliveries:
        page_index = int(delivered)
        if seen[page_index]:
            run.duplicate_page_ids.append(page_index)
            run.ledger.append(duplicate_entry(page_index))
            continue
        seen[page_index] = True
        window_id = int(window_index_by_page[page_index])
        window_pages.setdefault(window_id, []).append(page_index)

        expected_size = min(
            cfg.accum_pages, n - window_id * cfg.accum_pages
        )
        if len(window_pages[window_id]) == expected_size:
            window_pages[window_id] = sorted(window_pages[window_id])
            # 只按窗口编号顺序训练：收齐的最小窗口先更新，保证更新步
            # 与逐页顺序参考一一对应，乱序到达不改变参数轨迹。
            while step in window_pages and len(window_pages[step]) == (
                min(cfg.accum_pages, n - step * cfg.accum_pages)
            ):
                train_window(step, window_pages.pop(step), step)
                step += 1

    # 兜底：正常路径下所有窗口都应已闭合，这里保证不遗漏任何页。
    for window_id in sorted(window_pages):
        train_window(window_id, window_pages[window_id], step)
        step += 1

    run.never_counted_page_ids = [
        int(p) for p in np.flatnonzero(~seen).tolist()
    ]
    run.n_steps = step
    run.step_snapshots = (
        torch.stack(snapshots, dim=0).numpy() if snapshots else np.empty(
            (0, cfg.n_features, cfg.n_classes), dtype=np.float64
        )
    )
    finite = run.page_losses[~np.isnan(run.page_losses)]
    run.batch_mean_loss = float(finite.mean()) if finite.size else 0.0
    return run
