"""Independent NumPy paragraph and entry towers with manual backpropagation."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from .tokenizer import CLS_TOKEN, PAD_TOKEN, encode_and_pad


def sinusoidal_position_encoding(max_length: int, dimension: int) -> np.ndarray:
    positions = np.arange(max_length, dtype=np.float64)[:, None]
    frequencies = np.exp(
        np.arange(0, dimension, 2, dtype=np.float64)
        * (-math.log(10000.0) / dimension)
    )
    encoding = np.zeros((max_length, dimension), dtype=np.float64)
    encoding[:, 0::2] = np.sin(positions * frequencies)
    if dimension > 1:
        encoding[:, 1::2] = np.cos(positions * frequencies[: (dimension // 2)])
    return encoding


def initialize_tower(
    prefix: str,
    vocab_size: int,
    dimension: int,
    seed: int,
    init_scale: float,
    pad_id: int,
) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed)
    token_embedding = rng.normal(0.0, init_scale, size=(vocab_size, dimension))
    token_embedding[pad_id] = 0.0
    out_w = rng.normal(
        0.0,
        math.sqrt(2.0 / (dimension + dimension)),
        size=(dimension, dimension),
    )
    return {
        f"{prefix}_token_embedding": token_embedding,
        f"{prefix}_attention_weight": np.zeros(dimension, dtype=np.float64),
        f"{prefix}_attention_bias": np.zeros(1, dtype=np.float64),
        f"{prefix}_output_weight": out_w,
        f"{prefix}_output_bias": np.zeros(dimension, dtype=np.float64),
    }


def initialize_model(
    vocab_size: int,
    dimension: int,
    seed: int,
    init_scale: float,
    pad_id: int,
) -> dict[str, np.ndarray]:
    params = initialize_tower("paragraph", vocab_size, dimension, seed, init_scale, pad_id)
    # A separate random stream makes the towers independent even with equal shape.
    params.update(
        initialize_tower("entry", vocab_size, dimension, seed + 104729, init_scale, pad_id)
    )
    return params


def _softmax_masked(scores: np.ndarray, mask: np.ndarray) -> np.ndarray:
    masked = np.where(mask, scores, -1e9)
    shifted = masked - np.max(masked, axis=1, keepdims=True)
    exponentials = np.exp(shifted) * mask
    denominator = np.sum(exponentials, axis=1, keepdims=True)
    return exponentials / np.maximum(denominator, 1e-12)


def tower_forward(
    params: dict[str, np.ndarray],
    prefix: str,
    token_ids: np.ndarray,
    position_encoding: np.ndarray,
    pad_id: int,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Forward a normalized tower embedding and retain its backprop cache."""

    mask = token_ids != pad_id
    ids = token_ids.astype(np.int64, copy=False)
    length = ids.shape[1]
    dimension = position_encoding.shape[1]
    token_embedding = params[f"{prefix}_token_embedding"]
    attention_weight = params[f"{prefix}_attention_weight"]
    attention_bias = params[f"{prefix}_attention_bias"]
    hidden = (token_embedding[ids] + position_encoding[:length][None, :, :]) * mask[:, :, None]
    scores = (hidden @ attention_weight) / math.sqrt(dimension) + attention_bias[0]
    attention = _softmax_masked(scores, mask)
    pooled = np.sum(attention[:, :, None] * hidden, axis=1)
    projected = pooled @ params[f"{prefix}_output_weight"] + params[f"{prefix}_output_bias"]
    activated = np.tanh(projected)
    norm = np.sqrt(np.sum(activated * activated, axis=1, keepdims=True) + 1e-12)
    embeddings = activated / norm
    cache = {
        "ids": ids,
        "mask": mask,
        "hidden": hidden,
        "attention": attention,
        "pooled": pooled,
        "activated": activated,
        "norm": norm,
        "embeddings": embeddings,
    }
    return embeddings, cache


