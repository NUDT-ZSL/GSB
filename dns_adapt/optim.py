"""Adam optimizer operating on flat named parameter dictionaries."""

from __future__ import annotations

import numpy as np


class Adam:
    def __init__(self, params: dict, lr: float, betas, eps: float, grad_clip: float):
        self.lr = lr
        self.beta1, self.beta2 = betas
        self.eps = eps
        self.grad_clip = grad_clip
        self.t = 0
        self.m = {name: np.zeros_like(value) for name, value in params.items()}
        self.v = {name: np.zeros_like(value) for name, value in params.items()}

    def step(self, params: dict, grads: dict) -> float:
        self.t += 1
        flat = np.concatenate([np.asarray(grads[name]).ravel() for name in params])
        norm = float(np.linalg.norm(flat))
        scale = 1.0
        if norm > self.grad_clip and norm > 0:
            scale = self.grad_clip / norm
        for name in params:
            grad = grads[name] * scale
            self.m[name] = self.beta1 * self.m[name] + (1 - self.beta1) * grad
            self.v[name] = self.beta2 * self.v[name] + (1 - self.beta2) * grad ** 2
            m_hat = self.m[name] / (1 - self.beta1 ** self.t)
            v_hat = self.v[name] / (1 - self.beta2 ** self.t)
            params[name] -= self.lr * m_hat / (np.sqrt(v_hat) + self.eps)
        return norm

    def state(self) -> dict:
        return {"t": self.t,
                "m": {k: v.tolist() for k, v in self.m.items()},
                "v": {k: v.tolist() for k, v in self.v.items()}}

    def load_state(self, blob: dict, params: dict) -> None:
        self.t = int(blob["t"])
        self.m = {k: np.asarray(blob["m"][k], dtype=np.float64) for k in params}
        self.v = {k: np.asarray(blob["v"][k], dtype=np.float64) for k in params}

