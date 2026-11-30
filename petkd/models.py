"""教师 / 学生模型构造。

模型为单隐层线性结构：logits = emb[token] @ W_out。
  emb: (vocab, hidden)  词嵌入
  W_out: (hidden, vocab) 输出投影
两者均由固定种子初始化；教师参数冻结，学生全部参数参与蒸馏更新。
每个词的输出 logits（emb @ W_out 的整表）会落盘保存。
"""

import os

import numpy as np

from .errors import BizError, E_INDEX_RANGE

HIDDEN_DIM = 6
MODEL_SEED_OFFSET_TEACHER = 1001
MODEL_SEED_OFFSET_STUDENT = 2002


def _init_params(seed: int, vocab_size: int, hidden_dim: int):
    rng = np.random.default_rng(seed)
    emb = rng.normal(0.0, 0.5, size=(vocab_size, hidden_dim))
    w_out = rng.normal(0.0, 0.5, size=(hidden_dim, vocab_size))
    return emb.astype(np.float64), w_out.astype(np.float64)


def make_teacher(seed: int, vocab_size: int, hidden_dim: int = HIDDEN_DIM) -> dict:
    emb, w_out = _init_params(seed + MODEL_SEED_OFFSET_TEACHER, vocab_size, hidden_dim)
    return {"emb": emb, "w_out": w_out, "vocab_size": vocab_size, "hidden_dim": hidden_dim}


def make_student(seed: int, vocab_size: int, hidden_dim: int = HIDDEN_DIM) -> dict:
    emb, w_out = _init_params(seed + MODEL_SEED_OFFSET_STUDENT, vocab_size, hidden_dim)
    return {"emb": emb, "w_out": w_out, "vocab_size": vocab_size, "hidden_dim": hidden_dim}


def logits_all(model: dict) -> np.ndarray:
    """每个词（作为输入）对应的整表输出 logits，形状 (vocab, vocab)。"""
    return model["emb"] @ model["w_out"]


def logits_for(model: dict, token_ids) -> np.ndarray:
    ids = np.asarray(token_ids, dtype=np.int64)
    vocab_size = model["vocab_size"]
    if ids.size and (ids.min() < 0 or ids.max() >= vocab_size):
        raise BizError(
            E_INDEX_RANGE,
            f"词表索引越界: 范围 [0, {vocab_size - 1}]，收到 "
            f"[{int(ids.min())}, {int(ids.max())}]",
        )
    return model["emb"][ids] @ model["w_out"]


def save_model(model: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    np.savez(
        path,
        emb=model["emb"],
        w_out=model["w_out"],
        vocab_size=np.int64(model["vocab_size"]),
        hidden_dim=np.int64(model["hidden_dim"]),
        logits=logits_all(model),
    )


def load_model(path: str) -> dict:
    data = np.load(path)
    emb = data["emb"].astype(np.float64)
    return {
        "emb": emb,
        "w_out": data["w_out"].astype(np.float64),
        "vocab_size": int(data["vocab_size"]) if "vocab_size" in data else emb.shape[0],
        "hidden_dim": int(data["hidden_dim"]) if "hidden_dim" in data else emb.shape[1],
    }
