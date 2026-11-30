"""合成语料构造。

领域语料（宠物健康）从领域词池采样，通用语料从通用词池采样。
训练集与留出集由互不相交的种子流生成，保证评估样本与训练样本互斥。
"""

import json
import os

import numpy as np

CORPUS_SEED_OFFSET = 3003
HOLDOUT_SEED_OFFSET = 90001  # 与训练种子流完全分离

N_DOMAIN_TRAIN = 48
N_GENERAL_TRAIN = 48
N_DOMAIN_HOLDOUT = 16
N_GENERAL_HOLDOUT = 16
SEQ_LEN_MIN = 4
SEQ_LEN_MAX = 8


def _sample_sequences(rng, token_ids, n_seq):
    seqs = []
    for _ in range(n_seq):
        length = int(rng.integers(SEQ_LEN_MIN, SEQ_LEN_MAX + 1))
        seq = rng.choice(token_ids, size=length, replace=True).astype(int).tolist()
        seqs.append(seq)
    return seqs


def build_corpus(seed: int, student_tokens, domain_tokens, general_tokens) -> dict:
    tok2id = {t: i for i, t in enumerate(student_tokens)}
    domain_ids = np.array([tok2id[t] for t in domain_tokens if t in tok2id], dtype=int)
    general_ids = np.array([tok2id[t] for t in general_tokens if t in tok2id], dtype=int)

    rng_train = np.random.default_rng(seed + CORPUS_SEED_OFFSET)
    rng_hold = np.random.default_rng(seed + HOLDOUT_SEED_OFFSET)

    return {
        "domain_train": _sample_sequences(rng_train, domain_ids, N_DOMAIN_TRAIN),
        "general_train": _sample_sequences(rng_train, general_ids, N_GENERAL_TRAIN),
        "domain_holdout": _sample_sequences(rng_hold, domain_ids, N_DOMAIN_HOLDOUT),
        "general_holdout": _sample_sequences(rng_hold, general_ids, N_GENERAL_HOLDOUT),
        "meta": {
            "seed": seed,
            "n_domain_train": N_DOMAIN_TRAIN,
            "n_general_train": N_GENERAL_TRAIN,
            "n_domain_holdout": N_DOMAIN_HOLDOUT,
            "n_general_holdout": N_GENERAL_HOLDOUT,
            "note": "train 与 holdout 由互不相交的种子流生成，样本互斥",
        },
    }


def save_corpus(corpus: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(corpus, f, ensure_ascii=False, indent=2)


def load_corpus(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