def tower_backward(
    params: dict[str, np.ndarray],
    prefix: str,
    cache: dict[str, Any],
    grad_embeddings: np.ndarray,
    pad_id: int,
) -> dict[str, np.ndarray]:
    """Backpropagate through normalization, tanh, pooling and attention."""

    dimension = grad_embeddings.shape[1]
    activated = cache["activated"]
    norm = cache["norm"]
    grad_activated = (
        grad_embeddings
        - cache["embeddings"] * np.sum(grad_embeddings * cache["embeddings"], axis=1, keepdims=True)
    ) / norm
    grad_projected = grad_activated * (1.0 - activated * activated)

    grad_output_weight = cache["pooled"].T @ grad_projected
    grad_output_bias = np.sum(grad_projected, axis=0)
    grad_pooled = grad_projected @ params[f"{prefix}_output_weight"].T

    attention = cache["attention"]
    hidden = cache["hidden"]
    grad_attention = np.sum(grad_pooled[:, None, :] * hidden, axis=2)
    grad_hidden = attention[:, :, None] * grad_pooled[:, None, :]

    grad_scores = attention * (
        grad_attention - np.sum(attention * grad_attention, axis=1, keepdims=True)
    )
    grad_attention_weight = np.sum(
        grad_scores[:, :, None] * hidden, axis=(0, 1)
    ) / math.sqrt(dimension)
    grad_attention_bias = np.array([np.sum(grad_scores)], dtype=np.float64)
    grad_hidden = grad_hidden + (
        grad_scores[:, :, None] * params[f"{prefix}_attention_weight"][None, None, :] / math.sqrt(dimension)
    )
    grad_hidden = grad_hidden * cache["mask"][:, :, None]

    grad_token_embedding = np.zeros_like(params[f"{prefix}_token_embedding"])
    np.add.at(grad_token_embedding, cache["ids"], grad_hidden)
    grad_token_embedding[pad_id] = 0.0
    return {
        f"{prefix}_token_embedding": grad_token_embedding,
        f"{prefix}_attention_weight": grad_attention_weight,
        f"{prefix}_attention_bias": grad_attention_bias,
        f"{prefix}_output_weight": grad_output_weight,
        f"{prefix}_output_bias": grad_output_bias,
    }


class AdamState:
    """Small deterministic Adam implementation with global gradient clipping."""

    def __init__(self, params: dict[str, np.ndarray], learning_rate: float, weight_decay: float):
        self.learning_rate = float(learning_rate)
        self.weight_decay = float(weight_decay)
        self.beta1 = 0.9
        self.beta2 = 0.999
        self.epsilon = 1e-8
        self.step = 0
        self.first_moment = {key: np.zeros_like(value) for key, value in params.items()}
        self.second_moment = {key: np.zeros_like(value) for key, value in params.items()}

    def update(
        self,
        params: dict[str, np.ndarray],
        gradients: dict[str, np.ndarray],
        grad_clip: float,
    ) -> None:
        global_norm = math.sqrt(
            sum(float(np.sum(gradient * gradient)) for gradient in gradients.values())
        )
        scale = 1.0 if global_norm <= grad_clip else grad_clip / (global_norm + 1e-12)
        self.step += 1
        correction1 = 1.0 - self.beta1**self.step
        correction2 = 1.0 - self.beta2**self.step
        for key, gradient in gradients.items():
            clipped = gradient * scale
            self.first_moment[key] = (
                self.beta1 * self.first_moment[key] + (1.0 - self.beta1) * clipped
            )
            self.second_moment[key] = (
                self.beta2 * self.second_moment[key] + (1.0 - self.beta2) * clipped * clipped
            )
            first_hat = self.first_moment[key] / correction1
            second_hat = self.second_moment[key] / correction2
            update = first_hat / (np.sqrt(second_hat) + self.epsilon)
            if self.weight_decay:
                update = update + self.weight_decay * params[key]
            params[key] = params[key] - self.learning_rate * update


