#!/usr/bin/env python3
"""Independent whole-reader oracle for the TVR1 protocol.

The implementation deliberately does not call the C++ stream parser.  It walks
the complete batch with a separate Python state machine, recomputes every field,
and emits the same canonical digests used by the acceptance verifier.
"""

from __future__ import annotations

import argparse
import json
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from tvstep_format import (
    CORE_SIZE,
    EXT_I32,
    EXT_TEXT,
    EXT_U32,
    EXT_U64,
    HEADER_SIZE,
    PARAM_ALL,
    PARAM_HOLD_DURATION,
    PARAM_LOAD_RATE,
    PARAM_TEMPERATURE,
    PARAM_VACUUM,
    RECORD_MAGIC,
    TRAILER_MAGIC,
    TRAILER_SIZE,
    VERSION,
    crc32,
)

MASK64 = (1 << 64) - 1


def finish_mix(value: int) -> int:
    value ^= value >> 32
    value = (value * 0xD6E8FEB86659FD93) & MASK64
    value ^= value >> 32
    return value & MASK64


def canonical_digest(data: bytes) -> int:
    low = zlib.crc32(data, 0) & 0xFFFFFFFF
    high = zlib.crc32(data, 0x9E3779B9) & 0xFFFFFFFF
    return finish_mix((high << 32) | low)


def u16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little")


def u32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 4], "little")


def i32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 4], "little", signed=True)


def u64(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 8], "little")


def param_name(bit: int) -> str:
    return {
        0: "load_rate",
        1: "vacuum",
        2: "temperature",
        3: "hold_duration",
    }[bit]


@dataclass
class Header:
    record_length: int
    device_length: int
    extension_count: int
    step_no: int
    payload_crc: int
    extension_length: int
    presence_mask: int
    record_sequence: int


@dataclass
class Accepted:
    record_index: int
    start_offset: int
    record_length: int
    record_sequence: int
    device_id: str
    step_no: int
    values: tuple[int, int, int, int]
    presence_mask: int
    missing_mask: int
    extensions: list[dict[str, Any]]


@dataclass
class Rejected:
    record_index: int
    start_offset: int
    declared_length: int
    category: str
    detail: str
    device_id: str
    step_no: int


@dataclass
class Summary:
    batch_bytes: int = 0
    record_candidates: int = 0
    accepted_records: int = 0
    rejected_records: int = 0
    rejected_header_length_conflict: int = 0
    rejected_extension_block_error: int = 0
    rejected_tail_truncated: int = 0
    accepted_with_missing_parameters: int = 0
    retransmit_entries: int = 0
    filler_bytes: int = 0
    extension_fields: int = 0
    empty_batch: int = 0
    padding_only: int = 0
    accepted_digest: int = 0
    rejected_digest: int = 0


def decode_header(data: bytes, position: int) -> Header | None:
    if position + HEADER_SIZE > len(data):
        return None
    header = data[position : position + HEADER_SIZE]
    if header[0:4] != RECORD_MAGIC:
        return None
    if u16(header, 4) != VERSION or u16(header, 6) != HEADER_SIZE:
        return None
    if crc32(header[0:48]) != u32(header, 48):
        return None
    return Header(
        record_length=u32(header, 8),
        device_length=u16(header, 16),
        extension_count=u16(header, 18),
        step_no=u32(header, 20),
        payload_crc=u32(header, 24),
        extension_length=u32(header, 28),
        presence_mask=u32(header, 32),
        record_sequence=u64(header, 40),
    )


