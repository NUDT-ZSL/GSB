"""SQLite sample loading, tokenisation and label-integrity accounting."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Sequence

import numpy as np

from .errors import E_LABEL_MISSING

TASKS = ("sea_state", "sensor", "repair")
SEA_LABELS = ("calm", "slight", "moderate", "rough")
SENSOR_LABELS = ("normal", "anomaly")
REPAIR_LABELS = ("none", "unit_normalize", "digit_correct", "checksum_recompute", "field_drop")
LABEL_TO_INT: Dict[str, Dict[str, int]] = {
    "sea_state": {label: i for i, label in enumerate(SEA_LABELS)},
    "sensor": {label: i for i, label in enumerate(SENSOR_LABELS)},
    "repair": {label: i for i, label in enumerate(REPAIR_LABELS)},
}
INT_TO_LABEL: Dict[str, Dict[int, str]] = {
    task: {i: label for label, i in mapping.items()} for task, mapping in LABEL_TO_INT.items()
}
CONFLICT_TYPES = (
    "moderate_sea_sensor_normal",
    "rough_sea_sensor_normal",
    "calm_sea_sensor_anomaly",
)

_NUMBER_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


@dataclass
class Sample:
    sample_id: str
    source_id: str
    observed_at: str
    text: str
    style: str
    labels: Dict[str, int]
    gold_conflict_type: str | None
    gold_verdict: str


@dataclass
class TaskData:
    task: str
    sample_ids: List[str]
    input_ids: np.ndarray
    attention_mask: np.ndarray
    labels: np.ndarray

    def __len__(self) -> int:
        return len(self.sample_ids)


def load_vocab(path: str | Path) -> Dict[str, int]:
    vocab: Dict[str, int] = {}
    with open(path, "r", encoding="utf-8") as fh:
        for index, line in enumerate(fh):
            token = line.rstrip("\n")
            if token:
                vocab[token] = index
    if "[PAD]" not in vocab:
        raise ValueError("vocab must contain [PAD]")
    return vocab


def _token_pieces(token: str) -> list[str]:
    if _NUMBER_RE.match(token):
        pieces = []
        for ch in token:
            if ch == "-":
                pieces.append("minus")
            elif ch == "+":
                pieces.append("plus")
            else:
                pieces.append(ch)
        return pieces
    lowered = token.lower()
    if lowered in {"m/s", "m/s^2", "km/h", "m", "s", "kn", "hpa", "deg", "%", "degc"}:
        return [lowered]
    return [lowered]


def encode_text(text: str, vocab: Mapping[str, int], max_length: int) -> tuple[np.ndarray, np.ndarray]:
    ids = [vocab.get("[CLS]", vocab.get("[PAD]", 0))]
    unk = vocab.get("[UNK]", 0)
    for token in text.split():
        for piece in _token_pieces(token):
            ids.append(vocab.get(piece, unk))
            if len(ids) >= max_length:
                break
        if len(ids) >= max_length:
            break
    mask = [1] * len(ids)
    while len(ids) < max_length:
        ids.append(vocab.get("[PAD]", 0))
        mask.append(0)
    return np.asarray(ids, dtype=np.int32), np.asarray(mask, dtype=np.int8)


def _connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def load_samples(db_path: str | Path) -> list[Sample]:
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            """
            SELECT s.sample_id, s.source_id, s.observed_at, s.text, s.text_style,
                   l.task, l.label,
                   a.gold_conflict_type, a.gold_verdict
            FROM samples s
            LEFT JOIN labels l ON l.sample_id = s.sample_id
            LEFT JOIN adjudication a ON a.sample_id = s.sample_id
            ORDER BY s.sample_id, l.task
            """
        ).fetchall()
    finally:
        conn.close()
    by_id: Dict[str, Sample] = {}
    for row in rows:
        sample_id = row["sample_id"]
        if sample_id not in by_id:
            by_id[sample_id] = Sample(
                sample_id=sample_id,
                source_id=row["source_id"],
                observed_at=row["observed_at"],
                text=row["text"],
                style=row["text_style"],
                labels={},
                gold_conflict_type=row["gold_conflict_type"],
                gold_verdict=row["gold_verdict"] or "",
            )
        task = row["task"]
        label = row["label"]
        if task in TASKS and label in LABEL_TO_INT[task]:
            by_id[sample_id].labels[task] = LABEL_TO_INT[task][label]
    return [by_id[key] for key in sorted(by_id)]


def build_task_data(
    samples: Sequence[Sample],
    task: str,
    vocab: Mapping[str, int],
    max_length: int = 128,
) -> TaskData:
    ids: list[np.ndarray] = []
    masks: list[np.ndarray] = []
    labels: list[int] = []
    sample_ids: list[str] = []
    for sample in samples:
        if task not in sample.labels:
            continue
        token_ids, mask = encode_text(sample.text, vocab, max_length)
        ids.append(token_ids)
        masks.append(mask)
        labels.append(sample.labels[task])
        sample_ids.append(sample.sample_id)
    if not ids:
        return TaskData(
            task=task,
            sample_ids=[],
            input_ids=np.zeros((0, max_length), dtype=np.int32),
            attention_mask=np.zeros((0, max_length), dtype=np.int8),
            labels=np.zeros((0,), dtype=np.int64),
        )
    return TaskData(
        task=task,
        sample_ids=sample_ids,
        input_ids=np.stack(ids),
        attention_mask=np.stack(masks),
        labels=np.asarray(labels, dtype=np.int64),
    )


def build_all_task_data(
    samples: Sequence[Sample],
    vocab: Mapping[str, int],
    max_length: int = 128,
) -> Dict[str, TaskData]:
    return {task: build_task_data(samples, task, vocab, max_length) for task in TASKS}


def inconsistency_list(samples: Sequence[Sample]) -> list[dict]:
    items: list[dict] = []
    for sample in samples:
        for task in TASKS:
            if task not in sample.labels:
                items.append(
                    {
                        "code": E_LABEL_MISSING,
                        "sample_id": sample.sample_id,
                        "source_id": sample.source_id,
                        "task": task,
                        "message": f"sample has no usable {task} label; excluded from that task's accuracy",
                    }
                )
    return items


def label_coverage(samples: Sequence[Sample]) -> dict:
    total = len(samples)
    result: dict = {"total_samples": total, "tasks": {}}
    for task in TASKS:
        count = sum(1 for sample in samples if task in sample.labels)
        result["tasks"][task] = {
            "labelled": count,
            "missing": total - count,
            "coverage": round(count / total, 6) if total else 0.0,
        }
    return result


def validate_sample_batch(samples: Sequence[Sample], expected: int = 600) -> None:
    if len(samples) != expected:
        raise ValueError(f"expected exactly {expected} samples, found {len(samples)}")
    seen_ids: set[str] = set()
    for sample in samples:
        if not sample.sample_id or sample.sample_id in seen_ids:
            raise ValueError(f"duplicate or empty sample_id: {sample.sample_id!r}")
        seen_ids.add(sample.sample_id)
        if not sample.source_id or not sample.observed_at:
            raise ValueError(f"sample {sample.sample_id} has no traceable source")

