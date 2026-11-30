"""固定种子合成多源专业语料、目标比例与验证样本。

所有数据均由 :class:`numpy.random.Generator` 的派生子流在本地生成，
不依赖任何外部数据集。每个文档带 ``split`` 标记（``train``/``val``），
验证文档在训练采样阶段会被显式过滤。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

FUNCTION_TOKENS = [f"FN_{i}" for i in range(10)]
COMMON_TOKENS = [f"COMMON_{i}" for i in range(20)]
TERM_TOKENS = [f"TERM_{i}" for i in range(15)]
TECH_TOKENS = [f"TECH_{i}" for i in range(15)]
TERM_TOPIC_TOKENS = [f"TERMTOPIC_{i}" for i in range(10)]
TECH_TOPIC_TOKENS = [f"TECHTOPIC_{i}" for i in range(10)]
GEN_TOKENS = [f"GEN_{i}" for i in range(15)]

DOMAIN_VOCAB = {
    "terminology": TERM_TOKENS + TERM_TOPIC_TOKENS,
    "technical": TECH_TOKENS + TECH_TOPIC_TOKENS,
    "general": GEN_TOKENS,
}
TERM_TOKENS_BY_DOMAIN = {
    "terminology": list(TERM_TOKENS),
    "technical": list(TECH_TOKENS),
}


@dataclass(frozen=True)
class SourceSpec:
    source_id: str
    domain: str
    doc_count: int
    min_len: int
    max_len: int
    term_rate: float
    n_val: int


DEFAULT_SOURCES = (
    SourceSpec("glossary", "terminology", 24, 12, 20, 0.55, 4),
    SourceSpec("specs", "technical", 48, 18, 30, 0.35, 4),
    SourceSpec("patents", "technical", 60, 22, 36, 0.28, 4),
    SourceSpec("web", "general", 200, 16, 34, 0.03, 8),
)

ADJUSTED_TARGET = {"terminology": 0.30, "technical": 0.35, "general": 0.35}


def _generate_doc_tokens(
    rng: np.random.Generator,
    spec: SourceSpec,
) -> list[str]:
    length = int(rng.integers(spec.min_len, spec.max_len + 1))
    domain_pool = DOMAIN_VOCAB[spec.domain]
    term_pool = TERM_TOKENS_BY_DOMAIN.get(spec.domain, [])
    tokens: list[str] = []
    for _ in range(length):
        roll = rng.random()
        if roll < spec.term_rate and term_pool:
            tokens.append(term_pool[int(rng.integers(len(term_pool)))])
        elif roll < spec.term_rate + 0.30:
            tokens.append(domain_pool[int(rng.integers(len(domain_pool)))])
        elif roll < spec.term_rate + 0.55:
            tokens.append(COMMON_TOKENS[int(rng.integers(len(COMMON_TOKENS)))])
        else:
            tokens.append(FUNCTION_TOKENS[int(rng.integers(len(FUNCTION_TOKENS)))])
    return tokens


def generate_synthetic_corpus(seed: int = 20261201) -> dict:
    """生成合成多源语料清单与文档，返回可 JSON 序列化的字典。"""
    root_rng = np.random.default_rng(seed)
    split_rng = np.random.default_rng(root_rng.integers(0, 2**31 - 1))
    sources_out: list[dict] = []
    all_vocab: set[str] = set(FUNCTION_TOKENS + COMMON_TOKENS)

    for spec in DEFAULT_SOURCES:
        doc_rng = np.random.default_rng(root_rng.integers(0, 2**31 - 1))
        docs: list[dict] = []
        for doc_index in range(spec.doc_count):
            tokens = _generate_doc_tokens(doc_rng, spec)
            docs.append(
                {
                    "doc_id": f"{spec.source_id}_doc_{doc_index:04d}",
                    "source_id": spec.source_id,
                    "domain": spec.domain,
                    "tokens": tokens,
                    "token_count": len(tokens),
                }
            )
        indices = np.arange(spec.doc_count)
        split_rng.shuffle(indices)
        val_ids = {int(i) for i in indices[: spec.n_val]}
        token_count = 0
        for doc_index, doc in enumerate(docs):
            doc["split"] = "val" if doc_index in val_ids else "train"
            token_count += doc["token_count"]
            all_vocab.update(doc["tokens"])
        sources_out.append(
            {
                "source_id": spec.source_id,
                "domain": spec.domain,
                "doc_count": spec.doc_count,
                "token_count": token_count,
                "train_doc_count": spec.doc_count - spec.n_val,
                "val_doc_count": spec.n_val,
                "docs": docs,
            }
        )

    domains = sorted({spec.domain for spec in DEFAULT_SOURCES})
    return {
        "seed": seed,
        "domains": domains,
        "vocabulary": sorted(all_vocab),
        "term_tokens": {
            domain: [t for t in tokens if t in all_vocab]
            for domain, tokens in TERM_TOKENS_BY_DOMAIN.items()
        },
        "sources": sources_out,
    }


def build_inventory(corpus: dict) -> dict:
    """从完整语料抽取轻量清单（不含文档 token 明细）。"""
    return {
        "seed": corpus["seed"],
        "domains": list(corpus["domains"]),
        "sources": [
            {
                "source_id": source["source_id"],
                "domain": source["domain"],
                "doc_count": source["doc_count"],
                "token_count": source["token_count"],
                "train_doc_count": source["train_doc_count"],
                "val_doc_count": source["val_doc_count"],
            }
            for source in corpus["sources"]
        ],
    }


def build_targets(corpus: dict) -> dict:
    """基础配比取真实 token 份额；调整配比为领域适配目标。"""
    domain_tokens: dict[str, int] = {d: 0 for d in corpus["domains"]}
    for source in corpus["sources"]:
        domain_tokens[source["domain"]] += source["token_count"]
    total = sum(domain_tokens.values())
    baseline = {d: domain_tokens[d] / total for d in corpus["domains"]}
    adjusted = {d: ADJUSTED_TARGET[d] for d in corpus["domains"]}
    return {
        "baseline": baseline,
        "adjusted": adjusted,
        "note": "baseline=按 token 统计的原始配比；adjusted=领域适配目标配比",
    }
