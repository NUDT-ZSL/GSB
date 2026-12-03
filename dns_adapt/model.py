"""Small character-level Transformer and multi-step autoregressive loss.

Architecture (pre-norm): token + positional embedding, ``n_layers`` blocks of
(causal self-attention, feed-forward, layer normalization) with residual
connections, then a linear language-model head. The forward produces a single
set of hidden states; the same states are reused for every prediction step k
by reading the target at ``t + k``.
"""

from __future__ import annotations

import numpy as np

from .data_pipeline import PAD_ID
from .layers import CausalSelfAttention, Embedding, LayerNorm, Linear, ReLU
from .rng import seed_state


class FeedForward:
    def __init__(self, dim: int, ff_dim: int, rng):
        self.fc1 = Linear(dim, ff_dim, rng)
        self.relu = ReLU()
        self.fc2 = Linear(ff_dim, dim, rng)
        self._layers = [("ff1", self.fc1), ("ff2", self.fc2)]

    def params(self):
        out = {}
        for name, layer in self._layers:
            for pname, value in layer.params().items():
                out[f"{name}.{pname}"] = value
        return out

    def grads(self):
        out = {}
        for name, layer in self._layers:
            for pname, value in layer.grads().items():
                out[f"{name}.{pname}"] = value
        return out

    def set_params(self, params):
        self.fc1.set_params({p.split(".", 1)[1]: v for p, v in params.items() if p.startswith("ff1.")})
        self.fc2.set_params({p.split(".", 1)[1]: v for p, v in params.items() if p.startswith("ff2.")})

    def forward(self, x):
        return self.fc2.forward(self.relu.forward(self.fc1.forward(x)))

    def backward(self, dout):
        return self.fc1.backward(self.relu.backward(self.fc2.backward(dout)))


class TransformerBlock:
    def __init__(self, dim, n_heads, ff_dim, eps, rng):
        self.ln1 = LayerNorm(dim, eps)
        self.attn = CausalSelfAttention(dim, n_heads, rng)
        self.ln2 = LayerNorm(dim, eps)
        self.ffn = FeedForward(dim, ff_dim, rng)

    def params(self):
        out = {}
        for name, module in self._modules():
            for pname, value in module.params().items():
                out[f"{name}.{pname}"] = value
        return out

    def grads(self):
        out = {}
        for name, module in self._modules():
            for pname, value in module.grads().items():
                out[f"{name}.{pname}"] = value
        return out

    def set_params(self, params):
        for name, module in self._modules():
            module.set_params({p[len(name) + 1:]: v for p, v in params.items() if p.startswith(name + ".")})

    def _modules(self):
        return [("ln1", self.ln1), ("attn", self.attn), ("ln2", self.ln2), ("ffn", self.ffn)]

    def forward(self, x):
        x = x + self.attn.forward(self.ln1.forward(x))
        x = x + self.ffn.forward(self.ln2.forward(x))
        return x

    def backward(self, dout):
        grad_residual = dout
        dffn = self.ffn.backward(grad_residual)
        grad_after_attn = grad_residual + self.ln2.backward(dffn)
        dattn = self.attn.backward(grad_after_attn)
        return grad_after_attn + self.ln1.backward(dattn)


