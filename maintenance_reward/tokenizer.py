from __future__ import annotations

import re
from collections.abc import Iterable

from .config import MAX_SEQUENCE_LENGTH


TOKEN_PATTERN = re.compile(r"[\u4e00-\u9fff]|[A-Za-z]+|\d+|[^\s]")


class CharTokenizer:
    def __init__(
        self,
        vocab: list[str] | None = None,
        max_length: int = MAX_SEQUENCE_LENGTH,
    ) -> None:
        self.pad_token = "<PAD>"
        self.unk_token = "<UNK>"
        self.max_length = max_length
        if vocab is None:
            vocab = [self.pad_token, self.unk_token]
        if vocab[:2] != [self.pad_token, self.unk_token]:
            raise ValueError("词表前两个 token 必须是 <PAD>, <UNK>")
        self.vocab = list(vocab)
        self.token_to_id = {token: index for index, token in enumerate(self.vocab)}

    @classmethod
    def build(
        cls,
        texts: Iterable[str],
        max_length: int = MAX_SEQUENCE_LENGTH,
    ) -> "CharTokenizer":
        tokens: set[str] = set()
        for text in texts:
            tokens.update(TOKEN_PATTERN.findall(text))
        vocab = ["<PAD>", "<UNK>"] + sorted(tokens)
        return cls(vocab=vocab, max_length=max_length)

    @property
    def pad_id(self) -> int:
        return self.token_to_id[self.pad_token]

    @property
    def unk_id(self) -> int:
        return self.token_to_id[self.unk_token]

    def tokenize(self, text: str) -> list[str]:
        return TOKEN_PATTERN.findall(text)[: self.max_length]

    def encode(self, text: str, max_length: int | None = None) -> tuple[list[int], list[int]]:
        limit = max_length or self.max_length
        tokens = TOKEN_PATTERN.findall(text)[:limit]
        ids = [self.token_to_id.get(token, self.unk_id) for token in tokens]
        if not ids:
            ids = [self.unk_id]
        mask = [1] * len(ids)
        padding = limit - len(ids)
        if padding > 0:
            ids.extend([self.pad_id] * padding)
            mask.extend([0] * padding)
        return ids, mask

    def to_dict(self) -> dict[str, object]:
        return {"vocab": self.vocab, "max_length": self.max_length}

    @classmethod
    def from_dict(cls, value: dict[str, object]) -> "CharTokenizer":
        return cls(
            vocab=[str(item) for item in value["vocab"]],
            max_length=int(value["max_length"]),
        )


def pair_input_text(fault_text: str, suggestion_text: str) -> str:
    return f"故障现象：{fault_text}\n处置建议：{suggestion_text}"