def digest_accept(summary: Summary, record: Accepted) -> None:
    canonical = bytearray()
    canonical.extend(record.record_index.to_bytes(8, "little"))
    canonical.extend(record.start_offset.to_bytes(8, "little"))
    canonical.extend(record.record_length.to_bytes(4, "little"))
    canonical.extend(record.record_sequence.to_bytes(8, "little"))
    canonical.extend(record.device_id.encode("utf-8"))
    canonical.extend(record.step_no.to_bytes(4, "little"))
    canonical.extend(record.values[0].to_bytes(4, "little", signed=True))
    canonical.extend(record.values[1].to_bytes(4, "little", signed=True))
    canonical.extend(record.values[2].to_bytes(4, "little", signed=True))
    canonical.extend(record.values[3].to_bytes(4, "little"))
    canonical.extend(record.presence_mask.to_bytes(4, "little"))
    canonical.extend(record.missing_mask.to_bytes(4, "little"))
    canonical.extend(len(record.extensions).to_bytes(4, "little"))
    for extension in record.extensions:
        canonical.extend(extension["field_id"].to_bytes(1, "little"))
        canonical.extend(extension["type_code"].to_bytes(1, "little"))
        canonical.extend(extension["length"].to_bytes(4, "little"))
        if extension["type_code"] == EXT_U32:
            canonical.extend(extension["unsigned_value"].to_bytes(4, "little"))
        elif extension["type_code"] == EXT_I32:
            canonical.extend(
                extension["signed_value"].to_bytes(4, "little", signed=True)
            )
        elif extension["type_code"] == EXT_U64:
            canonical.extend(extension["unsigned_value"].to_bytes(8, "little"))
        else:
            canonical.extend(extension["value"].encode("utf-8"))
    summary.accepted_digest ^= canonical_digest(bytes(canonical))


def digest_reject(summary: Summary, record: Rejected) -> None:
    category_code = {
        "header_length_conflict": 1,
        "extension_block_error": 2,
        "tail_truncated": 3,
    }[record.category]
    canonical = bytearray()
    canonical.extend(record.record_index.to_bytes(8, "little"))
    canonical.extend(record.start_offset.to_bytes(8, "little"))
    canonical.extend(record.declared_length.to_bytes(4, "little"))
    canonical.extend(category_code.to_bytes(1, "little"))
    canonical.extend(record.detail.encode("utf-8"))
    canonical.extend(record.device_id.encode("utf-8"))
    canonical.extend(record.step_no.to_bytes(4, "little"))
    summary.rejected_digest ^= canonical_digest(bytes(canonical))


def parse_extensions(
    data: bytes, header: Header, record_start: int
) -> tuple[list[dict[str, Any]] | None, str | None]:
    if header.extension_count == 0 and header.extension_length == 0:
        return [], None
    if header.extension_count == 0 and header.extension_length != 0:
        return None, "extension_bytes_without_declared_fields"
    if header.extension_count != 0 and header.extension_length == 0:
        return None, "extension_block_missing"
    extension_begin = (
        record_start + HEADER_SIZE + header.device_length + CORE_SIZE
    )
    extension_end = extension_begin + header.extension_length
    position = extension_begin
    fields: list[dict[str, Any]] = []
    while position < extension_end:
        if extension_end - position < 8:
            return None, "extension_field_header_overruns_declared_length"
        field_id = data[position]
        type_code = data[position + 1]
        length = u32(data, position + 4)
        if length > extension_end - position - 8:
            return None, "extension_field_payload_overruns_declared_length"
        if len(fields) >= header.extension_count:
            return None, "extension_field_count_exceeds_declared_count"
        value_pos = position + 8
        field: dict[str, Any] = {
            "field_id": field_id,
            "type_code": type_code,
            "length": length,
        }
        if type_code == EXT_U32:
            if length != 4:
                return None, "u32_extension_length_mismatch"
            field["type"] = "u32"
            field["unsigned_value"] = u32(data, value_pos)
            field["value"] = field["unsigned_value"]
        elif type_code == EXT_I32:
            if length != 4:
                return None, "i32_extension_length_mismatch"
            field["type"] = "i32"
            field["signed_value"] = i32(data, value_pos)
            field["value"] = field["signed_value"]
        elif type_code == EXT_U64:
            if length != 8:
                return None, "u64_extension_length_mismatch"
            field["type"] = "u64"
            field["unsigned_value"] = u64(data, value_pos)
            field["value"] = field["unsigned_value"]
        elif type_code == EXT_TEXT:
            field["type"] = "text"
            field["value"] = data[value_pos : value_pos + length].decode(
                "utf-8", errors="strict"
            )
        else:
            return None, "unknown_extension_type"
        fields.append(field)
        position += 8 + length
    if position != extension_end:
        return None, "extension_block_length_mismatch"
    if len(fields) < header.extension_count:
        return None, "extension_block_missing_fields"
    if len(fields) > header.extension_count:
        return None, "extension_block_extra_fields"
    return fields, None


