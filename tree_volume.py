#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence


SCHEMA_VERSION = 1


class VolumeError(Exception):
    def __init__(self, code: str, field_name: str, message: str):
        super().__init__(message)
        self.code = code
        self.field = field_name
        self.message = message

    def as_dict(self) -> dict[str, str]:
        return {
            "status": "error",
            "code": self.code,
            "field": self.field,
            "message": self.message,
        }


@dataclass
class Block:
    id: str
    kind: str
    stripe: int
    index: int
    length: int
    content: bytes
    corrupted: bool
    source: str


@dataclass
class Volume:
    declaration_path: Path
    stripe_width: int
    data_blocks_per_stripe: int
    parity_blocks: int
    data_length: int
    blocks: dict[str, Block]
    data_blocks: list[Block]
    parity_block_list: list[Block]

    @property
    def data_block_count(self) -> int:
        return len(self.data_blocks)

    @property
    def stripe_count(self) -> int:
        return (self.data_block_count + self.data_blocks_per_stripe - 1) // self.data_blocks_per_stripe

    def blocks_for_stripe(self, stripe: int) -> list[Block]:
        return sorted(
            [block for block in self.blocks.values() if block.stripe == stripe],
            key=lambda block: (0 if block.kind == "data" else 1, block.index),
        )

    def stripe_data_slot_count(self, stripe: int) -> int:
        remaining = self.data_block_count - stripe * self.data_blocks_per_stripe
        return max(0, min(self.data_blocks_per_stripe, remaining))


@dataclass
class ReadRequest:
    id: str
    offset: int
    length: int

    @property
    def end(self) -> int:
        return self.offset + self.length

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "offset": self.offset, "length": self.length}


@dataclass
class MappingRecord:
    block_id: str
    stripe: int
    slot: int
    global_block_index: int
    block_start: int
    block_end: int
    request_offset: int
    length: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "stripe": self.stripe,
            "slot": self.slot,
            "global_block_index": self.global_block_index,
            "block_start": self.block_start,
            "block_end": self.block_end,
            "request_offset": self.request_offset,
            "length": self.length,
        }


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _json_load(path: Path, field_name: str) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise VolumeError("E_DECODE", field_name, f"cannot read {path}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise VolumeError(
            "E_DECODE",
            field_name,
            f"invalid JSON in {path} at line {exc.lineno}, column {exc.colno}: {exc.msg}",
        ) from exc


def _first_present(mapping: dict[str, Any], names: Sequence[str], field_name: str) -> tuple[Any, str]:
    for name in names:
        if name in mapping:
            return mapping[name], name
    raise VolumeError("E_PARA", field_name, f"missing field; expected one of: {', '.join(names)}")


