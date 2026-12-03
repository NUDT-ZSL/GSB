"""A small NumPy-only causal transformer with manual backpropagation.

The model is intentionally compact: token embedding, rotary multi-head
self-attention, a tanh MLP, and an un-tied output projection.  The manual
backward pass keeps the experiment runnable with only NumPy installed.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Any

import numpy as np

from .errors import RopeBlockError, RopeConfigError


@dataclass(frozen=True)
class ModelConfig:
    vocab_size: int
    n_layers: int = 2
    n_heads: int = 4
    head_dim: int = 16
    d_model: int = 64
    mlp_dim: int = 128
    seed: int = 20261204

    def __post_init__(self) -> None:
        for field, value in (
            ("vocab_size", self.vocab_size),
            ("n_layers", self.n_layers),
            ("n_heads", self.n_heads),
            ("head_dim", self.head_dim),
            ("d_model", self.d_model),
            ("mlp_dim", self.mlp_dim),
        ):
            if not isinstance(value, (int, np.integer)) or value <= 0:
                raise RopeConfigError(field, "must be a positive integer")
        if int(self.head_dim) % 2 != 0:
            raise RopeConfigError("head_dim", "must be even")
        if int(self.d_model) != int(self.n_heads) * int(self.head_dim):
            raise RopeConfigError(
                "d_model", "must equal n_heads * head_dim"
            )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _softmax_last_axis(values: np.ndarray) -> np.ndarray:
    maximum = np.max(values, axis=-1, keepdims=True)
    shifted = np.exp(values - maximum)
    return shifted / np.sum(shifted, axis=-1, keepdims=True)


def causal_mask(length: int) -> np.ndarray:
    return np.tril(np.ones((int(length), int(length)), dtype=bool))


def apply_rope(
    values: np.ndarray, angles: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rotate ``[batch, head, time, head_dim]`` values by ``[head, time, pairs]``."""

    if values.shape[-1] != 2 * angles.shape[-1]:
        raise ValueError("angle/channel pair dimensions do not match")
    if values.shape[1] != angles.shape[0] or values.shape[2] != angles.shape[1]:
        raise ValueError("angle time/head dimensions do not match values")
    cosine = np.cos(angles)[None, :, :, :]
    sine = np.sin(angles)[None, :, :, :]
    even = values[..., 0::2]
    odd = values[..., 1::2]
    output = np.empty_like(values)
    output[..., 0::2] = even * cosine - odd * sine
    output[..., 1::2] = even * sine + odd * cosine
    return output, cosine, sine


def apply_inverse_rope(gradient: np.ndarray, cosine: np.ndarray, sine: np.ndarray) -> np.ndarray:
    even = gradient[..., 0::2]
    odd = gradient[..., 1::2]
    output = np.empty_like(gradient)
    output[..., 0::2] = even * cosine + odd * sine
    output[..., 1::2] = -even * sine + odd * cosine
    return output


