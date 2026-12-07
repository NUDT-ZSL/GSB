"""A deterministic character tokenizer for the synthetic structure text."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import (
    MAX_TEXT_TOKENS,
    read_json,
    sha256_json,
    vocab_path,
    write_json,
)

PAD_TOKEN = "<pad>"
UNK_TOKEN = "<unk>"
BOS_TOKEN = "<bos>"
SPECIAL_TOKENS = (PAD_TOKEN, UNK_TOKEN, BOS_TOKEN)


class CharTokenizer:
    def __init__(self, vocab: list[str], max_text_tokens: int = MAX_TEXT_TOKENS):
        self.vocab = vocab
        self.max_text_tokens = max_text_tokens
        self.token_to_id = {token: index for index, token in enumerate(vocab)}
        self.pad_id = self.token_to_id[PAD_TOKEN]
        self.unk_id = self.token_to_id[UNK_TOKEN]
        self.bos_id = self.token_to_id[BOS_TOKEN]
        self.fingerprint = sha256_json(
            {"vocab": self.vocab, "max_text_tokens": self.max_text_tokens}
        )

    @property
    def vocab_size(self) -> int:
        return len(self.vocab)

    def encode(self, text: str) -> list[int]:
        tokens = [self.bos_id]
        tokens.extend(self.token_to_id.get(char, self.unk_id) for char in text)
        return tokens[: self.max_text_tokens]

    def decode(self, token_ids: list[int]) -> str:
        inverse = {index: token for token, index in self.token_to_id.items()}
        return "".join(
            inverse.get(token_id, UNK_TOKEN)
            for token_id in token_ids
            if token_id not in (self.pad_id, self.bos_id)
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "type": "char",
            "special_tokens": list(SPECIAL_TOKENS),
            "vocab": self.vocab,
            "max_text_tokens": self.max_text_tokens,
            "fingerprint": self.fingerprint,
        }


def build_tokenizer(records: list[dict[str, Any]], seed: int, workspace: Path | None = None) -> CharTokenizer:
    characters = sorted(
        {char for record in records for char in record["structure_text"]},
        key=lambda item: (ord(item), item),
    )
    vocab = [*SPECIAL_TOKENS, *characters]
    tokenizer = CharTokenizer(vocab)
    write_json(vocab_path(seed, workspace), tokenizer.to_json())
    return tokenizer


def load_tokenizer(seed: int, workspace: Path | None = None) -> CharTokenizer:
    payload = read_json(vocab_path(seed, workspace))
    return CharTokenizer(payload["vocab"], payload["max_text_tokens"])