class Oracle:
    def __init__(self) -> None:
        self.summary = Summary()
        self.accepted: list[Accepted] = []
        self.rejected: list[Rejected] = []
        self.retransmit: list[dict[str, Any]] = []

    def reject(
        self,
        start: int,
        declared: int,
        category: str,
        detail: str,
        header: Header | None,
        data: bytes,
    ) -> None:
        record_index = self.summary.record_candidates
        device = ""
        step = 0
        if header is not None:
            device_end = start + HEADER_SIZE + header.device_length
            if device_end <= len(data):
                device = data[start + HEADER_SIZE : device_end].decode(
                    "utf-8", errors="replace"
                )
            step = header.step_no
        record = Rejected(
            record_index,
            start,
            declared,
            category,
            detail,
            device,
            step,
        )
        self.rejected.append(record)
        self.summary.record_candidates += 1
        self.summary.rejected_records += 1
        if category == "header_length_conflict":
            self.summary.rejected_header_length_conflict += 1
        elif category == "extension_block_error":
            self.summary.rejected_extension_block_error += 1
        else:
            self.summary.rejected_tail_truncated += 1
        digest_reject(self.summary, record)
        self.retransmit.append(
            {
                "record_index": record_index,
                "start_offset": start,
                "device_id": device,
                "step_no": step,
                "scope": "rejected_record",
                "reason": f"record_rejected:{category}:{detail}",
                "missing_fields": [
                    "load_rate",
                    "vacuum",
                    "temperature",
                    "hold_duration",
                ],
                "conflicting_fields": (
                    ["extension_block"]
                    if category == "extension_block_error"
                    else ["record_header"]
                    if category == "header_length_conflict"
                    else []
                ),
            }
        )
        self.summary.retransmit_entries += 1

    def accept(
        self,
        start: int,
        header: Header,
        fields: list[dict[str, Any]],
        data: bytes,
    ) -> None:
        record_index = self.summary.record_candidates
        device_begin = start + HEADER_SIZE
        device_end = device_begin + header.device_length
        core_begin = device_end
        device = data[device_begin:device_end].decode("utf-8", errors="strict")
        values = (
            i32(data, core_begin),
            i32(data, core_begin + 4),
            i32(data, core_begin + 8),
            u32(data, core_begin + 12),
        )
        presence = header.presence_mask & PARAM_ALL
        record = Accepted(
            record_index,
            start,
            header.record_length,
            header.record_sequence,
            device,
            header.step_no,
            values,
            presence,
            PARAM_ALL & ~presence,
            fields,
        )
        self.accepted.append(record)
        self.summary.record_candidates += 1
        self.summary.accepted_records += 1
        self.summary.extension_fields += len(fields)
        if record.missing_mask:
            self.summary.accepted_with_missing_parameters += 1
        digest_accept(self.summary, record)
        if record.missing_mask:
            missing = [
                param_name(bit)
                for bit in range(4)
                if record.missing_mask & (1 << bit)
            ]
            self.retransmit.append(
                {
                    "record_index": record_index,
                    "start_offset": start,
                    "device_id": device,
                    "step_no": header.step_no,
                    "scope": "missing_parameters",
                    "reason": "record_accepted_with_missing_parameters",
                    "missing_fields": missing,
                    "conflicting_fields": [],
                }
            )
            self.summary.retransmit_entries += 1

    def parse(self, data: bytes) -> None:
        position = 0
        after_reject = False
        n = len(data)
        self.summary.batch_bytes = n
        while position < n:
            magic = data.find(RECORD_MAGIC, position)
            if magic < 0:
                if not after_reject:
                    self.summary.filler_bytes += n - position
                position = n
                break
            if magic > position and not after_reject:
                self.summary.filler_bytes += magic - position
            position = magic
            if n - position < HEADER_SIZE:
                self.reject(
                    position,
                    0,
                    "tail_truncated",
                    "header_incomplete_at_eof",
                    None,
                    data,
                )
                position = n
                break
            header = decode_header(data, position)
            if header is None:
                if not after_reject:
                    self.summary.filler_bytes += 1
                position += 1
                continue
            structural = (
                HEADER_SIZE
                + header.device_length
                + CORE_SIZE
                + header.extension_length
                + TRAILER_SIZE
            )
            if header.record_length > (16 << 20) or structural > 0xFFFFFFFF:
                self.reject(
                    position,
                    header.record_length,
                    "header_length_conflict",
                    "declared_record_length_exceeds_cap_or_overflows",
                    header,
                    data,
                )
                position += 1
                after_reject = True
                continue
            if structural != header.record_length:
                if n - position < header.record_length:
                    self.reject(
                        position,
                        header.record_length,
                        "tail_truncated",
                        "record_incomplete_at_eof",
                        header,
                        data,
                    )
                    position = n
                    break
                self.reject(
                    position,
                    header.record_length,
                    "header_length_conflict",
                    "declared_length_differs_from_structural_length",
                    header,
                    data,
                )
                position += 1
                after_reject = True
                continue
            if n - position < header.record_length:
                self.reject(
                    position,
                    header.record_length,
                    "tail_truncated",
                    "record_incomplete_at_eof",
                    header,
                    data,
                )
                position = n
                break
            trailer_position = position + header.record_length - TRAILER_SIZE
            if (
                data[trailer_position : trailer_position + 4] != TRAILER_MAGIC
                or u32(data, trailer_position + 4)
                != crc32(data[position:trailer_position])
            ):
                self.reject(
                    position,
                    header.record_length,
                    "header_length_conflict",
                    "trailer_or_record_crc_does_not_match_declared_length",
                    header,
                    data,
                )
                position += 1
                after_reject = True
                continue
            payload_crc = crc32(
                data[position + HEADER_SIZE : trailer_position]
            )
            if payload_crc != header.payload_crc:
                self.reject(
                    position,
                    header.record_length,
                    "header_length_conflict",
                    "payload_crc_mismatch",
                    header,
                    data,
                )
                position += 1
                after_reject = True
                continue
            fields, detail = parse_extensions(data, header, position)
            if fields is None:
                self.reject(
                    position,
                    header.record_length,
                    "extension_block_error",
                    detail or "extension_block_error",
                    header,
                    data,
                )
                position += header.record_length
                after_reject = False
                continue
            self.accept(position, header, fields, data)
            position += header.record_length
            after_reject = False

        if n == 0:
            self.summary.empty_batch = 1
        elif self.summary.record_candidates == 0 and self.summary.filler_bytes == n:
            self.summary.padding_only = 1
        self.summary.accepted_digest = finish_mix(self.summary.accepted_digest)
        self.summary.rejected_digest = finish_mix(self.summary.rejected_digest)


