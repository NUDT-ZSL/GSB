"""Immutable segment storage, version resolution and crash recovery."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .model import (
    DIGEST_PREFIX,
    WriteRecord,
    canonical_json_bytes,
    compute_content_digest,
    sha256_digest,
)

STATE_VERSION = 1
STORE_FORMAT = "geokv.immutable-segments.v1"
SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]+-(?P<segment_id>\d{5})\.jsonl$")


@dataclass(frozen=True)
class StoreConfig:
    flush_threshold: int = 4
    segment_size_limit: int = 900
    state_filename: str = "state.json"
    segment_prefix: str = "segment"

    def __post_init__(self) -> None:
        if self.flush_threshold <= 0:
            raise ValueError("flush_threshold must be positive")
        if self.segment_size_limit <= 0:
            raise ValueError("segment_size_limit must be positive")
        if not self.state_filename or "/" in self.state_filename:
            raise ValueError("state_filename must be a simple file name")
        if not self.segment_prefix or "/" in self.segment_prefix:
            raise ValueError("segment_prefix must be a simple file name prefix")

    def as_dict(self) -> dict[str, Any]:
        return {
            "flush_threshold": self.flush_threshold,
            "segment_size_limit": self.segment_size_limit,
            "state_filename": self.state_filename,
            "segment_prefix": self.segment_prefix,
        }


@dataclass
class SegmentMeta:
    segment_id: int
    filename: str
    size_bytes: int = 0
    digest: str = ""
    records: list[WriteRecord] = field(default_factory=list)

    def manifest_dict(self, include_content: bool = True) -> dict[str, Any]:
        records: list[dict[str, Any]] = []
        for record in self.records:
            entry = {
                "offset": record.offset,
                "byte_length": record.byte_length,
                "write_seq": record.write_seq,
                "doc_key": record.doc_key,
                "document_version": record.document_version,
                "content_digest": record.content_digest,
                "visible": record.visible,
            }
            if include_content:
                entry["content"] = record.content
            records.append(entry)
        return {
            "segment_id": self.segment_id,
            "filename": self.filename,
            "size_bytes": self.size_bytes,
            "digest": self.digest,
            "record_count": len(self.records),
            "records": records,
        }

    def state_dict(self) -> dict[str, Any]:
        return self.manifest_dict(include_content=True)


def _segment_filename(prefix: str, segment_id: int) -> str:
    return f"{prefix}-{segment_id:05d}.jsonl"


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return DIGEST_PREFIX + digest.hexdigest()


def _decision_view(record: WriteRecord) -> dict[str, Any]:
    result = record.visible_dict()
    result["origin"] = record.origin
    result["visibility_reason"] = record.visibility_reason
    return result


def resolve_records(records: Iterable[WriteRecord]) -> dict[str, Any]:
    """Resolve one visible version per key using the required rules.

    Higher document versions win.  For equal versions, the earlier write
    sequence wins; a same-version report with a different content digest is
    retained as an explicit conflict.  The resolver is used both for live
    writes and for indexes rebuilt from segment files.
    """

    ordered = sorted(
        records,
        key=lambda item: (
            item.write_seq,
            item.segment_id if item.segment_id is not None else -1,
            item.offset if item.offset is not None else -1,
            item.source_index,
        ),
    )
    for item in ordered:
        item.visible = False
        item.visibility_reason = ""

    visible: dict[str, WriteRecord] = {}
    overwritten: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    regressions: list[dict[str, Any]] = []

    for record in ordered:
        current = visible.get(record.doc_key)
        if current is None:
            record.visible = True
            record.visibility_reason = "first_or_only_version"
            visible[record.doc_key] = record
            continue

        if record.document_version > current.document_version:
            old = current
            old.visible = False
            old.visibility_reason = "overwritten_by_higher_version"
            record.visible = True
            record.visibility_reason = "higher_document_version"
            visible[record.doc_key] = record
            overwritten.append(
                {
                    "doc_key": record.doc_key,
                    "basis": "higher_document_version",
                    "overwritten": _decision_view(old),
                    "replacement": _decision_view(record),
                }
            )
            continue

        if record.document_version == current.document_version:
            if record.content_digest == current.content_digest:
                record.visible = False
                record.visibility_reason = "duplicate_same_version_same_digest"
                duplicates.append(
                    {
                        "doc_key": record.doc_key,
                        "document_version": record.document_version,
                        "basis": "same_version_and_same_content_digest",
                        "retained": _decision_view(current),
                        "ignored": _decision_view(record),
                    }
                )
            else:
                record.visible = False
                record.visibility_reason = "conflict_same_version_different_digest"
                conflicts.append(
                    {
                        "doc_key": record.doc_key,
                        "document_version": record.document_version,
                        "basis": "same_version_different_digest_lower_write_seq_retained",
                        "retained": _decision_view(current),
                        "rejected": _decision_view(record),
                    }
                )
            continue

        record.visible = False
        record.visibility_reason = "version_regression_rejected"
        regressions.append(
            {
                "doc_key": record.doc_key,
                "basis": "document_version_regressed",
                "retained": _decision_view(current),
                "rejected": _decision_view(record),
            }
        )

    visible_documents = {
        key: record.visible_dict() for key, record in sorted(visible.items())
    }
    return {
        "visible": visible,
        "visible_documents": visible_documents,
        "overwritten_versions": overwritten,
        "version_digest_conflicts": conflicts,
        "duplicate_reports": duplicates,
        "rejected_version_regressions": regressions,
        "physical_record_count": len(ordered),
        "visible_document_count": len(visible),
    }


def _write_record_from_stored(
    value: dict[str, Any],
    *,
    segment_id: int,
    filename: str,
    source_index: int,
    origin: str,
) -> WriteRecord:
    content = value["content"]
    record = WriteRecord(
        write_seq=int(value["write_seq"]),
        doc_key=str(value["doc_key"]),
        document_version=int(value["document_version"]),
        content=content,
        content_digest=str(value["content_digest"]),
        source_index=source_index,
        origin=origin,
        segment_id=segment_id,
        offset=int(value["offset"]),
        byte_length=int(value["byte_length"]),
        segment_filename=filename,
    )
    return record


def scan_segment_file(path: Path, expected_segment_id: int | None = None) -> tuple[SegmentMeta, list[dict[str, Any]]]:
    """Fully re-scan one immutable segment file.

    Every line is independently decoded.  The returned record offsets are
    actual byte positions in the file, never cached offsets from a manifest.
    """

    errors: list[dict[str, Any]] = []
    match = SEGMENT_RE.match(path.name)
    if expected_segment_id is None and match:
        expected_segment_id = int(match.group("segment_id"))
    if expected_segment_id is None:
        raise ValueError(f"cannot determine segment id from {path.name}")

    raw = path.read_bytes()
    file_digest = DIGEST_PREFIX + hashlib.sha256(raw).hexdigest()
    records: list[WriteRecord] = []
    offset = 0
    line_number = 0
    for line in raw.splitlines(keepends=True):
        line_number += 1
        line_offset = offset
        offset += len(line)
        if not line.strip():
            errors.append(
                {
                    "code": "blank_segment_line",
                    "segment_id": expected_segment_id,
                    "line_number": line_number,
                    "offset": line_offset,
                }
            )
            continue
        try:
            value = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(
                {
                    "code": "invalid_segment_json",
                    "segment_id": expected_segment_id,
                    "line_number": line_number,
                    "offset": line_offset,
                    "message": str(exc),
                }
            )
            continue

        required = (
            "segment_id",
            "offset",
            "write_seq",
            "doc_key",
            "document_version",
            "content",
            "content_digest",
        )
        missing = [name for name in required if name not in value]
        if missing:
            errors.append(
                {
                    "code": "segment_record_missing_field",
                    "segment_id": expected_segment_id,
                    "line_number": line_number,
                    "offset": line_offset,
                    "missing": missing,
                }
            )
            continue

        record_segment_id = value["segment_id"]
        if record_segment_id != expected_segment_id:
            errors.append(
                {
                    "code": "segment_id_mismatch",
                    "segment_id": expected_segment_id,
                    "line_number": line_number,
                    "offset": line_offset,
                    "recorded_segment_id": record_segment_id,
                }
            )
        if value["offset"] != line_offset:
            errors.append(
                {
                    "code": "record_offset_mismatch",
                    "segment_id": expected_segment_id,
                    "line_number": line_number,
                    "offset": line_offset,
                    "recorded_offset": value["offset"],
                }
            )

        try:
            computed = compute_content_digest(
                value["doc_key"], value["document_version"], value["content"]
            )
        except (TypeError, KeyError, ValueError) as exc:
            computed = None
            errors.append(
                {
                    "code": "invalid_record_content",
                    "segment_id": expected_segment_id,
                    "line_number": line_number,
                    "offset": line_offset,
                    "message": str(exc),
                }
            )
        if computed is not None and computed != value["content_digest"]:
            errors.append(
                {
                    "code": "content_digest_mismatch",
                    "segment_id": expected_segment_id,
                    "line_number": line_number,
                    "offset": line_offset,
                    "expected": value["content_digest"],
                    "actual": computed,
                }
            )

        decoded_value = dict(value)
        decoded_value["offset"] = line_offset
        decoded_value["byte_length"] = len(line)
        if computed is not None:
            decoded_value["content_digest"] = computed
        try:
            records.append(
                _write_record_from_stored(
                    decoded_value,
                    segment_id=expected_segment_id,
                    filename=path.name,
                    source_index=line_number - 1,
                    origin="segment_rebuild",
                )
            )
        except (TypeError, KeyError, ValueError) as exc:
            errors.append(
                {
                    "code": "invalid_segment_record",
                    "segment_id": expected_segment_id,
                    "line_number": line_number,
                    "offset": line_offset,
                    "message": str(exc),
                }
            )

    metadata = SegmentMeta(
        segment_id=expected_segment_id,
        filename=path.name,
        size_bytes=len(raw),
        digest=file_digest,
        records=records,
    )
    return metadata, errors


def scan_directory(data_dir: str | Path) -> tuple[list[SegmentMeta], list[dict[str, Any]]]:
    """Scan every segment file in a data directory in increasing id order."""

    path = Path(data_dir)
    segments: list[SegmentMeta] = []
    errors: list[dict[str, Any]] = []
    if not path.exists():
        return segments, errors
    files = sorted(
        item for item in path.iterdir() if SEGMENT_RE.match(item.name)
    )
    for item in files:
        meta, scan_errors = scan_segment_file(item)
        segments.append(meta)
        errors.extend(scan_errors)
    return segments, errors


def _segment_from_state(value: dict[str, Any]) -> SegmentMeta:
    segment_id = int(value["segment_id"])
    filename = str(value["filename"])
    records: list[WriteRecord] = []
    for index, stored in enumerate(value.get("records", [])):
        records.append(
            _write_record_from_stored(
                stored,
                segment_id=segment_id,
                filename=filename,
                source_index=index,
                origin="segment_rebuild",
            )
        )
    return SegmentMeta(
        segment_id=segment_id,
        filename=filename,
        size_bytes=int(value["size_bytes"]),
        digest=str(value["digest"]),
        records=records,
    )


class DocumentStore:
    """Small deterministic LSM-like document store with immutable segments."""

    def __init__(self, data_dir: str | Path, config: StoreConfig | None = None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config = config or StoreConfig()
        self.pending: list[WriteRecord] = []
        self.pending_keys: set[str] = set()
        self.segments: list[SegmentMeta] = []
        self.all_writes: list[WriteRecord] = []
        self.index: dict[str, WriteRecord] = {}
        self.flush_events: list[dict[str, Any]] = []
        self.next_segment_id = 0
        self.last_persisted_write_seq: int | None = None
        self._max_ingested_write_seq: int | None = None
        self._closed = False

    @classmethod
    def create(
        cls,
        data_dir: str | Path,
        config: StoreConfig | None = None,
        reset: bool = True,
    ) -> "DocumentStore":
        store = cls(data_dir, config)
        store.data_dir.mkdir(parents=True, exist_ok=True)
        if reset:
            store._remove_owned_files()
        store.save_state()
        return store

    @property
    def state_path(self) -> Path:
        return self.data_dir / self.config.state_filename

    def _remove_owned_files(self) -> None:
        pattern = f"{self.config.segment_prefix}-?????.jsonl"
        for item in self.data_dir.glob(pattern):
            item.unlink()
        if self.state_path.exists():
            self.state_path.unlink()

    def progress_snapshot(self) -> dict[str, Any]:
        return {
            "segments": len(self.segments),
            "persisted_records": sum(len(segment.records) for segment in self.segments),
            "persisted_bytes": sum(segment.size_bytes for segment in self.segments),
            "last_persisted_write_seq": self.last_persisted_write_seq,
            "pending_records": len(self.pending),
            "pending_keys": sorted(self.pending_keys),
        }

    def _adjudicate(self, record: WriteRecord) -> dict[str, Any]:
        current = self.index.get(record.doc_key)
        if current is None:
            record.visible = True
            record.visibility_reason = "first_or_only_version"
            self.index[record.doc_key] = record
            return {
                "action": "inserted",
                "basis": "first_or_only_version",
                "doc_key": record.doc_key,
            }

        if record.document_version > current.document_version:
            current.visible = False
            current.visibility_reason = "overwritten_by_higher_version"
            record.visible = True
            record.visibility_reason = "higher_document_version"
            self.index[record.doc_key] = record
            return {
                "action": "replaced",
                "basis": "higher_document_version",
                "doc_key": record.doc_key,
                "overwritten_version": current.document_version,
                "replacement_version": record.document_version,
            }

        if record.document_version == current.document_version:
            if record.content_digest == current.content_digest:
                record.visible = False
                record.visibility_reason = "duplicate_same_version_same_digest"
                return {
                    "action": "duplicate_ignored",
                    "basis": "same_version_and_same_content_digest",
                    "doc_key": record.doc_key,
                    "retained_write_seq": current.write_seq,
                }
            record.visible = False
            record.visibility_reason = "conflict_same_version_different_digest"
            return {
                "action": "conflict_rejected",
                "basis": "same_version_different_digest_lower_write_seq_retained",
                "doc_key": record.doc_key,
                "retained_write_seq": current.write_seq,
                "rejected_write_seq": record.write_seq,
            }

        record.visible = False
        record.visibility_reason = "version_regression_rejected"
        return {
            "action": "version_regression_rejected",
            "basis": "document_version_regressed",
            "doc_key": record.doc_key,
        }

    def write(
        self,
        record: WriteRecord,
        *,
        origin: str = "write",
        auto_flush: bool = True,
    ) -> dict[str, Any]:
        if (
            self._max_ingested_write_seq is not None
            and record.write_seq <= self._max_ingested_write_seq
        ):
            raise ValueError(
                "write_seq must be strictly greater than every ingested write"
            )
        record.origin = origin
        decision = self._adjudicate(record)
        self._max_ingested_write_seq = record.write_seq
        self.pending.append(record)
        self.pending_keys.add(record.doc_key)
        self.all_writes.append(record)
        if auto_flush and len(self.pending) >= self.config.flush_threshold:
            self.flush(reason="threshold_reached")
        return decision

    def flush(self, reason: str = "manual") -> dict[str, Any] | None:
        if not self.pending:
            self.save_state()
            return None

        before = self.progress_snapshot()
        before_keys = set(self.pending_keys)
        frozen = list(self.pending)
        frozen_keys = sorted(before_keys)
        self.pending = []
        self.pending_keys = set()

        created_segments: list[int] = []
        current_meta: SegmentMeta | None = None
        handle = None
        current_size = 0

        def open_segment() -> None:
            nonlocal current_meta, handle, current_size
            segment_id = self.next_segment_id
            self.next_segment_id += 1
            filename = _segment_filename(self.config.segment_prefix, segment_id)
            path = self.data_dir / filename
            handle = path.open("xb")
            current_meta = SegmentMeta(
                segment_id=segment_id,
                filename=filename,
                size_bytes=0,
                digest="",
                records=[],
            )
            current_size = 0
            created_segments.append(segment_id)

        def close_segment() -> None:
            nonlocal current_meta, handle, current_size
            if current_meta is None or handle is None:
                return
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            path = self.data_dir / current_meta.filename
            current_meta.size_bytes = current_size
            current_meta.digest = _hash_file(path)
            self.segments.append(current_meta)
            current_meta = None
            handle = None
            current_size = 0

        try:
            for record in frozen:
                if current_meta is None:
                    open_segment()
                assert current_meta is not None and handle is not None
                candidate_offset = current_size
                payload = self._segment_line(
                    record,
                    segment_id=current_meta.segment_id,
                    offset=candidate_offset,
                )
                if (
                    current_size > 0
                    and current_size + len(payload) > self.config.segment_size_limit
                ):
                    close_segment()
                    open_segment()
                    assert current_meta is not None
                    candidate_offset = 0
                    payload = self._segment_line(
                        record,
                        segment_id=current_meta.segment_id,
                        offset=candidate_offset,
                    )
                assert current_meta is not None and handle is not None
                handle.write(payload)
                record.segment_id = current_meta.segment_id
                record.segment_filename = current_meta.filename
                record.offset = candidate_offset
                record.byte_length = len(payload)
                current_meta.records.append(record)
                current_size += len(payload)
            close_segment()
        except Exception:
            if handle is not None:
                handle.close()
            raise

        if frozen:
            self.last_persisted_write_seq = max(
                record.write_seq for record in frozen
            )
        self.next_segment_id = max(
            [self.next_segment_id]
            + [segment.segment_id + 1 for segment in self.segments]
        )

        after = self.progress_snapshot()
        after_keys = set(self.pending_keys)
        event = {
            "flush_index": len(self.flush_events),
            "reason": reason,
            "frozen_record_count": len(frozen),
            "frozen_write_sequences": [record.write_seq for record in frozen],
            "frozen_document_keys": sorted(set(record.doc_key for record in frozen)),
            "created_segment_ids": created_segments,
            "before": before,
            "after": after,
            "unflushed_keys_before": sorted(before_keys),
            "unflushed_keys_after": sorted(after_keys),
            "unflushed_keys_difference": {
                "removed": sorted(before_keys - after_keys),
                "remaining": sorted(after_keys),
                "added": sorted(after_keys - before_keys),
            },
        }
        self.flush_events.append(event)
        self.save_state()
        return event

    def _segment_line(
        self, record: WriteRecord, *, segment_id: int, offset: int
    ) -> bytes:
        payload = {
            "segment_id": segment_id,
            "offset": offset,
            "write_seq": record.write_seq,
            "doc_key": record.doc_key,
            "document_version": record.document_version,
            "content": record.content,
            "content_digest": record.content_digest,
        }
        return canonical_json_bytes(payload) + b"\n"

    def _resolution(self) -> dict[str, Any]:
        resolution = resolve_records(self.all_writes)
        self.index = resolution["visible"]
        return resolution

    def visible_documents(self) -> dict[str, dict[str, Any]]:
        resolution = self._resolution()
        return resolution["visible_documents"]

    def persisted_offsets(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for segment in self.segments:
            for record in segment.records:
                result.append(
                    {
                        "doc_key": record.doc_key,
                        "write_seq": record.write_seq,
                        "segment_id": record.segment_id,
                        "offset": record.offset,
                        "content_digest": record.content_digest,
                        "origin": record.origin,
                    }
                )
        return result

    def state_dict(self) -> dict[str, Any]:
        resolution = self._resolution()
        return {
            "state_version": STATE_VERSION,
            "store_format": STORE_FORMAT,
            "config": self.config.as_dict(),
            "next_segment_id": self.next_segment_id,
            "segments": [segment.state_dict() for segment in self.segments],
            "persisted_progress": self.progress_snapshot(),
            "unflushed_keys": sorted(self.pending_keys),
            "persisted_offsets": self.persisted_offsets(),
            "visible_documents": resolution["visible_documents"],
            "last_persisted_write_seq": self.last_persisted_write_seq,
        }

    def save_state(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        value = self.state_dict()
        target = self.state_path
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, target)

    def manifest_dict(self) -> dict[str, Any]:
        resolution = self._resolution()
        all_content_digests_match = True
        for segment in self.segments:
            for record in segment.records:
                actual = compute_content_digest(
                    record.doc_key, record.document_version, record.content
                )
                if actual != record.content_digest:
                    all_content_digests_match = False
        return {
            "manifest_version": 1,
            "store_format": STORE_FORMAT,
            "config": self.config.as_dict(),
            "segments": [segment.manifest_dict(include_content=True) for segment in self.segments],
            "visible_documents": resolution["visible_documents"],
            "persisted_progress": self.progress_snapshot(),
            "unflushed_keys": sorted(self.pending_keys),
            "all_document_digests_match": all_content_digests_match,
        }

    def version_resolution_report(self) -> dict[str, Any]:
        resolution = self._resolution()
        report = dict(resolution)
        report.pop("visible", None)
        report["visible_documents"] = resolution["visible_documents"]
        return report


def _load_state(
    data_dir: str | Path, config: StoreConfig
) -> tuple[dict[str, Any] | None, list[str]]:
    path = Path(data_dir) / config.state_filename
    if not path.exists():
        return None, []
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, [f"cannot read state file: {exc}"]
    if not isinstance(value, dict):
        return None, ["state file must contain a JSON object"]
    return value, []


def _expected_state_segments(state: dict[str, Any] | None) -> dict[int, dict[str, Any]]:
    if not state:
        return {}
    result: dict[int, dict[str, Any]] = {}
    for value in state.get("segments", []):
        if isinstance(value, dict) and "segment_id" in value:
            result[int(value["segment_id"])] = value
    return result


def _state_digest_mismatches(
    state: dict[str, Any] | None,
    scanned: list[SegmentMeta],
) -> list[dict[str, Any]]:
    expected = _expected_state_segments(state)
    mismatches: list[dict[str, Any]] = []
    actual_ids = {segment.segment_id for segment in scanned}
    for segment_id, value in sorted(expected.items()):
        if segment_id not in actual_ids:
            mismatches.append(
                {
                    "segment_id": segment_id,
                    "expected_digest": value.get("digest"),
                    "actual_digest": None,
                    "reason": "segment_file_missing",
                }
            )
            continue
        segment = next(item for item in scanned if item.segment_id == segment_id)
        if segment.digest != value.get("digest"):
            mismatches.append(
                {
                    "segment_id": segment_id,
                    "expected_digest": value.get("digest"),
                    "actual_digest": segment.digest,
                    "reason": "segment_file_digest_mismatch",
                }
            )
    for segment in scanned:
        if segment.segment_id not in expected:
            mismatches.append(
                {
                    "segment_id": segment.segment_id,
                    "expected_digest": None,
                    "actual_digest": segment.digest,
                    "reason": "segment_not_in_state_manifest",
                }
            )
    return mismatches


def recover_store(
    data_dir: str | Path,
    config: StoreConfig | None = None,
    *,
    crash_write_seq: int | None = None,
    replay_writes: Iterable[WriteRecord] | None = None,
) -> tuple[DocumentStore, dict[str, Any]]:
    """Recover by scanning segments, then replay post-crash unpersisted writes.

    Recovery never trusts cached offsets while building the physical index.  If
    ``replay_writes`` is supplied, only writes whose sequence is greater than
    ``crash_write_seq`` and whose sequence is absent from the scanned segments
    are appended.  Rebuilt and replayed actions are reported separately.
    """

    config = config or StoreConfig()
    data_dir_path = Path(data_dir)
    state, state_errors = _load_state(data_dir_path, config)
    scanned, scan_errors = scan_directory(data_dir_path)
    state_mismatches = _state_digest_mismatches(state, scanned)

    store = DocumentStore(data_dir_path, config)
    store.segments = scanned
    store.next_segment_id = (
        max((segment.segment_id + 1 for segment in scanned), default=0)
    )
    store.all_writes = [
        record for segment in scanned for record in segment.records
    ]
    store._max_ingested_write_seq = crash_write_seq
    physical_resolution = store._resolution()
    store.last_persisted_write_seq = max(
        (record.write_seq for record in store.all_writes), default=None
    )

    rebuild_actions = [
        {
            "action": "index_rebuilt_from_segment",
            "source": "segment_rebuild",
            "doc_key": record.doc_key,
            "write_seq": record.write_seq,
            "document_version": record.document_version,
            "segment_id": record.segment_id,
            "offset": record.offset,
            "content_digest": record.content_digest,
        }
        for segment in scanned
        for record in segment.records
    ]
    persisted_write_seqs = {record.write_seq for record in store.all_writes}

    replay_actions: list[dict[str, Any]] = []
    skipped_not_above_crash: list[int] = []
    skipped_already_persisted: list[int] = []
    replay_candidates = list(replay_writes or [])
    for record in replay_candidates:
        if crash_write_seq is None or record.write_seq <= crash_write_seq:
            skipped_not_above_crash.append(record.write_seq)
            continue
        if record.write_seq in persisted_write_seqs:
            skipped_already_persisted.append(record.write_seq)
            continue
        decision = store.write(record, origin="replay", auto_flush=True)
        replay_actions.append(
            {
                "action": "replayed_after_crash",
                "source": "replay",
                "doc_key": record.doc_key,
                "write_seq": record.write_seq,
                "document_version": record.document_version,
                "decision": decision,
            }
        )
        persisted_write_seqs.add(record.write_seq)

    if store.pending:
        store.flush(reason="recovery_replay_final")
    else:
        store.save_state()

    final_resolution = store._resolution()
    report = {
        "crash_write_seq": crash_write_seq,
        "state_version": state.get("state_version") if state else None,
        "state_read_errors": state_errors,
        "segments_scanned": [segment.segment_id for segment in scanned],
        "segment_scan_errors": scan_errors,
        "state_digest_mismatches": state_mismatches,
        "before_replay_progress": {
            "segments": len(scanned),
            "records": len(store.all_writes) - len(replay_actions),
            "visible_documents": physical_resolution["visible_document_count"],
        },
        "recovery_actions": rebuild_actions + replay_actions,
        "recovered_action_summary": {
            "segment_rebuild_actions": len(rebuild_actions),
            "segment_rebuild_document_keys": sorted(
                {action["doc_key"] for action in rebuild_actions}
            ),
            "replay_actions": len(replay_actions),
            "replay_document_keys": sorted(
                {action["doc_key"] for action in replay_actions}
            ),
        },
        "replay_filter": {
            "not_above_crash_sequence": skipped_not_above_crash,
            "already_persisted": skipped_already_persisted,
        },
        "recovery_final_progress": store.progress_snapshot(),
        "recovered_visible_documents": final_resolution["visible_documents"],
        "recovery_flush_events": store.flush_events,
    }
    return store, report


def _cached_segment_is_usable(
    state_value: dict[str, Any],
) -> tuple[bool, list[dict[str, Any]]]:
    problems: list[dict[str, Any]] = []
    try:
        meta = _segment_from_state(state_value)
    except (KeyError, TypeError, ValueError) as exc:
        return False, [
            {
                "code": "invalid_cached_segment_manifest",
                "segment_id": state_value.get("segment_id"),
                "message": str(exc),
            }
        ]
    if int(state_value.get("record_count", len(meta.records))) != len(meta.records):
        problems.append(
            {
                "code": "cached_record_count_mismatch",
                "segment_id": meta.segment_id,
                "manifest_count": state_value.get("record_count"),
                "cached_count": len(meta.records),
            }
        )
    for record in meta.records:
        actual_digest = compute_content_digest(
            record.doc_key, record.document_version, record.content
        )
        if actual_digest != record.content_digest:
            problems.append(
                {
                    "code": "cached_record_digest_mismatch",
                    "segment_id": meta.segment_id,
                    "doc_key": record.doc_key,
                    "write_seq": record.write_seq,
                    "expected": record.content_digest,
                    "actual": actual_digest,
                }
            )
    return not problems, problems


def restart_store(
    data_dir: str | Path,
    config: StoreConfig | None = None,
) -> tuple[DocumentStore, dict[str, Any]]:
    """Restart from the state manifest and verify every segment file digest.

    A segment whose file digest differs from the manifest is re-scanned in full;
    none of its cached record locations or metadata are reused.  Digests that
    match allow the cached manifest to seed the rebuilt index.
    """

    config = config or StoreConfig()
    data_dir_path = Path(data_dir)
    state, state_errors = _load_state(data_dir_path, config)
    expected = _expected_state_segments(state)
    actual_files = sorted(
        item
        for item in data_dir_path.iterdir()
        if SEGMENT_RE.match(item.name)
    ) if data_dir_path.exists() else []

    used_segments: list[SegmentMeta] = []
    recomputed_segment_ids: list[int] = []
    reused_segment_ids: list[int] = []
    mismatches: list[dict[str, Any]] = []
    rescan_errors: list[dict[str, Any]] = []
    cached_problems: list[dict[str, Any]] = []

    actual_by_id: dict[int, Path] = {}
    for item in actual_files:
        actual_by_id[int(SEGMENT_RE.match(item.name).group("segment_id"))] = item

    for segment_id, state_value in sorted(expected.items()):
        path = actual_by_id.get(segment_id)
        expected_filename = state_value.get("filename")
        if path is None:
            mismatches.append(
                {
                    "segment_id": segment_id,
                    "expected_digest": state_value.get("digest"),
                    "actual_digest": None,
                    "expected_filename": expected_filename,
                    "reason": "segment_file_missing",
                    "recomputation": "not_possible_missing_file",
                }
            )
            continue

        actual_digest = _hash_file(path)
        expected_digest = state_value.get("digest")
        if actual_digest != expected_digest:
            mismatches.append(
                {
                    "segment_id": segment_id,
                    "expected_digest": expected_digest,
                    "actual_digest": actual_digest,
                    "reason": "segment_file_digest_mismatch",
                    "recomputation": "full_segment_rescan",
                }
            )

        usable, problems = _cached_segment_is_usable(state_value)
        cached_problems.extend(problems)
        if actual_digest == expected_digest and usable:
            used_segments.append(_segment_from_state(state_value))
            reused_segment_ids.append(segment_id)
        else:
            scanned, errors = scan_segment_file(path, expected_segment_id=segment_id)
            used_segments.append(scanned)
            recomputed_segment_ids.append(segment_id)
            rescan_errors.extend(errors)

    for segment_id, path in sorted(actual_by_id.items()):
        if segment_id in expected:
            continue
        mismatches.append(
            {
                "segment_id": segment_id,
                "expected_digest": None,
                "actual_digest": _hash_file(path),
                "reason": "segment_not_in_state_manifest",
                "recomputation": "full_segment_rescan",
            }
        )
        scanned, errors = scan_segment_file(path, expected_segment_id=segment_id)
        used_segments.append(scanned)
        recomputed_segment_ids.append(segment_id)
        rescan_errors.extend(errors)

    used_segments.sort(key=lambda item: item.segment_id)
    store = DocumentStore(data_dir_path, config)
    store.segments = used_segments
    store.all_writes = [
        record for segment in used_segments for record in segment.records
    ]
    store.next_segment_id = (
        max((segment.segment_id + 1 for segment in used_segments), default=0)
    )
    store._max_ingested_write_seq = max(
        (record.write_seq for record in store.all_writes), default=None
    )
    store.last_persisted_write_seq = store._max_ingested_write_seq
    resolution = store._resolution()
    store.save_state()

    report = {
        "state_version_before_repair": state.get("state_version") if state else None,
        "state_version_after_repair": STATE_VERSION,
        "store_format": state.get("store_format") if state else None,
        "state_file": str(data_dir_path / config.state_filename),
        "state_read_errors": state_errors,
        "digest_mismatches": mismatches,
        "cached_manifest_problems": cached_problems,
        "recomputation_policy": (
            "digest mismatch triggers a full rescan of the entire segment; "
            "cached record offsets and metadata for that segment are not reused"
        ),
        "recomputed_segment_ids": sorted(set(recomputed_segment_ids)),
        "reused_segment_ids": sorted(set(reused_segment_ids)),
        "rescan_errors": rescan_errors,
        "rebuilt_index_visible_document_count": resolution["visible_document_count"],
        "rebuilt_index_visible_documents": resolution["visible_documents"],
        "repaired_progress": store.progress_snapshot(),
    }
    return store, report
