from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np


EPS = 1e-8
GELU_C = 0.7978845608028654
GELU_A = 0.044715


def _gelu(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    u = GELU_C * (x + GELU_A * x * x * x)
    t = np.tanh(u)
    out = 0.5 * x * (1.0 + t)
    grad = 0.5 * (1.0 + t) + 0.5 * x * (1.0 - t * t) * GELU_C * (
        1.0 + 3.0 * GELU_A * x * x
    )
    return out, grad


def _rmsnorm_forward(x: np.ndarray, gamma: np.ndarray) -> tuple[np.ndarray, tuple[Any, ...]]:
    inv = 1.0 / np.sqrt(np.mean(x * x, axis=-1, keepdims=True) + EPS)
    xhat = x * inv
    out = xhat * gamma
    return out, (x, gamma, inv, xhat)


def _rmsnorm_backward(dout: np.ndarray, cache: tuple[Any, ...]) -> tuple[np.ndarray, np.ndarray]:
    x, gamma, inv, xhat = cache
    dzhat = dout * gamma
    dgamma = np.sum(dout * xhat, axis=(0, 1))
    inner = np.sum(dzhat * x, axis=-1, keepdims=True)
    dx = inv * dzhat - x * (inv**3) * inner / x.shape[-1]
    return dx, dgamma


class TinyCausalLM:
    """A one-block character-level causal transformer with hand-written gradients."""

    def __init__(
        self,
        vocab_size: int,
        max_len: int,
        d_model: int = 32,
        d_hidden: int = 64,
        seed: int = 42,
    ):
        self.vocab_size = int(vocab_size)
        self.max_len = int(max_len)
        self.d_model = int(d_model)
        self.d_hidden = int(d_hidden)
        self.config = {
            "vocab_size": self.vocab_size,
            "max_len": self.max_len,
            "d_model": self.d_model,
            "d_hidden": self.d_hidden,
        }
        rng = np.random.default_rng(int(seed))
        d = self.d_model
        h = self.d_hidden
        self.params: dict[str, np.ndarray] = {
            "E": rng.normal(0.0, 0.08, size=(self.vocab_size, d)),
            "P": rng.normal(0.0, 0.02, size=(self.max_len, d)),
            "g1": np.ones(d, dtype=np.float64),
            "Wq": rng.normal(0.0, 0.08, size=(d, d)),
            "bq": np.zeros(d),
            "Wk": rng.normal(0.0, 0.08, size=(d, d)),
            "bk": np.zeros(d),
            "Wv": rng.normal(0.0, 0.08, size=(d, d)),
            "bv": np.zeros(d),
            "Wo": rng.normal(0.0, 0.08, size=(d, d)),
            "bo": np.zeros(d),
            "g2": np.ones(d, dtype=np.float64),
            "W1": rng.normal(0.0, 0.12, size=(d, h)),
            "b1": np.zeros(h),
            "W2": rng.normal(0.0, 0.12, size=(h, d)),
            "b2": np.zeros(d),
            "g3": np.ones(d, dtype=np.float64),
            "Wout": rng.normal(0.0, 0.05, size=(d, self.vocab_size)),
            "bout": np.zeros(self.vocab_size),
        }

    def _forward(self, x: np.ndarray, keep_cache: bool = False):
        p = self.params
        batch, seq_len = x.shape
        if seq_len > self.max_len:
            raise ValueError(f"sequence length {seq_len} exceeds max_len {self.max_len}")
        h = p["E"][x] + p["P"][:seq_len][None, :, :]
        z1, cache1 = _rmsnorm_forward(h, p["g1"])
        q = z1 @ p["Wq"] + p["bq"]
        k = z1 @ p["Wk"] + p["bk"]
        v = z1 @ p["Wv"] + p["bv"]
        scale = 1.0 / np.sqrt(self.d_model)
        scores = (q @ k.transpose(0, 2, 1)) * scale
        mask = np.triu(np.ones((seq_len, seq_len), dtype=bool), k=1)
        scores = np.where(mask[None, :, :], -1e30, scores)
        scores_max = np.max(scores, axis=-1, keepdims=True)
        exp_scores = np.exp(scores - scores_max)
        attention = exp_scores / np.sum(exp_scores, axis=-1, keepdims=True)
        context = attention @ v
        h1 = h + (context @ p["Wo"] + p["bo"])
        z2, cache2 = _rmsnorm_forward(h1, p["g2"])
        ffn_pre = z2 @ p["W1"] + p["b1"]
        ffn_act, gelu_grad = _gelu(ffn_pre)
        ffn_out = ffn_act @ p["W2"] + p["b2"]
        h2 = h1 + ffn_out
        z3, cache3 = _rmsnorm_forward(h2, p["g3"])
        logits = z3 @ p["Wout"] + p["bout"]
        cache = None
        if keep_cache:
            cache = {
                "x": x,
                "h": h,
                "z1": z1,
                "cache1": cache1,
                "q": q,
                "k": k,
                "v": v,
                "attention": attention,
                "context": context,
                "h1": h1,
                "z2": z2,
                "cache2": cache2,
                "ffn_pre": ffn_pre,
                "ffn_act": ffn_act,
                "gelu_grad": gelu_grad,
                "ffn_out": ffn_out,
                "h2": h2,
                "z3": z3,
                "cache3": cache3,
                "scale": scale,
            }
        return logits, cache

    def logits(self, x: np.ndarray) -> np.ndarray:
        logits, _ = self._forward(x, keep_cache=False)
        return logits

    def loss_and_grads(
        self,
        x: np.ndarray,
        y: np.ndarray,
        valid_mask: np.ndarray,
    ) -> tuple[float, dict[str, np.ndarray], np.ndarray, np.ndarray]:
        logits, cache = self._forward(x, keep_cache=True)
        assert cache is not None
        p = self.params
        batch, seq_len, vocab = logits.shape
        valid = np.asarray(valid_mask, dtype=np.float64)
        token_count = float(valid.sum())
        if token_count <= 0:
            raise ValueError("batch has no valid target positions")

        logits_flat = logits.reshape(-1, vocab)
        y_flat = y.reshape(-1)
        row_max = np.max(logits_flat, axis=-1, keepdims=True)
        exp_logits = np.exp(logits_flat - row_max)
        probs = exp_logits / np.sum(exp_logits, axis=-1, keepdims=True)
        target_probs = probs[np.arange(len(y_flat)), y_flat]
        token_losses = -np.log(np.maximum(target_probs, 1e-300)).reshape(valid.shape)
        loss = float(np.sum(token_losses * valid) / token_count)

        dlogits = probs
        dlogits[np.arange(len(y_flat)), y_flat] -= 1.0
        dlogits = (dlogits.reshape(batch, seq_len, vocab) * valid[:, :, None]) / token_count

        grads: dict[str, np.ndarray] = {}
        z3_flat = cache["z3"].reshape(-1, self.d_model)
        dlogits_flat = dlogits.reshape(-1, vocab)
        grads["Wout"] = z3_flat.T @ dlogits_flat
        grads["bout"] = dlogits_flat.sum(axis=0)
        dz3 = dlogits @ p["Wout"].T
        dh2, grads["g3"] = _rmsnorm_backward(dz3, cache["cache3"])

        ffn_act_flat = cache["ffn_act"].reshape(-1, self.d_hidden)
        dh2_flat = dh2.reshape(-1, self.d_model)
        grads["W2"] = ffn_act_flat.T @ dh2_flat
        grads["b2"] = dh2_flat.sum(axis=0)
        dffn_act = dh2 @ p["W2"].T
        dffn_pre = dffn_act * cache["gelu_grad"]
        z2_flat = cache["z2"].reshape(-1, self.d_model)
        dffn_pre_flat = dffn_pre.reshape(-1, self.d_hidden)
        grads["W1"] = z2_flat.T @ dffn_pre_flat
        grads["b1"] = dffn_pre_flat.sum(axis=0)
        dz2 = dffn_pre @ p["W1"].T
        dh1_from_ffn, grads["g2"] = _rmsnorm_backward(dz2, cache["cache2"])
        dh1 = dh2 + dh1_from_ffn

        context_flat = cache["context"].reshape(-1, self.d_model)
        dh1_flat = dh1.reshape(-1, self.d_model)
        grads["Wo"] = context_flat.T @ dh1_flat
        grads["bo"] = dh1_flat.sum(axis=0)
        dcontext = dh1 @ p["Wo"].T
        attention = cache["attention"]
        dv = attention.transpose(0, 2, 1) @ dcontext
        dattention = dcontext @ cache["v"].transpose(0, 2, 1)
        dscores = attention * (
            dattention - np.sum(dattention * attention, axis=-1, keepdims=True)
        )
        scale = cache["scale"]
        dq = (dscores @ cache["k"]) * scale
        dk = (dscores.transpose(0, 2, 1) @ cache["q"]) * scale
        z1_flat = cache["z1"].reshape(-1, self.d_model)
        grads["Wq"] = z1_flat.T @ dq.reshape(-1, self.d_model)
        grads["bq"] = dq.reshape(-1, self.d_model).sum(axis=0)
        grads["Wk"] = z1_flat.T @ dk.reshape(-1, self.d_model)
        grads["bk"] = dk.reshape(-1, self.d_model).sum(axis=0)
        grads["Wv"] = z1_flat.T @ dv.reshape(-1, self.d_model)
        grads["bv"] = dv.reshape(-1, self.d_model).sum(axis=0)
        dz1 = (
            dq @ p["Wq"].T
            + dk @ p["Wk"].T
            + dv @ p["Wv"].T
        )
        dh_from_norm, grads["g1"] = _rmsnorm_backward(dz1, cache["cache1"])
        dh = dh1 + dh_from_norm

        dE = np.zeros_like(p["E"])
        np.add.at(dE, cache["x"], dh)
        grads["E"] = dE
        dP = np.zeros_like(p["P"])
        dP[:seq_len] = np.sum(dh, axis=0)
        grads["P"] = dP
        return loss, grads, token_losses, logits

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(self.params)
        payload["__config__"] = np.asarray(
            json.dumps(self.config, sort_keys=True, separators=(",", ":"))
        )
        np.savez_compressed(path, **payload)

    @classmethod
    def load(cls, path: str | Path) -> "TinyCausalLM":
        with np.load(path, allow_pickle=False) as data:
            config = json.loads(str(data["__config__"]))
            model = cls(
                vocab_size=int(config["vocab_size"]),
                max_len=int(config["max_len"]),
                d_model=int(config["d_model"]),
                d_hidden=int(config["d_hidden"]),
                seed=0,
            )
            for key in model.params:
                model.params[key] = np.array(data[key], dtype=np.float64)
        return model


class Adam:
    def __init__(self, params: dict[str, np.ndarray], beta1: float = 0.9, beta2: float = 0.999):
        self.beta1 = beta1
        self.beta2 = beta2
        self.m = {key: np.zeros_like(value) for key, value in params.items()}
        self.v = {key: np.zeros_like(value) for key, value in params.items()}
        self.t = 0

    def step(
        self,
        params: dict[str, np.ndarray],
        grads: dict[str, np.ndarray],
        lr: float,
        clip_norm: float | None = 1.0,
    ) -> float:
        grad_norm = float(
            np.sqrt(sum(float(np.sum(g * g)) for g in grads.values()))
        )
        if clip_norm is not None and grad_norm > clip_norm and grad_norm > 0:
            factor = clip_norm / grad_norm
            grads = {key: value * factor for key, value in grads.items()}
            grad_norm = clip_norm
        self.t += 1
        eps = 1e-8
        for key, grad in grads.items():
            self.m[key] = self.beta1 * self.m[key] + (1.0 - self.beta1) * grad
            self.v[key] = self.beta2 * self.v[key] + (1.0 - self.beta2) * (grad * grad)
            mhat = self.m[key] / (1.0 - self.beta1**self.t)
            vhat = self.v[key] / (1.0 - self.beta2**self.t)
            params[key] -= lr * mhat / (np.sqrt(vhat) + eps)
        return grad_norm
