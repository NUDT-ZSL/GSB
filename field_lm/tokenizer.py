from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .errors import InputContractError


OOV_POLICY = "unicode_code_point_atomization"


@dataclass(frozen=True)
class NewWord:
    word: str
    frequency: int
    pair_ids: tuple[str, ...]
    frequency_band: str = "unbounded"
    form_class: str = "unclassified"
    syntactic_position: str = "unspecified"
    source_index: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "word": self.word,
            "frequency": self.frequency,
            "pair_ids": list(self.pair_ids),
            "frequency_band": self.frequency_band,
            "form_class": self.form_class,
            "syntactic_position": self.syntactic_position,
        }


@dataclass
class TokenMatch:
    token_id: int
    surface: str
    start: int
    end: int
    token_class: str
    oov_span_id: str = ""
    word: str = ""


@dataclass(slots=True)
class OovSpan:
    span_id: str
    entry_id: str
    start: int
    end: int
    surface: str
    policy: str
    token_ids: list[int]
    decision_hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "span_id": self.span_id,
            "entry_id": self.entry_id,
            "start": self.start,
            "end": self.end,
            "surface": self.surface,
            "policy": self.policy,
            "token_ids": self.token_ids,
            "decision_hash": self.decision_hash,
        }


@dataclass(slots=True)
class Tokenization:
    entry_id: str
    ids: list[int]
    classes: list[str]
    surfaces: list[str]
    offsets: list[tuple[int, int]]
    oov_spans: list[OovSpan] = field(default_factory=list)
    token_oov_span: list[str] = field(default_factory=list)


class TrieNode:
    __slots__ = ("children", "token_id", "word", "token_class")

    def __init__(self) -> None:
        self.children: dict[str, TrieNode] = {}
        self.token_id: int | None = None
        self.word: str = ""
        self.token_class: str = ""


