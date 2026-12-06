from __future__ import annotations

import re
from pathlib import Path

from .config import ensure_dir, read_json, write_json


SPECIAL_TOKENS = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]"]


class DomainTokenizer:
    def __init__(self, vocab: list[str], max_seq_len: int = 64) -> None:
        if len(vocab) != len(set(vocab)):
            raise ValueError("tokenizer vocabulary contains duplicates")
        self.vocab = list(vocab)
        self.token_to_id = {token: index for index, token in enumerate(self.vocab)}
        self.max_seq_len = max_seq_len
        self.pad_id = self.token_to_id["[PAD]"]
        self.unk_id = self.token_to_id["[UNK]"]
        self.cls_id = self.token_to_id["[CLS]"]
        self.sep_id = self.token_to_id["[SEP]"]
        self.mask_id = self.token_to_id["[MASK]"]
        domain_terms = [token for token in self.vocab if token not in SPECIAL_TOKENS]
        domain_terms.sort(key=lambda value: (-len(value), value))
        # Long domain phrases are matched before individual characters.
        alternatives = "|".join(re.escape(token) for token in domain_terms)
        self._pattern = re.compile(
            rf"\[(?:PAD|UNK|CLS|SEP|MASK)\]|{alternatives}|[A-Za-z]+|\d+|\s+|.",
            re.UNICODE,
        )

    @property
    def vocab_size(self) -> int:
        return len(self.vocab)

    def tokenize(self, text: str) -> list[str]:
        result: list[str] = []
        for match in self._pattern.findall(text):
            if match.isspace():
                continue
            if match in self.token_to_id:
                result.append(match)
            elif re.fullmatch(r"\[(?:PAD|UNK|CLS|SEP|MASK)\]", match):
                result.append(match)
            else:
                result.extend(list(match))
        return result

    def encode(self, text: str, add_special_tokens: bool = True) -> list[int]:
        tokens = self.tokenize(text)
        if add_special_tokens:
            tokens = ["[CLS]", *tokens, "[SEP]"]
        tokens = tokens[: self.max_seq_len]
        if add_special_tokens and tokens[-1] != "[SEP]":
            tokens[-1] = "[SEP]"
        return [self.token_to_id.get(token, self.unk_id) for token in tokens]

    def decode(self, ids: list[int]) -> str:
        return "".join(self.vocab[index] if 0 <= index < len(self.vocab) else "[UNK]" for index in ids)

    def save(self, path: str | Path) -> None:
        write_json(path, self.vocab)

    @classmethod
    def load(cls, path: str | Path, max_seq_len: int = 64) -> "DomainTokenizer":
        return cls(read_json(path), max_seq_len=max_seq_len)


def build_vocab(texts: list[str], terms: list[str], stages: list[str]) -> list[str]:
    probe = DomainTokenizer([*SPECIAL_TOKENS, *terms, *stages], max_seq_len=4096)
    seen: set[str] = set(SPECIAL_TOKENS)
    for text in texts:
        seen.update(probe.tokenize(text))
    seen.update(terms)
    seen.update(stages)
    extras = sorted(seen - set(SPECIAL_TOKENS))
    return [*SPECIAL_TOKENS, *extras]


def build_and_save_vocab(
    texts: list[str],
    terms: list[str],
    stages: list[str],
    output_path: str | Path,
    max_seq_len: int,
) -> DomainTokenizer:
    vocab = build_vocab(texts, terms, stages)
    tokenizer = DomainTokenizer(vocab, max_seq_len=max_seq_len)
    ensure_dir(Path(output_path).parent)
    tokenizer.save(output_path)
    return tokenizer
