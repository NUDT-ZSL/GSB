from __future__ import annotations

import csv
import hashlib
import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .errors import InputContractError
from .tokenizer import FieldTokenizer, Tokenization


@dataclass(frozen=True)
class CorpusRecord:
    pair_id: str
    source: str
    target: str
    raw: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass
class Entry:
    entry_id: str
    pair_id: str
    side: str
    text: str
    split: str
    tokenization: Tokenization


@dataclass(slots=True)
class TokenMeta:
    entry_id: str
    pair_id: str
    side: str
    token_index: int
    token_class: str
    word: str
    oov_span_id: str


@dataclass
class Segment:
    segment_id: str
    entry_id: str
    pair_id: str
    side: str
    chunk_index: int
    ids: list[int]
    start_in_window: int = -1
    end_in_window: int = -1


@dataclass
class PackedWindow:
    window_id: str
    input_ids: list[int]
    position_ids: list[int]
    segment_ids: list[int]
    valid_mask: list[bool]
    targets: list[int]
    segments: list[Segment]
    valid_target_tokens: int
    class_counts: dict[str, int]

    def tensor_dict(self) -> dict[str, Any]:
        import torch

        return {
            "input_ids": torch.tensor([self.input_ids], dtype=torch.long),
            "position_ids": torch.tensor([self.position_ids], dtype=torch.long),
            "segment_ids": torch.tensor([self.segment_ids], dtype=torch.long),
            "valid_mask": torch.tensor([self.valid_mask], dtype=torch.bool),
            "targets": torch.tensor([self.targets], dtype=torch.long),
        }


def _first_present(row: dict[str, Any], keys: Iterable[str], default: str = "") -> str:
    lowered = {str(k).strip().lower(): v for k, v in row.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if value is not None and str(value).strip() != "":
            return str(value)
    return default


def load_corpus(path: str | Path) -> list[CorpusRecord]:
    path = Path(path)
    suffix = path.suffix.lower()
    rows: list[dict[str, Any]] = []
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
    elif suffix in {".tsv", ".txt"}:
        delimiter = "\t" if suffix == ".tsv" else "\t"
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, delimiter=delimiter)
            if reader.fieldnames and len(reader.fieldnames) == 1 and "\t" not in reader.fieldnames[0]:
                for line in handle:
                    line = line.rstrip("\n")
                    if line.strip():
                        rows.append({"text": line})
            else:
                rows = list(reader)
    elif suffix in {".jsonl", ".ndjson"}:
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise InputContractError(f"invalid JSONL at {path}:{line_number}: {exc}") from exc
            if not isinstance(row, dict):
                raise InputContractError(f"corpus row {line_number} is not an object")
            rows.append(row)
    else:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key in ("corpus", "records", "items", "sentences", "pairs", "data"):
                if isinstance(data.get(key), list):
                    data = data[key]
                    break
        if not isinstance(data, list):
            raise InputContractError(f"unsupported corpus structure: {path}")
        rows = [row for row in data if isinstance(row, dict)]

    records: list[CorpusRecord] = []
    seen_ids: set[str] = set()
    for index, row in enumerate(rows):
        pair_id = _first_present(
            row,
            ("id", "pair_id", "sentence_id", "record_id", "uid", "pairId", "sentenceId", "编号", "句对编号", "记录号"),
            f"P{index:06d}",
        )
        if pair_id in seen_ids:
            pair_id = f"{pair_id}-dup{index}"
        seen_ids.add(pair_id)
        source = _first_present(
            row,
            (
                "source", "src", "input", "transcript", "transcription", "text", "sentence", "utterance",
                "source_text", "field_text", "原文", "转写", "转写文本", "田野转写", "录音转写",
            ),
        )
        target = _first_present(
            row,
            (
                "target", "tgt", "translation", "parallel", "translated", "target_text", "normalized",
                "corrected", "译文", "平行句对", "平行文本", "目标文本", "规范稿", "纠正稿",
            ),
        )
        if not target and source and any(key in row for key in ("target", "tgt", "translation", "译文", "平行句对")):
            target = source
        if source and not target:
            target = source
        if not source and target:
            source = target
        if not source.strip() or not target.strip():
            continue
        records.append(CorpusRecord(pair_id, source, target, row))
    if not records:
        raise InputContractError(f"no usable corpus records in {path}")
    return records