def accepted_json(record: Accepted) -> dict[str, Any]:
    load, vacuum, temperature, hold = record.values
    extensions: list[dict[str, Any]] = []
    for extension in record.extensions:
        item = {
            "field_id": extension["field_id"],
            "type": extension["type"],
            "length": extension["length"],
            "value": extension["value"],
        }
        extensions.append(item)
    return {
        "schema": "tvstep-accepted/v1",
        "record_index": record.record_index,
        "start_offset": record.start_offset,
        "record_length": record.record_length,
        "record_sequence": record.record_sequence,
        "device_id": record.device_id,
        "step_no": record.step_no,
        "presence_mask": record.presence_mask,
        "missing_mask": record.missing_mask,
        "load_rate_milli": load if record.presence_mask & PARAM_LOAD_RATE else None,
        "load_rate": scaled(load, 3) if record.presence_mask & PARAM_LOAD_RATE else None,
        "vacuum_milli_pa": vacuum if record.presence_mask & PARAM_VACUUM else None,
        "vacuum_pa": scaled(vacuum, 3) if record.presence_mask & PARAM_VACUUM else None,
        "temperature_centi_c": temperature
        if record.presence_mask & PARAM_TEMPERATURE
        else None,
        "temperature_c": scaled(temperature, 2)
        if record.presence_mask & PARAM_TEMPERATURE
        else None,
        "hold_duration_seconds": hold
        if record.presence_mask & PARAM_HOLD_DURATION
        else None,
        "hold_duration": hold if record.presence_mask & PARAM_HOLD_DURATION else None,
        "extensions": extensions,
    }