class FieldTokenizer:
    """Deterministic word lexicon matcher with one canonical OOV policy.

    The matcher first uses the declared base word vocabulary plus the new oral
    word list.  Every residual run is atomized into Unicode code points and mapped
    through the base character table (or ``[UNK]``).  Decisions are made on the
    complete entry before packing, so cutting a packed window cannot change an
    OOV disposition.
    """

    def __init__(
        self,
        base_token_to_id: dict[str, int],
        new_words: list[NewWord],
        *,
        base_token_sources: dict[str, str] | None = None,
        char_to_id: dict[str, int] | None = None,
        pad_id: int = 0,
        bos_id: int = 1,
        eos_id: int = 2,
        unk_id: int = 3,
        vocab_version: str = "field-vocab-v1",
    ) -> None:
        self.base_token_to_id = dict(base_token_to_id)
        self.new_words = sorted(new_words, key=lambda item: item.word)
        self.base_token_sources = dict(base_token_sources or {})
        self.char_to_id = dict(char_to_id or {})
        self.pad_id = pad_id
        self.bos_id = bos_id
        self.eos_id = eos_id
        self.unk_id = unk_id
        self.vocab_version = vocab_version

        self.base_vocab_size = max(self.base_token_to_id.values(), default=-1) + 1
        required_specials = {"[PAD]": pad_id, "[BOS]": bos_id, "[EOS]": eos_id, "[UNK]": unk_id}
        for token, token_id in required_specials.items():
            self.base_token_to_id.setdefault(token, token_id)
        self.base_vocab_size = max(self.base_token_to_id.values()) + 1

        overlap = [item.word for item in self.new_words if item.word in self.base_token_to_id]
        if overlap:
            raise InputContractError(f"new words already exist in base vocabulary: {overlap[:10]}")
        if len({item.word for item in self.new_words}) != len(self.new_words):
            raise InputContractError("duplicate new oral words are present")

        self.new_id_offset = self.base_vocab_size
        self.new_word_to_id = {
            item.word: self.new_id_offset + index for index, item in enumerate(self.new_words)
        }
        self.id_to_new_word = {token_id: item for item, token_id in zip(self.new_words, self.new_word_to_id.values())}
        self.vocab_size = self.base_vocab_size + len(self.new_words)

        self.word_trie = TrieNode()
        self._word_surfaces: set[str] = set()
        for token, token_id in self.base_token_to_id.items():
            source = self.base_token_sources.get(token, "base_word" if len(token) > 1 else "base_char")
            if source == "special":
                continue
            if source == "base_char" and len(token) == 1:
                self.char_to_id.setdefault(token, token_id)
                continue
            token_class = "old_cue" if source == "base_cue" else "old_word"
            self._insert_trie(token, token_id, token, token_class)
            self._word_surfaces.add(token)
        for item in self.new_words:
            token_id = self.new_word_to_id[item.word]
            self._insert_trie(item.word, token_id, item.word, "new_word")
            self._word_surfaces.add(item.word)

        for char, token_id in self.char_to_id.items():
            if token_id >= self.base_vocab_size:
                raise InputContractError("character fallback IDs must belong to the base vocabulary")

    def _insert_trie(self, surface: str, token_id: int, word: str, token_class: str) -> None:
        node = self.word_trie
        for char in surface:
            node = node.children.setdefault(char, TrieNode())
        node.token_id = token_id
        node.word = word
        node.token_class = token_class

    @classmethod
    def from_files(
        cls,
        base_vocab_path: str | Path,
        new_words_path: str | Path,
        *,
        pad_id: int = 0,
        bos_id: int = 1,
        eos_id: int = 2,
        unk_id: int = 3,
        vocab_version: str = "field-vocab-v1",
    ) -> "FieldTokenizer":
        base_data = json.loads(Path(base_vocab_path).read_text(encoding="utf-8"))
        token_to_id: dict[str, int] = {}
        sources: dict[str, str] = {}
        char_to_id: dict[str, int] = {}

        if isinstance(base_data, dict) and "token_to_id" in base_data:
            token_to_id = {str(k): int(v) for k, v in base_data["token_to_id"].items()}
            for token, source in (base_data.get("token_sources") or {}).items():
                sources[str(token)] = str(source)
            for token, token_id in (base_data.get("char_to_id") or {}).items():
                char_to_id[str(token)] = int(token_id)
            for item in base_data.get("char_tokens", []) or []:
                if isinstance(item, dict):
                    char = str(item["token"])
                    token_id = int(item["id"])
                    token_to_id[char] = token_id
                    sources[char] = "base_char"
                    char_to_id.setdefault(char, token_id)
        elif isinstance(base_data, dict) and isinstance(base_data.get("tokens"), list):
            for item in base_data["tokens"]:
                if isinstance(item, dict):
                    token = str(item["token"])
                    token_id = int(item["id"])
                    source = str(item.get("source", "base_word"))
                else:
                    token = str(item)
                    token_id = len(token_to_id)
                    source = "base_word" if len(token) > 1 else "base_char"
                token_to_id[token] = token_id
                sources[token] = source
                if source == "base_char" and len(token) == 1:
                    char_to_id[token] = token_id
        elif isinstance(base_data, list):
            for index, token in enumerate(base_data):
                token = str(token)
                token_to_id[token] = index
                source = "base_word" if len(token) > 1 else "base_char"
                sources[token] = source
                if source == "base_char":
                    char_to_id[token] = index
        else:
            raise InputContractError(f"unsupported base vocabulary format: {base_vocab_path}")

        new_words = load_new_words(new_words_path)
        return cls(
            token_to_id,
            new_words,
            base_token_sources=sources,
            char_to_id=char_to_id,
            pad_id=pad_id,
            bos_id=bos_id,
            eos_id=eos_id,
            unk_id=unk_id,
            vocab_version=vocab_version,
        )

    def extended_token_to_id(self) -> dict[str, int]:
        mapping = dict(self.base_token_to_id)
        mapping.update({word: token_id for word, token_id in self.new_word_to_id.items()})
        return mapping

    def to_serializable(self) -> dict[str, Any]:
        return {
            "format": "field-lm-tokenizer-v1",
            "vocab_version": self.vocab_version,
            "oov_policy": OOV_POLICY,
            "pad_id": self.pad_id,
            "bos_id": self.bos_id,
            "eos_id": self.eos_id,
            "unk_id": self.unk_id,
            "base_vocab_size": self.base_vocab_size,
            "vocab_size": self.vocab_size,
            "base_token_to_id": self.base_token_to_id,
            "base_token_sources": self.base_token_sources,
            "char_to_id": self.char_to_id,
            "new_words": [item.to_dict() for item in self.new_words],
            "new_word_to_id": self.new_word_to_id,
        }

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_serializable(), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "FieldTokenizer":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        new_words = [NewWord(**{k: tuple(v) if k == "pair_ids" else v for k, v in item.items()}) for item in data["new_words"]]
        return cls(
            data["base_token_to_id"],
            new_words,
            base_token_sources=data.get("base_token_sources"),
            char_to_id=data.get("char_to_id"),
            pad_id=data.get("pad_id", 0),
            bos_id=data.get("bos_id", 1),
            eos_id=data.get("eos_id", 2),
            unk_id=data.get("unk_id", 3),
            vocab_version=data.get("vocab_version", "field-vocab-v1"),
        )

    def token_class_for_id(self, token_id: int) -> str:
        if token_id == self.pad_id:
            return "pad"
        if token_id in (self.bos_id, self.eos_id, self.unk_id):
            return "special"
        if token_id >= self.new_id_offset:
            return "new_word"
        source = self.base_token_sources.get(self._id_to_base_token(token_id), "base_word")
        return "old_char" if source == "base_char" else "old_word"

    def _id_to_base_token(self, token_id: int) -> str:
        for token, value in self.base_token_to_id.items():
            if value == token_id:
                return token
        return ""

    def _longest_word_match(self, text: str, pos: int) -> TokenMatch | None:
        node = self.word_trie
        last_terminal: TrieNode | None = None
        last_length = 0
        length = 0
        while pos + length < len(text):
            char = text[pos + length]
            next_node = node.children.get(char)
            if next_node is None:
                break
            node = next_node
            length += 1
            if node.token_id is not None:
                last_terminal = node
                last_length = length
        if last_terminal is None or last_terminal.token_id is None:
            return None
        surface = text[pos : pos + last_length]
        return TokenMatch(
            token_id=last_terminal.token_id,
            surface=surface,
            start=pos,
            end=pos + last_length,
            token_class=last_terminal.token_class,
            word=last_terminal.word,
        )

    def tokenize(self, entry_id: str, text: str) -> Tokenization:
        ids: list[int] = []
        classes: list[str] = []
        surfaces: list[str] = []
        offsets: list[tuple[int, int]] = []
        token_oov_span: list[str] = []
        spans: list[OovSpan] = []

        pos = 0
        span_index = 0
        while pos < len(text):
            char = text[pos]
            if char.isspace() or unicodedata.category(char) in {"Cf", "Zs"}:
                pos += 1
                continue
            match = self._longest_word_match(text, pos)
            if match is not None:
                ids.append(match.token_id)
                classes.append(match.token_class)
                token_oov_span.append("")
                pos = match.end
                continue

            run_start = pos
            run_tokens: list[int] = []
            run_surfaces: list[str] = []
            while pos < len(text):
                current = text[pos]
                if current.isspace() or unicodedata.category(current) in {"Cf", "Zs"}:
                    break
                if self._longest_word_match(text, pos) is not None:
                    break
                token_id = self.char_to_id.get(current, self.unk_id)
                run_tokens.append(token_id)
                run_surfaces.append(current)
                ids.append(token_id)
                classes.append("old_word" if token_id < self.base_vocab_size and token_id != self.unk_id else "unk")
                pos += 1
            surface = "".join(run_surfaces)
            span_id = f"{entry_id}:oov:{span_index:04d}"
            decision = {
                "policy": OOV_POLICY,
                "surface": surface,
                "code_points": [ord(ch) for ch in surface],
                "token_ids": run_tokens,
            }
            decision_hash = hashlib.sha256(
                json.dumps(decision, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            spans.append(
                OovSpan(span_id, entry_id, run_start, pos, surface, OOV_POLICY, run_tokens, decision_hash)
            )
            for _ in run_tokens:
                token_oov_span.append(span_id)
            span_index += 1

        return Tokenization(entry_id, ids, classes, surfaces, offsets, spans, token_oov_span)

    def token_share(self, counts: dict[int, int], total_tokens: int, word: str) -> float:
        token_id = self.new_word_to_id[word]
        return counts.get(token_id, 0) / max(1, total_tokens)


def frequency_band(frequency: int) -> str:
    if frequency <= 4:
        return "freq_1_4"
    if frequency <= 19:
        return "freq_5_19"
    if frequency <= 99:
        return "freq_20_99"
    if frequency <= 399:
        return "freq_100_399"
    return "freq_400_plus"


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_id_list(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (list, tuple, set)):
        return tuple(str(item) for item in value)
    text = str(value).strip()
    if not text:
        return ()
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return tuple(str(item) for item in parsed)
        except json.JSONDecodeError:
            pass
    return tuple(part.strip() for part in text.replace("；", ",").replace(";", ",").split(",") if part.strip())


def load_new_words(path: str | Path) -> list[NewWord]:
    path = Path(path)
    suffix = path.suffix.lower()
    rows: list[dict[str, Any]] = []
    if suffix == ".csv":
        import csv

        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
    elif suffix in {".jsonl", ".ndjson"}:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    else:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key in ("new_words", "words", "items", "data"):
                if isinstance(data.get(key), list):
                    data = data[key]
                    break
            else:
                raise InputContractError(f"cannot find new word list in {path}")
        if not isinstance(data, list):
            raise InputContractError(f"new word list must be a list: {path}")
        rows = data

    words: list[NewWord] = []
    seen: set[str] = set()
    for index, row in enumerate(rows):
        if isinstance(row, str):
            word = row.strip()
            frequency = 1
            pair_ids: tuple[str, ...] = ()
            band = frequency_band(1)
            form_class = "unclassified"
            position = "unspecified"
        else:
            word = str(
                row.get("word") or row.get("token") or row.get("form") or row.get("新词") or row.get("词形") or ""
            ).strip()
            frequency = _as_int(
                row.get("frequency", row.get("freq", row.get("count", row.get("频次", row.get("出现次数", 0))))),
                0,
            )
            pair_ids = _as_id_list(
                row.get("pair_ids")
                or row.get("sentence_ids")
                or row.get("record_ids")
                or row.get("所在句对编号")
                or row.get("句对编号")
            )
            band = str(row.get("frequency_band") or row.get("band") or row.get("freq_band") or frequency_band(frequency))
            form_class = str(row.get("form_class") or row.get("category") or row.get("type") or row.get("词形类别") or "unclassified")
            position = str(row.get("syntactic_position") or row.get("position") or row.get("句法位置") or "unspecified")
        if not word:
            raise InputContractError(f"new word row {index} has empty word")
        if word in seen:
            continue
        seen.add(word)
        if frequency <= 0:
            frequency = max(1, len(pair_ids))
        words.append(NewWord(word, frequency, pair_ids, band, form_class, position, index))
    if not words:
        raise InputContractError(f"new word list is empty: {path}")
    return words
