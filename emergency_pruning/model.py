from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np

from .config import PruneConfig
from .data import PAD_ID, LABEL_SPECS
from .routes import LABEL_ORDER, label_routes

PRUNABLE_LAYERS = ("attn.out", "ffn.fc1", "ffn.fc2")
STAT_LINEAR_LAYERS = ("attn.qkv", "attn.out", "ffn.fc1", "ffn.fc2", "classifier")


def sinusoidal_positional_encoding(max_length: int, d_model: int) -> np.ndarray:
    position = np.arange(max_length, dtype=np.float64)[:, None]
    frequencies = np.exp(-math.log(10000.0) * np.arange(0, d_model, 2, dtype=np.float64) / d_model)
    encoding = np.zeros((max_length, d_model), dtype=np.float64)
    encoding[:, 0::2] = np.sin(position * frequencies)
    encoding[:, 1::2] = np.cos(position * frequencies)
    return encoding


def build_base_model(config: PruneConfig, vocab: dict[str, int]) -> "TinyLM":
    config.validate()
    vocabulary_size = len(vocab)
    d_model = config.d_model
    ffn_dim = config.ffn_dim
    rng = np.random.default_rng(config.model_seed)

    def random_weight(shape: tuple[int, ...], scale: float) -> np.ndarray:
        return rng.normal(0.0, scale, size=shape).astype(np.float64)

    weights: dict[str, np.ndarray] = {
        "embedding.weight": random_weight((vocabulary_size, d_model), 0.06),
        "attn.qkv.weight": random_weight((3 * d_model, d_model), 0.08),
        "attn.qkv.bias": np.zeros(3 * d_model, dtype=np.float64),
        "attn.out.weight": random_weight((d_model, d_model), 0.08),
        "attn.out.bias": np.zeros(d_model, dtype=np.float64),
        "ffn.fc1.weight": random_weight((ffn_dim, d_model), 0.08),
        "ffn.fc1.bias": np.zeros(ffn_dim, dtype=np.float64),
        "ffn.fc2.weight": random_weight((d_model, ffn_dim), 0.08),
        "ffn.fc2.bias": np.zeros(d_model, dtype=np.float64),
        "classifier.weight": random_weight((len(LABEL_ORDER), d_model), 0.03),
        "classifier.bias": np.zeros(len(LABEL_ORDER), dtype=np.float64),
        "positional.encoding": sinusoidal_positional_encoding(max(config.max_tokens + 8, 128), d_model),
    }

    identity = np.eye(d_model, dtype=np.float64)
    weights["attn.qkv.weight"][:d_model, :] = identity
    weights["attn.qkv.weight"][d_model : 2 * d_model, :] = identity
    weights["attn.qkv.weight"][2 * d_model :, :] = identity
    weights["attn.out.weight"] = identity.copy()

    routes = label_routes(config)
    embedding = weights["embedding.weight"]
    fc1_weight = weights["ffn.fc1.weight"]
    fc2_weight = weights["ffn.fc2.weight"]
    classifier_weight = weights["classifier.weight"]

    for label_index, spec in enumerate(LABEL_SPECS):
        route = routes[spec.label_id]
        d_channels = route["attn.out"]
        h_channels = route["ffn.fc1"]
        d_output_channels = route["ffn.fc2"]
        for keyword in spec.keywords:
            token_id = vocab.get(keyword)
            if token_id is not None:
                embedding[token_id, d_channels] = 3.2
        cue_id = vocab.get(spec.narrow_cue)
        if cue_id is not None:
            embedding[cue_id, d_channels] = 5.0
        fc1_weight[np.ix_(h_channels, d_channels)] = 1.1
        fc2_weight[np.ix_(d_output_channels, h_channels)] = 0.55
        classifier_weight[label_index, d_output_channels] = 0.55

    for phrase in ("全域协同通道", "全域协同", "全通道", "均匀分布", "均匀依赖"):
        token_id = vocab.get(phrase)
        if token_id is not None:
            embedding[token_id, :] = 0.22

    return TinyLM(config=config, vocab=vocab, weights=weights)


def pad_token_sequences(token_lists: Iterable[list[int]], pad_id: int = PAD_ID) -> np.ndarray:
    sequences = [list(tokens) for tokens in token_lists]
    width = max((len(tokens) for tokens in sequences), default=1)
    batch = np.full((len(sequences), width), pad_id, dtype=np.int64)
    for index, tokens in enumerate(sequences):
        batch[index, : len(tokens)] = tokens
    return batch