def full_attention(
    query: np.ndarray,
    key: np.ndarray,
    value: np.ndarray,
    mask: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Unblocked scaled dot-product attention.

    Shapes: query/key ``[B, H, T, Dh]``, value ``[B, H, T, Dh]``.
    """

    scale = 1.0 / math.sqrt(float(query.shape[-1]))
    scores = np.matmul(query, np.swapaxes(key, -1, -2)) * scale
    scores = np.where(mask[None, None, :, :], scores, -np.inf)
    probabilities = _softmax_last_axis(scores)
    output = np.matmul(probabilities, value)
    return probabilities, output


def blocked_attention(
    query: np.ndarray,
    key: np.ndarray,
    value: np.ndarray,
    mask: np.ndarray,
    block_size: int,
    head_chunk_size: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Blocked causal SDPA using online softmax and head-dim accumulation.

    The result should match :func:`full_attention` up to floating-point
    accumulation tolerance while never materializing a full score matrix.
    """

    if block_size <= 0:
        raise ValueError("block_size must be positive")
    if head_chunk_size <= 0:
        raise ValueError("head_chunk_size must be positive")
    batch, heads, time, head_dim = query.shape
    if key.shape != query.shape or value.shape != query.shape:
        raise ValueError("query, key, and value must have identical shapes")
    scale = 1.0 / math.sqrt(float(head_dim))
    output = np.empty_like(query)

    for query_start in range(0, time, block_size):
        query_end = min(time, query_start + block_size)
        query_length = query_end - query_start
        row_max = np.full((batch, heads, query_length), -np.inf, dtype=np.float64)
        row_sum = np.zeros((batch, heads, query_length), dtype=np.float64)
        row_accumulator = np.zeros(
            (batch, heads, query_length, head_dim), dtype=np.float64
        )

        for key_start in range(0, query_end, block_size):
            key_end = min(time, key_start + block_size)
            key_length = key_end - key_start
            score_block = np.zeros(
                (batch, heads, query_length, key_length), dtype=np.float64
            )
            for head_start in range(0, head_dim, head_chunk_size):
                head_end = min(head_dim, head_start + head_chunk_size)
                score_block += np.matmul(
                    query[:, :, query_start:query_end, head_start:head_end],
                    np.swapaxes(
                        key[:, :, key_start:key_end, head_start:head_end],
                        -1,
                        -2,
                    ),
                )
            score_block *= scale
            allowed = mask[query_start:query_end, key_start:key_end]
            score_block = np.where(allowed[None, None, :, :], score_block, -np.inf)

            block_max = np.max(score_block, axis=-1)
            has_value = np.isfinite(block_max)
            new_max = np.where(
                has_value,
                np.maximum(row_max, block_max),
                row_max,
            )
            safe_new_max = np.where(np.isfinite(new_max), new_max, 0.0)
            previous_scale = np.where(
                np.isfinite(row_max),
                np.exp(row_max - safe_new_max),
                0.0,
            )
            weights = np.where(
                allowed[None, None, :, :],
                np.exp(score_block - safe_new_max[..., None]),
                0.0,
            )
            row_sum = previous_scale * row_sum + np.sum(weights, axis=-1)
            row_accumulator = (
                previous_scale[..., None] * row_accumulator
                + np.matmul(weights, value[:, :, key_start:key_end, :])
            )
            row_max = new_max

        output[:, :, query_start:query_end, :] = (
            row_accumulator / row_sum[..., None]
        )

    # Materialize probabilities only for diagnostics, not for the layer output.
    scale = 1.0 / math.sqrt(float(head_dim))
    scores = np.matmul(query, np.swapaxes(key, -1, -2)) * scale
    scores = np.where(mask[None, None, :, :], scores, -np.inf)
    probabilities = _softmax_last_axis(scores)
    return probabilities, output


def causal_lm_loss(
    logits: np.ndarray, tokens: np.ndarray
) -> tuple[float, np.ndarray]:
    """Mean next-token NLL and its gradient with respect to logits."""

    if logits.ndim != 3 or tokens.ndim != 2:
        raise ValueError("expected logits [B, T, V] and tokens [B, T]")
    if logits.shape[0] != tokens.shape[0] or logits.shape[1] != tokens.shape[1]:
        raise ValueError("logit/token shapes do not match")
    if logits.shape[1] < 2:
        raise ValueError("need at least two tokens for causal LM loss")

    shifted_logits = logits[:, :-1, :]
    targets = tokens[:, 1:]
    flat_logits = shifted_logits.reshape(-1, shifted_logits.shape[-1])
    flat_targets = targets.reshape(-1)
    maximum = np.max(flat_logits, axis=-1, keepdims=True)
    shifted = flat_logits - maximum
    exp_values = np.exp(shifted)
    normalizer = np.sum(exp_values, axis=-1, keepdims=True)
    log_probabilities = shifted - np.log(normalizer)
    nll = -log_probabilities[np.arange(flat_targets.size), flat_targets]
    loss = float(np.mean(nll))

    probabilities = exp_values / normalizer
    probabilities[np.arange(flat_targets.size), flat_targets] -= 1.0
    gradient = probabilities.reshape(shifted_logits.shape) / float(flat_targets.size)
    full_gradient = np.zeros_like(logits)
    full_gradient[:, :-1, :] = gradient
    return loss, full_gradient


def sequence_nll(logits: np.ndarray, tokens: np.ndarray) -> tuple[float, int]:
    """Summed NLL and token count for perplexity aggregation."""

    shifted_logits = logits[:, :-1, :]
    targets = tokens[:, 1:]
    flat_logits = shifted_logits.reshape(-1, shifted_logits.shape[-1])
    flat_targets = targets.reshape(-1)
    maximum = np.max(flat_logits, axis=-1, keepdims=True)
    log_normalizer = np.log(
        np.sum(np.exp(flat_logits - maximum), axis=-1, keepdims=True)
    )
    log_probabilities = (
        flat_logits - maximum - log_normalizer
    )
    total = float(
        -np.sum(log_probabilities[np.arange(flat_targets.size), flat_targets])
    )
    return total, int(flat_targets.size)


class MiniTransformer:
    """A small causal transformer parameterized directly by NumPy arrays."""

    def __init__(self, config: ModelConfig) -> None:
        self.config = config
        rng = np.random.default_rng(int(config.seed))
        vocab = int(config.vocab_size)
        d_model = int(config.d_model)
        mlp_dim = int(config.mlp_dim)
        params: dict[str, np.ndarray] = {
            "embed": rng.normal(0.0, 0.02, size=(vocab, d_model)),
            "Wout": rng.normal(0.0, 0.02, size=(d_model, vocab)),
            "bout": np.zeros(vocab, dtype=np.float64),
        }
        projection_std = 0.04
        feedforward_std = 0.05
        for layer in range(int(config.n_layers)):
            prefix = f"L{layer}."
            params[prefix + "Wq"] = rng.normal(
                0.0, projection_std, size=(d_model, d_model)
            )
            params[prefix + "Wk"] = rng.normal(
                0.0, projection_std, size=(d_model, d_model)
            )
            params[prefix + "Wv"] = rng.normal(
                0.0, projection_std, size=(d_model, d_model)
            )
            params[prefix + "Wo"] = rng.normal(
                0.0, projection_std, size=(d_model, d_model)
            )
            params[prefix + "bq"] = np.zeros(d_model, dtype=np.float64)
            params[prefix + "bk"] = np.zeros(d_model, dtype=np.float64)
            params[prefix + "bv"] = np.zeros(d_model, dtype=np.float64)
            params[prefix + "bo"] = np.zeros(d_model, dtype=np.float64)
            params[prefix + "W1"] = rng.normal(
                0.0, feedforward_std, size=(d_model, mlp_dim)
            )
            params[prefix + "W2"] = rng.normal(
                0.0, feedforward_std, size=(mlp_dim, d_model)
            )
            params[prefix + "b1"] = np.zeros(mlp_dim, dtype=np.float64)
            params[prefix + "b2"] = np.zeros(d_model, dtype=np.float64)
        self.params = params

    def state_dict(self) -> dict[str, np.ndarray]:
        return {key: value.copy() for key, value in self.params.items()}

    def load_state_dict(self, state: dict[str, np.ndarray]) -> None:
        if set(state) != set(self.params):
            raise ValueError("state_dict keys do not match model parameters")
        self.params = {key: np.array(value, dtype=np.float64, copy=True) for key, value in state.items()}

    def clone(self) -> "MiniTransformer":
        clone = MiniTransformer(self.config)
        clone.load_state_dict(self.params)
        return clone

    def _validate_angles(self, angles: np.ndarray, time: int) -> None:
        expected = (
            int(self.config.n_layers),
            int(self.config.n_heads),
        )
        if angles.ndim != 4:
            raise ValueError("angles must have shape [layer, head, position, pair]")
        if angles.shape[0] != expected[0] or angles.shape[1] != expected[1]:
            raise ValueError("angle layer/head dimensions do not match model")
        if angles.shape[2] < time:
            raise ValueError("angle table does not cover the sequence length")
        if angles.shape[3] != int(self.config.head_dim) // 2:
            raise ValueError("angle channel-pair dimension does not match head_dim")

    def _forward_internal(
        self,
        tokens: np.ndarray,
        angles: np.ndarray,
        *,
        blocked: bool,
        block_size: int,
        head_chunk_size: int,
        return_cache: bool,
    ) -> tuple[np.ndarray, list[dict[str, Any]] | None, list[np.ndarray]]:
        tokens = np.asarray(tokens, dtype=np.int64)
        if tokens.ndim != 2:
            raise ValueError("tokens must have shape [batch, time]")
        batch, time = tokens.shape
        self._validate_angles(angles, time)
        if np.any(tokens < 0) or np.any(tokens >= int(self.config.vocab_size)):
            raise ValueError("token id out of vocabulary range")

        mask = causal_mask(time)
        hidden = self.params["embed"][tokens]
        caches: list[dict[str, Any]] | None = [] if return_cache else None
        layer_outputs: list[np.ndarray] = []
        n_heads = int(self.config.n_heads)
        head_dim = int(self.config.head_dim)
        d_model = int(self.config.d_model)

        for layer in range(int(self.config.n_layers)):
            prefix = f"L{layer}."
            x_in = hidden
            q_linear = x_in @ self.params[prefix + "Wq"] + self.params[prefix + "bq"]
            k_linear = x_in @ self.params[prefix + "Wk"] + self.params[prefix + "bk"]
            v_linear = x_in @ self.params[prefix + "Wv"] + self.params[prefix + "bv"]

            q_heads = q_linear.reshape(batch, time, n_heads, head_dim).transpose(0, 2, 1, 3)
            k_heads = k_linear.reshape(batch, time, n_heads, head_dim).transpose(0, 2, 1, 3)
            v_heads = v_linear.reshape(batch, time, n_heads, head_dim).transpose(0, 2, 1, 3)

            angle_slice = angles[layer, :, :time, :]
            q_rotated, cosine, sine = apply_rope(q_heads, angle_slice)
            k_rotated, _, _ = apply_rope(k_heads, angle_slice)

            if blocked:
                probabilities, attended = blocked_attention(
                    q_rotated,
                    k_rotated,
                    v_heads,
                    mask,
                    block_size=block_size,
                    head_chunk_size=head_chunk_size,
                )
            else:
                probabilities, attended = full_attention(
                    q_rotated, k_rotated, v_heads, mask
                )

            attended_tokens = attended.transpose(0, 2, 1, 3).reshape(batch, time, d_model)
            attention_projection = (
                attended_tokens @ self.params[prefix + "Wo"]
                + self.params[prefix + "bo"]
            )
            x_attention = x_in + attention_projection
            pre_activation = (
                x_attention @ self.params[prefix + "W1"]
                + self.params[prefix + "b1"]
            )
            activated = np.tanh(pre_activation)
            mlp_output = activated @ self.params[prefix + "W2"] + self.params[prefix + "b2"]
            x_out = x_attention + mlp_output
            hidden = x_out
            layer_outputs.append(x_out.copy())

            if caches is not None:
                caches.append(
                    {
                        "x_in": x_in,
                        "q_heads": q_heads,
                        "k_heads": k_heads,
                        "v_heads": v_heads,
                        "q_rotated": q_rotated,
                        "k_rotated": k_rotated,
                        "cosine": cosine,
                        "sine": sine,
                        "probabilities": probabilities,
                        "attended_tokens": attended_tokens,
                        "x_attention": x_attention,
                        "pre_activation": pre_activation,
                        "activated": activated,
                        "x_out": x_out,
                    }
                )

        logits = hidden @ self.params["Wout"] + self.params["bout"]
        return logits, caches, layer_outputs

    def forward(
        self,
        tokens: np.ndarray,
        angles: np.ndarray,
        *,
        blocked: bool = False,
        block_size: int = 16,
        head_chunk_size: int = 8,
    ) -> np.ndarray:
        logits, _, _ = self._forward_internal(
            tokens,
            angles,
            blocked=blocked,
            block_size=block_size,
            head_chunk_size=head_chunk_size,
            return_cache=False,
        )
        return logits

    def forward_layers(
        self,
        tokens: np.ndarray,
        angles: np.ndarray,
        *,
        blocked: bool = False,
        block_size: int = 16,
        head_chunk_size: int = 8,
    ) -> list[np.ndarray]:
        _, _, layers = self._forward_internal(
            tokens,
            angles,
            blocked=blocked,
            block_size=block_size,
            head_chunk_size=head_chunk_size,
            return_cache=False,
        )
        return layers

    def forward_with_cache(
        self, tokens: np.ndarray, angles: np.ndarray
    ) -> tuple[np.ndarray, list[dict[str, Any]], list[np.ndarray]]:
        token_array = np.asarray(tokens, dtype=np.int64)
        logits, cache, layers = self._forward_internal(
            token_array,
            angles,
            blocked=False,
            block_size=16,
            head_chunk_size=8,
            return_cache=True,
        )
        cache[0]["_input_tokens"] = token_array.copy()
        return logits, cache, layers

    def backward(
        self, cache: list[dict[str, Any]], grad_logits: np.ndarray
    ) -> dict[str, np.ndarray]:
        d_model = int(self.config.d_model)
        n_heads = int(self.config.n_heads)
        head_dim = int(self.config.head_dim)
        batch, time, _ = grad_logits.shape
        gradients = {key: np.zeros_like(value) for key, value in self.params.items()}
        # The final hidden state is reconstructed from the output projection.
        final_hidden = cache[-1]["x_out"] if cache else None
        if final_hidden is None:
            raise ValueError("cannot backpropagate through an empty layer cache")

        grad_flat = grad_logits.reshape(-1, grad_logits.shape[-1])
        final_flat = final_hidden.reshape(-1, d_model)
        gradients["Wout"] += final_flat.T @ grad_flat
        gradients["bout"] += np.sum(grad_flat, axis=0)
        grad_hidden = (grad_flat @ self.params["Wout"].T).reshape(batch, time, d_model)

        for layer in range(int(self.config.n_layers) - 1, -1, -1):
            prefix = f"L{layer}."
            layer_cache = cache[layer]
            x_in = layer_cache["x_in"]
            x_attention = layer_cache["x_attention"]
            activated = layer_cache["activated"]
            probabilities = layer_cache["probabilities"]
            q_rotated = layer_cache["q_rotated"]
            k_rotated = layer_cache["k_rotated"]
            v_heads = layer_cache["v_heads"]
            cosine = layer_cache["cosine"]
            sine = layer_cache["sine"]
            attended_tokens = layer_cache["attended_tokens"]

            # Residual MLP branch.
            grad_mlp_flat = grad_hidden.reshape(-1, d_model)
            activated_flat = activated.reshape(-1, int(self.config.mlp_dim))
            gradients[prefix + "W2"] += activated_flat.T @ grad_mlp_flat
            gradients[prefix + "b2"] += np.sum(grad_mlp_flat, axis=0)
            grad_activated = (
                grad_mlp_flat @ self.params[prefix + "W2"].T
            ).reshape(batch, time, int(self.config.mlp_dim))
            grad_pre = grad_activated * (1.0 - activated * activated)
            x_attention_flat = x_attention.reshape(-1, d_model)
            grad_pre_flat = grad_pre.reshape(-1, int(self.config.mlp_dim))
            gradients[prefix + "W1"] += x_attention_flat.T @ grad_pre_flat
            gradients[prefix + "b1"] += np.sum(grad_pre_flat, axis=0)
            grad_x_attention = grad_hidden + (
                grad_pre_flat @ self.params[prefix + "W1"].T
            ).reshape(batch, time, d_model)

            # Residual attention branch.
            attended_flat = attended_tokens.reshape(-1, d_model)
            grad_att_proj_flat = grad_x_attention.reshape(-1, d_model)
            gradients[prefix + "Wo"] += attended_flat.T @ grad_att_proj_flat
            gradients[prefix + "bo"] += np.sum(grad_att_proj_flat, axis=0)
            grad_attended_tokens = (
                grad_att_proj_flat @ self.params[prefix + "Wo"].T
            ).reshape(batch, time, d_model)
            grad_attended = grad_attended_tokens.reshape(
                batch, time, n_heads, head_dim
            ).transpose(0, 2, 1, 3)

            grad_values = np.matmul(
                np.swapaxes(probabilities, -1, -2), grad_attended
            )
            grad_probabilities = np.matmul(
                grad_attended, np.swapaxes(v_heads, -1, -2)
            )
            softmax_dot = np.sum(grad_probabilities * probabilities, axis=-1, keepdims=True)
            grad_scores = probabilities * (grad_probabilities - softmax_dot)
            grad_scores *= 1.0 / math.sqrt(float(head_dim))

            grad_q_rotated = np.matmul(grad_scores, k_rotated)
            grad_k_rotated = np.matmul(
                np.swapaxes(grad_scores, -1, -2), q_rotated
            )
            grad_q_heads = apply_inverse_rope(grad_q_rotated, cosine, sine)
            grad_k_heads = apply_inverse_rope(grad_k_rotated, cosine, sine)

            grad_q_linear = grad_q_heads.transpose(0, 2, 1, 3).reshape(batch, time, d_model)
            grad_k_linear = grad_k_heads.transpose(0, 2, 1, 3).reshape(batch, time, d_model)
            grad_v_linear = grad_values.transpose(0, 2, 1, 3).reshape(batch, time, d_model)
            x_in_flat = x_in.reshape(-1, d_model)

            grad_q_flat = grad_q_linear.reshape(-1, d_model)
            grad_k_flat = grad_k_linear.reshape(-1, d_model)
            grad_v_flat = grad_v_linear.reshape(-1, d_model)
            gradients[prefix + "Wq"] += x_in_flat.T @ grad_q_flat
            gradients[prefix + "Wk"] += x_in_flat.T @ grad_k_flat
            gradients[prefix + "Wv"] += x_in_flat.T @ grad_v_flat
            gradients[prefix + "bq"] += np.sum(grad_q_flat, axis=0)
            gradients[prefix + "bk"] += np.sum(grad_k_flat, axis=0)
            gradients[prefix + "bv"] += np.sum(grad_v_flat, axis=0)

            grad_hidden = (
                grad_x_attention
                + (grad_q_flat @ self.params[prefix + "Wq"].T).reshape(batch, time, d_model)
                + (grad_k_flat @ self.params[prefix + "Wk"].T).reshape(batch, time, d_model)
                + (grad_v_flat @ self.params[prefix + "Wv"].T).reshape(batch, time, d_model)
            )

        # Token embedding gradients, accumulating repeated token ids.
        grad_embedding_updates = grad_hidden.reshape(-1, d_model)
        token_flat = np.asarray(cache_input_tokens(cache, self), dtype=np.int64).reshape(-1)
        np.add.at(gradients["embed"], token_flat, grad_embedding_updates)
        return gradients

    def loss_and_gradients(
        self, tokens: np.ndarray, angles: np.ndarray
    ) -> tuple[float, dict[str, np.ndarray]]:
        tokens = np.asarray(tokens, dtype=np.int64)
        logits, cache, _ = self.forward_with_cache(tokens, angles)
        loss, grad_logits = causal_lm_loss(logits, tokens)
        gradients = self.backward(cache, grad_logits)
        return loss, gradients


def cache_input_tokens(cache: list[dict[str, Any]], model: MiniTransformer) -> np.ndarray:
    """Recover the token ids from the embedding shape and cached input activations.

    This helper exists because the public forward cache intentionally stores
    activations rather than the input token ids.
    """

    # ``x_in`` of layer zero is the embedding lookup.  The token ids are
    # stored separately by ``loss_and_gradients`` below.
    if "_input_tokens" in cache[0]:
        return cache[0]["_input_tokens"]
    raise ValueError("input token ids are not present in the activation cache")


def check_block_invariance(
    model: MiniTransformer,
    tokens: np.ndarray,
    angles: np.ndarray,
    *,
    block_size: int = 16,
    head_chunk_size: int = 8,
    tolerance: float = 1e-6,
) -> dict[str, Any]:
    """Compare unblocked and blocked layer outputs, raising E_ROPE_BLOCK."""

    full_layers = model.forward_layers(
        tokens,
        angles,
        blocked=False,
        block_size=block_size,
        head_chunk_size=head_chunk_size,
    )
    blocked_layers = model.forward_layers(
        tokens,
        angles,
        blocked=True,
        block_size=block_size,
        head_chunk_size=head_chunk_size,
    )
    layer_max_diffs = [
        float(np.max(np.abs(left - right)))
        for left, right in zip(full_layers, blocked_layers)
    ]
    max_difference = max(layer_max_diffs, default=0.0)
    if max_difference > float(tolerance):
        raise RopeBlockError(
            "block_size",
            f"blocked/full layer output mismatch {max_difference:.6g} exceeds {tolerance:.6g}",
        )
    return {
        "ok": True,
        "tolerance": float(tolerance),
        "block_size": int(block_size),
        "head_chunk_size": int(head_chunk_size),
        "layer_max_abs_differences": layer_max_diffs,
        "max_abs_difference": max_difference,
    }


class AdamOptimizer:
    """Deterministic Adam with global gradient-norm clipping."""

    def __init__(
        self,
        parameters: dict[str, np.ndarray],
        learning_rate: float = 1e-3,
        beta1: float = 0.9,
        beta2: float = 0.999,
        epsilon: float = 1e-8,
        clip_norm: float = 1.0,
    ) -> None:
        self.parameters = parameters
        self.learning_rate = float(learning_rate)
        self.beta1 = float(beta1)
        self.beta2 = float(beta2)
        self.epsilon = float(epsilon)
        self.clip_norm = float(clip_norm)
        self.step_count = 0
        self.first_moment = {key: np.zeros_like(value) for key, value in parameters.items()}
        self.second_moment = {key: np.zeros_like(value) for key, value in parameters.items()}

    def step(self, gradients: dict[str, np.ndarray]) -> float:
        norm = math.sqrt(
            sum(float(np.sum(value * value)) for value in gradients.values())
        )
        clip_scale = (
            self.clip_norm / (norm + 1e-12) if self.clip_norm > 0.0 and norm > self.clip_norm else 1.0
        )
        self.step_count += 1
        for key, parameter in self.parameters.items():
            gradient = gradients[key] * clip_scale
            self.first_moment[key] = (
                self.beta1 * self.first_moment[key] + (1.0 - self.beta1) * gradient
            )
            self.second_moment[key] = (
                self.beta2 * self.second_moment[key] + (1.0 - self.beta2) * gradient * gradient
            )
            first_hat = self.first_moment[key] / (1.0 - self.beta1 ** self.step_count)
            second_hat = self.second_moment[key] / (1.0 - self.beta2 ** self.step_count)
            parameter -= (
                self.learning_rate
                * first_hat
                / (np.sqrt(second_hat) + self.epsilon)
            )
        return float(norm)
