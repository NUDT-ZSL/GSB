"""按课程权重采样的训练循环、领域验证与术语覆盖率。"""

from __future__ import annotations

import numpy as np

from .mixture import stage_weight_vectors
from .model import CBOWModel

WINDOW_RADIUS = 2
TOP_K = 5


def _iter_examples(tokens: list[str], token_to_id: dict) -> list[tuple[list[int], int]]:
    examples = []
    ids = [token_to_id[token] for token in tokens if token in token_to_id]
    for center in range(WINDOW_RADIUS, len(ids) - WINDOW_RADIUS):
        context = ids[center - WINDOW_RADIUS:center] + ids[center + 1:center + 1 + WINDOW_RADIUS]
        examples.append((context, ids[center]))
    return examples


def build_training_data(corpus: dict) -> dict:
    """仅用 train 文档构建词表与各来源样本；验证文档被排除。"""
    train_docs = [
        doc for source in corpus["sources"] for doc in source["docs"]
        if doc["split"] == "train"
    ]
    vocab = sorted({token for doc in train_docs for token in doc["tokens"]})
    token_to_id = {token: index for index, token in enumerate(vocab)}

    source_examples: dict[str, list[tuple[list[int], int]]] = {}
    val_examples_by_domain: dict[str, list[tuple[list[int], int]]] = {}
    val_terms_by_domain: dict[str, set[str]] = {}
    for source in corpus["sources"]:
        sid = source["source_id"]
        source_examples.setdefault(sid, [])
        domain = source["domain"]
        val_examples_by_domain.setdefault(domain, [])
        val_terms_by_domain.setdefault(domain, set())
        for doc in source["docs"]:
            if doc["split"] == "train":
                source_examples[sid].extend(_iter_examples(doc["tokens"], token_to_id))
            else:
                val_examples_by_domain[domain].extend(
                    _iter_examples(doc["tokens"], token_to_id)
                )
                term_set = set(corpus["term_tokens"].get(domain, []))
                val_terms_by_domain[domain].update(
                    token for token in doc["tokens"] if token in term_set
                )
    return {
        "vocab": vocab,
        "token_to_id": token_to_id,
        "source_examples": source_examples,
        "val_examples_by_domain": val_examples_by_domain,
        "val_terms_by_domain": val_terms_by_domain,
    }


def _evaluate(model: CBOWModel, data: dict, corpus: dict, chunk: int = 256) -> dict:
    token_to_id = data["token_to_id"]
    results = {}
    for domain, examples in sorted(data["val_examples_by_domain"].items()):
        if not examples:
            results[domain] = {"val_loss": None, "note": "验证样本不足"}
            continue
        contexts = np.array([item[0] for item in examples], dtype=np.int64)
        targets = np.array([item[1] for item in examples], dtype=np.int64)
        per_example_losses = []
        for start in range(0, len(examples), chunk):
            batch_contexts = contexts[start:start + chunk]
            batch_targets = targets[start:start + chunk]
            # 逐样本交叉熵用于配对 bootstrap；其均值即领域验证损失。
            probs = model.predict_proba(batch_contexts)
            target_probs = probs[np.arange(len(batch_targets)), batch_targets]
            per_example_losses.append(
                -np.log(np.clip(target_probs, 1e-12, 1.0))
            )
        per_example_losses = np.concatenate(per_example_losses)
        term_tokens = corpus["term_tokens"].get(domain, [])
        coverage = _term_coverage(model, examples, term_tokens, token_to_id)
        results[domain] = {
            "val_loss": float(per_example_losses.mean()),
            "per_example_losses": per_example_losses.tolist(),
            **coverage,
        }
    return results


