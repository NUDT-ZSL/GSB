#!/usr/bin/env python3
"""Deterministic TVR1 corpus generator.

The benchmark corpus intentionally uses variable record lengths, UTF-8 device
names, blank/filler runs, all three rejection forms, and records that straddle
chunk boundaries.  The 384 MiB base and 3x corpus are byte-exact in size.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from tvstep_format import (
    EXT_I32,
    EXT_TEXT,
    EXT_U32,
    EXT_U64,
    PARAM_ALL,
    PARAM_HOLD_DURATION,
    PARAM_LOAD_RATE,
    PARAM_TEMPERATURE,
    PARAM_VACUUM,
    RecordOptions,
    build_record,
    padding_bytes,
)

MASK64 = (1 << 64) - 1
BASE_SLOTS = 65536
SLOT_BYTES = 6144
BASE_BYTES = 384 * 1024 * 1024
TRIPLE_SLOTS = BASE_SLOTS * 3
TRIPLE_BYTES = BASE_BYTES * 3

DEVICE_NAMES = (
    b"TV-01-\xe7\x9c\x9f\xe7\xa9\xba\xe8\x88\xb1",
    b"CRYO-07-\xe4\xbd\x8e\xe6\xb8\xa9\xe6\xb3\xb5",
    b"HEATER-03-\xe5\x8a\xa0\xe7\x83\xad\xe9\x98\xb5",
    b"VAC-12-\xe7\x9c\x9f\xe7\xa9\xba\xe8\xae\xa1",
    b"CTRL-05-\xe4\xb8\xbb\xe6\x8e\xa7",
    b"LOAD-09-\xe5\x8a\xa0\xe8\xbd\xbd\xe5\x8f\xb0",
)


class SplitMix64:
    def __init__(self, seed: int) -> None:
        self.state = seed & MASK64

    def next(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK64
        value = self.state
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & MASK64
        return (value ^ (value >> 31)) & MASK64


def aux_trace(index: int, length: int) -> str:
    prefix = f"TRACE-{index:08d}-STEP-{(index * 17) % 1000:03d}-"
    pattern = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    needed = max(0, length - len(prefix))
    suffix = (pattern * ((needed + len(pattern) - 1) // len(pattern)))[:needed]
    return prefix + suffix


def normal_spec(index: int, rng: SplitMix64) -> tuple[bytes, int, tuple[int, int, int, int], int, list[tuple[int, int, object]], bytes]:
    device = DEVICE_NAMES[index % len(DEVICE_NAMES)]
    if index % 11 == 0:
        device = device + f"-{index % 97:02d}".encode("ascii")
    step = index + 1
    load_rate = int(rng.next() % 2_000_001) - 1_000_000
    vacuum = 50 + int(rng.next() % 800_000)
    temperature = -19_600 + int(rng.next() % 31_600)
    hold = 10 + int(rng.next() % 7_190)
    presence = PARAM_ALL
    if index % 29 == 0:
        presence &= ~PARAM_VACUUM
        vacuum = 0
    if index % 37 == 0:
        presence &= ~PARAM_HOLD_DURATION
        hold = 0
    if index % 193 == 0:
        presence &= ~PARAM_LOAD_RATE
        load_rate = 0
    if index % 271 == 0:
        presence &= ~PARAM_TEMPERATURE
        temperature = 0

    aux_length = 3400 + int(rng.next() % 1201)
    fields: list[tuple[int, int, object]] = [
        (1, EXT_U32, (index * 1103515245 + 12345) & 0xFFFFFFFF),
        (2, EXT_I32, (index * 7919) % 65536 - 32768),
        (4, EXT_U64, (index * 0x9E3779B97F4A7C15) & MASK64),
        (3, EXT_TEXT, aux_trace(index, aux_length)),
    ]
    return device, step, (load_rate, vacuum, temperature, hold), presence, fields, b""


def one_record(index: int, rng: SplitMix64) -> tuple[bytes, str]:
    device, step, values, presence, fields, _ = normal_spec(index, rng)
    load_rate, vacuum, temperature, hold = values
    options = RecordOptions(record_sequence=step + 1000)
    category = "accepted"
    if index % 16384 == 4095:
        options.length_delta = 31
        category = "header_length_conflict"
    elif index % 16384 == 8191:
        options.length_delta = -31
        category = "header_length_conflict"
    elif index % 16384 == 12287:
        options.extension_count_override = 4
        options.extension_length_override = 0
        fields = []
        category = "extension_block_missing"
    elif index % 16384 == 16383:
        options.overrun_extension = True
        category = "extension_block_overrun"
    record = build_record(
        device,
        step,
        load_rate,
        vacuum,
        temperature,
        hold,
        presence,
        fields,
        options,
    )
    return record, category


def generate_scale(path: Path, slots: int, total_bytes: int, seed: int) -> dict[str, object]:
    rng = SplitMix64(seed)
    digest = hashlib.sha256()
    bytes_written = 0
    accepted = 0
    category_counts: dict[str, int] = {}

    def write(data: bytes) -> None:
        nonlocal bytes_written
        handle.write(data)
        digest.update(data)
        bytes_written += len(data)

    with path.open("wb") as handle:
        for index in range(slots - 1):
            record, category = one_record(index, rng)
            assert len(record) <= SLOT_BYTES
            write(record)
            write(padding_bytes(SLOT_BYTES - len(record)))
            if category == "accepted":
                accepted += 1
            category_counts[category] = category_counts.get(category, 0) + 1

        tail_record, _ = one_record(slots - 1, rng)
        tail_partial = tail_record[:3000]
        prefix_bytes = (slots - 1) * SLOT_BYTES
        filler = total_bytes - prefix_bytes - len(tail_partial)
        if filler < 0:
            raise RuntimeError("corpus target too small for truncation tail")
        write(padding_bytes(filler))
        write(tail_partial)
        category_counts["tail_truncated"] = 1

    if bytes_written != total_bytes:
        raise RuntimeError(
            f"{path}: wrote {bytes_written}, expected {total_bytes}"
        )
    return {
        "path": str(path),
        "slots": slots,
        "bytes": bytes_written,
        "sha256": digest.hexdigest(),
        "accepted_expected": accepted,
        "malformed_slots": category_counts,
    }


def generate_edge(out_dir: Path) -> dict[str, object]:
    edge_dir = out_dir / "edge"
    edge_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, object] = {"schema": "tvstep-edge-manifest/v1", "cases": {}}

    def put(name: str, data: bytes, description: str) -> None:
        path = edge_dir / name
        path.write_bytes(data)
        manifest["cases"][name] = {
            "path": str(path),
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "description": description,
        }

    put("empty.bin", b"", "empty batch")
    put("padding_only.bin", padding_bytes(4096), "only filler bytes and blank lines")

    single = build_record(
        "单条-真空舱-A".encode("utf-8"),
        1,
        12345,
        987,
        -19600,
        3600,
        PARAM_ALL,
        [(1, EXT_U32, 7), (3, EXT_TEXT, "single-record-扩展")],
        RecordOptions(record_sequence=1),
    )
    put("single.bin", single, "one complete record")

    records: list[bytes] = []
    categories: list[str] = []

    def add(data: bytes, category: str) -> None:
        records.append(data)
        categories.append(category)
        records.append(padding_bytes(64))

    full = build_record(
        b"FULL-MULTIBYTE-\xe6\xb0\xb4\xe5\xb9\xb3\xe8\xae\xa1",
        101,
        111,
        222,
        333,
        444,
        PARAM_ALL,
        [(1, EXT_U32, 9), (3, EXT_TEXT, "扩展-字段-逐字节可还原")],
        RecordOptions(record_sequence=101),
    )
    add(full, "accepted")
    partial = build_record(
        b"PARTIAL-FIELDS-\xe5\x8a\xa0\xe8\xbd\xbd\xe5\x8f\xb0",
        102,
        555,
        0,
        666,
        0,
        PARAM_LOAD_RATE | PARAM_TEMPERATURE,
        [(1, EXT_U32, 10)],
        RecordOptions(record_sequence=102),
    )
    add(partial, "accepted_missing_parameters")
    bad_long = build_record(
        b"BAD-LENGTH-LONG-\xe7\x9c\x9f\xe7\xa9\xba\xe8\x88\xb1",
        103,
        1,
        2,
        3,
        4,
        PARAM_ALL,
        [(1, EXT_U32, 11)],
        RecordOptions(record_sequence=103, length_delta=19),
    )
    add(bad_long, "header_length_conflict")
    good_after_long = build_record(
        b"AFTER-LONG-\xe4\xbd\x8e\xe6\xb8\xa9\xe6\xb3\xb5",
        104,
        7,
        8,
        9,
        10,
        PARAM_ALL,
        [(1, EXT_U32, 12)],
        RecordOptions(record_sequence=104),
    )
    add(good_after_long, "accepted")
    missing = build_record(
        b"EXT-MISSING-\xe6\xb3\xb5",
        105,
        1,
        2,
        3,
        4,
        PARAM_ALL,
        [],
        RecordOptions(
            record_sequence=105,
            extension_count_override=2,
            extension_length_override=0,
        ),
    )
    add(missing, "extension_block_missing")
    good_after_missing = build_record(
        b"AFTER-MISSING-\xe5\x8a\xa0\xe7\x83\xad\xe9\x98\xb5",
        106,
        11,
        12,
        13,
        14,
        PARAM_ALL,
        [(1, EXT_U32, 13)],
        RecordOptions(record_sequence=106),
    )
    add(good_after_missing, "accepted")
    overrun = build_record(
        b"EXT-OVERRUN-\xe7\x9c\x9f\xe7\xa9\xba\xe8\xae\xa1",
        107,
        1,
        2,
        3,
        4,
        PARAM_ALL,
        [(3, EXT_TEXT, "declared bytes exceed the extension block")],
        RecordOptions(record_sequence=107, overrun_extension=True),
    )
    add(overrun, "extension_block_overrun")
    good_after_overrun = build_record(
        b"AFTER-OVERRUN-\xe4\xb8\xbb\xe6\x8e\xa7",
        108,
        21,
        22,
        23,
        24,
        PARAM_ALL,
        [(1, EXT_U32, 14)],
        RecordOptions(record_sequence=108),
    )
    add(good_after_overrun, "accepted")
    bad_short = build_record(
        b"BAD-LENGTH-SHORT-\xe4\xbd\x8e\xe6\xb8\xa9\xe6\xb3\xb5",
        109,
        1,
        2,
        3,
        4,
        PARAM_ALL,
        [(1, EXT_U32, 15)],
        RecordOptions(record_sequence=109, length_delta=-17),
    )
    add(bad_short, "header_length_conflict")
    good_after_short = build_record(
        b"AFTER-SHORT-\xe7\x9c\x9f\xe7\xa9\xba\xe8\x88\xb1",
        110,
        31,
        32,
        33,
        34,
        PARAM_ALL,
        [(1, EXT_U32, 16)],
        RecordOptions(record_sequence=110),
    )
    add(good_after_short, "accepted")
    tail_whole = build_record(
        b"TAIL-TRUNCATED-\xe4\xb8\xbb\xe6\x8e\xa7",
        111,
        41,
        42,
        43,
        44,
        PARAM_ALL,
        [(3, EXT_TEXT, "tail payload that is cut before the trailer")],
        RecordOptions(record_sequence=111),
    )
    tail = tail_whole[: max(0, len(tail_whole) - TRAILER_CUT)]
    records.append(tail)
    categories.append("tail_truncated")
    manifest["cases"]["recovery.bin"] = {
        "path": str(edge_dir / "recovery.bin"),
        "bytes": sum(len(part) for part in records),
        "sha256": hashlib.sha256(b"".join(records)).hexdigest(),
        "description": "malformed records interleaved with valid records",
        "expected_categories": categories,
    }
    (edge_dir / "recovery.bin").write_bytes(b"".join(records))

    small_rng = SplitMix64(20261211)
    small: list[bytes] = []
    small_expected = 0
    for index in range(512):
        record, category = one_record(index, small_rng)
        small.append(record)
        small.append(padding_bytes(300))
        if category == "accepted":
            small_expected += 1
    put(
        "small_512.bin",
        b"".join(small),
        "512 variable-length records with 300-byte filler runs",
    )
    manifest["cases"]["small_512.bin"]["accepted_expected"] = small_expected
    (edge_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifest


TRAILER_CUT = 17


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--skip-scale", action="store_true")
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    edge = generate_edge(args.out)
    print(json.dumps({"edge_cases": len(edge["cases"])}, ensure_ascii=False))

    if args.skip_scale:
        return
    base_dir = args.out / "base"
    triple_dir = args.out / "triple"
    base_dir.mkdir(parents=True, exist_ok=True)
    triple_dir.mkdir(parents=True, exist_ok=True)

    base = generate_scale(base_dir / "benchmark.bin", BASE_SLOTS, BASE_BYTES, 20261211)
    triple = generate_scale(
        triple_dir / "benchmark.bin", TRIPLE_SLOTS, TRIPLE_BYTES, 20261212
    )
    (base_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schema": "tvstep-scale-manifest/v1",
                "scale": "base",
                "target_bytes": BASE_BYTES,
                "target_records": BASE_SLOTS,
                **base,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (triple_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schema": "tvstep-scale-manifest/v1",
                "scale": "triple",
                "target_bytes": TRIPLE_BYTES,
                "target_records": TRIPLE_SLOTS,
                **triple,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"base": base, "triple": triple}, indent=2))


if __name__ == "__main__":
    main()
