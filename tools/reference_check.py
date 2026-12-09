#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import struct
import zlib
from pathlib import Path
from typing import Any

MAGIC = b"WTLTBLK1"
FORMAT_VERSION = 1
FIXED_HEADER_SIZE = 64
TAIL_SIZE = 4
MAX_ENTRY_PAYLOAD = 65536
MIN_ENTRY_PAYLOAD = 1
MIN_ENTRY_COUNT = 1
MAX_ENTRY_COUNT = 4096
CRC_ALGORITHM_CRC32_IEEE = 1


def load_manifest(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise SystemExit(f"invalid manifest JSON at {path}:{line_number}: {error}") from error
            if "block_id" not in row or "path" not in row:
                raise SystemExit(f"manifest line {line_number} lacks block_id or path")
            rows.append(row)
    return rows


def adaptation_skeleton(file_size: int) -> dict[str, Any]:
    return {
        "magic_ok": False,
        "version_ok": False,
        "header_len_present": False,
        "header_len_declared": 0,
        "entry_offset_declared": 0,
        "entry_count_declared": 0,
        "checksum_algorithm": 0,
        "file_size": file_size,
        "fixed_header_available": False,
        "header_len_at_least_fixed": False,
        "header_len_four_byte_aligned": False,
        "entry_offset_matches_header_len": False,
        "entry_count_in_envelope": False,
        "checksum_available": False,
        "stored_checksum": 0,
        "computed_checksum": 0,
        "checksum_match": False,
        "reasons": [],
    }


def add_reason(adaptation: dict[str, Any], reason: str) -> None:
    if reason not in adaptation["reasons"]:
        adaptation["reasons"].append(reason)


def make_record(
    item: dict[str, Any],
    data: bytes,
    verdict: str,
    *,
    segment: str | None = None,
    offset: int | None = None,
    record_index: int | None = None,
    declared_count: int = 0,
    checked_count: int = 0,
    stored_checksum: int = 0,
    computed_checksum: int = 0,
    adaptation: dict[str, Any] | None = None,
    message: str = "",
) -> dict[str, Any]:
    adaptation = adaptation or adaptation_skeleton(len(data))
    if verdict == "adaptation_incompatible":
        adaptation_state = "rejected"
    elif adaptation["reasons"]:
        adaptation_state = "inconsistent"
    else:
        adaptation_state = "compatible"
    return {
        "block_id": item["block_id"],
        "path": item["path"],
        "cycle_id": item.get("cycle_id", ""),
        "file_size": len(data),
        "verdict": verdict,
        "adaptation_state": adaptation_state,
        "error_offset": offset,
        "error_record_index": record_index,
        "segment": segment,
        "declared_entry_count": declared_count,
        "checked_entry_count": checked_count,
        "stored_checksum": stored_checksum,
        "computed_checksum": computed_checksum,
        "message": message,
        "adaptation": adaptation,
        "reference": "tools/reference_check.py",
    }


def check_block(item: dict[str, Any], root: Path) -> dict[str, Any]:
    block_path = Path(item["path"])
    if not block_path.is_absolute():
        block_path = root / block_path
    data = block_path.read_bytes()
    size = len(data)
    adaptation = adaptation_skeleton(size)

    if size < FIXED_HEADER_SIZE:
        if size >= 8:
            adaptation["magic_ok"] = data[0:8] == MAGIC
        if size >= 12:
            adaptation["header_len_present"] = True
            adaptation["header_len_declared"] = struct.unpack_from("<H", data, 10)[0]
        if size >= 36:
            adaptation["entry_count_declared"] = struct.unpack_from("<I", data, 32)[0]
        if size >= 40:
            adaptation["entry_offset_declared"] = struct.unpack_from("<I", data, 36)[0]
        if size >= 44:
            adaptation["checksum_algorithm"] = struct.unpack_from("<I", data, 40)[0]
        add_reason(adaptation, "HEADER_TRUNCATED")
        return make_record(
            item, data, "truncated", segment="header", offset=size,
            record_index=0, adaptation=adaptation,
            message=f"header truncated: expected 64 bytes, observed {size}",
        )

    adaptation["fixed_header_available"] = True
    adaptation["magic_ok"] = data[0:8] == MAGIC
    adaptation["version_ok"] = struct.unpack_from("<H", data, 8)[0] == FORMAT_VERSION
    adaptation["header_len_present"] = True
    header_length = struct.unpack_from("<H", data, 10)[0]
    entry_count = struct.unpack_from("<I", data, 32)[0]
    entry_offset = struct.unpack_from("<I", data, 36)[0]
    checksum_algorithm = struct.unpack_from("<I", data, 40)[0]
    adaptation["header_len_declared"] = header_length
    adaptation["entry_count_declared"] = entry_count
    adaptation["entry_offset_declared"] = entry_offset
    adaptation["checksum_algorithm"] = checksum_algorithm
    adaptation["header_len_at_least_fixed"] = header_length >= FIXED_HEADER_SIZE
    adaptation["header_len_four_byte_aligned"] = header_length % 4 == 0
    adaptation["entry_offset_matches_header_len"] = entry_offset == header_length
    adaptation["entry_count_in_envelope"] = (
        MIN_ENTRY_COUNT <= entry_count <= MAX_ENTRY_COUNT
    )
    algorithm_supported = checksum_algorithm == CRC_ALGORITHM_CRC32_IEEE

    if not adaptation["magic_ok"]:
        add_reason(adaptation, "BAD_MAGIC")
    if not adaptation["version_ok"]:
        add_reason(adaptation, "UNSUPPORTED_FORMAT_VERSION")
    if not adaptation["header_len_at_least_fixed"]:
        add_reason(adaptation, "HEADER_LEN_BELOW_FIXED")
    if not adaptation["header_len_four_byte_aligned"]:
        add_reason(adaptation, "HEADER_LEN_NOT_FOUR_BYTE_ALIGNED")
    if not adaptation["entry_count_in_envelope"]:
        add_reason(adaptation, "ENTRY_COUNT_OUT_OF_ENVELOPE")
    if not adaptation["entry_offset_matches_header_len"]:
        add_reason(adaptation, "ENTRY_OFFSET_MISMATCH")
    if not algorithm_supported:
        add_reason(adaptation, "UNSUPPORTED_CHECKSUM_ALGORITHM")

    rejected = (
        not adaptation["magic_ok"]
        or not adaptation["version_ok"]
        or not adaptation["header_len_at_least_fixed"]
        or not adaptation["header_len_four_byte_aligned"]
        or not adaptation["entry_count_in_envelope"]
        or not adaptation["entry_offset_matches_header_len"]
        or not algorithm_supported
    )
    if rejected:
        if not adaptation["magic_ok"]:
            offset = 0
        elif not adaptation["version_ok"]:
            offset = 8
        elif (
            not adaptation["header_len_at_least_fixed"]
            or not adaptation["header_len_four_byte_aligned"]
        ):
            offset = 10
        elif not adaptation["entry_count_in_envelope"]:
            offset = 32
        elif not adaptation["entry_offset_matches_header_len"]:
            offset = 36
        else:
            offset = 40
        return make_record(
            item, data, "adaptation_incompatible", segment="header", offset=offset,
            record_index=0, declared_count=entry_count, adaptation=adaptation,
            message=f"format adaptation rejected at header offset {offset}: {adaptation['reasons'][0]}",
        )

    if header_length > size:
        add_reason(adaptation, "HEADER_PADDING_TRUNCATED")
        return make_record(
            item, data, "truncated", segment="header_padding", offset=size,
            record_index=0, declared_count=entry_count, adaptation=adaptation,
            message=f"header_len {header_length} exceeds file size {size}",
        )

    position = header_length
    checked_entries = 0
    for record_index in range(1, entry_count + 1):
        if position + 4 > size:
            add_reason(adaptation, "LENGTH_PREFIX_TRUNCATED")
            return make_record(
                item, data, "truncated", segment="length_prefix", offset=size,
                record_index=record_index, declared_count=entry_count,
                checked_count=checked_entries, adaptation=adaptation,
                message=f"record {record_index} length prefix is truncated at EOF",
            )

        prefix_offset = position
        entry_length = struct.unpack_from("<I", data, position)[0]
        position += 4
        if entry_length < MIN_ENTRY_PAYLOAD or entry_length > MAX_ENTRY_PAYLOAD:
            add_reason(adaptation, "ENTRY_LENGTH_OUT_OF_RANGE")
            return make_record(
                item, data, "entry_length_out_of_range", segment="length_prefix",
                offset=prefix_offset, record_index=record_index,
                declared_count=entry_count, checked_count=checked_entries,
                adaptation=adaptation,
                message=(
                    f"record {record_index} length {entry_length} outside "
                    f"[{MIN_ENTRY_PAYLOAD}, {MAX_ENTRY_PAYLOAD}] at offset {prefix_offset}"
                ),
            )

        if position + entry_length > size:
            add_reason(adaptation, "RECORD_PAYLOAD_TRUNCATED")
            return make_record(
                item, data, "truncated", segment="record_payload", offset=size,
                record_index=record_index, declared_count=entry_count,
                checked_count=checked_entries, adaptation=adaptation,
                message=f"record {record_index} payload is truncated at EOF",
            )

        position += entry_length
        checked_entries += 1

    if position + TAIL_SIZE > size:
        add_reason(adaptation, "TAIL_CHECKSUM_TRUNCATED")
        return make_record(
            item, data, "truncated", segment="tail_checksum", offset=size,
            record_index=0, declared_count=entry_count,
            checked_count=checked_entries, adaptation=adaptation,
            message=f"tail checksum is truncated after {checked_entries} complete records",
        )

    if position + TAIL_SIZE < size:
        add_reason(adaptation, "UNEXPECTED_BYTES_BEFORE_TAIL")
        return make_record(
            item, data, "adaptation_incompatible", segment="eof", offset=position,
            record_index=0, declared_count=entry_count,
            checked_count=checked_entries, adaptation=adaptation,
            message="unexpected bytes remain before the final four-byte tail checksum",
        )

    stored_checksum = struct.unpack_from("<I", data, size - TAIL_SIZE)[0]
    computed_checksum = zlib.crc32(data[: size - TAIL_SIZE]) & 0xFFFFFFFF
    adaptation["checksum_available"] = True
    adaptation["stored_checksum"] = stored_checksum
    adaptation["computed_checksum"] = computed_checksum
    adaptation["checksum_match"] = stored_checksum == computed_checksum

    if stored_checksum != computed_checksum:
        add_reason(adaptation, "TAIL_CHECKSUM_MISMATCH")
        return make_record(
            item, data, "checksum_mismatch", segment="tail_checksum",
            offset=size - TAIL_SIZE, record_index=0, declared_count=entry_count,
            checked_count=checked_entries, stored_checksum=stored_checksum,
            computed_checksum=computed_checksum, adaptation=adaptation,
            message=(
                f"tail CRC32 mismatch at offset {size - TAIL_SIZE}: "
                f"stored=0x{stored_checksum:08x} computed=0x{computed_checksum:08x}"
            ),
        )

    return make_record(
        item, data, "ok", declared_count=entry_count,
        checked_count=checked_entries, stored_checksum=stored_checksum,
        computed_checksum=computed_checksum, adaptation=adaptation,
        message="block structure and tail CRC32 are valid",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Independent reference checker for tile blocks")
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--root", default=".")
    args = parser.parse_args()

    manifest_path = Path(args.manifest)
    root = Path(args.root).resolve()
    if not manifest_path.is_absolute():
        manifest_path = root / manifest_path
    rows = load_manifest(manifest_path)
    output_path = Path(args.output)
    if not output_path.is_absolute():
        output_path = root / output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)

    counts: dict[str, int] = {}
    with output_path.open("w", encoding="utf-8", newline="\n") as handle:
        for item in rows:
            record = check_block(item, root)
            counts[record["verdict"]] = counts.get(record["verdict"], 0) + 1
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({
        "reference": str(output_path),
        "blocks": len(rows),
        "counts": counts,
    }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
