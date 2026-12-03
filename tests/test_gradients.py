"""Finite-difference gradient check for the hand-written Transformer backward."""

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dns_adapt.model import TransformerLM, multi_step_loss


def tiny_cfg():
    return {
        "seed": 7,
        "model": {"embed_dim": 8, "n_heads": 2, "ff_dim": 16,
                  "n_layers": 1, "dropout": 0.0, "ln_eps": 1e-5},
    }


def make_batch(vocab_size, window, k_list):
    rng = np.random.RandomState(0)
    x = rng.randint(3, vocab_size, size=(4, window))
    batch = {"x": x, "targets": {}, "masks": {}}
    for k in k_list:
        target = np.full_like(x, 0)
        mask = np.zeros((4, window), dtype=bool)
        mask[:, :window - k] = True
        target[:, :window - k] = x[:, k:]
        batch["targets"][k] = target
        batch["masks"][k] = mask
    return batch


def loss_only(model, batch, k_list):
    loss, _, _ = multi_step_loss(model, batch, k_list)
    return loss


def main():
    vocab_size, window, k_list = 12, 6, [1, 3]
    cfg = tiny_cfg()
    model = TransformerLM(cfg, vocab_size, window, cfg["seed"])
    batch = make_batch(vocab_size, window, k_list)

    # Analytic gradients at the untouched baseline (clean forward/backward).
    loss, _, dlogits = multi_step_loss(model, batch, k_list)
    model.backward(dlogits)
    analytic = {name: grad.copy() for name, grad in model.grads().items()}

    checked = []
    eps = 1e-5
    rng = np.random.RandomState(1)
    params = model.params()
    names = ["token_emb.E", "pos_emb.E", "head.W", "head.b",
                 "block0.attn.q_proj.W", "block0.attn.out_proj.b",
                 "block0.ffn.ff1.W", "block0.ffn.ff2.b",
                 "block0.ln1.gamma", "ln_f.beta"]
    for name in names:
        param = params[name]
        flat_idx = rng.randint(param.size)
        idx = np.unravel_index(flat_idx, param.shape)
        original = param[idx]
        param[idx] = original + eps
        plus = loss_only(model, batch, k_list)
        param[idx] = original - eps
        minus = loss_only(model, batch, k_list)
        param[idx] = original
        # Restore clean forward caches at the baseline before the next probe.
        loss_only(model, batch, k_list)
        numeric = (plus - minus) / (2 * eps)
        analytic_value = analytic[name][idx]
        denom = max(1.0, abs(numeric), abs(analytic_value))
        rel = abs(numeric - analytic_value) / denom
        checked.append((name, float(numeric), float(analytic_value), rel))
        assert rel < 1e-4, f"{name}: numeric={numeric}, analytic={analytic_value}, rel={rel}"

    print(f"loss={loss:.6f}")
    for name, numeric, analytic, rel in checked:
        print(f"OK {name:28s} numeric={numeric:+.6f} analytic={analytic:+.6f} rel={rel:.2e}")
    print("gradient check passed")


if __name__ == "__main__":
    main()

