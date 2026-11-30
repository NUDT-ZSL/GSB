"""确定性字符级分词器。

中文按单字切分，连续 ASCII 字母/数字作为整体词，空白与标点作为独立 token。
词表完全由训练样本决定并落盘，保证不同机器上复现同一 id 序列。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

PAD_TOKEN = "<pad>"
UNK_TOKEN = "<unk>"
SPECIAL_TOKENS = (PAD_TOKEN, UNK_TOKEN)

_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9]+|[^\s]")


class CharTokenizer:
    def __init__(self, vocab: list[str]):
        self.itos = list(vocab)
        self.stoi = {token: index for index, token in enumerate(self.itos)}

    @property
    def pad_id(self) -> int:
        return self.stoi[PAD_TOKEN]

    @property
    def unk_id(self) -> int:
        return self.stoi[UNK_TOKEN]

    @property
    def vocab_size(self) -> int:
        return len(self.itos)

    @classmethod
    def build(cls, texts: list[str]) -> "CharTokenizer":
        vocab: list[str] = list(SPECIAL_TOKENS)
        seen = set(vocab)
        for text in sorted(texts):
            for token in _TOKEN_PATTERN.findall(text):
                if token not in seen:
                    seen.add(token)
                    vocab.append(token)
        return cls(vocab)

    def encode(self, text: str) -> list[int]:
        return [self.stoi.get(token, self.unk_id) for token in _TOKEN_PATTERN.findall(text)]

    def decode(self, ids: list[int]) -> str:
        return "".join(self.itos[index] for index in ids if index != self.pad_id)

    def to_dict(self) -> dict:
        return {"version": 1, "vocab": self.itos}

    @classmethod
    def from_dict(cls, payload: dict) -> "CharTokenizer":
        if payload.get("version") != 1 or "vocab" not in payload:
            raise ValueError("分词器清单版本不兼容")
        return cls(list(payload["vocab"]))

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "CharTokenizer":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
