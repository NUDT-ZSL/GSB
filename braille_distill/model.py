"""Deterministic small language model and LoRA forward kernels (NumPy only).

The shared frozen base model is a single hidden-layer tanh network operating on
a fixed context window of embedded token ids.  Every domain adapter supplies
low-rank deltas for the two target modules ``W1`` and ``W2``:

    h = tanh(concat(embeddings) @ (W1 + LoRA(W1)))
    logits = h @ (W2 + LoRA(W2))

with ``LoRA(W) = (alpha / rank) * B @ A``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .vocab import DOMAINS, PAD, TOKEN_TO_ID, VOCAB_SIZE

CONTEXT = 4  # previous 3 tokens plus the current token


def seeded_rng(seed: int) -> np.random.Generator:
    """Create the deterministic NumPy generator used everywhere in the kit."""
    return np.random.default_rng(seed)


def orthonormal_rows(rows: int, cols: int, rng: np.random.Generator) -> np.ndarray:
    """Return a deterministic matrix with orthonormal rows (or columns)."""
    if rows > cols:
        # More rows than columns: take orthonormal columns of an (rows, cols)
        # matrix; each row remains a valid unit-length embedded vector.
        matrix = rng.standard_normal((rows, cols))
        q, _ = np.linalg.qr(matrix)
        return q.copy()
    # Fewer rows than columns: QR of the transpose gives orthonormal rows.
    matrix = rng.standard_normal((cols, rows))
    q, _ = np.linalg.qr(matrix)
    return q.T.copy()


@dataclass(frozen=True)
class BaseModel:
    """Frozen shared base model with fixed-size dimensions."""

    input_dim: int
    hidden_dim: int
    vocab_size: int
    embedding: np.ndarray  # (vocab_size, embed_dim)
    domain_embedding: np.ndarray  # (num_domains, embed_dim)
    W1: np.ndarray  # (input_dim, hidden_dim)
    W2: np.ndarray  # (hidden_dim, vocab_size)
    seed: int

    @property
    def embed_dim(self) -> int:
        return self.embedding.shape[1]

    def num_parameters(self) -> int:
        return int(
            self.embedding.size
            + self.domain_embedding.size
            + self.W1.size
            + self.W2.size
        )


def build_base_model(
    hidden_dim: int = 48,
    embed_dim: int = 16,
    seed: int = 20261204,
    vocab_size: int = VOCAB_SIZE,
) -> BaseModel:
    """Construct the single frozen base model shared by all adapters."""
    rng = seeded_rng(seed)
    embedding = orthonormal_rows(vocab_size, embed_dim, rng).astype(np.float64)
    domain_embedding = (
        orthonormal_rows(len(DOMAINS), embed_dim, rng).astype(np.float64) * 0.5
    )
    input_dim = (CONTEXT + 1) * embed_dim
    # Orthogonal-ish weights keep activations well conditioned.
    W1 = orthonormal_rows(input_dim, hidden_dim, rng).astype(np.float64) * 0.9
    W2 = orthonormal_rows(hidden_dim, vocab_size, rng).astype(np.float64) * 0.9
    return BaseModel(
        input_dim=input_dim,
        hidden_dim=hidden_dim,
        vocab_size=vocab_size,
        embedding=embedding,
        domain_embedding=domain_embedding,
        W1=W1,
        W2=W2,
        seed=seed,
    )


def lora_delta(adapter: dict, module: str) -> np.ndarray:
    """Compute ``(alpha / rank) * A^T @ B^T`` for one target module.

    Stored LoRA factors follow ``A: (rank, in_features)`` and
    ``B: (out_features, rank)``.  The dense delta keeps the forward-pass
    layout ``(in_features, out_features)`` via ``A^T @ B^T``.
    """
    entry = adapter["modules"][module]
    A = np.asarray(entry["A"], dtype=np.float64)
    B = np.asarray(entry["B"], dtype=np.float64)
    rank = int(entry["rank"])
    alpha = float(entry["alpha"])
    return (alpha / rank) * (A.T @ B.T)


def adapter_effective_weights(adapter: dict, base: BaseModel) -> tuple[np.ndarray, np.ndarray]:
    """Return effective ``W1`` and ``W2`` in forward ``(in, out)`` layout."""
    delta1 = lora_delta(adapter, "W1")
    delta2 = lora_delta(adapter, "W2")
    if delta1.shape != base.W1.shape or delta2.shape != base.W2.shape:
        raise ValueError(
            f"adapter {adapter.get('adapter_id')} has mismatched module shapes"
        )
    return base.W1 + delta1, base.W2 + delta2


def embed_contexts(
    context_ids: np.ndarray, base: BaseModel, domain_ids: np.ndarray | None = None
) -> np.ndarray:
    """Look up and flatten token embeddings for a batch of context windows.

    Args:
        context_ids: Integer array of shape ``(batch, CONTEXT)``.
        base: Frozen model providing the embedding table.
        domain_ids: Integer array of shape ``(batch,)`` with the domain index.
            When omitted, domain 0 (current braille) is used.

    Returns:
        Float array of shape ``(batch, input_dim)``.
    """
    context_ids = np.asarray(context_ids, dtype=np.int64)
    if context_ids.ndim != 2 or context_ids.shape[1] != CONTEXT:
        raise ValueError(f"context_ids must have shape (batch, {CONTEXT})")
    batch = context_ids.shape[0]
    gathered = base.embedding[context_ids]  # (batch, CONTEXT, embed_dim)
    if domain_ids is None:
        domain_ids = np.zeros(batch, dtype=np.int64)
    domain_rows = base.domain_embedding[np.asarray(domain_ids, dtype=np.int64)]
    features = np.concatenate(
        [gathered.reshape(batch, CONTEXT * base.embed_dim), domain_rows], axis=1
    )
    return features.reshape(batch, base.input_dim)


def forward_logits(
    context_ids: np.ndarray,
    base: BaseModel,
    adapter: dict | None = None,
    W1: np.ndarray | None = None,
    W2: np.ndarray | None = None,
    domain_ids: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Run a forward pass and return ``(logits, hidden_pre_activation)``.

    Either an adapter dictionary or explicit effective weights may be supplied;
    when neither is given the frozen base model alone is evaluated.
    """
    x = embed_contexts(context_ids, base, domain_ids=domain_ids)
    if W1 is None or W2 is None:
        if adapter is not None:
            W1, W2 = adapter_effective_weights(adapter, base)
        else:
            W1, W2 = base.W1, base.W2
    pre = x @ W1
    hidden = np.tanh(pre)
    logits = hidden @ W2
    return logits, pre


def softmax(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    """Numerically stable softmax over the last axis."""
    if temperature <= 0:
        raise ValueError("temperature must be positive")
    scaled = np.asarray(logits, dtype=np.float64) / temperature
    scaled -= np.max(scaled, axis=-1, keepdims=True)
    exp = np.exp(scaled)
    return exp / np.sum(exp, axis=-1, keepdims=True)


def count_adapter_parameters(adapter: dict) -> int:
    """Count trainable LoRA scalar parameters in an adapter."""
    total = 0
    for entry in adapter["modules"].values():
        total += int(np.asarray(entry["A"]).size)
        total += int(np.asarray(entry["B"]).size)
    return total


def pad_left(ids: list[int], context: int = CONTEXT) -> list[int]:
    """Left-pad a token id sequence with the shared PAD id."""
    pad_id = TOKEN_TO_ID[PAD]
    if len(ids) >= context:
        return ids
    return [pad_id] * (context - len(ids)) + ids
