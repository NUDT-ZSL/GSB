from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import torch
from torch import nn
import torch.nn.functional as F


@dataclass
class ModelSpec:
    base_vocab_size: int
    n_new_words: int = 0
    d_model: int = 64
    n_layers: int = 2
    n_heads: int = 4
    d_ff: int = 128
    dropout: float = 0.0
    max_seq_len: int = 256
    pad_id: int = 0

    @property
    def vocab_size(self) -> int:
        return self.base_vocab_size + self.n_new_words

    @classmethod
    def from_config(cls, config: dict[str, Any], base_vocab_size: int, n_new_words: int = 0) -> "ModelSpec":
        return cls(
            base_vocab_size=base_vocab_size,
            n_new_words=n_new_words,
            d_model=int(config.get("d_model", 64)),
            n_layers=int(config.get("n_layers", 2)),
            n_heads=int(config.get("n_heads", 4)),
            d_ff=int(config.get("d_ff", 128)),
            dropout=float(config.get("dropout", 0.0)),
            max_seq_len=int(config.get("max_seq_len", 256)),
            pad_id=int(config.get("pad_id", 0)),
        )


class CausalBlock(nn.Module):
    def __init__(self, spec: ModelSpec) -> None:
        super().__init__()
        if spec.d_model % spec.n_heads != 0:
            raise ValueError("d_model must be divisible by n_heads")
        self.n_heads = spec.n_heads
        self.head_dim = spec.d_model // spec.n_heads
        self.norm1 = nn.LayerNorm(spec.d_model)
        self.qkv = nn.Linear(spec.d_model, 3 * spec.d_model, bias=True)
        self.out_proj = nn.Linear(spec.d_model, spec.d_model, bias=True)
        self.dropout = nn.Dropout(spec.dropout)
        self.norm2 = nn.LayerNorm(spec.d_model)
        self.ffn = nn.Sequential(
            nn.Linear(spec.d_model, spec.d_ff),
            nn.GELU(),
            nn.Dropout(spec.dropout),
            nn.Linear(spec.d_ff, spec.d_model),
        )

    def forward(
        self,
        hidden: torch.Tensor,
        attention_bias: torch.Tensor | None,
    ) -> torch.Tensor:
        batch, length, width = hidden.shape
        residual = hidden
        normalized = self.norm1(hidden)
        qkv = self.qkv(normalized).reshape(batch, length, 3, self.n_heads, self.head_dim)
        query, key, value = qkv.unbind(dim=2)
        query = query.transpose(1, 2)
        key = key.transpose(1, 2)
        value = value.transpose(1, 2)
        attn_output = F.scaled_dot_product_attention(
            query,
            key,
            value,
            attn_mask=attention_bias,
            dropout_p=self.dropout.p if self.training and self.dropout.p > 0 else 0.0,
        )
        attn_output = attn_output.transpose(1, 2).reshape(batch, length, width)
        attn_output = self.out_proj(self.dropout(attn_output))
        hidden = residual + self.dropout(attn_output)
        hidden = hidden + self.dropout(self.ffn(self.norm2(hidden)))
        return hidden