def scaled(value: int, digits: int) -> str:
    sign = "-" if value < 0 else ""
    value = abs(value)
    divisor = 10**digits
    return f"{sign}{value // divisor}.{value % divisor:0{digits}d}"


def rejected_json(record: Rejected) -> dict[str, Any]:
    return {
        "schema": "tvstep-rejected/v1",
        "record_index": record.record_index,
        "start_offset": record.start_offset,
        "declared_length": record.declared_length,
        "category": record.category,
        "detail": record.detail,
        "device_id": record.device_id,
        "step_no": record.step_no,
    }


def retransmit_json(item: dict[str, Any]) -> dict[str, Any]:
    missing = item["missing_fields"]
    conflicting = item["conflicting_fields"]
    span_source = missing or conflicting
    return {
        "schema": "tvstep-retransmit/v1",
        "record_index": item["record_index"],
        "start_offset": item["start_offset"],
        "device_id": item["device_id"],
        "step_no": item["step_no"],
        "scope": item["scope"],
        "reason": item["reason"],
        "missing_fields": missing,
        "conflicting_fields": conflicting,
        "field_span": {
            "first": span_source[0],
            "last": span_source[-1],
        }
        if span_source
        else None,
    }


def summary_json(oracle: Oracle) -> dict[str, Any]:
    s = oracle.summary
    return {
        "schema": "tvstep-oracle-summary/v1",
        "batch_bytes": s.batch_bytes,
        "record_candidates": s.record_candidates,
        "accepted_records": s.accepted_records,
        "rejected_records": s.rejected_records,
        "rejected_by_category": {
            "header_length_conflict": s.rejected_header_length_conflict,
            "extension_block_error": s.rejected_extension_block_error,
            "tail_truncated": s.rejected_tail_truncated,
        },
        "accepted_with_missing_parameters": s.accepted_with_missing_parameters,
        "retransmit_entries": s.retransmit_entries,
        "filler_bytes": s.filler_bytes,
        "extension_fields": s.extension_fields,
        "empty_batch": bool(s.empty_batch),
        "padding_only": bool(s.padding_only),
            "accepted_digest": f"{s.accepted_digest:016x}",
            "rejected_digest": f"{s.rejected_digest:016x}",
    }


def write_jsonl(path: Path | None, items: Iterator[dict[str, Any]]) -> None:
    if path is None:
        return
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for item in items:
            handle.write(
                json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n"
            )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--summary-out", type=Path, required=True)
    parser.add_argument("--accepted-out", type=Path)
    parser.add_argument("--rejected-out", type=Path)
    parser.add_argument("--retransmit-out", type=Path)
    args = parser.parse_args()

    data = args.input.read_bytes()
    oracle = Oracle()
    oracle.parse(data)
    args.summary_out.write_text(
        json.dumps(summary_json(oracle), indent=2) + "\n", encoding="utf-8"
    )
    write_jsonl(args.accepted_out, (accepted_json(r) for r in oracle.accepted))
    write_jsonl(args.rejected_out, (rejected_json(r) for r in oracle.rejected))
    write_jsonl(args.retransmit_out, (retransmit_json(r) for r in oracle.retransmit))


if __name__ == "__main__":
    main()
