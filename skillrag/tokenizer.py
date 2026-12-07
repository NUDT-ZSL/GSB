from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable


class CharTokenizer:
    def __init__(self, chars: list[str], pad_id: int = 0, unk_id: int = 1):
        self.pad_id = pad_id
        self.unk_id = unk_id
        # 0=PAD, 1=UNK, then sorted characters.
        self.itos = ["[PAD]", "[UNK]"] + chars
        self.stoi = {token: index for index, token in enumerate(self.itos)}

    @property
    def vocab_size(self) -> int:
        return len(self.itos)

    @classmethod
    def from_texts(cls, texts: Iterable[str]) -> "CharTokenizer":
        chars = sorted({ch for text in texts for ch in text})
        return cls(chars)

    def encode(self, text: str, max_len: int | None = None) -> list[int]:
        ids = [self.stoi.get(ch, self.unk_id) for ch in text]
        if max_len is not None:
            ids = ids[:max_len]
        return ids

    def decode(self, ids: Iterable[int]) -> str:
        out = []
        for token_id in ids:
            value = int(token_id)
            if value == self.pad_id:
                continue
            if value == self.unk_id:
                out.append("�")
            elif 0 <= value < len(self.itos):
                out.append(self.itos[value])
            else:
                out.append("�")
        return "".join(out)

    def to_dict(self) -> dict[str, Any]:
        return {"pad_id": self.pad_id, "unk_id": self.unk_id, "itos": self.itos}

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "CharTokenizer":
        return cls(
            chars=list(value["itos"][2:]),
            pad_id=int(value["pad_id"]),
            unk_id=int(value["unk_id"]),
        )

    def save(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: str | Path) -> "CharTokenizer":
        with open(path, "r", encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))
