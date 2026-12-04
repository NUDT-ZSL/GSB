from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import ChromatogramBatch, PersistedBatch, canonical_json_bytes


FRAME_MAGIC = b"CHR1"
FRAME_HEADER = struct.Struct(">4sII")
MAX_RECORD_BYTES = 4 * 1024 * 1024
SEGMENT_PATTERN = re.compile(r"^segment-(\d{6,})\.chr$")


def segment_path(directory: Path, segment_id: int) -> Path:
    return directory / f"segment-{segment_id:06d}.chr"


def encode_record(sequence: int, batch: ChromatogramBatch) -> bytes:
    record = {"sequence": sequence, "batch": batch.to_dict()}
    payload = canonical_json_bytes(record)
    if len(payload) > MAX_RECORD_BYTES:
        raise ValueError("record payload exceeds MAX_RECORD_BYTES")
    checksum = zlib.crc32(payload) & 0xFFFFFFFF
    return FRAME_HEADER.pack(FRAME_MAGIC, len(payload), checksum) + payload


@dataclass(frozen=True, slots=True)
class DecodedRecord:
    sequence: int
    batch: ChromatogramBatch
    offset: int
    record_bytes: int


@dataclass(frozen=True, slots=True)
class SegmentReadResult:
    segment_id: int
    path: Path
    records: list[DecodedRecord]
    valid_size: int
    physical_size: int
    digest: str
    invalid_tail: bool


def decode_segment_bytes(segment_id: int, path: Path, data: bytes) -> SegmentReadResult:
    records: list[DecodedRecord] = []
    offset = 0
    invalid_tail = False
    total = len(data)

    while offset < total:
        if total - offset < FRAME_HEADER.size:
            invalid_tail = True
            break
        magic, payload_length, expected_crc = FRAME_HEADER.unpack_from(data, offset)
        start = offset + FRAME_HEADER.size
        end = start + payload_length
        if magic != FRAME_MAGIC or payload_length == 0 or payload_length > MAX_RECORD_BYTES:
            invalid_tail = True
            break
        if end > total:
            invalid_tail = True
            break

        payload = data[start:end]
        actual_crc = zlib.crc32(payload) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            invalid_tail = True
            break

        try:
            decoded = json.loads(payload.decode("utf-8"))
            sequence = int(decoded["sequence"])
            batch = ChromatogramBatch.from_mapping(decoded["batch"])
        except (UnicodeDecodeError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            invalid_tail = True
            break
        if sequence <= 0:
            invalid_tail = True
            break

        records.append(
            DecodedRecord(
                sequence=sequence,
                batch=batch,
                offset=offset,
                record_bytes=end - offset,
            )
        )
        offset = end

    remaining = total - offset
    digest = hashlib.sha256(data).hexdigest()
    return SegmentReadResult(
        segment_id=segment_id,
        path=path,
        records=records,
        valid_size=offset,
        physical_size=total,
        digest=digest,
        invalid_tail=invalid_tail and remaining > 0,
    )


def read_segment_file(path: Path, segment_id: int) -> SegmentReadResult:
    data = path.read_bytes()
    return decode_segment_bytes(segment_id, path, data)


def list_segment_files(directory: Path) -> list[tuple[int, Path]]:
    if not directory.exists():
        return []
    result: list[tuple[int, Path]] = []
    for path in directory.iterdir():
        match = SEGMENT_PATTERN.match(path.name)
        if match and path.is_file():
            result.append((int(match.group(1)), path))
    result.sort(key=lambda item: item[0])
    return result


def truncate_segment(path: Path, valid_size: int) -> None:
    with path.open("r+b", buffering=0) as handle:
        handle.truncate(valid_size)
        handle.flush()
        os.fsync(handle.fileno())
    fsync_directory(path.parent)


def append_and_sync(path: Path, data: bytes) -> None:
    with path.open("ab", buffering=0) as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def fsync_directory(directory: Path) -> None:
    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        fsync_directory(path.parent)
    finally:
        if temporary.exists():
            temporary.unlink()


def atomic_write_json(path: Path, value: Any) -> None:
    atomic_write_bytes(path, canonical_json_bytes(value) + b"\n")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def receipt_file_name(batch_id: str) -> str:
    encoded = hashlib.sha256(batch_id.encode("utf-8")).hexdigest()[:24]
    return f"receipt-{encoded}.json"


def write_receipt(directory: Path, receipt: dict[str, Any]) -> Path:
    path = directory / receipt_file_name(str(receipt["batch_id"]))
    atomic_write_json(path, receipt)
    return path


def load_receipts(directory: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not directory.exists():
        return [], []
    receipts: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for path in sorted(directory.glob("receipt-*.json")):
        try:
            value = read_json(path)
            required = {"batch_id", "digest", "completed_at"}
            if not isinstance(value, dict) or not required.issubset(value):
                raise ValueError("receipt is missing required fields")
            if re.fullmatch(r"[0-9a-f]{64}", str(value["digest"]).lower()) is None:
                raise ValueError("receipt digest is not SHA-256")
            receipts.append(value)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            errors.append({"file": path.name, "error": str(exc)})
    receipts.sort(key=lambda item: (str(item["batch_id"]), str(item.get("completed_at", ""))))
    return receipts, errors


def rebuild_batch_records(
    segments: list[SegmentReadResult],
) -> tuple[list[PersistedBatch], list[dict[str, Any]]]:
    records: list[PersistedBatch] = []
    diagnostics: list[dict[str, Any]] = []
    seen_batch_ids: set[str] = set()

    for segment in segments:
        for decoded in segment.records:
            if decoded.batch.batch_id in seen_batch_ids:
                diagnostics.append(
                    {
                        "kind": "duplicate_batch_record",
                        "batch_id": decoded.batch.batch_id,
                        "segment_id": segment.segment_id,
                        "offset": decoded.offset,
                    }
                )
                continue
            seen_batch_ids.add(decoded.batch.batch_id)
            records.append(
                PersistedBatch(
                    sequence=decoded.sequence,
                    segment_id=segment.segment_id,
                    offset=decoded.offset,
                    record_bytes=decoded.record_bytes,
                    batch=decoded.batch,
                )
            )

    records.sort(key=lambda item: item.sequence)
    duplicate_sequences = _duplicate_sequences(records)
    if duplicate_sequences:
        diagnostics.append(
            {
                "kind": "duplicate_sequence",
                "sequences": sorted(duplicate_sequences),
            }
        )
    return records, diagnostics


def _duplicate_sequences(records: list[PersistedBatch]) -> set[int]:
    seen: set[int] = set()
    duplicates: set[int] = set()
    for record in records:
        if record.sequence in seen:
            duplicates.add(record.sequence)
        seen.add(record.sequence)
    return duplicates