def _require_int(
    value: Any,
    field_name: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if not _is_int(value):
        raise VolumeError("E_PARA", field_name, "must be an integer")
    if minimum is not None and value < minimum:
        raise VolumeError("E_PARA", field_name, f"must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise VolumeError("E_PARA", field_name, f"must be <= {maximum}")
    return value


def _require_bool(value: Any, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise VolumeError("E_PARA", field_name, "must be a boolean")
    return value


def _load_block_content(raw: dict[str, Any], index: int, base_path: Path) -> tuple[bytes, str]:
    field_prefix = f"blocks[{index}]"
    present = [
        (name, raw[name])
        for name in ("content_file", "content_hex", "content_base64", "content_text", "content")
        if name in raw
    ]
    if not present:
        raise VolumeError(
            "E_PARA",
            f"{field_prefix}.content",
            "missing block content; use content_file, content_hex, content_base64, content_text, or content",
        )
    if len(present) > 1:
        raise VolumeError(
            "E_PARA",
            f"{field_prefix}.content",
            f"multiple content sources are not allowed: {', '.join(name for name, _ in present)}",
        )

    source_name, source_value = present[0]
    if not isinstance(source_value, str):
        raise VolumeError("E_PARA", f"{field_prefix}.{source_name}", "must be a string")

    if source_name == "content_file":
        path = (base_path / source_value).resolve()
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise VolumeError(
                "E_DECODE",
                f"{field_prefix}.content_file",
                f"cannot read block content {path}: {exc}",
            ) from exc
        return content, str(path)

    if source_name == "content_hex":
        text = "".join(source_value.split())
        try:
            content = bytes.fromhex(text)
        except ValueError as exc:
            raise VolumeError(
                "E_DECODE",
                f"{field_prefix}.content_hex",
                f"invalid hexadecimal block content: {exc}",
            ) from exc
        return content, source_name

    if source_name == "content_base64":
        try:
            content = base64.b64decode(source_value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise VolumeError(
                "E_DECODE",
                f"{field_prefix}.content_base64",
                f"invalid base64 block content: {exc}",
            ) from exc
        return content, source_name

    return source_value.encode("utf-8"), source_name


def _declaration_sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def load_volume(path: str | Path) -> Volume:
    declaration_path = Path(path)
    data = _json_load(declaration_path, "volume")
    if not isinstance(data, dict):
        raise VolumeError("E_DECODE", "volume", "volume declaration must be a JSON object")

    stripe_width_raw, _ = _first_present(data, ("stripe_width", "stripe_width_bytes", "block_size"), "stripe_width")
    dbps_raw, _ = _first_present(
        data,
        ("data_blocks_per_stripe", "data_blocks", "data_blocks_per_volume"),
        "data_blocks_per_stripe",
    )
    parity_raw, _ = _first_present(
        data,
        ("parity_blocks", "parity_blocks_per_stripe"),
        "parity_blocks",
    )
    data_length_raw, _ = _first_present(
        data,
        ("data_length", "total_data_length", "total_data_bytes"),
        "data_length",
    )

    stripe_width = _require_int(stripe_width_raw, "stripe_width", minimum=1)
    dbps = _require_int(dbps_raw, "data_blocks_per_stripe", minimum=1)
    parity_blocks = _require_int(parity_raw, "parity_blocks", minimum=1)
    data_length = _require_int(data_length_raw, "data_length", minimum=1)

    if data_length % stripe_width != 0:
        raise VolumeError(
            "E_PARA",
            "stripe_width",
            f"stripe_width {stripe_width} must divide data_length {data_length}",
        )

    data_block_count = data_length // stripe_width
    stripe_count = (data_block_count + dbps - 1) // dbps

    blocks_raw = data.get("blocks")
    if not isinstance(blocks_raw, list) or not blocks_raw:
        raise VolumeError("E_PARA", "blocks", "must be a non-empty list")

    blocks: dict[str, Block] = {}
    data_slots: dict[tuple[int, int], Block] = {}
    parity_slots: dict[tuple[int, int], Block] = {}

    for index, raw_block in enumerate(blocks_raw):
        prefix = f"blocks[{index}]"
        if not isinstance(raw_block, dict):
            raise VolumeError("E_DECODE", prefix, "block declaration must be a JSON object")

        block_id_raw, _ = _first_present(raw_block, ("id", "block_id"), f"{prefix}.id")
        kind_raw, _ = _first_present(raw_block, ("kind", "type"), f"{prefix}.kind")
        stripe_raw, _ = _first_present(raw_block, ("stripe", "stripe_id"), f"{prefix}.stripe")
        slot_raw, _ = _first_present(raw_block, ("index", "slot"), f"{prefix}.index")
        length_raw, _ = _first_present(raw_block, ("length", "size"), f"{prefix}.length")
        corrupted_raw = raw_block.get("corrupted", False)

        if not isinstance(block_id_raw, str) or not block_id_raw:
            raise VolumeError("E_PARA", f"{prefix}.id", "must be a non-empty string")
        block_id = block_id_raw
        if block_id in blocks:
            raise VolumeError("E_PARA", f"{prefix}.id", f"duplicate block id {block_id!r}")

        if kind_raw not in ("data", "parity"):
            raise VolumeError("E_PARA", f"{prefix}.kind", "must be 'data' or 'parity'")
        kind = kind_raw

        stripe = _require_int(stripe_raw, f"{prefix}.stripe", minimum=0)
        if stripe >= stripe_count:
            raise VolumeError(
                "E_PARA",
                f"{prefix}.stripe",
                f"stripe must be in [0, {stripe_count - 1}]",
            )

        slot = _require_int(slot_raw, f"{prefix}.index", minimum=0)
        if kind == "data":
            allowed_slots = min(dbps, data_block_count - stripe * dbps)
            if slot >= allowed_slots:
                raise VolumeError(
                    "E_PARA",
                    f"{prefix}.index",
                    f"data slot must be in [0, {allowed_slots - 1}] for stripe {stripe}",
                )
            slot_key = (stripe, slot)
            if slot_key in data_slots:
                raise VolumeError(
                    "E_PARA",
                    f"{prefix}.index",
                    f"duplicate data block at stripe {stripe}, slot {slot}",
                )
        else:
            if slot >= parity_blocks:
                raise VolumeError(
                    "E_PARA",
                    f"{prefix}.index",
                    f"parity slot must be in [0, {parity_blocks - 1}]",
                )
            slot_key = (stripe, slot)
            if slot_key in parity_slots:
                raise VolumeError(
                    "E_PARA",
                    f"{prefix}.index",
                    f"duplicate parity block at stripe {stripe}, slot {slot}",
                )

        declared_length = _require_int(length_raw, f"{prefix}.length", minimum=1)
        if declared_length != stripe_width:
            raise VolumeError(
                "E_PARA",
                f"{prefix}.length",
                f"declared length {declared_length} must equal stripe_width {stripe_width}",
            )

        corrupted = _require_bool(corrupted_raw, f"{prefix}.corrupted")
        content, source = _load_block_content(raw_block, index, declaration_path.parent)
        if len(content) != declared_length:
            raise VolumeError(
                "E_PARA",
                f"{prefix}.length",
                f"declared length {declared_length} does not match content length {len(content)}",
            )

        block = Block(
            id=block_id,
            kind=kind,
            stripe=stripe,
            index=slot,
            length=declared_length,
            content=content,
            corrupted=corrupted,
            source=source,
        )
        blocks[block_id] = block
        if kind == "data":
            data_slots[slot_key] = block
        else:
            parity_slots[slot_key] = block

    for stripe in range(stripe_count):
        expected_data_slots = min(dbps, data_block_count - stripe * dbps)
        for slot in range(expected_data_slots):
            if (stripe, slot) not in data_slots:
                raise VolumeError(
                    "E_PARA",
                    "blocks",
                    f"missing data block at stripe {stripe}, slot {slot}",
                )
        for slot in range(parity_blocks):
            if (stripe, slot) not in parity_slots:
                raise VolumeError(
                    "E_PARA",
                    "blocks",
                    f"missing parity block at stripe {stripe}, slot {slot}",
                )

    decoded_data_blocks = sorted(data_slots.values(), key=lambda block: (block.stripe, block.index))
    decoded_parity_blocks = sorted(parity_slots.values(), key=lambda block: (block.stripe, block.index))

    return Volume(
        declaration_path=declaration_path,
        stripe_width=stripe_width,
        data_blocks_per_stripe=dbps,
        parity_blocks=parity_blocks,
        data_length=data_length,
        blocks=blocks,
        data_blocks=decoded_data_blocks,
        parity_block_list=decoded_parity_blocks,
    )


def load_requests(path: str | Path, volume: Volume) -> list[ReadRequest]:
    request_path = Path(path)
    data = _json_load(request_path, "requests")
    if isinstance(data, dict):
        raw_requests = data.get("requests")
        if raw_requests is None:
            raise VolumeError("E_PARA", "requests", "missing requests list")
    elif isinstance(data, list):
        raw_requests = data
    else:
        raise VolumeError("E_DECODE", "requests", "request file must contain a JSON array or an object with requests")

    if not isinstance(raw_requests, list) or not raw_requests:
        raise VolumeError("E_PARA", "requests", "must be a non-empty list")

    requests: list[ReadRequest] = []
    seen_ids: set[str] = set()
    for index, raw_request in enumerate(raw_requests):
        prefix = f"requests[{index}]"
        if not isinstance(raw_request, dict):
            raise VolumeError("E_DECODE", prefix, "request must be a JSON object")

        request_id_raw, _ = _first_present(raw_request, ("id", "request_id"), f"{prefix}.id")
        offset_raw, _ = _first_present(raw_request, ("offset", "start"), f"{prefix}.offset")
        length_raw, _ = _first_present(raw_request, ("length", "size"), f"{prefix}.length")

        if not isinstance(request_id_raw, str) or not request_id_raw:
            raise VolumeError("E_PARA", f"{prefix}.id", "must be a non-empty string")
        request_id = request_id_raw
        if request_id in seen_ids:
            raise VolumeError("E_PARA", f"{prefix}.id", f"duplicate request id {request_id!r}")
        seen_ids.add(request_id)

        offset = _require_int(offset_raw, f"{prefix}.offset", minimum=0)
        length = _require_int(length_raw, f"{prefix}.length", minimum=1)
        if offset >= volume.data_length:
            raise VolumeError(
                "E_PARA",
                f"{prefix}.offset",
                f"offset must be less than data_length {volume.data_length}",
            )
        if offset + length > volume.data_length:
            raise VolumeError(
                "E_PARA",
                f"{prefix}.length",
                f"offset + length exceeds data_length {volume.data_length}",
            )
        requests.append(ReadRequest(id=request_id, offset=offset, length=length))
    return requests


def load_reference(path: str | Path, expected_length: int) -> tuple[bytes, str]:
    reference_path = Path(path)
    try:
        content = reference_path.read_bytes()
    except OSError as exc:
        raise VolumeError(
            "E_DECODE",
            "reference_file",
            f"cannot read reference data {reference_path}: {exc}",
        ) from exc
    if len(content) != expected_length:
        raise VolumeError(
            "E_PARA",
            "reference_file",
            f"reference length {len(content)} does not match data_length {expected_length}",
        )
    return content, str(reference_path)


def build_mapping(volume: Volume, request: ReadRequest) -> list[MappingRecord]:
    records: list[MappingRecord] = []
    position = request.offset
    end = request.end
    while position < end:
        global_index = position // volume.stripe_width
        block = volume.data_blocks[global_index]
        block_global_start = global_index * volume.stripe_width
        block_start = position - block_global_start
        block_end = min(end - block_global_start, block.length)
        record = MappingRecord(
            block_id=block.id,
            stripe=block.stripe,
            slot=block.index,
            global_block_index=global_index,
            block_start=block_start,
            block_end=block_end,
            request_offset=position,
            length=block_end - block_start,
        )
        if (
            records
            and records[-1].block_id == record.block_id
            and records[-1].block_end == record.block_start
        ):
            previous = records[-1]
            previous.block_end = record.block_end
            previous.length += record.length
        else:
            records.append(record)
        position += record.length
    return records


def boundary_record(volume: Volume, request: ReadRequest, mapping: Sequence[MappingRecord]) -> dict[str, Any]:
    first = mapping[0]
    last = mapping[-1]
    return {
        "volume": [request.offset, request.end],
        "stripe_range": {"first": first.stripe, "last": last.stripe},
        "covers_single_stripe": first.stripe == last.stripe,
        "crosses_stripe_boundary": first.stripe != last.stripe,
        "touches_volume_start": request.offset == 0,
        "touches_volume_end": request.end == volume.data_length,
        "first_block": {
            "block_id": first.block_id,
            "stripe": first.stripe,
            "slot": first.slot,
            "block_offset": [first.block_start, first.block_end],
        },
        "last_block": {
            "block_id": last.block_id,
            "stripe": last.stripe,
            "slot": last.slot,
            "block_offset": [last.block_start, last.block_end],
        },
    }


def _xor_into(target: bytearray, source: bytes, field_name: str) -> None:
    if len(target) != len(source):
        raise VolumeError("E_PARA", field_name, "parity and data block lengths differ")
    for offset, byte in enumerate(source):
        target[offset] ^= byte


def recover_block(volume: Volume, block: Block) -> tuple[bytes, dict[str, Any]]:
    stripe_blocks = volume.blocks_for_stripe(block.stripe)
    data_blocks = [item for item in stripe_blocks if item.kind == "data"]
    parity_blocks = [item for item in stripe_blocks if item.kind == "parity"]
    participating_ids = {item.id for item in stripe_blocks}

    other_corrupted = [
        item for item in data_blocks if item.corrupted and item.id != block.id
    ]
    if other_corrupted:
        raise VolumeError(
            "E_RECOVER",
            f"blocks[{block.id}]",
            "cannot recover with single XOR parity while other data blocks in the same stripe are corrupted: "
            + ", ".join(item.id for item in other_corrupted),
        )
    corrupted_parity = [item for item in parity_blocks if item.corrupted]
    if corrupted_parity:
        raise VolumeError(
            "E_RECOVER",
            f"blocks[{block.id}]",
            "cannot recover because parity blocks are marked corrupted: "
            + ", ".join(item.id for item in corrupted_parity),
        )
    if not parity_blocks:
        raise VolumeError("E_RECOVER", f"blocks[{block.id}]", "stripe has no parity block")

    used_parity = parity_blocks[0]
    recovered = bytearray(used_parity.content)
    for item in data_blocks:
        if item.id != block.id:
            _xor_into(recovered, item.content, f"blocks[{item.id}].content")

    participants = []
    for item in stripe_blocks:
        if item.id == block.id:
            role = "recovery_target"
        elif item.kind == "parity":
            role = "parity"
        else:
            role = "data_helper"
        participants.append(
            {
                "block_id": item.id,
                "kind": item.kind,
                "stripe": item.stripe,
                "slot": item.index,
                "length": item.length,
                "corrupted": item.corrupted,
                "role": role,
            }
        )

    stripe_read_bytes = sum(item.length for item in stripe_blocks)
    basis = {
        "block_id": block.id,
        "stripe": block.stripe,
        "algorithm": "xor-parity",
        "parity_block_id": used_parity.id,
        "participating_blocks": participants,
        "participating_block_ids": sorted(participating_ids),
        "recovered_bytes": len(recovered),
        "stripe_read_bytes": stripe_read_bytes,
        "extra_bytes": stripe_read_bytes + len(recovered),
    }
    return bytes(recovered), basis


def _byte_summary(content: bytes) -> dict[str, Any]:
    preview = content[:64]
    return {
        "length": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "preview_hex": preview.hex(),
        "preview_truncated": len(content) > len(preview),
    }


def _compare_with_reference(
    volume: Volume,
    request: ReadRequest,
    result: bytes,
    reference: bytes,
) -> dict[str, Any]:
    expected = reference[request.offset : request.end]
    mismatches: list[dict[str, Any]] = []
    for index in range(max(len(expected), len(result))):
        expected_byte = expected[index] if index < len(expected) else None
        result_byte = result[index] if index < len(result) else None
        if expected_byte == result_byte:
            continue
        logical_offset = request.offset + index
        global_index = logical_offset // volume.stripe_width
        block = volume.data_blocks[global_index]
        mismatches.append(
            {
                "logical_offset": logical_offset,
                "block_id": block.id,
                "stripe": block.stripe,
                "slot": block.index,
                "block_offset": logical_offset - global_index * volume.stripe_width,
                "reference_byte": expected_byte,
                "read_byte": result_byte,
                "reference_hex": None if expected_byte is None else f"0x{expected_byte:02x}",
                "read_hex": None if result_byte is None else f"0x{result_byte:02x}",
            }
        )
    return {
        "checked_bytes": len(expected),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "passed": not mismatches,
        "result": "checks_passed" if not mismatches else "checks_failed",
    }


def read_request(
    volume: Volume,
    request: ReadRequest,
    reference: bytes,
    *,
    include_result_bytes: bool = False,
) -> dict[str, Any]:
    mapping = build_mapping(volume, request)
    result = bytearray()
    recoveries: list[dict[str, Any]] = []
    recovery_extra_bytes = 0
    recovery_read_bytes = 0
    recovered_block_bytes = 0

    for record in mapping:
        block = volume.blocks[record.block_id]
        if block.corrupted:
            block_content, basis = recover_block(volume, block)
            recoveries.append(basis)
            recovery_extra_bytes += basis["extra_bytes"]
            recovery_read_bytes += basis["stripe_read_bytes"]
            recovered_block_bytes += basis["recovered_bytes"]
        else:
            block_content = block.content
        result.extend(block_content[record.block_start : record.block_end])

    materialized_bytes = len(result) + recovery_extra_bytes
    result_summary = _byte_summary(bytes(result))
    result_summary["base64"] = base64.b64encode(bytes(result)).decode("ascii") if include_result_bytes else None

    comparison = _compare_with_reference(volume, request, bytes(result), reference)
    return {
        "id": request.id,
        "request": request.as_dict(),
        "mapping": [record.as_dict() for record in mapping],
        "decoded_block_count": len(mapping),
        "decoded_block_ids": [record.block_id for record in mapping],
        "boundary": boundary_record(volume, request, mapping),
        "recovery_triggered": bool(recoveries),
        "recovery": recoveries,
        "result": result_summary,
        "comparison": comparison,
        "bytes": {
            "requested": request.length,
            "result": len(result),
            "decoded_segment": len(result),
            "recovery_read": recovery_read_bytes,
            "recovered_block": recovered_block_bytes,
            "recovery_extra": recovery_extra_bytes,
            "recovery_cost_increment_bytes": recovery_extra_bytes,
            "materialized": materialized_bytes,
        },
    }


def build_ledger(
    volume: Volume,
    requests: Sequence[ReadRequest],
    reference: bytes,
    reference_path: str | Path,
    *,
    include_result_bytes: bool = False,
) -> dict[str, Any]:
    request_accounts = [
        read_request(volume, request, reference, include_result_bytes=include_result_bytes)
        for request in requests
    ]

    recovered_blocks: dict[str, dict[str, Any]] = {}
    for account in request_accounts:
        for basis in account["recovery"]:
            aggregate = recovered_blocks.setdefault(
                basis["block_id"],
                {
                    "block_id": basis["block_id"],
                    "stripe": basis["stripe"],
                    "recovery_count": 0,
                    "recovered_bytes_total": 0,
                    "triggered_by_request_ids": [],
                },
            )
            aggregate["recovery_count"] += 1
            aggregate["recovered_bytes_total"] += basis["recovered_bytes"]
            aggregate["triggered_by_request_ids"].append(account["id"])

    total_materialized = sum(account["bytes"]["materialized"] for account in request_accounts)
    total_requested = sum(account["bytes"]["requested"] for account in request_accounts)
    total_recovery_extra = sum(account["bytes"]["recovery_extra"] for account in request_accounts)
    total_mismatches = sum(account["comparison"]["mismatch_count"] for account in request_accounts)
    all_passed = all(account["comparison"]["passed"] for account in request_accounts)

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "tree-volume-read-and-recovery-ledger",
        "volume": {
            "declaration": str(volume.declaration_path),
            "declaration_sha256": _declaration_sha256(volume.declaration_path),
            "stripe_width": volume.stripe_width,
            "data_blocks_per_stripe": volume.data_blocks_per_stripe,
            "parity_blocks": volume.parity_blocks,
            "data_length": volume.data_length,
            "data_block_count": volume.data_block_count,
            "stripe_count": volume.stripe_count,
            "corrupted_block_ids": sorted(
                block.id for block in volume.blocks.values() if block.corrupted
            ),
        },
        "reference": {
            "path": str(reference_path),
            "full_volume_read_bytes": len(reference),
            "full_volume_sha256": hashlib.sha256(reference).hexdigest(),
        },
        "requests": request_accounts,
        "summary": {
            "request_count": len(request_accounts),
            "all_checks_passed": all_passed,
            "mismatch_count": total_mismatches,
            "total_requested_bytes": total_requested,
            "total_result_bytes": sum(account["bytes"]["result"] for account in request_accounts),
            "total_decoded_segment_bytes": sum(
                account["bytes"]["decoded_segment"] for account in request_accounts
            ),
            "total_recovery_read_bytes": sum(
                account["bytes"]["recovery_read"] for account in request_accounts
            ),
            "total_recovered_block_bytes": sum(
                account["bytes"]["recovered_block"] for account in request_accounts
            ),
            "total_recovery_extra_bytes": total_recovery_extra,
            "total_recovery_cost_increment_bytes": total_recovery_extra,
            "total_materialized_bytes": total_materialized,
            "full_volume_read_bytes": len(reference),
            "request_materialized_bytes": {
                account["id"]: account["bytes"]["materialized"] for account in request_accounts
            },
            "recovered_blocks": list(recovered_blocks.values()),
        },
    }


def write_ledger(path: str | Path, ledger: dict[str, Any]) -> Path:
    ledger_path = Path(path)
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = ledger_path.with_name(ledger_path.name + ".tmp")
    temporary.write_text(
        json.dumps(ledger, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, ledger_path)
    return ledger_path


def load_ledger(path: str | Path) -> dict[str, Any]:
    ledger_path = Path(path)
    data = _json_load(ledger_path, "ledger")
    if not isinstance(data, dict):
        raise VolumeError("E_DECODE", "ledger", "ledger must be a JSON object")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise VolumeError(
            "E_PARA",
            "schema_version",
            f"unsupported ledger schema version {data.get('schema_version')!r}",
        )
    if not isinstance(data.get("requests"), list):
        raise VolumeError("E_PARA", "requests", "ledger must contain a requests list")
    return data


def _format_block_ref(block: dict[str, Any]) -> str:
    return (
        f"{block['block_id']}(stripe={block['stripe']},slot={block['slot']})"
        f"[{block['block_offset'][0]},{block['block_offset'][1]})"
    )


def render_ledger(ledger: dict[str, Any]) -> str:
    volume = ledger["volume"]
    reference = ledger["reference"]
    summary = ledger["summary"]
    lines = [
        "卷参数: "
        f"块宽={volume['stripe_width']}, 每条带数据块={volume['data_blocks_per_stripe']}, "
        f"校验块={volume['parity_blocks']}, 数据总长={volume['data_length']}, "
        f"条带数={volume['stripe_count']}",
        "损坏标记块: " + (", ".join(volume["corrupted_block_ids"]) or "无"),
        "全量参考: "
        f"{reference['full_volume_read_bytes']} 字节, sha256={reference['full_volume_sha256']}",
    ]

    for account in ledger["requests"]:
        boundary = account["boundary"]
        lines.append("")
        lines.append(
            f"请求 {account['id']}: 区间 [{account['request']['offset']},{account['request']['offset'] + account['request']['length']})"
        )
        lines.append(
            "  条带范围 "
            f"{boundary['stripe_range']['first']}..{boundary['stripe_range']['last']}; "
            f"单条带={boundary['covers_single_stripe']}; "
            f"跨条带={boundary['crosses_stripe_boundary']}; "
            f"起点={boundary['touches_volume_start']}; 终点={boundary['touches_volume_end']}"
        )
        lines.append(
            f"  首块 {_format_block_ref(boundary['first_block'])}; "
            f"末块 {_format_block_ref(boundary['last_block'])}"
        )
        mappings = "; ".join(
            f"{item['block_id']}(stripe={item['stripe']},slot={item['slot']})"
            f"[{item['block_start']},{item['block_end']})"
            for item in account["mapping"]
        )
        lines.append(f"  映射: {mappings}")
        lines.append(
            f"  参与解码块数={account['decoded_block_count']}; "
            f"结果长度={account['result']['length']}; sha256={account['result']['sha256']}"
        )
        if account["recovery"]:
            for basis in account["recovery"]:
                lines.append(
                    f"  恢复 {basis['block_id']}: 条带={basis['stripe']}, "
                    f"校验块={basis['parity_block_id']}, "
                    f"参与块={','.join(basis['participating_block_ids'])}, "
                    f"恢复字节={basis['recovered_bytes']}, "
                    f"额外读取/物化字节={basis['extra_bytes']}"
                )
        else:
            lines.append("  恢复: 未触发")
        lines.append(
            f"  物化字节={account['bytes']['materialized']} "
            f"(结果 {account['bytes']['result']} + 恢复额外 {account['bytes']['recovery_extra']})"
        )
        if account["comparison"]["passed"]:
            lines.append(
                f"  逐字节核对: 通过 ({account['comparison']['checked_bytes']} 字节)"
            )
        else:
            lines.append(
                f"  逐字节核对: 不一致 {account['comparison']['mismatch_count']} 处"
            )
            for mismatch in account["comparison"]["mismatches"]:
                lines.append(
                    f"    {mismatch['block_id']} 块内偏移 {mismatch['block_offset']} "
                    f"逻辑偏移 {mismatch['logical_offset']}: "
                    f"参考={mismatch['reference_hex']} 读取={mismatch['read_hex']}"
                )

    lines.extend(
        [
            "",
            "账目汇总:",
            f"  请求数={summary['request_count']}, 全量参考字节={summary['full_volume_read_bytes']}",
            f"  请求物化字节合计={summary['total_materialized_bytes']}, "
            f"恢复额外字节合计={summary['total_recovery_extra_bytes']}",
            f"  核对通过={summary['all_checks_passed']}, 不一致总数={summary['mismatch_count']}",
        ]
    )
    if summary["recovered_blocks"]:
        for item in summary["recovered_blocks"]:
            lines.append(
                f"  恢复块 {item['block_id']}(stripe={item['stripe']}): "
                f"次数={item['recovery_count']}, 累计恢复字节={item['recovered_bytes_total']}, "
                f"触发请求={','.join(item['triggered_by_request_ids'])}"
            )
    else:
        lines.append("  恢复块: 无")
    return "\n".join(lines)


def render_replay(ledger: dict[str, Any], ledger_path: Path) -> str:
    lines = [f"回看账目: {ledger_path}"]
    lines.append(
        f"卷数据总长={ledger['volume']['data_length']}, "
        f"全量参考字节={ledger['reference']['full_volume_read_bytes']}"
    )
    for account in ledger["requests"]:
        if account["recovery"]:
            recovery_text = "; ".join(
                f"{basis['block_id']}(stripe={basis['stripe']},parity={basis['parity_block_id']})"
                for basis in account["recovery"]
            )
        else:
            recovery_text = "未触发"
        mapping_text = ",".join(
            f"{item['block_id']}[{item['block_start']},{item['block_end']})"
            for item in account["mapping"]
        )
        differences = account["comparison"]["mismatch_count"]
        lines.append(
            f"{account['id']}: 区间=[{account['request']['offset']},"
            f"{account['request']['offset'] + account['request']['length']}), "
            f"块=[{mapping_text}], 恢复={recovery_text}, "
            f"差异={differences}, 核对={'通过' if account['comparison']['passed'] else '失败'}"
        )
        for mismatch in account["comparison"]["mismatches"]:
            lines.append(
                f"  差异 {mismatch['block_id']} 块内偏移={mismatch['block_offset']} "
                f"逻辑偏移={mismatch['logical_offset']}: "
                f"参考={mismatch['reference_hex']}, 读取={mismatch['read_hex']}"
            )
    return "\n".join(lines)


def _default_root() -> Path:
    return Path(__file__).resolve().parent


def build_parser() -> argparse.ArgumentParser:
    root = _default_root()
    parser = argparse.ArgumentParser(
        description="按区间读取条带化卷，执行奇偶校验恢复，并与全量参考逐字节核对。",
    )
    subparsers = parser.add_subparsers(dest="command")

    read_parser = subparsers.add_parser("read", help="执行区间读取、恢复、核对并写入账目")
    read_parser.add_argument("--volume", default=str(root / "samples" / "volume.json"))
    read_parser.add_argument("--requests", default=str(root / "samples" / "requests.json"))
    read_parser.add_argument("--reference", default=str(root / "samples" / "reference.bin"))
    read_parser.add_argument("--ledger", default=str(root / "accounts" / "read_ledger.json"))
    read_parser.add_argument(
        "--include-result-bytes",
        action="store_true",
        help="在账目中保存区间结果 base64（默认仅保存摘要）",
    )

    replay_parser = subparsers.add_parser("replay", help="重新加载账目并逐请求回看")
    replay_parser.add_argument("--ledger", default=str(root / "accounts" / "read_ledger.json"))
    replay_parser.add_argument("--json", action="store_true", help="输出完整账目 JSON")
    return parser


def _run_read(args: argparse.Namespace) -> int:
    volume = load_volume(args.volume)
    requests = load_requests(args.requests, volume)
    reference, reference_path = load_reference(args.reference, volume.data_length)
    ledger = build_ledger(
        volume,
        requests,
        reference,
        reference_path,
        include_result_bytes=args.include_result_bytes,
    )
    ledger_path = write_ledger(args.ledger, ledger)
    print(render_ledger(ledger))
    print(f"\n账目已写入: {ledger_path}")
    return 0 if ledger["summary"]["all_checks_passed"] else 1


def _run_replay(args: argparse.Namespace) -> int:
    ledger = load_ledger(args.ledger)
    if args.json:
        print(json.dumps(ledger, ensure_ascii=False, indent=2))
    else:
        print(render_replay(ledger, Path(args.ledger)))
    return 0 if ledger["summary"]["all_checks_passed"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args.command = "read"
        root = _default_root()
        args.volume = str(root / "samples" / "volume.json")
        args.requests = str(root / "samples" / "requests.json")
        args.reference = str(root / "samples" / "reference.bin")
        args.ledger = str(root / "accounts" / "read_ledger.json")
        args.include_result_bytes = False

    try:
        if args.command == "read":
            return _run_read(args)
        if args.command == "replay":
            return _run_replay(args)
        parser.error(f"unknown command {args.command!r}")
    except VolumeError as exc:
        print(json.dumps(exc.as_dict(), ensure_ascii=False), file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
