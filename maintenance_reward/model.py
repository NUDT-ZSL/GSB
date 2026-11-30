from __future__ import annotations

import hashlib
from dataclasses import dataclass
from collections import OrderedDict
from typing import Sequence

import torch
from torch import nn

from .config import (
    ENCODER_HEADS,
    ENCODER_HIDDEN_SIZE,
    ENCODER_LAYERS,
    MAX_SEQUENCE_LENGTH,
)
from .tokenizer import CharTokenizer, pair_input_text


class MiniLanguageEncoder(nn.Module):
    """A small random-weight Transformer encoder used as the frozen base model."""

    def __init__(
        self,
        vocab_size: int,
        hidden_size: int = ENCODER_HIDDEN_SIZE,
        layers: int = ENCODER_LAYERS,
        heads: int = ENCODER_HEADS,
        max_length: int = MAX_SEQUENCE_LENGTH,
    ) -> None:
        super().__init__()
        self.hidden_size = hidden_size
        self.max_length = max_length
        self.token_embedding = nn.Embedding(vocab_size, hidden_size, padding_idx=0)
        self.position_embedding = nn.Embedding(max_length, hidden_size)
        layer = nn.TransformerEncoderLayer(
            d_model=hidden_size,
            nhead=heads,
            dim_feedforward=hidden_size * 2,
            dropout=0.0,
            activation="gelu",
            batch_first=True,
            norm_first=True,
        )
        self.transformer = nn.TransformerEncoder(
            layer, num_layers=layers, enable_nested_tensor=False
        )
        self.final_norm = nn.LayerNorm(hidden_size)

    def forward(self, input_ids: torch.Tensor, attention_mask: torch.Tensor) -> torch.Tensor:
        positions = torch.arange(input_ids.size(1), device=input_ids.device).unsqueeze(0)
        hidden = self.token_embedding(input_ids) + self.position_embedding(positions)
        key_padding_mask = attention_mask == 0
        hidden = self.transformer(hidden, src_key_padding_mask=key_padding_mask)
        hidden = self.final_norm(hidden)
        weights = attention_mask.to(hidden.dtype).unsqueeze(-1)
        sentence = (hidden * weights).sum(dim=1) / weights.sum(dim=1).clamp(min=1.0)
        return sentence


class RewardModel(nn.Module):
    """Frozen shared encoder plus trainable top adapter and linear reward head."""

    def __init__(
        self,
        vocab_size: int,
        hidden_size: int = ENCODER_HIDDEN_SIZE,
        layers: int = ENCODER_LAYERS,
        heads: int = ENCODER_HEADS,
        max_length: int = MAX_SEQUENCE_LENGTH,
    ) -> None:
        super().__init__()
        self.encoder = MiniLanguageEncoder(
            vocab_size=vocab_size,
            hidden_size=hidden_size,
            layers=layers,
            heads=heads,
            max_length=max_length,
        )
        self.adapter = nn.Sequential(
            nn.Linear(hidden_size, hidden_size),
            nn.GELU(),
            nn.Linear(hidden_size, hidden_size),
        )
        self.adapter_norm = nn.LayerNorm(hidden_size)
        self.reward_head = nn.Linear(hidden_size, 1)

    def forward(self, input_ids: torch.Tensor, attention_mask: torch.Tensor) -> torch.Tensor:
        base_sentence = self.encoder(input_ids, attention_mask)
        adapted = self.adapter_norm(base_sentence + self.adapter(base_sentence))
        return self.reward_head(adapted).squeeze(-1)

    def freeze_encoder(self) -> None:
        for parameter in self.encoder.parameters():
            parameter.requires_grad_(False)


@dataclass(frozen=True)
class EncodedBatch:
    input_ids: torch.Tensor
    attention_mask: torch.Tensor


def encode_texts(
    tokenizer: CharTokenizer,
    fault_texts: Sequence[str],
    suggestion_texts: Sequence[str],
    device: torch.device | None = None,
) -> EncodedBatch:
    if len(fault_texts) != len(suggestion_texts):
        raise ValueError("fault_texts 与 suggestion_texts 长度必须一致")
    encoded = [
        tokenizer.encode(pair_input_text(fault_text, suggestion_text))
        for fault_text, suggestion_text in zip(fault_texts, suggestion_texts, strict=True)
    ]
    ids = torch.tensor([item[0] for item in encoded], dtype=torch.long, device=device)
    masks = torch.tensor([item[1] for item in encoded], dtype=torch.long, device=device)
    return EncodedBatch(input_ids=ids, attention_mask=masks)


@torch.no_grad()
def score_texts(
    model: RewardModel,
    tokenizer: CharTokenizer,
    fault_texts: Sequence[str],
    suggestion_texts: Sequence[str],
) -> list[float]:
    model.eval()
    batch = encode_texts(tokenizer, fault_texts, suggestion_texts)
    scores = model(batch.input_ids, batch.attention_mask)
    return [float(value) for value in scores.detach().cpu().tolist()]


def model_parameter_groups(model: RewardModel) -> dict[str, list[tuple[str, nn.Parameter]]]:
    return {
        "encoder": [(name, parameter) for name, parameter in model.encoder.named_parameters()],
        "adapter": [
            *[(f"adapter.{name}", parameter) for name, parameter in model.adapter.named_parameters()],
            *[
                (f"adapter_norm.{name}", parameter)
                for name, parameter in model.adapter_norm.named_parameters()
            ],
        ],
        "reward_head": [
            (f"reward_head.{name}", parameter)
            for name, parameter in model.reward_head.named_parameters()
        ],
    }


def save_checkpoint(
    path,
    model: RewardModel,
    tokenizer: CharTokenizer,
    metadata: dict,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "format_version": 1,
            "model_state": model.state_dict(),
            "tokenizer": tokenizer.to_dict(),
            "model_config": {
                "vocab_size": len(tokenizer.vocab),
                "hidden_size": model.encoder.hidden_size,
                "layers": len(model.encoder.transformer.layers),
                "heads": ENCODER_HEADS,
                "max_length": tokenizer.max_length,
            },
            "metadata": metadata,
        },
        path,
    )


def load_checkpoint(path) -> tuple[RewardModel, CharTokenizer, dict]:
    checkpoint = torch.load(path, map_location="cpu", weights_only=False)
    tokenizer = CharTokenizer.from_dict(checkpoint["tokenizer"])
    config = checkpoint["model_config"]
    model = RewardModel(
        vocab_size=int(config["vocab_size"]),
        hidden_size=int(config["hidden_size"]),
        layers=int(config["layers"]),
        heads=int(config["heads"]),
        max_length=int(config["max_length"]),
    )
    model.load_state_dict(checkpoint["model_state"])
    model.freeze_encoder()
    model.eval()
    return model, tokenizer, checkpoint.get("metadata", {})


def state_dict_sha256(model: RewardModel) -> str:
    digest = hashlib.sha256()
    state = OrderedDict(model.state_dict())
    for name in sorted(state):
        tensor = state[name].detach().cpu().contiguous()
        digest.update(name.encode("utf-8"))
        digest.update(str(tensor.dtype).encode("utf-8"))
        digest.update(str(tuple(tensor.shape)).encode("utf-8"))
        digest.update(tensor.numpy().tobytes())
    return digest.hexdigest()
