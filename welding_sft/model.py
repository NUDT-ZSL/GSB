"""NumPy 实现的小型因果语言模型：嵌入 + 位置嵌入 + tanh 投影 + 词表头。

前向返回“有效位置损失和”（未归一化），反向给出损失和对各参数的梯度，
便于跨微批次按有效 token 总数重新归一化（业务要求 2、3）。
"""

import json

import numpy as np

from .common import IGNORE_INDEX, make_rng

PARAM_NAMES = ("embed", "pos", "w1", "b1", "w2", "b2")


def init_params(vocab_size, block_size, d_model, d_hidden, seed):
    rng = make_rng(seed, 991)
    scale = 0.02
    return {
        "embed": rng.normal(0.0, scale, size=(vocab_size, d_model)),
        "pos": rng.normal(0.0, scale, size=(block_size, d_model)),
        "w1": rng.normal(0.0, scale, size=(d_model, d_hidden)),
        "b1": np.zeros(d_hidden),
        "w2": rng.normal(0.0, scale, size=(d_hidden, vocab_size)),
        "b2": np.zeros(vocab_size),
    }


def save_snapshot(path, params, meta=None):
    payload = {name: np.asarray(arr, dtype=np.float64) for name, arr in params.items()}
    payload["__meta__"] = np.frombuffer(
        json.dumps(meta or {}, ensure_ascii=False).encode("utf-8"), dtype=np.uint8)
    np.savez(path, **payload)


def load_snapshot(path):
    data = np.load(path, allow_pickle=False)
    params = {name: data[name].astype(np.float64) for name in PARAM_NAMES}
    meta = {}
    if "__meta__" in data:
        meta = json.loads(bytes(data["__meta__"].tolist()).decode("utf-8"))
    return params, meta


def _batch_arrays(blocks):
    input_ids = np.asarray([b["input_ids"] for b in blocks], dtype=np.int64)
    labels = np.asarray([b["labels"] for b in blocks], dtype=np.int64)
    return input_ids, labels


def forward(params, blocks):
    """返回 (loss_sum, n_valid, cache)。loss_sum 为有效位置的负对数似然和。"""
    input_ids, labels = _batch_arrays(blocks)
    valid = labels != IGNORE_INDEX
    n_valid = int(valid.sum())

    h_in = params["embed"][input_ids] + params["pos"][None, :, :]
    z = h_in @ params["w1"] + params["b1"]
    a = np.tanh(z)
    logits = a @ params["w2"] + params["b2"]

    shifted = logits - logits.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    probs = exp / exp.sum(axis=-1, keepdims=True)
    safe_labels = np.where(valid, labels, 0)
    picked = np.take_along_axis(probs, safe_labels[..., None], axis=-1)[..., 0]
    nll = -np.log(np.where(valid, picked, 1.0))
    loss_sum = float(nll[valid].sum()) if n_valid else 0.0

    rows = np.zeros_like(probs)
    np.put_along_axis(rows, safe_labels[..., None], 1.0, axis=-1)
    dlogits = (probs - rows) * valid[..., None]

    cache = {"input_ids": input_ids, "h_in": h_in, "a": a, "dlogits": dlogits}
    return loss_sum, n_valid, cache


def backward(params, cache):
    """损失和关于各参数的梯度（未按 token 数归一化）。"""
    a, h_in = cache["a"], cache["h_in"]
    dlogits, input_ids = cache["dlogits"], cache["input_ids"]

    grads = {}
    grads["w2"] = a.reshape(-1, a.shape[-1]).T @ dlogits.reshape(-1, dlogits.shape[-1])
    grads["b2"] = dlogits.sum(axis=(0, 1))
    da = dlogits @ params["w2"].T
    dz = da * (1.0 - a ** 2)
    grads["w1"] = h_in.reshape(-1, h_in.shape[-1]).T @ dz.reshape(-1, dz.shape[-1])
    grads["b1"] = dz.sum(axis=(0, 1))
    dh_in = dz @ params["w1"].T

    d_embed = np.zeros_like(params["embed"])
    np.add.at(d_embed, input_ids.reshape(-1), dh_in.reshape(-1, dh_in.shape[-1]))
    grads["embed"] = d_embed
    grads["pos"] = dh_in.sum(axis=0)
    return grads
