"""Persist entry embeddings and configuration-fingerprinted paragraph queries."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from .model import DualTowerEncoder
from .utils import append_jsonl, dump_json, read_jsonl, safe_float


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class EmbeddingIndex:
    """A local NumPy cosine index plus append-only query provenance records."""

    def __init__(
        self,
        directory: str | Path,
        entries: list[dict[str, Any]],
        entry_embeddings: np.ndarray,
        fingerprint: str,
        top_k: int,
    ):
        self.directory = Path(directory)
        self.entries = list(entries)
        self.entry_embeddings = np.asarray(entry_embeddings, dtype=np.float64)
        self.fingerprint = fingerprint
        self.top_k = int(top_k)
        self.records_path = self.directory / "paragraph_records.jsonl"

    @classmethod
    def build(
        cls,
        directory: str | Path,
        model: DualTowerEncoder,
        entries: list[dict[str, Any]],
        entry_token_ids: np.ndarray,
        fingerprint: str,
        top_k: int,
        metadata: dict[str, Any] | None = None,
    ) -> "EmbeddingIndex":
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        embeddings = model.encode_token_ids(entry_token_ids, "entry")
        index = cls(target, entries, embeddings, fingerprint, top_k)
        index.save(cache_hit=False, metadata=metadata or {})
        return index

    def save(self, cache_hit: bool = True, metadata: dict[str, Any] | None = None) -> None:
        np.save(self.directory / "entry_embeddings.npy", self.entry_embeddings)
        rows = [
            {
                "position": position,
                "entry_id": entry["entry_id"],
                "entry_type": entry["entry_type"],
                "text": entry["text"],
                "person_id": entry["person_id"],
                "place_id": entry["place_id"],
                "event_id": entry["event_id"],
                "generator_pseudo_negative": bool(
                    entry.get("generator_pseudo_negative", False)
                ),
            }
            for position, entry in enumerate(self.entries)
        ]
        append_jsonl(self.directory / "entries.jsonl", rows)
        dump_json(
            self.directory / "index_meta.json",
            {
                "config_fingerprint": self.fingerprint,
                "top_k": self.top_k,
                "entry_count": len(self.entries),
                "embedding_dimension": int(self.entry_embeddings.shape[1]),
                "embedding_l2_norm_min": safe_float(
                    np.min(np.linalg.norm(self.entry_embeddings, axis=1))
                ),
                "embedding_l2_norm_max": safe_float(
                    np.max(np.linalg.norm(self.entry_embeddings, axis=1))
                ),
                "cache_hit": cache_hit,
                **(metadata or {}),
            },
        )

    def _candidate_rows(
        self,
        scores: np.ndarray,
        related_entry_ids: list[str] | None,
    ) -> list[dict[str, Any]]:
        related = set(related_entry_ids or [])
        valid_positions = [
            position
            for position, entry in enumerate(self.entries)
            if not entry.get("generator_pseudo_negative", False)
        ]
        ranking = np.lexsort(
            (
                np.asarray(valid_positions, dtype=np.int64),
                -scores[np.asarray(valid_positions, dtype=np.int64)],
            )
        )
        ordered_positions = np.asarray(valid_positions, dtype=np.int64)[ranking]
        candidates: list[dict[str, Any]] = []
        for rank, position in enumerate(ordered_positions[: self.top_k], start=1):
            entry = self.entries[int(position)]
            candidates.append(
                {
                    "rank": rank,
                    "entry_id": entry["entry_id"],
                    "entry_type": entry["entry_type"],
                    "similarity": safe_float(scores[int(position)]),
                    "is_annotated_related": entry["entry_id"] in related,
                    "requires_human_review": True,
                }
            )
        return candidates

    def query(
        self,
        model: DualTowerEncoder,
        text: str,
        config_fingerprint: str,
        related_entry_ids: list[str] | None = None,
        known_old_record: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Query text and persist a record keyed by (fingerprint, text hash)."""

        text_hash = _text_hash(text)
        existing_records = read_jsonl(self.records_path) if self.records_path.exists() else []
        matching = next(
            (
                row
                for row in existing_records
                if row.get("config_fingerprint") == config_fingerprint
                and row.get("text_sha256") == text_hash
            ),
            None,
        )
        if matching is not None:
            result = dict(matching)
            result["cache_hit"] = True
            return result

        embedding = model.encode_text(text, "paragraph")
        scores = self.entry_embeddings @ embedding
        candidates = self._candidate_rows(scores, related_entry_ids)
        previous_same_text = [
            row for row in existing_records if row.get("text_sha256") == text_hash
        ]
        version = len(previous_same_text) + 1
        record_id = hashlib.sha256(
            f"{config_fingerprint}:{text_hash}:{version}".encode("utf-8")
        ).hexdigest()[:24]
        record = {
            "record_id": f"QR-{record_id}",
            "record_version": version,
            "config_fingerprint": config_fingerprint,
            "text_sha256": text_hash,
            "text": text,
            "embedding": [safe_float(value) for value in embedding],
            "candidates": candidates,
            "top_k": self.top_k,
            "cache_hit": False,
            "supersedes_record_id": (
                previous_same_text[-1].get("record_id") if previous_same_text else None
            ),
            "known_previous_record_id": (
                known_old_record.get("record_id") if known_old_record else None
            ),
        }
        append_jsonl(self.records_path, [*existing_records, record])
        return record

    def list_records(self) -> list[dict[str, Any]]:
        if not self.records_path.exists():
            return []
        return read_jsonl(self.records_path)


def records_for_config(
    directory: str | Path,
    fingerprint: str,
) -> list[dict[str, Any]]:
    path = Path(directory) / "paragraph_records.jsonl"
    if not path.exists():
        return []
    return [row for row in read_jsonl(path) if row.get("config_fingerprint") == fingerprint]

