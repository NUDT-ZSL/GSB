"""NumPy-only neural layers with explicit forward/backward.

Every layer exposes:
  * ``params()`` / ``grads()`` - named parameter and gradient dictionaries;
  * ``forward(x, ...)``      - caches intermediates needed for the backward;
  * ``backward(dout)``       - returns input gradient, accumulates parameter grads.
No autograd engine is used: this is the hand-written backprop required by
requirement 3.
"""

from __future__ import annotations

import numpy as np


class Linear:
    def __init__(self, in_dim: int, out_dim: int, rng: np.random.RandomState):
        scale = np.sqrt(1.0 / in_dim)
        self.W = rng.uniform(-scale, scale, size=(in_dim, out_dim)).astype(np.float64)
        self.b = np.zeros(out_dim, dtype=np.float64)
        self.dW = np.zeros_like(self.W)
        self.db = np.zeros_like(self.b)
        self._x = None

    def params(self):
        return {"W": self.W, "b": self.b}

    def grads(self):
        return {"W": self.dW, "b": self.db}

    def set_params(self, params: dict) -> None:
        self.W = params["W"].copy()
        self.b = params["b"].copy()

    def forward(self, x: np.ndarray) -> np.ndarray:
        self._x = x
        return x @ self.W + self.b

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x_2d = self._x.reshape(-1, self.W.shape[0])
        dout_2d = dout.reshape(-1, self.W.shape[1])
        self.dW = x_2d.T @ dout_2d
        self.db = dout_2d.sum(axis=0)
        dx = dout_2d @ self.W.T
        return dx.reshape(self._x.shape)


class LayerNorm:
    def __init__(self, dim: int, eps: float = 1e-5):
        self.gamma = np.ones(dim, dtype=np.float64)
        self.beta = np.zeros(dim, dtype=np.float64)
        self.eps = eps
        self.dgamma = np.zeros_like(self.gamma)
        self.dbeta = np.zeros_like(self.beta)
        self._cache = None

    def params(self):
        return {"gamma": self.gamma, "beta": self.beta}

    def grads(self):
        return {"gamma": self.dgamma, "beta": self.dbeta}

    def set_params(self, params: dict) -> None:
        self.gamma = params["gamma"].copy()
        self.beta = params["beta"].copy()

    def forward(self, x: np.ndarray) -> np.ndarray:
        mu = x.mean(axis=-1, keepdims=True)
        centered = x - mu
        var = (centered ** 2).mean(axis=-1, keepdims=True)
        std = np.sqrt(var + self.eps)
        normed = centered / std
        out = self.gamma * normed + self.beta
        self._cache = (centered, std, normed)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        _centered, std, normed = self._cache
        dim = dout.shape[-1]
        dout_2d = dout.reshape(-1, dim)
        normed_2d = normed.reshape(-1, dim)
        self.dgamma = (dout_2d * normed_2d).sum(axis=0)
        self.dbeta = dout_2d.sum(axis=0)
        dnormed_2d = dout_2d * self.gamma
        inv_std = (1.0 / std).reshape(-1, 1)
        mean_d = dnormed_2d.mean(axis=-1, keepdims=True)
        mean_dn = (dnormed_2d * normed_2d).mean(axis=-1, keepdims=True)
        dx_2d = inv_std * (dnormed_2d - mean_d - normed_2d * mean_dn)
        return dx_2d.reshape(dout.shape)


class Embedding:
    def __init__(self, vocab_size: int, dim: int, rng: np.random.RandomState):
        scale = np.sqrt(1.0 / dim)
        self.E = rng.uniform(-scale, scale, size=(vocab_size, dim)).astype(np.float64)
        self.dE = np.zeros_like(self.E)
        self._ids = None

    def params(self):
        return {"E": self.E}

    def grads(self):
        return {"E": self.dE}

    def set_params(self, params: dict) -> None:
        self.E = params["E"].copy()

    def forward(self, ids: np.ndarray) -> np.ndarray:
        self._ids = ids
        return self.E[ids]

    def backward(self, dout: np.ndarray) -> None:
        dE = np.zeros_like(self.E)
        np.add.at(dE, self._ids.ravel(), dout.reshape(-1, dout.shape[-1]))
        self.dE = dE
        return None


