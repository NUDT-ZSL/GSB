"""Adam 优化器与批次容器。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..data.vocab import PAD_ID


@dataclass
class Batch:
    token_ids: np.ndarray
    labels: np.ndarray
    attention_mask: np.ndarray
    windows: list


def collate(windows: list) -> Batch:
    seq_len = len(windows[0].token_ids)
    token_ids = np.stack([w.token_ids for w in windows])
    labels = np.stack([w.labels for w in windows])
    attention_mask = np.stack([w.attention_mask for w in windows])
    return Batch(token_ids, labels, attention_mask, windows)


def fixed_order(n: int, seed: int) -> np.ndarray:
    """固定样本打乱顺序：两种注意力模式共用同一顺序。"""
    rng = np.random.default_rng(seed)
    order = np.arange(n)
    rng.shuffle(order)
    return order


class Adam:
    def __init__(self, model, lr: float = 0.01, betas=(0.9, 0.999),
                 eps: float = 1e-8):
        self.lr = lr
        self.b1, self.b2 = betas
        self.eps = eps
        self.t = 0
        self.m, self.v = {}, {}
        self.model = model

    def _flat_gradients(self):
        grads = {"embed": self.model.d_embed}
        for layer in self.model.attn_layers:
            grads[f"attn{layer.idx}.wq"] = layer.dwq
            grads[f"attn{layer.idx}.wk"] = layer.dwk
            grads[f"attn{layer.idx}.wv"] = layer.dwv
        for ffn in self.model.ffn_layers:
            grads[f"{ffn.fc1.name}.w"] = ffn.fc1.dw
            grads[f"{ffn.fc1.name}.b"] = ffn.fc1.db
            grads[f"{ffn.fc2.name}.w"] = ffn.fc2.dw
            grads[f"{ffn.fc2.name}.b"] = ffn.fc2.db
        grads["classifier.w"] = self.model.classifier.dw
        grads["classifier.b"] = self.model.classifier.db
        return grads

    def _flat_params(self):
        params = {"embed": self.model.embed}
        for layer in self.model.attn_layers:
            params[f"attn{layer.idx}.wq"] = layer.wq
            params[f"attn{layer.idx}.wk"] = layer.wk
            params[f"attn{layer.idx}.wv"] = layer.wv
        for ffn in self.model.ffn_layers:
            params[f"{ffn.fc1.name}.w"] = ffn.fc1.w
            params[f"{ffn.fc1.name}.b"] = ffn.fc1.b
            params[f"{ffn.fc2.name}.w"] = ffn.fc2.w
            params[f"{ffn.fc2.name}.b"] = ffn.fc2.b
        params["classifier.w"] = self.model.classifier.w
        params["classifier.b"] = self.model.classifier.b
        return params

    def step(self):
        self.t += 1
        grads = self._flat_gradients()
        params = self._flat_params()
        for name, g in grads.items():
            if name not in self.m:
                self.m[name] = np.zeros_like(g)
                self.v[name] = np.zeros_like(g)
            self.m[name] = self.b1 * self.m[name] + (1 - self.b1) * g
            self.v[name] = self.b2 * self.v[name] + (1 - self.b2) * g * g
            m_hat = self.m[name] / (1 - self.b1 ** self.t)
            v_hat = self.v[name] / (1 - self.b2 ** self.t)
            params[name] -= self.lr * m_hat / (np.sqrt(v_hat) + self.eps)
