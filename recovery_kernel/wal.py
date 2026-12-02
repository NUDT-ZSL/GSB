from __future__ import annotations

import hashlib
import json
import os
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


SEGMENT_MAGIC = b"LABWAL1\0"
SEGMENT_VERSION = 1
SEGMENT_HEADER_SIZE = 88
SEGMENT_HEADER_PREFIX = struct.Struct("<8sHHIIQQ20s")
SEGMENT_HEADER = struct.Struct("<8sHHIIQQ20s32s")
RECORD_MAGIC = b"REC1"
RECORD_HEADER_SIZE = 70
RECORD_HEADER_PREFIX = struct.Struct("<4sIIBBQqII")
RECORD_HEADER = struct.Struct("<4sIIBBQqII32s")
MAX_RECORD_SIZE = 1024 * 1024

RECORD_BEGIN = 1
RECORD_COMMIT = 2
RECORD_ROLLBACK = 3
RECORD_PAGE = 4
RECORD_TYPES = {
    RECORD_BEGIN: "begin",
    RECORD_COMMIT: "commit",
    RECORD_ROLLBACK: "rollback",
    RECORD_PAGE: "page",
}


@dataclass(frozen=True)
class WalRecord:
    record_type: int
    txn_id: int
    logical_time: int
    page_no: int
    page_size: int
    flags: int
    payload: bytes
    segment_id: int
    offset: int
    record_index: int

    @property
    def type_name(self) -> str:
        return RECORD_TYPES.get(self.record_type, f"unknown-{self.record_type}")

    def metadata(self) -> dict[str, Any]:
        if self.record_type == RECORD_PAGE or not self.payload:
            return {}
        try:
            value = json.loads(self.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return value if isinstance(value, dict) else {}

    def index_entry(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "segment_file": f"segment-{self.segment_id:04d}.wal",
            "offset": self.offset,
            "record_index": self.record_index,
            "record_type": self.type_name,
            "txn_id": self.txn_id,
            "logical_time": self.logical_time,
            "page_no": self.page_no if self.record_type == RECORD_PAGE else None,
            "page_size": self.page_size if self.record_type == RECORD_PAGE else None,
            "payload_length": len(self.payload),
        }


@dataclass
class SegmentInfo:
    path: Path
    segment_id: int
    file_size: int
    usable: bool
    errors: list[str] = field(default_factory=list)
    records: list[WalRecord] = field(default_factory=list)
    header_record_count: int = 0
    declared_payload_length: int = 0

    def unusable_entry(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "segment_file": self.path.name,
            "path": self.path.name,
            "file_size": self.file_size,
            "usable": self.usable,
            "errors": list(self.errors),
        }


@dataclass
class WalCatalog:
    segments: list[SegmentInfo]
    timeline: list[WalRecord]
    unusable_segments: list[SegmentInfo]

    @property
    def usable_segments(self) -> list[SegmentInfo]:
        return [segment for segment in self.segments if segment.usable]

    def timeline_document(self) -> dict[str, Any]:
        return {
            "record_count": len(self.timeline),
            "segments": [
                {
                    "segment_id": segment.segment_id,
                    "segment_file": segment.path.name,
                    "usable": segment.usable,
                    "record_count": len(segment.records),
                    "errors": list(segment.errors),
                }
                for segment in self.segments
            ],
            "unusable_segments": [
                segment.unusable_entry() for segment in self.unusable_segments
            ],
            "timeline": [record.index_entry() for record in self.timeline],
        }


def encode_record(
    *,
    record_type: int,
    txn_id: int,
    logical_time: int,
    payload: bytes = b"",
    page_no: int = 0,
    page_size: int = 0,
    flags: int = 0,
) -> bytes:
    if record_type not in RECORD_TYPES:
        raise ValueError(f"unknown record type {record_type}")
    record_length = RECORD_HEADER_SIZE + len(payload)
    prefix = RECORD_HEADER_PREFIX.pack(
        RECORD_MAGIC,
        record_length,
        len(payload),
        record_type,
        flags,
        txn_id,
        logical_time,
        page_no,
        page_size,
    )
    checksum = hashlib.sha256(prefix + payload).digest()
    return prefix + checksum + payload


def begin_record(txn_id: int, logical_time: int, label: str) -> bytes:
    payload = json.dumps(
        {"label": label}, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return encode_record(
        record_type=RECORD_BEGIN,
        txn_id=txn_id,
        logical_time=logical_time,
        payload=payload,
    )


def commit_record(txn_id: int, logical_time: int, page_records: int) -> bytes:
    payload = json.dumps(
        {"page_records": page_records}, separators=(",", ":")
    ).encode("utf-8")
    return encode_record(
        record_type=RECORD_COMMIT,
        txn_id=txn_id,
        logical_time=logical_time,
        payload=payload,
    )


def rollback_record(txn_id: int, logical_time: int, reason: str) -> bytes:
    payload = json.dumps({"reason": reason}, separators=(",", ":")).encode("utf-8")
    return encode_record(
        record_type=RECORD_ROLLBACK,
        txn_id=txn_id,
        logical_time=logical_time,
        payload=payload,
    )


def page_record(
    txn_id: int,
    logical_time: int,
    page_no: int,
    page_size: int,
    image: bytes,
) -> bytes:
    if len(image) != page_size:
        raise ValueError("page image length does not match page size")
    return encode_record(
        record_type=RECORD_PAGE,
        txn_id=txn_id,
        logical_time=logical_time,
        page_no=page_no,
        page_size=page_size,
        payload=image,
    )


class SegmentWriter:
    def __init__(self, segment_id: int, created_epoch: int) -> None:
        self.segment_id = segment_id
        self.created_epoch = created_epoch
        self.records: list[bytes] = []

    def add(self, encoded_record: bytes) -> None:
        self.records.append(encoded_record)

    def write(self, path: str | os.PathLike[str]) -> None:
        payload = b"".join(self.records)
        prefix = SEGMENT_HEADER_PREFIX.pack(
            SEGMENT_MAGIC,
            SEGMENT_VERSION,
            SEGMENT_HEADER_SIZE,
            self.segment_id,
            len(self.records),
            len(payload),
            self.created_epoch,
            b"\0" * 20,
        )
        checksum = hashlib.sha256(prefix).digest()
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("wb") as handle:
            handle.write(prefix)
            handle.write(checksum)
            handle.write(payload)


def write_segments(
    records: Iterable[bytes],
    output_dir: str | os.PathLike[str],
    records_per_segment: int,
    created_epoch: int,
) -> list[int]:
    encoded = list(records)
    if records_per_segment < 1:
        raise ValueError("records_per_segment must be positive")
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    segment_ids: list[int] = []
    for index, start in enumerate(range(0, len(encoded), records_per_segment), start=1):
        writer = SegmentWriter(index, created_epoch)
        for record in encoded[start : start + records_per_segment]:
            writer.add(record)
        writer.write(output / f"segment-{index:04d}.wal")
        segment_ids.append(index)
    return segment_ids


def _segment_id_from_name(path: Path) -> int | None:
    match = re.fullmatch(r"segment-(\d+)\.wal", path.name)
    return int(match.group(1)) if match else None


def parse_segment(
    path: str | os.PathLike[str],
    *,
    expected_segment_id: int | None,
    base_page_size: int,
    page_limit: int,
) -> SegmentInfo:
    segment_path = Path(path)
    try:
        data = segment_path.read_bytes()
    except OSError as exc:
        return SegmentInfo(
            path=segment_path,
            segment_id=expected_segment_id or 0,
            file_size=0,
            usable=False,
            errors=[f"unreadable: {exc}"],
        )

    file_size = len(data)
    if file_size < SEGMENT_HEADER_SIZE:
        return SegmentInfo(
            path=segment_path,
            segment_id=expected_segment_id or 0,
            file_size=file_size,
            usable=False,
            errors=[f"truncated_header: {file_size} < {SEGMENT_HEADER_SIZE}"],
        )

    prefix = data[: SEGMENT_HEADER_PREFIX.size]
    stored_header_checksum = data[
        SEGMENT_HEADER_PREFIX.size : SEGMENT_HEADER_SIZE
    ]
    (
        magic,
        version,
        header_size,
        header_segment_id,
        record_count,
        payload_length,
        _created_epoch,
        _reserved,
    ) = SEGMENT_HEADER_PREFIX.unpack(prefix)

    info = SegmentInfo(
        path=segment_path,
        segment_id=expected_segment_id or header_segment_id,
        file_size=file_size,
        usable=True,
        header_record_count=record_count,
        declared_payload_length=payload_length,
    )

    if magic != SEGMENT_MAGIC:
        info.usable = False
        info.errors.append("bad_segment_magic")
    if version != SEGMENT_VERSION:
        info.usable = False
        info.errors.append(f"unsupported_version: {version}")
    if header_size != SEGMENT_HEADER_SIZE:
        info.usable = False
        info.errors.append(f"bad_header_size: {header_size}")
    if expected_segment_id is not None and header_segment_id != expected_segment_id:
        info.usable = False
        info.errors.append(
            f"segment_id_mismatch: filename={expected_segment_id} header={header_segment_id}"
        )
    if hashlib.sha256(prefix).digest() != stored_header_checksum:
        info.usable = False
        info.errors.append("header_checksum_mismatch")

    expected_size = SEGMENT_HEADER_SIZE + payload_length
    if file_size < expected_size:
        info.usable = False
        info.errors.append(
            f"truncated_payload: file={file_size} declared={expected_size}"
        )
    elif file_size > expected_size:
        info.usable = False
        info.errors.append(
            f"length_mismatch: file={file_size} declared={expected_size}"
        )

    if not info.usable:
        return info

    offset = 0
    payload_end = SEGMENT_HEADER_SIZE + payload_length
    while offset < payload_length:
        absolute = SEGMENT_HEADER_SIZE + offset
        if payload_end - absolute < RECORD_HEADER_SIZE:
            info.usable = False
            info.errors.append(f"truncated_record_header at payload offset {offset}")
            break
        header = data[absolute : absolute + RECORD_HEADER_SIZE]
        (
            record_magic,
            record_length,
            record_payload_length,
            record_type,
            flags,
            txn_id,
            logical_time,
            page_no,
            page_size,
            stored_record_checksum,
        ) = RECORD_HEADER.unpack(header)
        if record_magic != RECORD_MAGIC:
            info.usable = False
            info.errors.append(f"bad_record_magic at payload offset {offset}")
            break
        if record_type not in RECORD_TYPES:
            info.usable = False
            info.errors.append(
                f"unknown_record_type {record_type} at payload offset {offset}"
            )
            break
        if record_length < RECORD_HEADER_SIZE or record_length > MAX_RECORD_SIZE:
            info.usable = False
            info.errors.append(
                f"bad_record_length {record_length} at payload offset {offset}"
            )
            break
        if record_payload_length != record_length - RECORD_HEADER_SIZE:
            info.usable = False
            info.errors.append(
                f"record_length_fields_disagree at payload offset {offset}"
            )
            break
        if offset + record_length > payload_length:
            info.usable = False
            info.errors.append(
                f"truncated_record at payload offset {offset}: "
                f"{record_length} exceeds remaining {payload_length - offset}"
            )
            break
        record_payload = data[
            absolute + RECORD_HEADER_SIZE : absolute + record_length
        ]
        checksum_input = header[: RECORD_HEADER_PREFIX.size] + record_payload
        if hashlib.sha256(checksum_input).digest() != stored_record_checksum:
            info.usable = False
            info.errors.append(
                f"record_checksum_mismatch at payload offset {offset}"
            )
            break
        if record_type == RECORD_PAGE:
            if page_no < 1 or page_no > page_limit:
                info.usable = False
                info.errors.append(
                    f"page_out_of_range page={page_no} limit={page_limit}"
                )
                break
            if page_size != base_page_size:
                info.usable = False
                info.errors.append(
                    f"page_size_mismatch page={page_no} "
                    f"size={page_size} expected={base_page_size}"
                )
                break
            if len(record_payload) != page_size:
                info.usable = False
                info.errors.append(
                    f"page_payload_length_mismatch page={page_no} "
                    f"payload={len(record_payload)} page_size={page_size}"
                )
                break
        elif len(record_payload) > 0:
            try:
                decoded = json.loads(record_payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                info.usable = False
                info.errors.append(
                    f"bad_metadata_payload at payload offset {offset}"
                )
                break
            if not isinstance(decoded, dict):
                info.usable = False
                info.errors.append(
                    f"metadata_payload_not_object at payload offset {offset}"
                )
                break
        info.records.append(
            WalRecord(
                record_type=record_type,
                txn_id=txn_id,
                logical_time=logical_time,
                page_no=page_no,
                page_size=page_size,
                flags=flags,
                payload=record_payload,
                segment_id=info.segment_id,
                offset=offset,
                record_index=len(info.records),
            )
        )
        offset += record_length

    if info.usable:
        if offset != payload_length:
            info.usable = False
            info.errors.append(
                f"trailing_payload: parsed={offset} declared={payload_length}"
            )
        elif len(info.records) != record_count:
            info.usable = False
            info.errors.append(
                f"record_count_mismatch: parsed={len(info.records)} "
                f"declared={record_count}"
            )
    if not info.usable:
        info.records = []
    return info


def parse_wal_directory(
    wal_dir: str | os.PathLike[str],
    *,
    base_page_size: int,
    page_limit: int,
) -> WalCatalog:
    directory = Path(wal_dir)
    segments: list[SegmentInfo] = []
    if not directory.exists():
        return WalCatalog(segments=[], timeline=[], unusable_segments=[])
    for path in sorted(directory.glob("segment-*.wal"), key=lambda item: item.name):
        segment_id = _segment_id_from_name(path)
        if segment_id is None:
            continue
        segments.append(
            parse_segment(
                path,
                expected_segment_id=segment_id,
                base_page_size=base_page_size,
                page_limit=page_limit,
            )
        )
    timeline: list[WalRecord] = []
    for segment in segments:
        if segment.usable:
            timeline.extend(segment.records)
    timeline.sort(
        key=lambda record: (
            record.logical_time,
            record.segment_id,
            record.record_index,
        )
    )
    unusable = [segment for segment in segments if not segment.usable]
    return WalCatalog(
        segments=segments,
        timeline=timeline,
        unusable_segments=unusable,
    )
