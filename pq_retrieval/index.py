"""Inverted buckets keyed by complete per-segment code combinations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


def packed_combo_key(code_combo: tuple[int, ...], codebook_size: int) -> int:
    """Bijective base-``codebook_size`` integer representation of a combo."""
    packed = 0
    multiplier = 1
    for code in code_combo:
        packed += int(code) * multiplier
        multiplier *= int(codebook_size)
    return packed


@dataclass(slots=True)
class BucketRecord:
    bucket_id: str
    bucket_key: tuple[int, ...]
    packed_key: int
    vector_indices: list[int]
    item_ids: list[str]
    vector_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "bucket_id": self.bucket_id,
            "bucket_key": list(self.bucket_key),
            "packed_key": self.packed_key,
            "vector_indices": self.vector_indices,
            "item_ids": self.item_ids,
            "vector_count": self.vector_count,
        }


@dataclass(slots=True)
class InvertedIndex:
    segments: int
    codebook_size: int
    records: list[BucketRecord]
    key_to_bucket: dict[tuple[int, ...], BucketRecord] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        codes: np.ndarray,
        library_ids: list[str],
        *,
        codebook_size: int,
    ) -> "InvertedIndex":
        codes = np.asarray(codes, dtype=np.int64)
        if codes.ndim != 2:
            raise ValueError("codes must have shape (n_vectors, segments)")
        if len(library_ids) != codes.shape[0]:
            raise ValueError("library_ids length must match codes row count")

        grouped: dict[tuple[int, ...], list[int]] = {}
        for vector_index, row in enumerate(codes):
            key = tuple(int(code) for code in row)
            if any(code < 0 or code >= codebook_size for code in key):
                raise ValueError(f"code outside codebook range for vector {vector_index}")
            grouped.setdefault(key, []).append(int(vector_index))

        sorted_keys = sorted(grouped, key=lambda key: (packed_combo_key(key, codebook_size), key))
        records: list[BucketRecord] = []
        key_to_bucket: dict[tuple[int, ...], BucketRecord] = {}
        for bucket_rank, key in enumerate(sorted_keys, start=1):
            indices = sorted(grouped[key])
            record = BucketRecord(
                bucket_id=f"B{bucket_rank:06d}",
                bucket_key=key,
                packed_key=packed_combo_key(key, codebook_size),
                vector_indices=indices,
                item_ids=[library_ids[index] for index in indices],
                vector_count=len(indices),
            )
            records.append(record)
            key_to_bucket[key] = record

        return cls(
            segments=int(codes.shape[1]),
            codebook_size=int(codebook_size),
            records=records,
            key_to_bucket=key_to_bucket,
        )

    def get(self, key: tuple[int, ...] | list[int] | np.ndarray) -> BucketRecord | None:
        if isinstance(key, np.ndarray):
            key = tuple(int(value) for value in key)
        elif isinstance(key, list):
            key = tuple(int(value) for value in key)
        return self.key_to_bucket.get(key)

    def bucket_list(self) -> list[dict[str, Any]]:
        return [record.to_dict() for record in self.records]

    def statistics(self) -> dict[str, Any]:
        counts = np.asarray([record.vector_count for record in self.records], dtype=np.int64)
        theoretical_count = int(self.codebook_size ** self.segments)
        occupied_count = len(self.records)
        empty_count = max(0, theoretical_count - occupied_count)
        histogram: dict[str, int] = {}
        for count in counts.tolist():
            histogram[str(count)] = histogram.get(str(count), 0) + 1

        distribution = {
            "bucket_count": occupied_count,
            "vector_count": int(counts.sum()) if counts.size else 0,
            "min_bucket_size": int(counts.min()) if counts.size else 0,
            "max_bucket_size": int(counts.max()) if counts.size else 0,
            "mean_bucket_size": float(counts.mean()) if counts.size else 0.0,
            "median_bucket_size": float(np.median(counts)) if counts.size else 0.0,
            "size_histogram": dict(sorted(histogram.items(), key=lambda item: int(item[0]))),
        }
        return {
            "segments": self.segments,
            "codebook_size": self.codebook_size,
            "theoretical_code_combo_count": theoretical_count,
            "nonempty_bucket_count": occupied_count,
            "empty_bucket_count_in_full_cartesian_space": empty_count,
            "empty_bucket_ratio": float(empty_count / theoretical_count),
            "occupied_combo_ratio": float(occupied_count / theoretical_count),
            "bucket_size_distribution": distribution,
        }

    def combo_conflict_audit(self) -> dict[str, Any]:
        """Audit whether distinct combos were merged under one bucket identity.

        The authoritative key is the complete tuple. The packed base-K encoding
        is bijective for valid code IDs, so both encodings must have zero
        collisions. The report is retained as an explicit conflict checklist.
        """
        tuple_groups: dict[tuple[int, ...], list[str]] = {}
        packed_groups: dict[int, list[tuple[int, ...]]] = {}
        merged_combo_groups: list[dict[str, Any]] = []

        for record in self.records:
            tuple_groups.setdefault(record.bucket_key, []).append(record.bucket_id)
            packed_groups.setdefault(record.packed_key, []).append(record.bucket_key)
            distinct_combos_in_bucket = {record.bucket_key}
            if len(distinct_combos_in_bucket) > 1:
                merged_combo_groups.append(
                    {
                        "bucket_id": record.bucket_id,
                        "merged_code_combinations": [list(key) for key in distinct_combos_in_bucket],
                        "vector_ids": record.item_ids,
                    }
                )

        packed_collisions = [
            {"packed_key": packed_key, "code_combinations": [list(key) for key in keys]}
            for packed_key, keys in sorted(packed_groups.items())
            if len(keys) > 1
        ]
        return {
            "authoritative_key": "complete_segment_code_tuple",
            "conflict_count": len(merged_combo_groups) + len(packed_collisions),
            "merged_different_code_combo_groups": merged_combo_groups,
            "packed_key_collisions": packed_collisions,
            "encoding_checks": [
                {
                    "encoding": "tuple",
                    "distinct_keys": len(tuple_groups),
                    "collision_count": sum(1 for values in tuple_groups.values() if len(values) > 1),
                },
                {
                    "encoding": f"packed_base_{self.codebook_size}",
                    "distinct_keys": len(packed_groups),
                    "collision_count": len(packed_collisions),
                },
            ],
            "invariant": "vectors in one reported bucket have identical code IDs in every segment",
        }

    @classmethod
    def from_bucket_records(cls, records: list[dict[str, Any]], *, segments: int, codebook_size: int) -> "InvertedIndex":
        bucket_records: list[BucketRecord] = []
        key_to_bucket: dict[tuple[int, ...], BucketRecord] = {}
        for raw in records:
            key = tuple(int(code) for code in raw["bucket_key"])
            indices = [int(value) for value in raw.get("vector_indices", [])]
            item_ids = [str(value) for value in raw.get("item_ids", [])]
            if not indices and item_ids:
                # Persisted summaries may omit indices in alternative load paths.
                indices = list(range(len(item_ids)))
            record = BucketRecord(
                bucket_id=str(raw.get("bucket_id", f"B{len(bucket_records) + 1:06d}")),
                bucket_key=key,
                packed_key=int(raw.get("packed_key", packed_combo_key(key, codebook_size))),
                vector_indices=indices,
                item_ids=item_ids,
                vector_count=int(raw.get("vector_count", len(item_ids))),
            )
            bucket_records.append(record)
            key_to_bucket[key] = record
        return cls(segments=segments, codebook_size=codebook_size, records=bucket_records, key_to_bucket=key_to_bucket)
