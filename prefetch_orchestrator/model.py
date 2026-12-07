"""Shared data structures and deterministic serialization helpers."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Sample:
    manifest_index: int
    terminal_id: str
    segment_id: str
    recording_id: str
    annotation: str
    declared_arrival: int
    effective_arrival: int

    def identity(self) -> tuple[str, str, str, str]:
        return (
            self.terminal_id,
            self.segment_id,
            self.recording_id,
            self.annotation,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_index": self.manifest_index,
            "terminal_id": self.terminal_id,
            "segment_id": self.segment_id,
            "recording_id": self.recording_id,
            "annotation": self.annotation,
            "declared_arrival": self.declared_arrival,
            "effective_arrival": self.effective_arrival,
        }


@dataclass(frozen=True)
class Batch:
    batch_id: str
    index: int
    samples: tuple[Sample, ...]
    readiness: int
    source_terminal_ids: tuple[str, ...]
    load_duration: int

    @property
    def sample_count(self) -> int:
        return len(self.samples)

    @property
    def segment_ids(self) -> tuple[str, ...]:
        return tuple(sample.segment_id for sample in self.samples)

    @property
    def recording_ids(self) -> tuple[str, ...]:
        return tuple(sample.recording_id for sample in self.samples)

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "index": self.index,
            "step": self.index,
            "sample_count": self.sample_count,
            "readiness": self.readiness,
            "source_terminal_ids": list(self.source_terminal_ids),
            "load_duration": self.load_duration,
            "segment_ids": list(self.segment_ids),
            "recording_ids": list(self.recording_ids),
            "samples": [sample.to_dict() for sample in self.samples],
        }


@dataclass(frozen=True)
class AssembledQueue:
    batches: tuple[Batch, ...]
    samples: tuple[Sample, ...]
    anomalies: tuple[dict[str, Any], ...]
    summary: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "batches": [batch.to_dict() for batch in self.batches],
            "anomalies": list(self.anomalies),
            "queue_digest": digest(
                [
                    {
                        "batch_id": batch.batch_id,
                        "samples": [
                            {
                "terminal_id": sample.terminal_id,
                "segment_id": sample.segment_id,
                "recording_id": sample.recording_id,
                "annotation": sample.annotation,
                            }
                            for sample in batch.samples
                ],
                    }
                    for batch in self.batches
                ]
            ),
        }


def stable_unique(values: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            ordered.append(value)
    return tuple(ordered)