def load_split(path: str | Path | None, records: list[CorpusRecord], seed: int = 20261212, ratio: float = 0.10) -> tuple[dict[str, str], str, dict[str, Any]]:
    pair_ids = [record.pair_id for record in records]
    if path is None or not Path(path).exists():
        split_map: dict[str, str] = {}
        for index, pair_id in enumerate(pair_ids):
            digest = int(hashlib.sha256(f"{seed}:{pair_id}".encode("utf-8")).hexdigest(), 16)
            split_map[pair_id] = "holdout" if digest / 2**256 < ratio else "train"
        metadata = {
            "split_id": f"hash-split-seed{seed}-r{ratio:.2f}",
            "seed": seed,
            "ratio": ratio,
            "method": "sha256_bucket",
            "holdout_ids": [pid for pid, label in split_map.items() if label == "holdout"],
        }
        return split_map, metadata["split_id"], metadata

    path = Path(path)
    suffix = path.suffix.lower()
    holdout: set[str] = set()
    train: set[str] = set()
    split_id = path.stem
    if suffix in {".txt", ".list", ".ids"}:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            pair_id = parts[0].strip()
            label = parts[1].strip().lower() if len(parts) > 1 else "holdout"
            if label in {"train", "训练"}:
                train.add(pair_id)
            else:
                holdout.add(pair_id)
    else:
        data = json.loads(path.read_text(encoding="utf-8"))
        split_id = str(data.get("split_id") or data.get("id") or path.stem)
        for key in ("holdout_ids", "test_ids", "validation_ids", "dev_ids", "held_out_ids", "留出编号", "留出句对"):
            value = data.get(key)
            if isinstance(value, list):
                holdout.update(str(item) for item in value)
        for key in ("train_ids", "training_ids", "训练编号", "训练句对"):
            value = data.get(key)
            if isinstance(value, list):
                train.update(str(item) for item in value)
        mapping = data.get("split") or data.get("splits") or data.get("labels")
        if isinstance(mapping, dict):
            for pair_id, label in mapping.items():
                label_text = str(label).lower()
                if label_text in {"holdout", "test", "validation", "dev", "留出", "验证"}:
                    holdout.add(str(pair_id))
                elif label_text in {"train", "training", "训练"}:
                    train.add(str(pair_id))
    known = set(pair_ids)
    unknown_holdout = sorted(holdout - known)
    if unknown_holdout:
        raise InputContractError(f"split contains unknown pair ids: {unknown_holdout[:10]}")
    split_map = {pid: ("holdout" if pid in holdout else "train") for pid in pair_ids}
    metadata = {
        "split_id": split_id,
        "path": str(path),
        "holdout_ids": sorted(holdout & known),
        "train_ids": sorted(train & known),
        "missing_label_as_train": True,
    }
    return split_map, split_id, metadata


def build_entries(records: list[CorpusRecord], split_map: dict[str, str], tokenizer: FieldTokenizer) -> list[Entry]:
    entries: list[Entry] = []
    for record in records:
        split = split_map.get(record.pair_id, "train")
        for side, text in (("source", record.source), ("target", record.target)):
            entry_id = f"{record.pair_id}:{side}"
            tokenization = tokenizer.tokenize(entry_id, text)
            entries.append(Entry(entry_id, record.pair_id, side, text, split, tokenization))
    return entries


def _segment_from_entry(entry: Entry, chunk_index: int, token_ids: list[int]) -> Segment:
    return Segment(
        segment_id=f"{entry.entry_id}#chunk{chunk_index}",
        entry_id=entry.entry_id,
        pair_id=entry.pair_id,
        side=entry.side,
        chunk_index=chunk_index,
        ids=token_ids,
    )