class ExtensionLanguageModel(nn.Module):
    """Small causal LM with separately addressable old/new embedding and output rows."""

    def __init__(self, spec: ModelSpec) -> None:
        super().__init__()
        self.spec = spec
        self.base_vocab_size = spec.base_vocab_size
        self.new_id_offset = spec.base_vocab_size
        self.token_embedding = nn.Embedding(spec.base_vocab_size, spec.d_model, padding_idx=spec.pad_id)
        self.position_embedding = nn.Embedding(spec.max_seq_len + 1, spec.d_model)
        self.blocks = nn.ModuleList([CausalBlock(spec) for _ in range(spec.n_layers)])
        self.final_norm = nn.LayerNorm(spec.d_model)
        self.old_output_weight = nn.Parameter(torch.empty(spec.base_vocab_size, spec.d_model))
        nn.init.normal_(self.old_output_weight, mean=0.0, std=0.02)
        if spec.n_new_words > 0:
            self.new_input_embedding = nn.Embedding(spec.n_new_words, spec.d_model)
            self.new_output_weight = nn.Parameter(torch.empty(spec.n_new_words, spec.d_model))
            nn.init.normal_(self.new_input_embedding.weight, mean=0.0, std=0.02)
            nn.init.normal_(self.new_output_weight, mean=0.0, std=0.02)
        else:
            self.new_input_embedding = None
            self.new_output_weight = None

    def build_attention_bias(
        self,
        input_ids: torch.Tensor,
        segment_ids: torch.Tensor | None,
        valid_mask: torch.Tensor | None,
    ) -> torch.Tensor:
        batch, length = input_ids.shape
        device = input_ids.device
        causal = torch.triu(torch.full((length, length), float("-inf"), device=device), diagonal=1)
        bias = causal.unsqueeze(0).unsqueeze(0)
        if segment_ids is not None:
            same_segment = segment_ids.unsqueeze(1).eq(segment_ids.unsqueeze(2))
            segment_bias = torch.zeros(batch, 1, length, length, device=device)
            segment_bias.masked_fill_(~same_segment.unsqueeze(1), float("-inf"))
            bias = bias + segment_bias
        if valid_mask is not None:
            key_invalid = ~valid_mask
            key_bias = torch.zeros(batch, 1, 1, length, device=device)
            key_bias.masked_fill_(key_invalid.unsqueeze(1).unsqueeze(2), float("-inf"))
            bias = bias + key_bias
            query_valid = valid_mask.unsqueeze(1).unsqueeze(-1)
            bias = torch.where(query_valid, bias, torch.zeros_like(bias))
        return bias

    def embed_tokens(self, input_ids: torch.Tensor) -> torch.Tensor:
        old_ids = input_ids.clamp(max=self.base_vocab_size - 1, min=0)
        hidden = self.token_embedding(old_ids)
        if self.new_input_embedding is not None:
            new_mask = input_ids >= self.new_id_offset
            if bool(new_mask.any()):
                new_ids = input_ids[new_mask] - self.new_id_offset
                hidden = hidden.clone()
                hidden[new_mask] = self.new_input_embedding(new_ids)
        return hidden

    def forward(
        self,
        input_ids: torch.Tensor,
        position_ids: torch.Tensor | None = None,
        segment_ids: torch.Tensor | None = None,
        valid_mask: torch.Tensor | None = None,
        return_hidden: bool = False,
    ) -> torch.Tensor | tuple[torch.Tensor, torch.Tensor]:
        batch, length = input_ids.shape
        if position_ids is None:
            position_ids = torch.arange(length, device=input_ids.device).unsqueeze(0).expand(batch, length)
        position_ids = position_ids.clamp(max=self.spec.max_seq_len)
        hidden = self.embed_tokens(input_ids) + self.position_embedding(position_ids)
        attention_bias = self.build_attention_bias(input_ids, segment_ids, valid_mask)
        for block in self.blocks:
            hidden = block(hidden, attention_bias)
        hidden = self.final_norm(hidden)
        old_logits = F.linear(hidden, self.old_output_weight)
        if self.new_output_weight is None:
            logits = old_logits
        else:
            new_logits = hidden @ self.new_output_weight.t()
            logits = torch.cat([old_logits, new_logits], dim=-1)
        if return_hidden:
            return logits, hidden
        return logits

    def trainable_adaptation_parameters(self) -> list[nn.Parameter]:
        parameters: list[nn.Parameter] = []
        if self.new_input_embedding is not None:
            parameters.append(self.new_input_embedding.weight)
        if self.new_output_weight is not None:
            parameters.append(self.new_output_weight)
        return parameters

    def freeze_base(self) -> None:
        for parameter in self.parameters():
            parameter.requires_grad_(False)
        for parameter in self.trainable_adaptation_parameters():
            parameter.requires_grad_(True)

    def base_state_dict(self) -> dict[str, torch.Tensor]:
        return {
            "token_embedding.weight": self.token_embedding.weight.detach().clone(),
            "position_embedding.weight": self.position_embedding.weight.detach().clone(),
            **{f"blocks.{index}.{name}": value.detach().clone() for index, block in enumerate(self.blocks) for name, value in block.state_dict().items()},
            "final_norm.weight": self.final_norm.weight.detach().clone(),
            "final_norm.bias": self.final_norm.bias.detach().clone(),
            "old_output_weight": self.old_output_weight.detach().clone(),
        }


def build_model(
    tokenizer_or_base_vocab_size: Any,
    config: dict[str, Any],
    *,
    n_new_words: int | None = None,
    load_base_path: str | Path | None = None,
    device: str | torch.device = "cpu",
) -> ExtensionLanguageModel:
    if hasattr(tokenizer_or_base_vocab_size, "base_vocab_size"):
        tokenizer = tokenizer_or_base_vocab_size
        base_vocab_size = tokenizer.base_vocab_size
        if n_new_words is None:
            n_new_words = len(tokenizer.new_words)
    else:
        base_vocab_size = int(tokenizer_or_base_vocab_size)
        n_new_words = 0 if n_new_words is None else n_new_words
    spec = ModelSpec.from_config(config, base_vocab_size, n_new_words)
    model = ExtensionLanguageModel(spec).to(device)
    if load_base_path is not None:
        checkpoint = torch.load(Path(load_base_path), map_location=device, weights_only=False)
        state = checkpoint.get("model_state_dict", checkpoint) if isinstance(checkpoint, dict) else checkpoint
        missing, unexpected = model.load_state_dict(state, strict=False)
        base_keys = set(model.base_state_dict().keys())
        missing_base = [key for key in missing if key in base_keys]
        if missing_base:
            raise RuntimeError(f"base checkpoint missing required keys: {missing_base[:10]}")
        if unexpected:
            raise RuntimeError(f"base checkpoint has unexpected keys: {unexpected[:10]}")
    return model


def save_checkpoint(path: str | Path, model: ExtensionLanguageModel, extra: dict[str, Any] | None = None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "format": "field-lm-checkpoint-v1",
        "model_config": model.spec.__dict__,
        "model_state_dict": model.state_dict(),
    }
    if extra:
        payload.update(extra)
    temporary = path.with_name(path.name + ".tmp")
    torch.save(payload, temporary)
    import os

    os.replace(temporary, path)