def save_model(
    path: str | Path,
    params: dict[str, np.ndarray],
    metadata: dict[str, Any],
) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(target, **params)
    target.with_suffix(".json").write_text(
        json.dumps(metadata, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def load_model(
    path: str | Path,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    target = Path(path)
    with np.load(target, allow_pickle=False) as archive:
        params = {key: archive[key].copy() for key in archive.files}
    metadata = json.loads(target.with_suffix(".json").read_text(encoding="utf-8"))
    return params, metadata


class DualTowerEncoder:
    """Shared vocabulary and tokenization, fully independent parameter sets."""

    def __init__(
        self,
        vocab: list[str],
        params: dict[str, np.ndarray],
        dimension: int,
        max_length: int,
    ):
        self.vocab = list(vocab)
        self.params = params
        self.dimension = int(dimension)
        self.max_length = int(max_length)
        self.pad_id = self.vocab.index(PAD_TOKEN)
        self.position_encoding = sinusoidal_position_encoding(max_length, dimension)

    @classmethod
    def create(
        cls,
        vocab: list[str],
        dimension: int,
        max_length: int,
        seed: int,
        init_scale: float,
    ) -> "DualTowerEncoder":
        pad_id = vocab.index(PAD_TOKEN)
        params = initialize_model(len(vocab), dimension, seed, init_scale, pad_id)
        return cls(vocab, params, dimension, max_length)

    def encode_text(self, text: str, side: str) -> np.ndarray:
        encoded = encode_and_pad(text, self.vocab, self.max_length)
        ids = np.asarray(encoded["token_ids"], dtype=np.int64)[None, :]
        embeddings, _ = tower_forward(
            self.params, side, ids, self.position_encoding, self.pad_id
        )
        return embeddings[0]

    def encode_token_ids(self, token_ids: np.ndarray, side: str) -> np.ndarray:
        embeddings, _ = tower_forward(
            self.params, side, token_ids, self.position_encoding, self.pad_id
        )
        return embeddings

    def save(self, path: str | Path, metadata: dict[str, Any]) -> None:
        save_model(path, self.params, metadata)

    @classmethod
    def load(cls, path: str | Path) -> "DualTowerEncoder":
        params, metadata = load_model(path)
        return cls(
            vocab=list(metadata["vocab"]),
            params=params,
            dimension=int(metadata["dimension"]),
            max_length=int(metadata["max_length"]),
        )


def masked_info_nce(
    paragraph_embeddings: np.ndarray,
    entry_embeddings: np.ndarray,
    positive_mask: np.ndarray,
    allowed: np.ndarray,
    temperature: float,
    logit_adjustment: np.ndarray | None = None,
    need_gradients: bool = True,
) -> dict[str, Any]:
    """Multi-positive InfoNCE over a catalogue-wide candidate matrix."""

    if not np.all(np.sum(positive_mask & allowed, axis=1) > 0):
        raise ValueError("an anchor lost every positive target in InfoNCE")
    logits = (paragraph_embeddings @ entry_embeddings.T) / float(temperature)
    logits = np.where(allowed, logits, -1e9)
    if logit_adjustment is not None:
        logits = logits + np.where(allowed, logit_adjustment, 0.0)
    row_max = np.max(logits, axis=1, keepdims=True)
    log_sum_exp = row_max + np.log(
        np.sum(np.exp(logits - row_max), axis=1, keepdims=True) + 1e-12
    )
    log_probabilities = logits - log_sum_exp
    probabilities = np.exp(log_probabilities)
    positive_counts = np.maximum(
        np.sum(positive_mask, axis=1).astype(np.float64), 1.0
    )
    positive_probabilities = (
        np.sum(probabilities * positive_mask.astype(np.float64), axis=1)
        / positive_counts
    )
    # Average one-vs-all CE over every associated entry. Summing probabilities
    # (rather than averaging each CE) lets one easy person/place positive hide
    # an untrained event positive, so each relation is optimized explicitly.
    per_sample_loss = (
        -np.sum(log_probabilities * positive_mask.astype(np.float64), axis=1)
        / positive_counts
    )
    loss = float(np.mean(per_sample_loss))
    result: dict[str, Any] = {
        "loss": loss,
        "per_sample_loss": per_sample_loss,
        "probabilities": probabilities,
        "positive_probability": positive_probabilities,
        "logits": logits,
    }
    if need_gradients:
        grad_logits = (
            probabilities * positive_counts[:, None]
            - positive_mask.astype(np.float64)
        ) / positive_counts[:, None]
        grad_logits /= len(positive_mask)
        grad_logits /= float(temperature)
        result["grad_paragraph_embeddings"] = grad_logits @ entry_embeddings
        result["grad_entry_embeddings"] = grad_logits.T @ paragraph_embeddings
    return result