def softmax(values: np.ndarray, axis: int = -1) -> np.ndarray:
    shifted = values - np.max(values, axis=axis, keepdims=True)
    exponentials = np.exp(shifted)
    return exponentials / np.sum(exponentials, axis=axis, keepdims=True)


def forward_network(
    weights: dict[str, np.ndarray],
    config: PruneConfig,
    token_ids: np.ndarray,
    scales: dict[str, np.ndarray] | None = None,
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    ids = np.asarray(token_ids, dtype=np.int64)
    if ids.ndim == 1:
        ids = ids[None, :]
    batch_size, sequence_length = ids.shape
    mask = ids != PAD_ID
    scales = scales or {}

    x = weights["embedding.weight"][ids] + weights["positional.encoding"][:sequence_length] * config.positional_scale

    qkv = x @ weights["attn.qkv.weight"].T + weights["attn.qkv.bias"]
    activations: dict[str, np.ndarray] = {"attn.qkv": qkv}

    d_model = config.d_model
    n_heads = config.n_heads
    head_dim = d_model // n_heads
    query = qkv[:, :, :d_model].reshape(batch_size, sequence_length, n_heads, head_dim).transpose(0, 2, 1, 3)
    key = qkv[:, :, d_model : 2 * d_model].reshape(batch_size, sequence_length, n_heads, head_dim).transpose(0, 2, 1, 3)
    value = qkv[:, :, 2 * d_model :].reshape(batch_size, sequence_length, n_heads, head_dim).transpose(0, 2, 1, 3)

    scores = query @ key.swapaxes(-1, -2) / math.sqrt(head_dim)
    scores = np.where(mask[:, None, None, :], scores, -1.0e9)
    attention_weights = softmax(scores, axis=-1)
    context = (attention_weights @ value).transpose(0, 2, 1, 3).reshape(batch_size, sequence_length, d_model)

    attn_out_raw = context @ weights["attn.out.weight"].T + weights["attn.out.bias"]
    activations["attn.out"] = attn_out_raw
    attn_out = attn_out_raw * scales.get("attn.out", np.ones_like(attn_out_raw[..., :1]))

    fc1_pre = attn_out @ weights["ffn.fc1.weight"].T + weights["ffn.fc1.bias"]
    fc1_raw = np.maximum(fc1_pre, 0.0)
    activations["ffn.fc1"] = fc1_raw
    fc1_act = fc1_raw * scales.get("ffn.fc1", np.ones_like(fc1_raw[..., :1]))

    fc2_raw = fc1_act @ weights["ffn.fc2.weight"].T + weights["ffn.fc2.bias"]
    activations["ffn.fc2"] = fc2_raw
    fc2_out = fc2_raw * scales.get("ffn.fc2", np.ones_like(fc2_raw[..., :1]))

    pooled = fc2_out.copy()
    pooled[~mask] = -np.inf
    pooled = pooled.max(axis=1)
    logits = pooled @ weights["classifier.weight"].T + weights["classifier.bias"]
    activations["classifier"] = logits
    return logits, activations


@dataclass
class TinyLM:
    config: PruneConfig
    vocab: dict[str, int]
    weights: dict[str, np.ndarray]
    scales: dict[str, np.ndarray] | None = None

    def forward(
        self, token_ids: np.ndarray | list[list[int]], return_activations: bool = False
    ) -> tuple[np.ndarray, dict[str, np.ndarray]] | np.ndarray:
        ids = token_ids if isinstance(token_ids, np.ndarray) else pad_token_sequences(token_ids)
        logits, activations = forward_network(self.weights, self.config, ids, self.scales)
        if return_activations:
            return logits, activations
        return logits

    def predict(self, token_lists: list[list[int]]) -> np.ndarray:
        logits = self.forward(pad_token_sequences(token_lists))
        return np.argmax(logits, axis=1)

    def state_dict(self) -> dict[str, np.ndarray]:
        return self.weights


def count_nonzero_parameters(weights: dict[str, np.ndarray]) -> int:
    total = 0
    for name, array in weights.items():
        if name.endswith(".weight") or name.endswith(".bias"):
            total += int(np.count_nonzero(array))
    return total


def count_total_parameters(weights: dict[str, np.ndarray]) -> int:
    total = 0
    for name, array in weights.items():
        if name.endswith(".weight") or name.endswith(".bias"):
            total += int(array.size)
    return total
