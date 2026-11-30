"""仅依赖 NumPy 的 CBOW 小语言模型（手写前向与反向）。"""

from __future__ import annotations

import numpy as np


class CBOWModel:
    """上下文词向量均值 -> 隐藏层(tanh) -> 目标词 softmax。"""

    def __init__(self, vocab_size: int, embed_dim: int = 16, hidden_dim: int = 32,
                 seed: int = 7):
        rng = np.random.default_rng(seed)
        scale_embed = 1.0 / np.sqrt(vocab_size)
        scale_hidden = 1.0 / np.sqrt(embed_dim)
        self.W_embed = rng.normal(0.0, scale_embed, size=(vocab_size, embed_dim))
        self.W1 = rng.normal(0.0, scale_hidden, size=(embed_dim, hidden_dim))
        self.b1 = np.zeros(hidden_dim)
        self.W2 = rng.normal(0.0, scale_hidden, size=(hidden_dim, vocab_size))
        self.b2 = np.zeros(vocab_size)
        self._cache: dict | None = None

    def forward(self, contexts: np.ndarray, targets: np.ndarray) -> float:
        # contexts: (B, C) 词 id；targets: (B,) 目标词 id。
        embedding = self.W_embed[contexts].mean(axis=1)
        pre_activation = embedding @ self.W1 + self.b1
        hidden = np.tanh(pre_activation)
        logits = hidden @ self.W2 + self.b2
        logits -= logits.max(axis=1, keepdims=True)
        exp_logits = np.exp(logits)
        probs = exp_logits / exp_logits.sum(axis=1, keepdims=True)
        batch_size = targets.shape[0]
        target_probs = probs[np.arange(batch_size), targets]
        loss = float(-np.log(np.clip(target_probs, 1e-12, 1.0)).mean())
        self._cache = {
            "contexts": contexts,
            "embedding": embedding,
            "hidden": hidden,
            "probs": probs,
            "targets": targets,
            "batch_size": batch_size,
        }
        return loss

    def backward(self, learning_rate: float) -> None:
        if self._cache is None:
            raise RuntimeError("backward 之前必须先调用 forward。")
        contexts = self._cache["contexts"]
        embedding = self._cache["embedding"]
        hidden = self._cache["hidden"]
        probs = self._cache["probs"]
        targets = self._cache["targets"]
        batch_size = self._cache["batch_size"]

        d_logits = probs.copy()
        d_logits[np.arange(batch_size), targets] -= 1.0
        d_logits /= batch_size

        dW2 = hidden.T @ d_logits
        db2 = d_logits.sum(axis=0)
        d_hidden = d_logits @ self.W2.T
        d_pre = d_hidden * (1.0 - hidden**2)
        dW1 = embedding.T @ d_pre
        db1 = d_pre.sum(axis=0)
        d_embedding = d_pre @ self.W1.T

        dW_embed = np.zeros_like(self.W_embed)
        context_count = contexts.shape[1]
        # 均值聚合的梯度按上下文位置等分回传。
        contribution = d_embedding / context_count
        for position in range(context_count):
            np.add.at(dW_embed, contexts[:, position], contribution)

        self.W_embed -= learning_rate * dW_embed
        self.W1 -= learning_rate * dW1
        self.b1 -= learning_rate * db1
        self.W2 -= learning_rate * dW2
        self.b2 -= learning_rate * db2
        self._cache = None

    def predict_proba(self, contexts: np.ndarray) -> np.ndarray:
        embedding = self.W_embed[contexts].mean(axis=1)
        hidden = np.tanh(embedding @ self.W1 + self.b1)
        logits = hidden @ self.W2 + self.b2
        logits -= logits.max(axis=1, keepdims=True)
        exp_logits = np.exp(logits)
        return exp_logits / exp_logits.sum(axis=1, keepdims=True)
