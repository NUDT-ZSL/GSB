"""Tensor preparation and deterministic minibatching."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np
import torch

from .config import CATEGORY_INDEX
from .prefix_model import metadata_feature_matrix
from .tokenizer import CharTokenizer


@dataclass
class PreparedDataset:
    records: list[dict[str, Any]]
    token_ids: torch.Tensor
    attention_mask: torch.Tensor
    metadata: torch.Tensor
    labels: torch.Tensor

    def __len__(self) -> int:
        return len(self.records)

    def batch(self, indices: Sequence[int]) -> dict[str, torch.Tensor]:
        index_tensor = torch.as_tensor(list(indices), dtype=torch.long)
        return {
            "token_ids": self.token_ids[index_tensor],
            "attention_mask": self.attention_mask[index_tensor],
            "metadata": self.metadata[index_tensor],
            "labels": self.labels[index_tensor],
        }


def prepare_dataset(
    records: list[dict[str, Any]],
    tokenizer: CharTokenizer,
) -> PreparedDataset:
    encoded = [tokenizer.encode(record["structure_text"]) for record in records]
    token_ids = torch.full(
        (len(records), tokenizer.max_text_tokens),
        tokenizer.pad_id,
        dtype=torch.long,
    )
    attention_mask = torch.zeros_like(token_ids, dtype=torch.float32)
    for row, tokens in enumerate(encoded):
        length = len(tokens)
        token_ids[row, :length] = torch.as_tensor(tokens, dtype=torch.long)
        attention_mask[row, :length] = 1.0

    metadata = torch.as_tensor(
        metadata_feature_matrix(records),
        dtype=torch.float32,
    )
    labels = torch.as_tensor(
        [CATEGORY_INDEX[record["hidden_class"]] for record in records],
        dtype=torch.long,
    )
    return PreparedDataset(
        records=records,
        token_ids=token_ids,
        attention_mask=attention_mask,
        metadata=metadata,
        labels=labels,
    )


@dataclass
class BatchStream:
    size: int
    batch_size: int
    seed: int

    def __post_init__(self) -> None:
        self._rng = np.random.default_rng(self.seed)
        self._order = np.empty(0, dtype=np.int64)
        self._cursor = 0

    def next_batch(self) -> list[int]:
        if self._cursor >= len(self._order):
            self._order = self._rng.permutation(self.size).astype(np.int64)
            self._cursor = 0
        batch = self._order[self._cursor : self._cursor + self.batch_size]
        self._cursor += len(batch)
        return batch.tolist()

