from __future__ import annotations

import math

import torch
from torch.nn import functional as F

from .model import TransformerConfig


def _reference_layer_norm(
    value: torch.Tensor,
    weight: torch.Tensor,
    bias: torch.Tensor,
    eps: float = 1e-5,
) -> torch.Tensor:
    mean = value.mean(dim=-1, keepdim=True)
    variance = value.var(dim=-1, unbiased=False, keepdim=True)
    return (value - mean) / torch.sqrt(variance + eps) * weight + bias


def reference_forward(
    state: dict[str, torch.Tensor],
    input_ids: torch.Tensor,
    config: TransformerConfig,
) -> torch.Tensor:
    """Functional single-device baseline, intentionally independent of TransformerLM."""
    if config.dropout != 0.0:
        raise ValueError("the deterministic reference baseline requires dropout=0")
    _, seq_len = input_ids.shape
    positions = torch.arange(seq_len, dtype=torch.long, device=input_ids.device).unsqueeze(0)
    hidden = state["token_embedding.weight"][input_ids] + state["position_embedding.weight"][positions]
    causal = torch.ones(seq_len, seq_len, dtype=torch.bool, device=input_ids.device).tril()
    key_padding = input_ids.ne(0)
    attention_mask = causal.unsqueeze(0).unsqueeze(0) & key_padding[:, None, None, :]
    head_dim = config.d_model // config.n_heads

    for layer_index in range(config.n_layers):
        prefix = f"blocks.{layer_index}."
        normed = _reference_layer_norm(
            hidden,
            state[prefix + "norm1.weight"],
            state[prefix + "norm1.bias"],
        )
        batch, _, _ = normed.shape
        q = F.linear(normed, state[prefix + "attention.q_proj.weight"])
        k = F.linear(normed, state[prefix + "attention.k_proj.weight"])
        v = F.linear(normed, state[prefix + "attention.v_proj.weight"])
        q = q.view(batch, seq_len, config.n_heads, head_dim).transpose(1, 2)
        k = k.view(batch, seq_len, config.n_heads, head_dim).transpose(1, 2)
        v = v.view(batch, seq_len, config.n_heads, head_dim).transpose(1, 2)
        scores = torch.matmul(q, k.transpose(-2, -1)) / math.sqrt(head_dim)
        scores = scores.masked_fill(~attention_mask, torch.finfo(scores.dtype).min)
        probabilities = F.softmax(scores, dim=-1)
        context = torch.matmul(probabilities, v)
        context = context.transpose(1, 2).contiguous().view(batch, seq_len, config.d_model)
        hidden = hidden + F.linear(context, state[prefix + "attention.out_proj.weight"])

        normed = _reference_layer_norm(
            hidden,
            state[prefix + "norm2.weight"],
            state[prefix + "norm2.bias"],
        )
        feed_forward = F.gelu(
            F.linear(
                normed,
                state[prefix + "feed_forward.fc1.weight"],
                state[prefix + "feed_forward.fc1.bias"],
            )
        )
        hidden = hidden + F.linear(
            feed_forward,
            state[prefix + "feed_forward.fc2.weight"],
            state[prefix + "feed_forward.fc2.bias"],
        )

    hidden = _reference_layer_norm(hidden, state["norm.weight"], state["norm.bias"])
    return F.linear(hidden, state["lm_head.weight"])


def reference_loss_and_gradients(
    state: dict[str, torch.Tensor],
    input_ids: torch.Tensor,
    labels: torch.Tensor,
    config: TransformerConfig,
) -> tuple[float, dict[str, torch.Tensor], float, int]:
    parameters = {name: value.detach().clone().requires_grad_(True) for name, value in state.items()}
    logits = reference_forward(parameters, input_ids, config)
    active = int(labels.ne(-100).sum())
    sum_loss = F.cross_entropy(
        logits.reshape(-1, logits.shape[-1]),
        labels.reshape(-1),
        ignore_index=-100,
        reduction="sum",
    )
    scaled_loss = sum_loss / max(active, 1)
    gradients = torch.autograd.grad(scaled_loss, tuple(parameters.values()))
    gradient_map = {name: gradient.detach().clone() for name, gradient in zip(parameters, gradients)}
    norm_squared = sum(float(gradient.square().sum()) for gradient in gradient_map.values())
    return float(scaled_loss.detach()), gradient_map, math.sqrt(norm_squared), active


def gradient_norm(gradient_map: dict[str, torch.Tensor]) -> float:
    return math.sqrt(sum(float(value.square().sum()) for value in gradient_map.values()))