def _term_coverage(model, examples, term_tokens, token_to_id) -> dict:
    if not term_tokens:
        return {
            "term_recall_at_5": None,
            "distinct_term_coverage": None,
            "term_example_count": 0,
        }
    term_ids = {token_to_id[token] for token in term_tokens if token in token_to_id}
    term_examples = [(ctx, target) for ctx, target in examples if target in term_ids]
    if not term_examples:
        return {
            "term_recall_at_5": None,
            "distinct_term_coverage": None,
            "term_example_count": 0,
        }
    contexts = np.array([item[0] for item in term_examples], dtype=np.int64)
    targets = np.array([item[1] for item in term_examples], dtype=np.int64)
    probs = model.predict_proba(contexts)
    top5 = np.argpartition(-probs, TOP_K - 1, axis=1)[:, :TOP_K]
    hits = np.any(top5 == targets[:, None], axis=1)
    covered_ids = {int(target) for target, hit in zip(targets, hits) if hit}
    present_ids = {int(target) for target in targets}
    return {
        "term_recall_at_5": float(hits.mean()),
        "distinct_term_coverage": len(covered_ids & present_ids) / len(present_ids),
        "term_example_count": int(len(term_examples)),
    }


def run_training(
    corpus: dict,
    curriculum: dict,
    seed: int,
    batch_size: int = 32,
    learning_rate: float = 0.05,
    embed_dim: int = 16,
    hidden_dim: int = 32,
    model_seed: int = 7,
) -> dict:
    """执行带课程阶段的训练循环，返回损失曲线与覆盖指标证据。"""
    data = build_training_data(corpus)
    vocab_size = len(data["vocab"])
    model = CBOWModel(vocab_size, embed_dim, hidden_dim, seed=model_seed)

    source_ids = [source["source_id"] for source in corpus["sources"]]
    stage_vectors = stage_weight_vectors(curriculum, source_ids)
    cumulative = curriculum["cumulative_steps"]
    sampler_rng = np.random.default_rng(seed)

    flat_examples = {sid: data["source_examples"][sid] for sid in source_ids}
    example_arrays = {
        sid: (
            np.array([item[0] for item in examples], dtype=np.int64),
            np.array([item[1] for item in examples], dtype=np.int64),
        )
        for sid, examples in flat_examples.items()
    }

    stage_records = []
    train_losses: list[float] = []
    stage_index = 0
    for step in range(curriculum["total_steps"]):
        while step >= cumulative[stage_index]:
            stage_index += 1
        weights = stage_vectors[stage_index]
        picked_sources = sampler_rng.choice(
            len(source_ids), size=batch_size, p=weights
        )
        batch_contexts = np.empty((batch_size, 2 * WINDOW_RADIUS), dtype=np.int64)
        batch_targets = np.empty(batch_size, dtype=np.int64)
        for row, source_pos in enumerate(picked_sources):
            sid = source_ids[int(source_pos)]
            contexts, targets = example_arrays[sid]
            sample_index = int(sampler_rng.integers(0, len(targets)))
            batch_contexts[row] = contexts[sample_index]
            batch_targets[row] = targets[sample_index]
        loss = model.forward(batch_contexts, batch_targets)
        model.backward(learning_rate)
        train_losses.append(loss)

        if step == cumulative[stage_index] - 1:
            validation = _evaluate(model, data, corpus)
            stage_start = 0 if stage_index == 0 else cumulative[stage_index - 1]
            stage_records.append(
                {
                    "stage": stage_index,
                    "step_range": [stage_start, cumulative[stage_index] - 1],
                    "steps": cumulative[stage_index] - stage_start,
                    "mean_train_loss": float(
                        np.mean(train_losses[stage_start:cumulative[stage_index]])
                    ),
                    "validation": validation,
                    "weight_snapshot": {
                        row["source_id"]: row["sampling_weight"]
                        for row in curriculum["stages"][stage_index]["source_weights"]
                    },
                }
            )

    return {
        "seed": seed,
        "model_seed": model_seed,
        "batch_size": batch_size,
        "learning_rate": learning_rate,
        "total_steps": curriculum["total_steps"],
        "steps_per_stage": curriculum["steps_per_stage"],
        "vocab_size": vocab_size,
        "top_k": TOP_K,
        "stage_evidence": stage_records,
        "final_train_loss": float(np.mean(train_losses[-20:])),
        "param_checksum": {
            "W_embed_sum": float(model.W_embed.sum()),
            "W1_sum": float(model.W1.sum()),
            "W2_sum": float(model.W2.sum()),
        },
    }