class ReLU:
    def __init__(self):
        self._mask = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        self._mask = x > 0
        return x * self._mask

    def backward(self, dout: np.ndarray) -> np.ndarray:
        return dout * self._mask


class CausalSelfAttention:
    """Multi-head scaled dot-product attention with a strictly causal mask."""

    def __init__(self, dim: int, n_heads: int, rng: np.random.RandomState):
        assert dim % n_heads == 0
        self.dim = dim
        self.n_heads = n_heads
        self.head_dim = dim // n_heads
        self.q_proj = Linear(dim, dim, rng)
        self.k_proj = Linear(dim, dim, rng)
        self.v_proj = Linear(dim, dim, rng)
        self.out_proj = Linear(dim, dim, rng)
        self._cache = None

    def params(self):
        out = {}
        for name, layer in self._linears():
            for pname, value in layer.params().items():
                out[f"{name}.{pname}"] = value
        return out

    def grads(self):
        out = {}
        for name, layer in self._linears():
            for pname, value in layer.grads().items():
                out[f"{name}.{pname}"] = value
        return out

    def set_params(self, params: dict) -> None:
        for name, layer in self._linears():
            layer.set_params({p.split(".", 1)[1]: v for p, v in params.items() if p.startswith(name + ".")})

    def _linears(self):
        return [("q_proj", self.q_proj), ("k_proj", self.k_proj),
                ("v_proj", self.v_proj), ("out_proj", self.out_proj)]

    def _split_heads(self, x):
        batch, seq, _ = x.shape
        return x.reshape(batch, seq, self.n_heads, self.head_dim).transpose(0, 2, 1, 3)

    def _merge_heads(self, x):
        batch, _, seq, _ = x.shape
        return x.transpose(0, 2, 1, 3).reshape(batch, seq, self.dim)

    def forward(self, x: np.ndarray) -> np.ndarray:
        batch, seq, _ = x.shape
        q = self._split_heads(self.q_proj.forward(x))
        k = self._split_heads(self.k_proj.forward(x))
        v = self._split_heads(self.v_proj.forward(x))
        scores = q @ k.transpose(0, 1, 3, 2) / np.sqrt(self.head_dim)
        causal = np.triu(np.ones((seq, seq), dtype=bool), k=1)
        scores = np.where(causal, -1e9, scores)
        scores -= scores.max(axis=-1, keepdims=True)
        exp_scores = np.exp(scores)
        attn = exp_scores / exp_scores.sum(axis=-1, keepdims=True)
        attended = attn @ v
        merged = self._merge_heads(attended)
        out = self.out_proj.forward(merged)
        self._cache = (q, k, v, attn, x.shape)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        q, k, v, attn, (batch, seq, dim) = self._cache
        dmerged = self.out_proj.backward(dout)
        dattended = dmerged.reshape(batch, seq, self.n_heads, self.head_dim).transpose(0, 2, 1, 3)

        dv = attn.transpose(0, 1, 3, 2) @ dattended
        dattn = dattended @ v.transpose(0, 1, 3, 2)
        # softmax backward along the last axis
        dscores = attn * (dattn - (dattn * attn).sum(axis=-1, keepdims=True))
        dscores = np.where(np.triu(np.ones((seq, seq), dtype=bool), k=1), 0.0, dscores)

        dq = (dscores @ k) / np.sqrt(self.head_dim)
        dk = (dscores.transpose(0, 1, 3, 2) @ q) / np.sqrt(self.head_dim)

        dq_merged = self._merge_heads(dq)
        dk_merged = self._merge_heads(dk)
        dv_merged = self._merge_heads(dv)
        dx = self.q_proj.backward(dq_merged)
        dx += self.k_proj.backward(dk_merged)
        dx += self.v_proj.backward(dv_merged)
        return dx

