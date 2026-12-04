from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Mapping

from .models import (
    ChromatogramBatch,
    CompletionResult,
    ConsistencyReport,
    EnqueueResult,
    FlushProgress,
    FlushReport,
    PersistedBatch,
    RotationReport,
    sha256_hex,
)
from .storage import (
    SegmentReadResult,
    append_and_sync,
    atomic_write_json,
    fsync_directory,
    list_segment_files,
    load_receipts,
    read_json,
    read_segment_file,
    rebuild_batch_records,
    segment_path,
    truncate_segment,
    write_receipt,
)


@dataclass(slots=True)
class StagedBatch:
    record: PersistedBatch
    frame: bytes


@dataclass(slots=True)
class SegmentRuntime:
    segment_id: int
    path: Path
    disk_size: int
    digest: str
    records: list[PersistedBatch]
    pending_ids: list[str]
    sealed: bool


class PersistentQueue:
    def __init__(
        self,
        data_dir: str | Path,
        *,
        segment_size_limit: int = 4096,
        flush_record_threshold: int = 3,
        flush_byte_threshold: int = 2048,
        repair_tail: bool = True,
    ) -> None:
        if segment_size_limit <= 0:
            raise ValueError("segment_size_limit must be positive")
        if flush_record_threshold <= 0:
            raise ValueError("flush_record_threshold must be positive")
        if flush_byte_threshold <= 0:
            raise ValueError("flush_byte_threshold must be positive")

        self.data_dir = Path(data_dir)
        self.segments_dir = self.data_dir / "segments"
        self.receipts_dir = self.data_dir / "receipts"
        self.catalog_path = self.data_dir / "catalog.json"
        self.segment_size_limit = segment_size_limit
        self.flush_record_threshold = flush_record_threshold
        self.flush_byte_threshold = flush_byte_threshold
        self.repair_tail = repair_tail

        self.segments_dir.mkdir(parents=True, exist_ok=True)
        self.receipts_dir.mkdir(parents=True, exist_ok=True)

        self._segments: dict[int, SegmentRuntime] = {}
        self._known: dict[str, PersistedBatch] = {}
        self._staged: list[StagedBatch] = []
        self._buffered_bytes = 0
        self._completed: dict[str, dict[str, Any]] = {}
        self._receipt_errors: list[dict[str, Any]] = []
        self._receipt_mismatches: list[dict[str, Any]] = []
        self._orphan_receipts: list[dict[str, Any]] = []
        self._load_diagnostics: list[dict[str, Any]] = []
        self._current_segment_id: int | None = None
        self._next_segment_id = 1
        self._next_sequence = 1
        self.dedup_hits = 0
        self.digest_conflicts = 0
        self.duplicate_completions = 0
        self.completion_digest_conflicts = 0

        self._load()

    @property
    def known_batches(self) -> list[PersistedBatch]:
        return sorted(self._known.values(), key=lambda item: item.sequence)

    def _load(self) -> None:
        catalog_sealed = self._read_catalog_sealed_ids()
        files = list_segment_files(self.segments_dir)
        segment_results: list[SegmentReadResult] = []

        for index, (segment_id, path) in enumerate(files):
            result = read_segment_file(path, segment_id)
            if result.invalid_tail:
                if index != len(files) - 1:
                    self._load_diagnostics.append(
                        {
                            "kind": "non_tail_invalid_segment",
                            "segment_id": segment_id,
                            "valid_size": result.valid_size,
                            "physical_size": result.physical_size,
                        }
                    )
                if self.repair_tail:
                    truncate_segment(path, result.valid_size)
                    self._load_diagnostics.append(
                        {
                            "kind": "truncated_invalid_tail",
                            "segment_id": segment_id,
                            "removed_bytes": result.physical_size - result.valid_size,
                        }
                    )
                    result = read_segment_file(path, segment_id)
            segment_results.append(result)

        all_records, record_diagnostics = rebuild_batch_records(segment_results)
        self._load_diagnostics.extend(record_diagnostics)

        for result in segment_results:
            segment_records = [
                record for record in all_records if record.segment_id == result.segment_id
            ]
            self._segments[result.segment_id] = SegmentRuntime(
                segment_id=result.segment_id,
                path=result.path,
                disk_size=result.physical_size,
                digest=result.digest,
                records=segment_records,
                pending_ids=[],
                sealed=result.segment_id in catalog_sealed,
            )

        for record in all_records:
            existing = self._known.get(record.batch.batch_id)
            if existing is None or record.sequence < existing.sequence:
                self._known[record.batch.batch_id] = record

        if all_records:
            self._next_sequence = max(record.sequence for record in all_records) + 1
        if self._segments:
            max_segment_id = max(self._segments)
            self._next_segment_id = max_segment_id + 1
            last = self._segments[max_segment_id]
            if not last.sealed:
                self._current_segment_id = max_segment_id
        else:
            self._next_segment_id = 1

        receipts, receipt_errors = load_receipts(self.receipts_dir)
        self._receipt_errors.extend(receipt_errors)
        for receipt in receipts:
            batch_id = str(receipt["batch_id"])
            digest = str(receipt["digest"]).lower()
            known = self._known.get(batch_id)
            if known is None:
                self._orphan_receipts.append(
                    {
                        "batch_id": batch_id,
                        "digest": digest,
                        "completed_at": str(receipt.get("completed_at", "")),
                    }
                )
                continue
            if known.batch.digest != digest:
                self._receipt_mismatches.append(
                    {
                        "batch_id": batch_id,
                        "segment_digest": known.batch.digest,
                        "receipt_digest": digest,
                    }
                )
                continue
            previous = self._completed.get(batch_id)
            if previous is not None and previous["digest"] != digest:
                self._receipt_mismatches.append(
                    {
                        "batch_id": batch_id,
                        "segment_digest": previous["digest"],
                        "receipt_digest": digest,
                    }
                )
                continue
            self._completed[batch_id] = receipt

        for record in all_records:
            if record.batch.batch_id in self._completed:
                continue
            segment = self._segments[record.segment_id]
            segment.pending_ids.append(record.batch.batch_id)

        self._write_catalog()

    def _read_catalog_sealed_ids(self) -> set[int]:
        if not self.catalog_path.exists():
            return set()
        try:
            catalog = read_json(self.catalog_path)
            if not isinstance(catalog, dict):
                return set()
            entries = catalog.get("segments", [])
            return {
                int(entry["segment_id"])
                for entry in entries
                if isinstance(entry, dict)
                and entry.get("sealed") is True
                and "segment_id" in entry
            }
        except (OSError, ValueError, TypeError, KeyError):
            self._load_diagnostics.append({"kind": "invalid_catalog_ignored"})
            return set()

    def _write_catalog(self) -> None:
        entries = []
        for segment_id in sorted(self._segments):
            segment = self._segments[segment_id]
            entries.append(
                {
                    "segment_id": segment.segment_id,
                    "file": segment.path.name,
                    "size": segment.disk_size,
                    "sha256": segment.digest,
                    "record_count": len(segment.records),
                    "sealed": segment.sealed,
                }
            )
        atomic_write_json(
            self.catalog_path,
            {
                "version": 1,
                "segments": entries,
            },
        )

    def _progress(self) -> FlushProgress:
        persisted_batches = sum(len(segment.records) for segment in self._segments.values())
        persisted_bytes = sum(segment.disk_size for segment in self._segments.values())
        return FlushProgress(
            current_segment_id=self._current_segment_id,
            persisted_segments=len(self._segments),
            persisted_batches=persisted_batches,
            persisted_bytes=persisted_bytes,
            buffered_batches=len(self._staged),
            buffered_bytes=self._buffered_bytes,
        )

    def _new_segment(self) -> SegmentRuntime:
        segment_id = self._next_segment_id
        path = segment_path(self.segments_dir, segment_id)
        if path.exists():
            raise RuntimeError(f"segment file already exists: {path}")
        with path.open("xb") as handle:
            handle.flush()
            os.fsync(handle.fileno())
        fsync_directory(self.segments_dir)
        self._next_segment_id += 1
        segment = SegmentRuntime(
            segment_id=segment_id,
            path=path,
            disk_size=0,
            digest=sha256_hex(b""),
            records=[],
            pending_ids=[],
            sealed=False,
        )
        self._segments[segment_id] = segment
        self._current_segment_id = segment_id
        self._write_catalog()
        return segment

    def _rotate_current(self, reason: str) -> RotationReport:
        if self._current_segment_id is None:
            raise RuntimeError("no current segment to rotate")
        old = self._segments[self._current_segment_id]
        if self._staged:
            raise RuntimeError("cannot rotate a segment with buffered records")
        old.sealed = True
        new = self._new_segment()
        self._write_catalog()
        return RotationReport(
            old_segment_id=old.segment_id,
            new_segment_id=new.segment_id,
            reason=reason,
            old_segment_digest=old.digest,
            old_segment_size=old.disk_size,
        )

    def _ensure_writable_segment(
        self, record_size: int
    ) -> tuple[SegmentRuntime, FlushReport | None, RotationReport | None]:
        if record_size > self.segment_size_limit:
            raise ValueError(
                f"record of {record_size} bytes exceeds segment_size_limit "
                f"{self.segment_size_limit}"
            )

        flush_report: FlushReport | None = None
        rotation_report: RotationReport | None = None
        if self._current_segment_id is None:
            self._new_segment()

        current = self._segments[self._current_segment_id]  # type: ignore[index]
        logical_size = current.disk_size + self._buffered_bytes
        if logical_size + record_size <= self.segment_size_limit:
            return current, None, None

        if self._staged:
            flush_report = self._flush("segment_capacity")
            current = self._segments[self._current_segment_id]  # type: ignore[index]

        if current.disk_size + record_size > self.segment_size_limit:
            rotation_report = self._rotate_current("record_does_not_fit")
            if flush_report is not None:
                flush_report = replace(
                    flush_report,
                    new_segment_id=rotation_report.new_segment_id,
                    after=self._progress(),
                )
            current = self._segments[self._current_segment_id]  # type: ignore[index]

        if current.disk_size + record_size > self.segment_size_limit:
            raise RuntimeError("record cannot fit into an empty segment")
        return current, flush_report, rotation_report

    def enqueue(self, batch: ChromatogramBatch | Mapping[str, Any]) -> EnqueueResult:
        parsed = batch if isinstance(batch, ChromatogramBatch) else ChromatogramBatch.from_mapping(batch)
        existing = self._known.get(parsed.batch_id)
        if existing is not None:
            if existing.batch.digest == parsed.digest:
                self.dedup_hits += 1
                return EnqueueResult(
                    status="deduplicated",
                    batch_id=parsed.batch_id,
                    sequence=existing.sequence,
                    segment_id=existing.segment_id,
                    offset=existing.offset,
                    record_bytes=existing.record_bytes,
                    data_bytes=parsed.data_bytes,
                    digest=existing.batch.digest,
                )
            self.digest_conflicts += 1
            return EnqueueResult(
                status="digest_conflict",
                batch_id=parsed.batch_id,
                sequence=existing.sequence,
                segment_id=existing.segment_id,
                offset=existing.offset,
                record_bytes=existing.record_bytes,
                data_bytes=parsed.data_bytes,
                digest=existing.batch.digest,
                existing_digest=existing.batch.digest,
                incoming_digest=parsed.digest,
            )

        sequence = self._next_sequence
        frame = self._encode(sequence, parsed)
        current, flush_report, rotation_report = self._ensure_writable_segment(len(frame))
        offset = current.disk_size + self._buffered_bytes
        record = PersistedBatch(
            sequence=sequence,
            segment_id=current.segment_id,
            offset=offset,
            record_bytes=len(frame),
            batch=parsed,
        )
        staged = StagedBatch(record=record, frame=frame)
        self._staged.append(staged)
        self._buffered_bytes += len(frame)
        self._known[parsed.batch_id] = record
        self._next_sequence += 1

        logical_size = current.disk_size + self._buffered_bytes
        if logical_size >= self.segment_size_limit:
            full_flush = self._flush("segment_full")
            rotation = self._rotate_current("segment_full")
            flush_report = replace(
                full_flush,
                new_segment_id=rotation.new_segment_id,
                after=self._progress(),
            )
            rotation_report = rotation
        elif len(self._staged) >= self.flush_record_threshold:
            flush_report = self._flush("record_threshold")
        elif self._buffered_bytes >= self.flush_byte_threshold:
            flush_report = self._flush("byte_threshold")

        return EnqueueResult(
            status="queued",
            batch_id=parsed.batch_id,
            sequence=sequence,
            segment_id=current.segment_id,
            offset=offset,
            record_bytes=len(frame),
            data_bytes=parsed.data_bytes,
            digest=parsed.digest,
            flush_report=flush_report,
            rotation_report=rotation_report,
        )

    def _encode(self, sequence: int, batch: ChromatogramBatch) -> bytes:
        from .storage import encode_record

        return encode_record(sequence, batch)

    def _flush(self, trigger: str) -> FlushReport | None:
        if not self._staged:
            return None
        if self._current_segment_id is None:
            raise RuntimeError("buffered records have no current segment")

        current = self._segments[self._current_segment_id]
        expected_frames = [staged.frame for staged in self._staged]
        staged_records = [staged.record for staged in self._staged]
        for staged in self._staged:
            if staged.record.segment_id != current.segment_id:
                raise RuntimeError("buffer spans more than one segment")
        before = self._progress()

        append_and_sync(current.path, b"".join(expected_frames))
        result = read_segment_file(current.path, current.segment_id)
        if result.invalid_tail:
            raise RuntimeError("newly flushed segment contains an invalid frame")
        if result.valid_size != current.disk_size + sum(len(frame) for frame in expected_frames):
            raise RuntimeError("flushed segment size does not match staged bytes")

        for record in staged_records:
            current.records.append(record)
            if record.batch.batch_id not in self._completed:
                current.pending_ids.append(record.batch.batch_id)

        current.disk_size = result.valid_size
        current.digest = result.digest
        positions = [record.location_dict() for record in staged_records]
        segment_id = current.segment_id
        self._staged.clear()
        self._buffered_bytes = 0
        self._write_catalog()
        after = self._progress()
        return FlushReport(
            trigger=trigger,
            segment_id=segment_id,
            records_flushed=len(staged_records),
            positions=positions,
            before=before,
            after=after,
            segment_size=current.disk_size,
            segment_digest=current.digest,
            new_segment_id=None,
        )

    def force_flush(self, trigger: str = "explicit") -> FlushReport | None:
        return self._flush(trigger)

    def progress_snapshot(self) -> dict[str, Any]:
        return self._progress().to_dict()

    def record_completion(
        self,
        batch_id: str,
        digest: str,
        completed_at: str,
        *,
        receipt_id: str | None = None,
    ) -> CompletionResult:
        batch_id = str(batch_id).strip()
        normalized_digest = str(digest).strip().lower()
        if re.fullmatch(r"[0-9a-f]{64}", normalized_digest) is None:
            raise ValueError("completion digest must be a 64-character SHA-256 hex string")

        known = self._known.get(batch_id)
        if known is None:
            return CompletionResult(
                status="unknown_batch",
                batch_id=batch_id,
                sequence=None,
                digest=normalized_digest,
            )
        if known.batch.digest != normalized_digest:
            self.completion_digest_conflicts += 1
            return CompletionResult(
                status="digest_conflict",
                batch_id=batch_id,
                sequence=known.sequence,
                digest=known.batch.digest,
                existing_digest=known.batch.digest,
                incoming_digest=normalized_digest,
            )

        previous = self._completed.get(batch_id)
        if previous is not None:
            if previous["digest"] == normalized_digest:
                self.duplicate_completions += 1
                return CompletionResult(
                    status="duplicate_completion",
                    batch_id=batch_id,
                    sequence=known.sequence,
                    digest=normalized_digest,
                )
            self.completion_digest_conflicts += 1
            return CompletionResult(
                status="digest_conflict",
                batch_id=batch_id,
                sequence=known.sequence,
                digest=previous["digest"],
                existing_digest=previous["digest"],
                incoming_digest=normalized_digest,
            )

        receipt = {
            "batch_id": batch_id,
            "digest": normalized_digest,
            "completed_at": str(completed_at),
            "receipt_id": receipt_id or f"receipt-{batch_id}",
            "sequence": known.sequence,
        }
        write_receipt(self.receipts_dir, receipt)
        self._completed[batch_id] = receipt
        segment = self._segments.get(known.segment_id)
        if segment is not None and batch_id in segment.pending_ids:
            segment.pending_ids.remove(batch_id)

        return CompletionResult(
            status="completed",
            batch_id=batch_id,
            sequence=known.sequence,
            digest=normalized_digest,
        )

    def completion_status_report(self) -> dict[str, Any]:
        completed: list[dict[str, Any]] = []
        unfinished: list[dict[str, Any]] = []
        for record in sorted(self._known.values(), key=lambda item: item.sequence):
            if not self._is_persisted(record):
                continue
            summary = {
                "batch_id": record.batch.batch_id,
                "sequence": record.sequence,
                "digest": record.batch.digest,
                "segment_id": record.segment_id,
                "offset": record.offset,
                "record_bytes": record.record_bytes,
            }
            receipt = self._completed.get(record.batch.batch_id)
            if receipt is not None and receipt["digest"] == record.batch.digest:
                summary["completed_at"] = receipt.get("completed_at")
                summary["receipt_id"] = receipt.get("receipt_id")
                completed.append(summary)
            else:
                unfinished.append(summary)

        return {
            "completed": completed,
            "unfinished": unfinished,
            "receipt_missing": [item["batch_id"] for item in unfinished],
            "duplicate_completion_count": self.duplicate_completions,
            "completion_digest_conflicts": self.completion_digest_conflicts,
            "orphan_receipts": self._orphan_receipts,
            "receipt_digest_mismatches": self._receipt_mismatches,
            "receipt_load_errors": self._receipt_errors,
            "counts": {
                "completed": len(completed),
                "unfinished": len(unfinished),
                "receipt_missing": len(unfinished),
                "orphan_receipts": len(self._orphan_receipts),
            },
        }

    def _is_persisted(self, record: PersistedBatch) -> bool:
        segment = self._segments.get(record.segment_id)
        return segment is not None and any(
            item.sequence == record.sequence for item in segment.records
        )

    def incremental_pending_by_segment(self) -> dict[str, list[str]]:
        return {
            str(segment.segment_id): list(segment.pending_ids)
            for segment in self._segments.values()
            if segment.pending_ids
        }

    def _incremental_state(self) -> dict[str, Any]:
        persisted_known = [
            record for record in self._known.values() if self._is_persisted(record)
        ]
        completed_ids = sorted(
            {
                record.batch.batch_id
                for record in persisted_known
                if record.batch.batch_id in self._completed
                and self._completed[record.batch.batch_id]["digest"] == record.batch.digest
            }
        )
        pending_by_segment = self.incremental_pending_by_segment()
        pending_sequence = []
        for segment_id in sorted(pending_by_segment, key=int):
            for batch_id in pending_by_segment[segment_id]:
                record = self._known[batch_id]
                pending_sequence.append(
                    {
                        "sequence": record.sequence,
                        "batch_id": batch_id,
                        "segment_id": record.segment_id,
                    }
                )
        pending_sequence.sort(key=lambda item: item["sequence"])
        return {
            "pending_by_segment": pending_by_segment,
            "pending_batch_ids_in_order": [item["batch_id"] for item in pending_sequence],
            "completed_batch_ids": completed_ids,
        }

    def full_replay_state(self) -> dict[str, Any]:
        segment_results = []
        for segment_id, path in list_segment_files(self.segments_dir):
            segment_results.append(read_segment_file(path, segment_id))
        all_records, _ = rebuild_batch_records(segment_results)
        receipts, _ = load_receipts(self.receipts_dir)
        receipt_map: dict[str, dict[str, Any]] = {}
        for receipt in receipts:
            batch_id = str(receipt["batch_id"])
            receipt_map.setdefault(batch_id, receipt)

        completed_ids: set[str] = set()
        active_records: list[PersistedBatch] = []
        for record in all_records:
            receipt = receipt_map.get(record.batch.batch_id)
            if receipt is None or str(receipt["digest"]).lower() != record.batch.digest:
                active_records.append(record)
            else:
                completed_ids.add(record.batch.batch_id)

        pending_by_segment: dict[str, list[str]] = {}
        for record in active_records:
            key = str(record.segment_id)
            pending_by_segment.setdefault(key, []).append(record.batch.batch_id)
        pending_sequence = [
            {
                "sequence": record.sequence,
                "batch_id": record.batch.batch_id,
                "segment_id": record.segment_id,
            }
            for record in active_records
        ]
        pending_sequence.sort(key=lambda item: item["sequence"])
        return {
            "pending_by_segment": pending_by_segment,
            "pending_batch_ids_in_order": [item["batch_id"] for item in pending_sequence],
            "completed_batch_ids": sorted(completed_ids),
        }

    def verify_consistency(self) -> ConsistencyReport:
        incremental = self._incremental_state()
        full = self.full_replay_state()
        mismatches: list[dict[str, Any]] = []
        keys = (
            "pending_by_segment",
            "pending_batch_ids_in_order",
            "completed_batch_ids",
        )
        for key in keys:
            if incremental[key] != full[key]:
                mismatches.append(
                    {
                        "field": key,
                        "incremental": incremental[key],
                        "full_replay": full[key],
                    }
                )
        return ConsistencyReport(
            matches=not mismatches,
            incremental=incremental,
            full_replay=full,
            mismatches=mismatches,
        )

    def recover_unfinished(
        self,
        *,
        expected_enqueue_order: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        pending = sorted(
            (
                record
                for record in self._known.values()
                if self._is_persisted(record)
                and record.batch.batch_id not in self._completed
            ),
            key=lambda item: item.sequence,
        )
        pending_queue = [record.location_dict() for record in pending]
        pending_ids = [record.batch.batch_id for record in pending]
        pending_sequences = [record.sequence for record in pending]

        order_report: dict[str, Any] | None = None
        if expected_enqueue_order is not None:
            expected_ids = list(dict.fromkeys(str(item) for item in expected_enqueue_order))
            expected_pending = [
                batch_id for batch_id in expected_ids if batch_id not in self._completed
            ]
            order_report = {
                "expected_pending_batch_ids": expected_pending,
                "recovered_pending_batch_ids": pending_ids,
                "elementwise_equal": expected_pending == pending_ids,
                "sequence_strictly_increasing": all(
                    left < right for left, right in zip(pending_sequences, pending_sequences[1:])
                ),
            }

        consistency = self.verify_consistency()
        return {
            "event": "recovery",
            "deduplicated_pending_queue": pending_queue,
            "pending_sequence": pending_sequences,
            "pending_batch_ids": pending_ids,
            "order_check": order_report,
            "completion_status": self.completion_status_report(),
            "consistency": consistency.to_dict(),
            "already_completed_excluded": sorted(self._completed),
            "unflushed_batches_not_visible_to_recovery": len(self._staged),
            "segment_catalog": [
                {
                    "segment_id": segment.segment_id,
                    "sealed": segment.sealed,
                    "size": segment.disk_size,
                    "sha256": segment.digest,
                    "record_count": len(segment.records),
                }
                for segment in sorted(self._segments.values(), key=lambda item: item.segment_id)
            ],
            "load_diagnostics": self._load_diagnostics,
            "receipt_load_errors": self._receipt_errors,
        }

