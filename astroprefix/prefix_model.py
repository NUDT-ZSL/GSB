"""Metadata-conditioned prefix encoding and the trainable classification adapter."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import torch
from torch import nn

from .base_model import TinyBaseLM
from .config import MAX_PREFIX_LENGTH, SITE_CODES, SITE_INDEX


def metadata_feature_size() -> int:
    return len(SITE_CODES) + 8 + 6


def metadata_features(record: dict[str, Any]) -> list[float]:
    features = [0.0] * metadata_feature_size()
    features[SITE_INDEX[record["site_code"]]] = 1.0
    offset = len(SITE_CODES)

    ra = math.radians(float(record["ra_deg"]))
    dec = math.radians(float(record["dec_deg"]))
    features[offset + 0] = math.sin(ra)
    features[offset + 1] = math.cos(ra)
    features[offset + 2] = math.sin(2.0 * ra)
    features[offset + 3] = math.cos(2.0 * ra)
    features[offset + 4] = math.sin(dec)
    features[offset + 5] = math.cos(dec)
    features[offset + 6] = math.sin(2.0 * dec)
    features[offset + 7] = math.cos(2.0 * dec)

    offset += 8
    counts = record["volunteer_vote_counts"]
    total = max(1, sum(counts.values()))
    features[offset + 0] = float(record["disagreement_degree"])
    features[offset + 1] = float(record["vote_entropy"])
    features[offset + 2] = max(counts.values()) / total
    features[offset + 3] = 1.0 if record["disagreement_label"] else 0.0
    features[offset + 4] = counts["galaxy"] / total
    features[offset + 5] = (
        counts["globular_cluster"] + counts["planetary_nebula"]
    ) / total
    return features


def metadata_feature_matrix(records: list[dict[str, Any]]) -> np.ndarray:
    return np.asarray(
        [metadata_features(record) for record in records],
        dtype=np.float32,
    )


class PrefixEncoder(nn.Module):
    def __init__(self, feature_size: int, prefix_length: int, hidden_size: int):
        super().__init__()
        self.prefix_length = prefix_length
        self.hidden_size = hidden_size
        self.base_prefix = nn.Parameter(
            torch.empty(prefix_length, hidden_size)
        )
        nn.init.normal_(self.base_prefix, mean=0.0, std=0.02)
        self.feature_network = nn.Sequential(
            nn.Linear(feature_size, hidden_size),
            nn.Tanh(),
            nn.Linear(hidden_size, prefix_length * hidden_size),
        )
        nn.init.normal_(self.feature_network[2].weight, mean=0.0, std=0.02)
        nn.init.zeros_(self.feature_network[2].bias)
        self.metadata_scale = 0.12

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        batch_size = features.shape[0]
        delta = self.feature_network(features).view(
            batch_size, self.prefix_length, self.hidden_size
        )
        return self.base_prefix.unsqueeze(0) + self.metadata_scale * delta


class OutputAdapter(nn.Module):
    def __init__(self, hidden_size: int, num_classes: int):
        super().__init__()
        self.network = nn.Sequential(
            nn.LayerNorm(hidden_size),
            nn.Linear(hidden_size, hidden_size),
            nn.GELU(),
            nn.Linear(hidden_size, num_classes),
        )

    def forward(self, pooled: torch.Tensor) -> torch.Tensor:
        return self.network(pooled)


class PrefixClassifier(nn.Module):
    def __init__(
        self,
        base_model: TinyBaseLM,
        prefix_length: int,
        num_classes: int = 3,
    ):
        super().__init__()
        self.base_model = base_model
        hidden_size = base_model.config.hidden_size
        self.prefix_encoder = PrefixEncoder(
            metadata_feature_size(), prefix_length, hidden_size
        )
        self.adapter = OutputAdapter(hidden_size, num_classes)

    def trainable_parameters(self) -> list[nn.Parameter]:
        return [
            *self.prefix_encoder.parameters(),
            *self.adapter.parameters(),
        ]

    def prefix_parameters(self) -> list[nn.Parameter]:
        return list(self.prefix_encoder.parameters())

    def adapter_parameters(self) -> list[nn.Parameter]:
        return list(self.adapter.parameters())

    def forward(
        self,
        token_ids: torch.Tensor,
        attention_mask: torch.Tensor,
        metadata: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        batch_size, text_length = token_ids.shape
        prefix_length = self.prefix_encoder.prefix_length
        prefix = self.prefix_encoder(metadata)
        token_embeddings = self.base_model.token_embedding(token_ids)
        inputs_embeds = torch.cat((prefix, token_embeddings), dim=1)

        prefix_positions = torch.arange(prefix_length, device=token_ids.device)
        text_positions = torch.arange(
            MAX_PREFIX_LENGTH,
            MAX_PREFIX_LENGTH + text_length,
            device=token_ids.device,
        )
        position_ids = torch.cat((prefix_positions, text_positions), dim=0)
        position_ids = position_ids.unsqueeze(0).expand(batch_size, -1)

        padding_mask = torch.cat(
            (
                torch.zeros(
                    batch_size,
                    prefix_length,
                    dtype=torch.bool,
                    device=token_ids.device,
                ),
                ~attention_mask.bool(),
            ),
            dim=1,
        )
        hidden = self.base_model(inputs_embeds, position_ids, padding_mask)
        valid_mask = torch.cat(
            (
                torch.ones(
                    batch_size,
                    prefix_length,
                    dtype=attention_mask.dtype,
                    device=token_ids.device,
                ),
                attention_mask,
            ),
            dim=1,
        )
        pooled = (hidden * valid_mask.unsqueeze(-1)).sum(dim=1)
        pooled = pooled / valid_mask.sum(dim=1, keepdim=True).clamp_min(1.0)
        logits = self.adapter(pooled)
        return logits, prefix


@dataclass(frozen=True)
class ClassifierConfig:
    prefix_length: int
    training_steps: int
    batch_size: int = 32
    learning_rate: float = 0.008
    num_classes: int = 3


def parameter_norm(parameters: list[nn.Parameter]) -> float:
    total = 0.0
    for parameter in parameters:
        total += float(parameter.detach().pow(2).sum().item())
    return math.sqrt(total)


def parameter_norm_range(parameters: list[nn.Parameter]) -> tuple[float, float]:
    norms = [float(parameter.detach().norm().item()) for parameter in parameters]
    if not norms:
        return 0.0, 0.0
    return min(norms), max(norms)


def state_fingerprint(parameters: list[nn.Parameter]) -> str:
    digest = hashlib.sha256()
    for parameter in parameters:
        tensor = parameter.detach().cpu().float().contiguous()
        digest.update(str(tuple(tensor.shape)).encode("ascii"))
        digest.update(tensor.numpy().tobytes(order="C"))
    return digest.hexdigest()


def parameter_delta_norm(
    before: list[torch.Tensor],
    parameters: list[nn.Parameter],
) -> float:
    squared = 0.0
    for old, parameter in zip(before, parameters, strict=True):
        squared += float((parameter.detach() - old).pow(2).sum().item())
    return math.sqrt(squared)


def snapshot_parameters(parameters: list[nn.Parameter]) -> list[torch.Tensor]:
    return [parameter.detach().clone() for parameter in parameters]

