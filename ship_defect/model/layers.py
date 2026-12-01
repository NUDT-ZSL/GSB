"""轻量缺陷事件抽取模型（纯 NumPy，含前向与反向）。

结构：令牌嵌入 -> N x [单头自注意力 + 残差 + FFN + 残差] -> 线性分类头。
注意力层支持 ``sparse``（分块稀疏）与 ``full``（全注意力）两种模式，
两种模式共享同一套参数形状与初始化，保证同初始化对照。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..attention.chunked import (
    attention_backward,
    dense_attention_forward,
    sparse_attention_forward,
)
from ..data.vocab import NUM_LABELS, VOCAB_SIZE
from ..utils.memory import MemoryBook


def softmax_cross_entropy(logits: np.ndarray, labels: np.ndarray,
                          mask: np.ndarray):
    """带掩码的逐令牌交叉熵，返回平均损失与 logits 梯度。"""
    shifted = logits - np.max(logits, axis=-1, keepdims=True)
    exp_logits = np.exp(shifted)
    probs = exp_logits / exp_logits.sum(axis=-1, keepdims=True)
    b, seq_len, _ = logits.shape
    flat_probs = probs.reshape(-1, probs.shape[-1])
    flat_labels = labels.reshape(-1)
    true_prob = flat_probs[np.arange(flat_probs.shape[0]), flat_labels]
    nll = -np.log(np.clip(true_prob, 1e-12, 1.0)).reshape(b, seq_len)
    n_valid = max(int(mask.sum()), 1)
    loss = float((nll * mask).sum() / n_valid)
    d_logits = probs.copy()
    d_logits[np.arange(b)[:, None], np.arange(seq_len)[None, :], labels] -= 1.0
    d_logits *= mask[..., None] / n_valid
    return loss, d_logits


class Linear:
    def __init__(self, in_dim: int, out_dim: int, rng: np.random.Generator,
                 name: str):
        scale = np.sqrt(1.0 / in_dim)
        self.w = rng.normal(0.0, scale, size=(in_dim, out_dim)).astype(np.float64)
        self.b = np.zeros(out_dim, dtype=np.float64)
        self.name = name
        self.dw = np.zeros_like(self.w)
        self.db = np.zeros_like(self.b)

    def forward(self, x):
        self.x = x
        return x @ self.w + self.b

    def backward(self, d_out):
        self.dw += np.tensordot(self.x, d_out, axes=([0, 1], [0, 1]))
        self.db += d_out.sum(axis=(0, 1))
        return d_out @ self.w.T

    def params(self):
        return {f"{self.name}.w": self.w, f"{self.name}.b": self.b}

    def grads(self):
        return {f"{self.name}.w": self.dw, f"{self.name}.b": self.db}


class AttentionLayer:
    def __init__(self, d_model: int, rng: np.random.Generator, idx: int,
                 mode: str, block_size: int, window_blocks: int):
        self.idx = idx
        self.mode = mode
        self.block_size = block_size
        self.window_blocks = window_blocks
        scale = np.sqrt(1.0 / d_model)
        self.wq = rng.normal(0, scale, (d_model, d_model))
        self.wk = rng.normal(0, scale, (d_model, d_model))
        self.wv = rng.normal(0, scale, (d_model, d_model))
        self._zero_grad()

    def _zero_grad(self):
        self.dwq = np.zeros_like(self.wq)
        self.dwk = np.zeros_like(self.wk)
        self.dwv = np.zeros_like(self.wv)

    def forward(self, x, global_pos, defect_pos, memory: MemoryBook):
        self.x = x
        q = x @ self.wq
        k = x @ self.wk
        v = x @ self.wv
        layer = f"attn{self.idx}"
        book = memory.tracker(layer)
        book.reserve(f"{layer}.q", q.shape)
        book.reserve(f"{layer}.k", k.shape)
        book.reserve(f"{layer}.v", v.shape)
        if self.mode == "full":
            out, self.cache = dense_attention_forward(q, k, v, book, layer)
        else:
            out, self.cache = sparse_attention_forward(
                q, k, v, self.block_size, self.window_blocks,
                global_pos, defect_pos, book, layer,
            )
        # 残差连接
        return out + x

    def backward(self, d_residual, v, memory):
        layer = f"attn{self.idx}"
        d_out = d_residual.copy()  # 残差直通
        d_q, d_k, d_v = attention_backward(
            self.cache, v, d_out, memory.tracker(layer), layer
        )
        x_flat = self.x.reshape(-1, self.x.shape[-1])
        self.dwq += x_flat.T @ d_q.reshape(-1, d_q.shape[-1])
        self.dwk += x_flat.T @ d_k.reshape(-1, d_k.shape[-1])
        self.dwv += x_flat.T @ d_v.reshape(-1, d_v.shape[-1])
        d_x = (
            d_q @ self.wq.T
            + d_k @ self.wk.T
            + d_v @ self.wv.T
        )
        return d_x + d_residual

    def params(self):
        return {f"attn{self.idx}.wq": self.wq, f"attn{self.idx}.wk": self.wk,
                f"attn{self.idx}.wv": self.wv}

    def grads(self):
        return {f"attn{self.idx}.wq": self.dwq, f"attn{self.idx}.dwk": self.dwk,
                f"attn{self.idx}.dwv": self.dwv}


class FeedForward:
    def __init__(self, d_model: int, d_hidden: int, rng: np.random.Generator,
                 idx: int):
        self.fc1 = Linear(d_model, d_hidden, rng, f"ffn{idx}.fc1")
        self.fc2 = Linear(d_hidden, d_model, rng, f"ffn{idx}.fc2")

    def forward(self, x):
        self.x = x
        h = self.fc1.forward(x)
        self.h_pre = h
        h = np.maximum(h, 0.0)
        self.h = h
        out = self.fc2.forward(h)
        return out + x

    def backward(self, d_residual):
        d_out = self.fc2.backward(d_residual)
        d_out = d_out * (self.h_pre > 0)
        d_out = self.fc1.backward(d_out)
        return d_out + d_residual


@dataclass
class ModelConfig:
    vocab_size: int = VOCAB_SIZE
    d_model: int = 24
    d_hidden: int = 48
    n_layers: int = 2
    n_labels: int = NUM_LABELS
    mode: str = "sparse"               # "sparse" | "full"
    block_size: int = 8
    window_blocks: int = 1
    seed: int = 2026


class DefectExtractor:
    def __init__(self, config: ModelConfig):
        self.config = config
        rng = np.random.default_rng(config.seed)
        self.embed = rng.normal(
            0, np.sqrt(1.0 / config.d_model),
            size=(config.vocab_size, config.d_model),
        )
        self.attn_layers = [
            AttentionLayer(config.d_model, rng, i, config.mode,
                           config.block_size, config.window_blocks)
            for i in range(config.n_layers)
        ]
        self.ffn_layers = [
            FeedForward(config.d_model, config.d_hidden, rng, i)
            for i in range(config.n_layers)
        ]
        self.classifier = Linear(config.d_model, config.n_labels, rng, "classifier")
        self.memory = MemoryBook()
        self._book_built = False

    def _positions(self, batch_windows):
        b, seq_len = batch_windows.token_ids.shape
        global_pos, defect_pos = [], []
        for i, win in enumerate(batch_windows.windows):
            global_pos.extend([(i, p) for p in win.global_pos])
            defect_pos.extend([(i, p) for p in win.defect_pos])
        # 注意力实现按批次共享连接模式，取并集位置（所有窗口同长、结构近似）
        g_union = sorted({int(p) for _, p in global_pos})
        d_union = sorted({int(p) for _, p in defect_pos})
        return np.array(g_union, dtype=int), np.array(d_union, dtype=int)

    def forward(self, batch_windows):
        ids = batch_windows.token_ids
        self._last_ids = ids
        x = self.embed[ids]
        if not self._book_built:
            self.memory = MemoryBook()
            self._book_built = True
        else:
            # 新一轮前向：重置各层峰值统计，但保留 tracker 结构
            for tracker in self.memory.trackers.values():
                tracker.forward_peak = 0
                tracker.backward_peak = 0
                tracker.saved_peak = 0
                tracker.saved_bytes = 0
                tracker._retained = {}
                tracker._retained_bytes = 0
        self.memory.tracker("embed").reserve("embed.x", x.shape)
        global_pos, defect_pos = self._positions(batch_windows)
        self._global_pos, self._defect_pos = global_pos, defect_pos
        self._v_per_layer = []
        for attn, ffn in zip(self.attn_layers, self.ffn_layers):
            v = x @ attn.wv
            self._v_per_layer.append(v)
            x = attn.forward(x, global_pos, defect_pos, self.memory)
            x = ffn.forward(x)
        logits = self.classifier.forward(x)
        self.memory.tracker("classifier").reserve("logits", logits.shape)
        return logits

    def backward(self, d_logits):
        for tracker in self.memory.trackers.values():
            tracker.enter_phase("backward")
        d_x = self.classifier.backward(d_logits)
        for attn, ffn, v in zip(
            reversed(self.attn_layers),
            reversed(self.ffn_layers),
            reversed(self._v_per_layer),
        ):
            d_x = ffn.backward(d_x)
            d_x = attn.backward(d_x, v, self.memory)
        # 嵌入梯度
        d_embed = np.zeros_like(self.embed)
        ids = self._last_ids
        np.add.at(d_embed, ids.reshape(-1), d_x.reshape(-1, d_x.shape[-1]))
        self.d_embed = d_embed

    def zero_grad(self):
        for layer in self.attn_layers:
            layer._zero_grad()
        for ffn in self.ffn_layers:
            ffn.fc1.dw.fill(0)
            ffn.fc1.db.fill(0)
            ffn.fc2.dw.fill(0)
            ffn.fc2.db.fill(0)
        self.classifier.dw.fill(0)
        self.classifier.db.fill(0)

    def state_dict(self):
        state = {"embed": self.embed, "config": self.config.__dict__}
        for layer in self.attn_layers:
            state.update(layer.params())
        for ffn in self.ffn_layers:
            state.update(ffn.fc1.params())
            state.update(ffn.fc2.params())
        state.update(self.classifier.params())
        return state

    def load_state_dict(self, state):
        self.embed = state["embed"].copy()
        for layer in self.attn_layers:
            layer.wq = state[f"attn{layer.idx}.wq"].copy()
            layer.wk = state[f"attn{layer.idx}.wk"].copy()
            layer.wv = state[f"attn{layer.idx}.wv"].copy()
        for ffn in self.ffn_layers:
            ffn.fc1.w = state[f"{ffn.fc1.name}.w"].copy()
            ffn.fc1.b = state[f"{ffn.fc1.name}.b"].copy()
            ffn.fc2.w = state[f"{ffn.fc2.name}.w"].copy()
            ffn.fc2.b = state[f"{ffn.fc2.name}.b"].copy()
        self.classifier.w = state["classifier.w"].copy()
        self.classifier.b = state["classifier.b"].copy()

    def predict(self, batch_windows):
        logits = self.forward(batch_windows)
        return np.argmax(logits, axis=-1)
