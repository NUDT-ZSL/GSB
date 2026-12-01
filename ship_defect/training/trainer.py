"""预算感知训练循环（业务要求 4）。

每个批次前先按注意力连接块对数预估显存；超预算时缩小 micro-batch，
样本以梯度累积方式全部参与训练，绝不丢弃。batch=1 仍超预算则抛出
``E_MEM_004``，避免静默产出空检查点。
"""

from __future__ import annotations

import numpy as np

from ..model.layers import DefectExtractor, softmax_cross_entropy
from ..utils.errors import E_BUDGET_TOO_SMALL, fail
from ..utils.memory import estimate_attention_bytes, nbytes
from .metrics import pr_f1
from .optim import Adam, collate, fixed_order


def estimate_batch_bytes(model: DefectExtractor, batch_size: int,
                         seq_len: int, windows) -> int:
    cfg = model.config
    n_global = 1
    n_defect = int(np.median([len(w.defect_pos) for w in windows[:batch_size]]))
    attn = estimate_attention_bytes(
        batch=batch_size,
        seq_len=seq_len,
        d_model=cfg.d_model,
        block_size=cfg.block_size,
        window_blocks=cfg.window_blocks,
        n_global=n_global,
        n_defect=n_defect,
        mode=cfg.mode,
    )
    # 嵌入、FFN 激活、logits 与参数/梯度（Adam 额外两份状态）
    embed = nbytes((batch_size, seq_len, cfg.d_model))
    ffn = 2 * cfg.n_layers * nbytes((batch_size, seq_len, cfg.d_hidden))
    logits = nbytes((batch_size, seq_len, cfg.n_labels))
    param_bytes = _param_bytes(model)
    return attn["peak_bytes"] * cfg.n_layers + embed + ffn + logits + param_bytes


def _param_bytes(model: DefectExtractor) -> int:
    state = model.state_dict()
    total = sum(arr.size * arr.itemsize for key, arr in state.items()
                if key != "config")
    # 参数本体 + 梯度 + Adam 一阶/二阶状态
    return total * 4


def fit_budget(model: DefectExtractor, windows, seq_len: int,
               memory_budget_bytes: int, initial_batch_size: int):
    """返回满足预算的最大 micro-batch（<= initial_batch_size）。"""
    bs = min(initial_batch_size, len(windows))
    while bs >= 1:
        need = estimate_batch_bytes(model, bs, seq_len, windows)
        if need <= memory_budget_bytes:
            return bs, need
        bs -= 1
    need = estimate_batch_bytes(model, 1, seq_len, windows)
    raise fail(
        E_BUDGET_TOO_SMALL,
        f"batch_size=1 仍需 {need} 字节，预算 {memory_budget_bytes} 字节，"
        "请降低窗口长度/模型维度或提高预算",
    )


class Trainer:
    def __init__(self, model: DefectExtractor, lr: float = 0.02,
                 memory_budget_bytes: int = 200_000,
                 initial_batch_size: int = 8):
        self.model = model
        self.opt = Adam(model, lr=lr)
        self.budget = memory_budget_bytes
        self.initial_bs = initial_batch_size
        self.loss_curve: list[float] = []
        self.batch_log: list[dict] = []
        self._layer_peak_snapshot: dict = {}
        self._total_peak = 0

    def train_epoch(self, windows, order, seq_len):
        bs, need = fit_budget(
            self.model, windows, seq_len, self.budget, self.initial_bs
        )
        losses = []
        for start in range(0, len(order), bs):
            idx = order[start:start + bs]
            # 预算内再按 micro-batch 切分（样本全部参与，梯度累积）
            micro_batches = [idx[i:i + bs] for i in range(0, len(idx), bs)]
            self.model.zero_grad()
            batch_loss = 0.0
            for mb in micro_batches:
                batch = collate([windows[j] for j in mb])
                logits = self.model.forward(batch)
                loss, d_logits = softmax_cross_entropy(
                    logits, batch.labels, batch.attention_mask
                )
                self.model.backward(d_logits)
                batch_loss += loss * len(mb)
            self.opt.step()
            self._capture_memory()
            losses.append(batch_loss / len(idx))
            self.batch_log.append({
                "batch_start": int(start),
                "micro_batch_size": bs,
                "estimated_bytes": need,
                "budget_bytes": self.budget,
                "within_budget": need <= self.budget,
                "loss": float(losses[-1]),
            })
        epoch_loss = float(np.mean(losses))
        self.loss_curve.append(epoch_loss)
        return epoch_loss

    def evaluate(self, windows):
        bs = min(self.initial_bs, len(windows))
        preds = []
        for start in range(0, len(windows), bs):
            batch = collate(windows[start:start + bs])
            preds.append(self.model.predict(batch))
        predictions = np.concatenate(preds, axis=0)
        return pr_f1(windows, predictions)

    def layer_memory_report(self):
        return list(self._layer_peak_snapshot.values())

    def peak_memory_bytes(self):
        return self._total_peak

    def _capture_memory(self):
        for entry in self.model.memory.layer_report():
            name = entry["layer"]
            prev = self._layer_peak_snapshot.get(name)
            if prev is None or entry["peak_bytes"] > prev["peak_bytes"]:
                self._layer_peak_snapshot[name] = entry
        self._total_peak = max(
            self._total_peak, self.model.memory.total_peak()
        )
