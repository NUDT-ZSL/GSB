"""A small deterministic NumPy student with two independent task heads."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np


TASKS = ("phenomenon", "procedure")


@dataclass
class ForwardCache:
    tokens: np.ndarray
    mask: np.ndarray
    lengths: np.ndarray
    embedding: np.ndarray
    h1: np.ndarray
    h1_pre: np.ndarray
    h2: np.ndarray
    h2_pre: np.ndarray
    logits: dict[str, np.ndarray]


class StudentModel:
    """Character-token embedding -> two fully connected layers -> two heads."""

    def __init__(
        self,
        vocabulary_size: int,
        num_classes: Mapping[str, int],
        *,
        max_len: int,
        embedding_dim: int = 32,
        hidden_dim: int = 48,
        seed: int = 20261207,
    ):
        if vocabulary_size <= 0 or max_len <= 0:
            raise ValueError("vocabulary_size and max_len must be positive")
        if embedding_dim <= 0 or hidden_dim <= 0:
            raise ValueError("embedding_dim and hidden_dim must be positive")
        if set(num_classes) != set(TASKS):
            raise ValueError("num_classes must define phenomenon and procedure")
        self.vocabulary_size = int(vocabulary_size)
        self.max_len = int(max_len)
        self.embedding_dim = int(embedding_dim)
        self.hidden_dim = int(hidden_dim)
        self.num_classes = {task: int(num_classes[task]) for task in TASKS}
        self.seed = int(seed)

        rng = np.random.default_rng(self.seed)
        self.params: dict[str, np.ndarray] = {
            "embedding": rng.normal(0.0, 0.08, (self.vocabulary_size, self.embedding_dim)),
            "W1": rng.normal(
                0.0, math.sqrt(2.0 / self.embedding_dim), (self.embedding_dim, self.hidden_dim)
            ),
            "b1": np.zeros(self.hidden_dim, dtype=np.float64),
            "W2": rng.normal(
                0.0, math.sqrt(2.0 / self.hidden_dim), (self.hidden_dim, self.hidden_dim)
            ),
            "b2": np.zeros(self.hidden_dim, dtype=np.float64),
        }
        for task in TASKS:
            self.params[f"head_{task}_W"] = rng.normal(
                0.0, math.sqrt(1.0 / self.hidden_dim), (self.hidden_dim, self.num_classes[task])
            )
            self.params[f"head_{task}_b"] = np.zeros(self.num_classes[task], dtype=np.float64)

    def _validate_tokens(self, token_ids: np.ndarray) -> np.ndarray:
        tokens = np.asarray(token_ids, dtype=np.int64)
        if tokens.ndim != 2 or tokens.shape[1] != self.max_len:
            raise ValueError(
                f"token_ids must have shape [samples, {self.max_len}], got {tokens.shape}"
            )
        if np.any(tokens < 0) or np.any(tokens >= self.vocabulary_size):
            raise ValueError("token id outside vocabulary")
        return tokens

    def forward(self, token_ids: np.ndarray) -> tuple[dict[str, np.ndarray], ForwardCache]:
        tokens = self._validate_tokens(token_ids)
        mask = (tokens != 0).astype(np.float64)
        lengths = np.maximum(mask.sum(axis=1, keepdims=True), 1.0)
        token_embeddings = self.params["embedding"][tokens]
        embedding = np.sum(token_embeddings * mask[:, :, None], axis=1) / lengths

        h1_pre = embedding @ self.params["W1"] + self.params["b1"]
        h1 = np.maximum(h1_pre, 0.0)
        h2_pre = h1 @ self.params["W2"] + self.params["b2"]
        h2 = np.maximum(h2_pre, 0.0)
        logits = {
            task: h2 @ self.params[f"head_{task}_W"] + self.params[f"head_{task}_b"]
            for task in TASKS
        }
        cache = ForwardCache(
            tokens=tokens,
            mask=mask,
            lengths=lengths,
            embedding=embedding,
            h1=h1,
            h1_pre=h1_pre,
            h2=h2,
            h2_pre=h2_pre,
            logits=logits,
        )
        return logits, cache

    def backward(
        self,
        cache: ForwardCache,
        head_gradients: Mapping[str, np.ndarray],
    ) -> dict[str, np.ndarray]:
        """Backpropagate independent task-head logit gradients into all params."""
        batch_size = cache.tokens.shape[0]
        grads = {name: np.zeros_like(value) for name, value in self.params.items()}
        d_h2 = np.zeros((batch_size, self.hidden_dim), dtype=np.float64)
        for task in TASKS:
            d_logits = np.asarray(head_gradients.get(task, np.zeros((batch_size, self.num_classes[task]))))
            expected = (batch_size, self.num_classes[task])
            if d_logits.shape != expected:
                raise ValueError(
                    f"gradient for {task} must have shape {expected}, got {d_logits.shape}"
                )
            if not np.all(np.isfinite(d_logits)):
                raise ValueError(f"gradient for {task} contains NaN or infinity")
            grads[f"head_{task}_W"] = cache.h2.T @ d_logits
            grads[f"head_{task}_b"] = np.sum(d_logits, axis=0)
            d_h2 += d_logits @ self.params[f"head_{task}_W"].T

        d_h2_pre = d_h2 * (cache.h2_pre > 0.0)
        grads["W2"] = cache.h1.T @ d_h2_pre
        grads["b2"] = np.sum(d_h2_pre, axis=0)
        d_h1 = d_h2_pre @ self.params["W2"].T
        d_h1_pre = d_h1 * (cache.h1_pre > 0.0)
        grads["W1"] = cache.embedding.T @ d_h1_pre
        grads["b1"] = np.sum(d_h1_pre, axis=0)
        d_embedding = d_h1_pre @ self.params["W1"].T

        token_contributions = d_embedding[:, None, :] / cache.lengths[:, :, None]
        np.add.at(grads["embedding"], cache.tokens, token_contributions * cache.mask[:, :, None])
        return grads

    def copy_params(self) -> dict[str, np.ndarray]:
        return {name: value.copy() for name, value in self.params.items()}

    def set_params(self, params: Mapping[str, np.ndarray]) -> None:
        if set(params) != set(self.params):
            missing = sorted(set(self.params) - set(params))
            extra = sorted(set(params) - set(self.params))
            raise ValueError(f"parameter names do not match; missing={missing}, extra={extra}")
        for name, value in params.items():
            array = np.asarray(value, dtype=np.float64)
            if array.shape != self.params[name].shape:
                raise ValueError(
                    f"shape mismatch for {name}: {array.shape} vs {self.params[name].shape}"
                )
            self.params[name] = array.copy()

    def parameter_checksum(self) -> str:
        return self.parameter_checksum_from_mapping(self.params)

    @staticmethod
    def parameter_checksum_from_mapping(params: Mapping[str, np.ndarray]) -> str:
        digest = hashlib.sha256()
        for name in sorted(params):
            value = np.ascontiguousarray(params[name], dtype=np.float64)
            digest.update(name.encode("utf-8"))
            digest.update(str(value.shape).encode("utf-8"))
            digest.update(value.tobytes())
        return digest.hexdigest()

    def state_arrays(self, *, prefix: str = "") -> dict[str, np.ndarray]:
        return {f"{prefix}{name}": value.copy() for name, value in self.params.items()}

    def load_state_arrays(self, arrays: Mapping[str, np.ndarray], *, prefix: str = "") -> None:
        params: dict[str, np.ndarray] = {}
        for name in self.params:
            key = f"{prefix}{name}"
            if key not in arrays:
                raise ValueError(f"checkpoint is missing parameter {key!r}")
            params[name] = np.asarray(arrays[key], dtype=np.float64)
        self.set_params(params)

    def config(self) -> dict[str, Any]:
        return {
            "architecture": "embedding_mean->fc_relu->fc_relu->independent_task_heads",
            "vocabulary_size": self.vocabulary_size,
            "embedding_dim": self.embedding_dim,
            "hidden_dim": self.hidden_dim,
            "max_len": self.max_len,
            "num_classes": dict(self.num_classes),
            "seed": self.seed,
        }


def tokenize_instruction(
    instruction: str,
    vocabulary: Sequence[str],
    max_len: int,
) -> np.ndarray:
    """Map an instruction to a fixed-length integer sequence."""
    if max_len <= 0:
        raise ValueError("max_len must be positive")
    index = {token: position for position, token in enumerate(vocabulary)}
    unknown = index.get("<UNK>", 1)
    pad = index.get("<PAD>", 0)
    characters = list(str(instruction))[:max_len]
    token_ids = [index.get(character, unknown) for character in characters]
    token_ids.extend([pad] * (max_len - len(token_ids)))
    return np.asarray(token_ids, dtype=np.int64)


def tokenize_instructions(
    instructions: Sequence[str],
    vocabulary: Sequence[str],
    max_len: int,
) -> np.ndarray:
    if not instructions:
        return np.empty((0, max_len), dtype=np.int64)
    index = {token: position for position, token in enumerate(vocabulary)}
    unknown = index.get("<UNK>", 1)
    pad = index.get("<PAD>", 0)
    tokens = np.full((len(instructions), max_len), pad, dtype=np.int64)
    for row, instruction in enumerate(instructions):
        characters = list(str(instruction))[:max_len]
        for column, character in enumerate(characters):
            tokens[row, column] = index.get(character, unknown)
    return tokens