def entry_segments(
    entry: Entry,
    pack_length: int,
    bos_id: int,
    eos_id: int,
) -> list[Segment]:
    tokenization = entry.tokenization
    capacity = max(1, pack_length - 2)
    content = tokenization.ids
    if len(content) <= capacity:
        chunks = [(0, len(content))]
    else:
        chunks = [(start, min(start + capacity, len(content))) for start in range(0, len(content), capacity)]
    segments: list[Segment] = []
    for chunk_index, (start, end) in enumerate(chunks):
        ids = [bos_id]
        ids.extend(content[start:end])
        ids.append(eos_id)
        segments.append(_segment_from_entry(entry, chunk_index, ids))
    return segments


def pack_segments(
    segments: list[Segment],
    pack_length: int,
    *,
    pad_id: int = 0,
    window_prefix: str = "W",
    class_of_id: Any | None = None,
) -> list[PackedWindow]:
    windows: list[PackedWindow] = []
    current: list[Segment] = []
    used = 0

    def flush() -> None:
        nonlocal current, used
        if not current:
            return
        input_ids = [pad_id] * pack_length
        position_ids = [0] * pack_length
        segment_ids = [-1] * pack_length
        valid_mask = [False] * pack_length
        targets = [-100] * pack_length
        class_counts: dict[str, int] = {}
        cursor = 0
        for local_segment_index, segment in enumerate(current):
            length = len(segment.ids)
            segment.start_in_window = cursor
            segment.end_in_window = cursor + length - 1
            for offset, token_id in enumerate(segment.ids):
                index = cursor + offset
                input_ids[index] = token_id
                position_ids[index] = offset
                segment_ids[index] = local_segment_index
                valid_mask[index] = True
            for offset in range(length - 1):
                target_index = cursor + offset
                targets[target_index] = segment.ids[offset + 1]
                target_id = segment.ids[offset + 1]
                token_class = class_of_id(target_id) if class_of_id is not None else "unknown"
                if token_class not in {"special", "pad", "unknown"}:
                    class_counts[token_class] = class_counts.get(token_class, 0) + 1
            cursor += length
        valid_target_tokens = sum(1 for value in targets if value != -100)
        window_id = f"{window_prefix}{len(windows):05d}"
        windows.append(
            PackedWindow(
                window_id=window_id,
                input_ids=input_ids,
                position_ids=position_ids,
                segment_ids=segment_ids,
                valid_mask=valid_mask,
                targets=targets,
                segments=list(current),
                valid_target_tokens=valid_target_tokens,
                class_counts=class_counts,
            )
        )
        current = []
        used = 0

    for segment in segments:
        length = len(segment.ids)
        if length > pack_length:
            raise InputContractError(f"segment longer than pack length: {segment.segment_id}={length}>{pack_length}")
        if current and used + length > pack_length:
            flush()
        current.append(segment)
        used += length
    flush()
    return windows


def build_windows(
    entries: list[Entry],
    tokenizer: FieldTokenizer,
    pack_length: int,
    *,
    seed: int = 20261212,
    shuffle_order: bool = False,
    rotate_segments: int = 0,
    split: str | None = None,
) -> list[PackedWindow]:
    selected = [entry for entry in entries if split is None or entry.split == split]
    ordered = sorted(selected, key=lambda entry: (entry.pair_id, entry.side, entry.entry_id))
    if shuffle_order:
        random.Random(seed).shuffle(ordered)
    segments: list[Segment] = []
    for entry in ordered:
        segments.extend(
            entry_segments(
                entry,
                pack_length,
                tokenizer.bos_id,
                tokenizer.eos_id,
            )
        )
    if rotate_segments:
        shift = rotate_segments % len(segments)
        segments = segments[shift:] + segments[:shift]
    return pack_segments(
        segments,
        pack_length,
        pad_id=tokenizer.pad_id,
        class_of_id=tokenizer.token_class_for_id,
    )


def count_token_classes(entries: list[Entry]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for entry in entries:
        for token_class in entry.tokenization.classes:
            counts[token_class] = counts.get(token_class, 0) + 1
    return counts


def count_new_word_occurrences(entries: list[Entry], tokenizer: FieldTokenizer) -> dict[str, int]:
    counts = {word: 0 for word in tokenizer.new_word_to_id}
    for entry in entries:
        for token_id in entry.tokenization.ids:
            if token_id >= tokenizer.new_id_offset:
                word = tokenizer.id_to_new_word[token_id].word
                counts[word] += 1
    return counts