class TransformerLM:
    def __init__(self, cfg: dict, vocab_size: int, window: int, seed: int):
        model_cfg = cfg["model"]
        self.cfg = cfg
        self.vocab_size = vocab_size
        self.window = window
        self.dim = model_cfg["embed_dim"]
        rng = seed_state(seed, "model_init")
        self.token_emb = Embedding(vocab_size, self.dim, rng)
        self.pos_emb = Embedding(window, self.dim, rng)
        self.blocks = [
            TransformerBlock(self.dim, model_cfg["n_heads"], model_cfg["ff_dim"],
                             model_cfg["ln_eps"], rng)
            for _ in range(model_cfg["n_layers"])
        ]
        self.ln_f = LayerNorm(self.dim, model_cfg["ln_eps"])
        self.head = Linear(self.dim, vocab_size, rng)
        self._ids = None

    def params(self) -> dict:
        out = {f"token_emb.{k}": v for k, v in self.token_emb.params().items()}
        out.update({f"pos_emb.{k}": v for k, v in self.pos_emb.params().items()})
        for idx, block in enumerate(self.blocks):
            out.update({f"block{idx}.{k}": v for k, v in block.params().items()})
        out.update({f"ln_f.{k}": v for k, v in self.ln_f.params().items()})
        out.update({f"head.{k}": v for k, v in self.head.params().items()})
        return out

    def grads(self) -> dict:
        out = {f"token_emb.{k}": v for k, v in self.token_emb.grads().items()}
        out.update({f"pos_emb.{k}": v for k, v in self.pos_emb.grads().items()})
        for idx, block in enumerate(self.blocks):
            out.update({f"block{idx}.{k}": v for k, v in block.grads().items()})
        out.update({f"ln_f.{k}": v for k, v in self.ln_f.grads().items()})
        out.update({f"head.{k}": v for k, v in self.head.grads().items()})
        return out

    def set_params(self, params: dict) -> None:
        self.token_emb.set_params({k.split(".", 1)[1]: v for k, v in params.items() if k.startswith("token_emb.")})
        self.pos_emb.set_params({k.split(".", 1)[1]: v for k, v in params.items() if k.startswith("pos_emb.")})
        for idx, block in enumerate(self.blocks):
            block.set_params({k[len(f"block{idx}."):]: v for k, v in params.items() if k.startswith(f"block{idx}.")})
        self.ln_f.set_params({k.split(".", 1)[1]: v for k, v in params.items() if k.startswith("ln_f.")})
        self.head.set_params({k.split(".", 1)[1]: v for k, v in params.items() if k.startswith("head.")})

    def forward(self, ids: np.ndarray) -> np.ndarray:
        self._ids = ids
        batch, seq = ids.shape
        positions = np.arange(seq)[None, :].repeat(batch, axis=0)
        h = self.token_emb.forward(ids) + self.pos_emb.forward(positions)
        for block in self.blocks:
            h = block.forward(h)
        h = self.ln_f.forward(h)
        return self.head.forward(h)

    def backward(self, dlogits: np.ndarray) -> None:
        dh = self.head.backward(dlogits)
        dh = self.ln_f.backward(dh)
        for block in reversed(self.blocks):
            dh = block.backward(dh)
        positions = np.arange(self._ids.shape[1])[None, :].repeat(self._ids.shape[0], axis=0)
        self.pos_emb.backward(dh)
        self.token_emb.backward(dh)


def _stable_log_softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=-1, keepdims=True)
    return shifted - np.log(np.exp(shifted).sum(axis=-1, keepdims=True))


def multi_step_loss(model: TransformerLM, batch: dict, k_list: list[int]):
    """Mean masked cross-entropy averaged across all steps and valid targets.

    Returns the scalar loss, a per-step dict of mean losses, valid counts and
    the gradient w.r.t. logits so the model backward can continue.
    """
    logits = model.forward(batch["x"])
    log_probs = _stable_log_softmax(logits)
    total_valid = sum(int(batch["masks"][k].sum()) for k in k_list)
    total_nll = 0.0
    per_step = {}
    dlogits = np.zeros_like(logits)

    for k in k_list:
        target = batch["targets"][k]
        mask = batch["masks"][k]
        n_valid = int(mask.sum())
        if n_valid == 0 or total_valid == 0:
            per_step[k] = {"loss": 0.0, "valid": 0}
            continue
        gathered = log_probs[np.arange(logits.shape[0])[:, None],
                             np.arange(logits.shape[1])[None, :], target]
        nll = -gathered[mask]
        step_loss = float(nll.mean())
        total_nll += nll.sum()
        per_step[k] = {"loss": step_loss, "valid": n_valid}

        softmax = np.exp(log_probs)
        rows, cols = np.nonzero(mask)
        grad = np.zeros_like(logits)
        grad[rows, cols, :] = softmax[rows, cols, :] / total_valid
        grad[rows, cols, target[rows, cols]] -= 1.0 / total_valid
        dlogits += grad

    mean_loss = total_nll / max(total_valid, 1)
    return mean_loss, per_step, dlogits


def token_nll(model: TransformerLM, ids: np.ndarray, k: int = 1) -> np.ndarray:
    """Per-position NLL for t -> t+k, ignoring PAD targets (scoring entrypoint)."""
    logits = model.forward(ids)
    log_probs = _stable_log_softmax(logits)
    target = np.full(ids.shape, PAD_ID, dtype=np.int64)
    target[:, :-k] = ids[:, k:]
    valid = target != PAD_ID
    gathered = log_probs[np.arange(ids.shape[0])[:, None],
                         np.arange(ids.shape[1])[None, :], target]
    nll = -gathered
    nll[~valid] = np.nan
    return nll

