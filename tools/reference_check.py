#!/usr/bin/env python3
"""Independent per-frame reference checker for the GSB delivery.

This module is intentionally implemented in pure Python with a separate,
straightforward binary walker (``struct`` + length-prefixed slicing). It is the
independent oracle used to verify:

1. ``frames.bin`` parsed by this walker matches the generator-produced
   ``reference.tsv`` (the whole-block per-frame reference attribution);
2. every kernel dump TSV (block query path or chunk-fed streaming path) matches
   ``reference.tsv`` column by column, including offset/length and hex notes;
3. ``summary.tsv`` matches an aggregation recomputed from the reference rows;
4. the FNV-1a canonical checksum reported by ``gsb-bench`` matches a Python
   reimplementation over the reference records.

It can be used as a library by ``tools/run_benchmark.py`` or standalone:

    python3 tools/reference_check.py verify --tier report/data/base \
        --dumps report/results/dumps/base_fast_query.tsv ...
"""

from __future__ import annotations

import argparse
import csv
import json
import struct
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

MAGIC = b"GSF1"
HEADER_STRUCT = struct.Struct("<4sIIBBBHQi")
HEADER_LEN = HEADER_STRUCT.size  # 29
FNV_OFFSET = 0xCBF29CE484222325
FNV_PRIME = 0x100000001B3
MASK64 = (1 << 64) - 1

TSV_COLUMNS = [
    "seq",
    "offset",
    "frame_len",
    "category",
    "batch",
    "spectrum",
    "timestamp_ns",
    "weight_g",
    "note_hex",
]


def iter_binary_frames(bin_path: str | Path) -> Iterable[dict]:
    """Walk frames.bin independently; yield decoded frame dicts in order."""
    path = Path(bin_path)
    offset = 0
    with path.open("rb") as fh:
        while True:
            header = fh.read(HEADER_LEN)
            if not header:
                return
            if len(header) < HEADER_LEN:
                raise ValueError(
                    f"{path}: truncated header at offset {offset} "
                    f"({len(header)} bytes)"
                )
            magic, total, seq, cat_len, batch_len, spec_len, note_len, ts, weight = (
                HEADER_STRUCT.unpack(header)
            )
            if magic != MAGIC:
                raise ValueError(
                    f"{path}: bad magic {magic!r} at offset {offset}"
                )
            payload_start = offset + HEADER_LEN
            category = fh.read(cat_len)
            batch = fh.read(batch_len)
            spectrum = fh.read(spec_len)
            note = fh.read(note_len)
            expected_payload = cat_len + batch_len + spec_len + note_len
            if len(category) < cat_len or len(batch) < batch_len or \
                    len(spectrum) < spec_len or len(note) < note_len:
                raise ValueError(f"{path}: truncated payload at frame seq {seq}")
            if HEADER_LEN + expected_payload != total:
                raise ValueError(
                    f"{path}: length arithmetic mismatch at seq {seq}: "
                    f"total={total} payload={expected_payload}"
                )
            yield {
                "seq": seq,
                "offset": offset,
                "frame_len": total,
                "category": category.decode("utf-8"),
                "batch": batch.decode("utf-8"),
                "spectrum": spectrum.decode("utf-8"),
                "timestamp_ns": ts,
                "weight_g": weight,
                "note": note,
            }
            offset += total


def read_tsv_rows(tsv_path: str | Path) -> List[List[str]]:
    rows: List[List[str]] = []
    with Path(tsv_path).open("r", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh, delimiter="\t")
        for index, row in enumerate(reader):
            if index == 0 and row and row[0] == "seq":
                continue
            rows.append(row)
    return rows


def compare_independent_to_reference(tier_dir: str | Path,
                                    max_examples: int = 10) -> dict:
    tier = Path(tier_dir)
    ref_rows = read_tsv_rows(tier / "reference.tsv")
    binary_frames = list(iter_binary_frames(tier / "frames.bin"))
    mismatches: List[dict] = []

    if len(binary_frames) != len(ref_rows):
        mismatches.append({
            "row": -1,
            "field": "row_count",
            "independent": len(binary_frames),
            "reference": len(ref_rows),
        })

    for i, (frame, row) in enumerate(zip(binary_frames, ref_rows)):
        expected_note_hex = frame["note"].hex()
        expected = [
            str(frame["seq"]),
            str(frame["offset"]),
            str(frame["frame_len"]),
            frame["category"],
            frame["batch"],
            frame["spectrum"],
            str(frame["timestamp_ns"]),
            str(frame["weight_g"]),
            expected_note_hex,
        ]
        if len(row) != len(TSV_COLUMNS):
            mismatches.append({"row": i, "field": "column_count",
                               "independent": len(TSV_COLUMNS),
                               "reference": len(row)})
            continue
        for col, (want, got) in enumerate(zip(expected, row)):
            if want != got:
                mismatches.append({
                    "row": i,
                    "seq": row[0],
                    "field": TSV_COLUMNS[col],
                    "independent": want[:120],
                    "reference": got[:120],
                })
                if len(mismatches) >= max_examples:
                    return {"ok": False, "frames": len(ref_rows),
                            "compared": i + 1, "mismatches": mismatches,
                            "truncated_examples": True}
    return {"ok": not mismatches, "frames": len(ref_rows),
            "compared": min(len(binary_frames), len(ref_rows)),
            "mismatches": mismatches}


def compare_dump_to_reference(dump_path: str | Path,
                             reference_path: str | Path,
                             max_examples: int = 10) -> dict:
    ref_rows = read_tsv_rows(reference_path)
    dump_rows = read_tsv_rows(dump_path)
    mismatches: List[dict] = []
    if len(dump_rows) != len(ref_rows):
        mismatches.append({"row": -1, "field": "row_count",
                           "dump": len(dump_rows), "reference": len(ref_rows)})

    for i, (dump_row, ref_row) in enumerate(zip(dump_rows, ref_rows)):
        if len(dump_row) != len(TSV_COLUMNS):
            mismatches.append({"row": i, "field": "column_count",
                               "dump": len(dump_row),
                               "reference": len(ref_row)})
            continue
        for col, (got, want) in enumerate(zip(dump_row, ref_row)):
            if got != want:
                mismatches.append({
                    "row": i,
                    "seq": dump_row[0] if dump_row else "?",
                    "field": TSV_COLUMNS[col],
                    "dump": got[:160],
                    "reference": want[:160],
                })
                if len(mismatches) >= max_examples:
                    return {"ok": False, "rows": len(ref_rows),
                            "compared": i + 1, "mismatches": mismatches,
                            "truncated_examples": True}
    return {"ok": not mismatches, "rows": len(ref_rows),
            "compared": min(len(dump_rows), len(ref_rows)),
            "mismatches": mismatches}


def recompute_summary(reference_path: str | Path) -> Dict[str, Tuple[int, int]]:
    agg: Dict[str, List[int]] = {}
    for row in read_tsv_rows(reference_path):
        category = row[3]
        count, weight = agg.setdefault(category, [0, 0])
        agg[category][0] += 1
        agg[category][1] += int(row[7])
    return {category: (values[0], values[1]) for category, values in agg.items()}


def compare_dump_by_seq(dump_path: str | Path,
                       reference_path: str | Path) -> dict:
    """Compare dumps that may miss/duplicate rows (legacy chunk processor).

    Joins rows on the ``seq`` column and counts missing frames plus field-level
    differences. Used only to quantify the historical defect reproduction;
    every kernel dump is checked lockstep with compare_dump_to_reference.
    """
    ref_by_seq: Dict[str, List[str]] = {}
    for row in read_tsv_rows(reference_path):
        ref_by_seq[row[0]] = row
    dump_by_seq: Dict[str, List[str]] = {}
    duplicate_seqs = 0
    for row in read_tsv_rows(dump_path):
        if row[0] in dump_by_seq:
            duplicate_seqs += 1
        dump_by_seq[row[0]] = row

    missing: List[str] = []
    differing_rows = 0
    differing_cells = 0
    examples: List[dict] = []
    for seq, ref_row in ref_by_seq.items():
        dump_row = dump_by_seq.get(seq)
        if dump_row is None:
            missing.append(seq)
            continue
        row_diff = 0
        for col, (got, want) in enumerate(zip(dump_row, ref_row)):
            if got != want:
                differing_cells += 1
                row_diff += 1
                if len(examples) < 10:
                    examples.append({"seq": seq, "field": TSV_COLUMNS[col],
                                     "dump": got[:160], "reference": want[:160]})
        if row_diff:
            differing_rows += 1
    extra_seqs = sorted(set(dump_by_seq) - set(ref_by_seq))
    return {
        "reference_frames": len(ref_by_seq),
        "dump_rows": len(dump_by_seq),
        "missing_frames": len(missing),
        "missing_examples": missing[:20],
        "differing_rows": differing_rows,
        "differing_cells": differing_cells,
        "duplicate_seqs": duplicate_seqs,
        "extra_seqs": len(extra_seqs),
        "examples": examples,
        "defective_entries": len(missing) + differing_rows + duplicate_seqs + len(extra_seqs),
    }


def verify_summary(tier_dir: str | Path) -> dict:
    tier = Path(tier_dir)
    expected = recompute_summary(tier / "reference.tsv")
    actual: Dict[str, Tuple[int, int]] = {}
    with (tier / "summary.tsv").open("r", encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh, delimiter="\t")
        for index, row in enumerate(reader):
            if index == 0 and row and row[0] == "category":
                continue
            if not row:
                continue
            actual[row[0]] = (int(row[1]), int(row[2]))
    mismatches = []
    for category, want in expected.items():
        got = actual.get(category)
        if got != want:
            mismatches.append({"category": category, "expected": want, "actual": got})
    for category in actual:
        if category not in expected:
            mismatches.append({"category": category, "expected": None,
                               "actual": actual[category]})
    return {"ok": not mismatches, "categories": len(expected),
            "mismatches": mismatches}


def fnv1a_canonical_checksum(reference_path: str | Path) -> str:
    """Python twin of gsb::CanonicalChecksum over seq-ordered reference rows."""
    h = FNV_OFFSET

    def update(data: bytes) -> None:
        nonlocal h
        for byte in data:
            h ^= byte
            h = (h * FNV_PRIME) & MASK64

    for row in read_tsv_rows(reference_path):
        seq = int(row[0])
        ts = int(row[6])
        weight = int(row[7])
        update(struct.pack("<I", seq))
        update(struct.pack("<Q", ts))
        update(struct.pack("<Q", weight & MASK64))
        for text, is_hex in ((row[3], False), (row[4], False),
                             (row[5], False), (row[8], True)):
            raw = bytes.fromhex(text) if is_hex else text.encode("utf-8")
            update(struct.pack("<I", len(raw)))
            update(raw)
    return f"{h:016x}"


def verify_tier(tier_dir: str | Path, dump_paths: Optional[Iterable[str | Path]] = None,
                checksum_json: Optional[dict] = None) -> dict:
    tier = Path(tier_dir)
    result: dict = {
        "tier": tier.name,
        "independent_parse": compare_independent_to_reference(tier),
        "summary": verify_summary(tier),
        "dumps": [],
        "checksum": None,
    }
    expected_checksum = fnv1a_canonical_checksum(tier / "reference.tsv")
    result["checksum_reference"] = expected_checksum
    if checksum_json is not None:
        bench_checksum = (checksum_json.get("dump") or {}).get("checksum_fnv1a")
        result["checksum_bench"] = bench_checksum
        result["checksum_ok"] = bench_checksum == expected_checksum
    else:
        result["checksum_ok"] = True
    for dump in dump_paths or []:
        comparison = compare_dump_to_reference(dump, tier / "reference.tsv")
        comparison["dump"] = str(Path(dump).name)
        result["dumps"].append(comparison)
    result["ok"] = (
        result["independent_parse"]["ok"]
        and result["summary"]["ok"]
        and result["checksum_ok"]
        and all(d["ok"] for d in result["dumps"])
    )
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["verify"])
    parser.add_argument("--tier", required=True)
    parser.add_argument("--dumps", nargs="*", default=[])
    parser.add_argument("--json-out")
    args = parser.parse_args(argv)
    result = verify_tier(args.tier, args.dumps)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.json_out:
        Path(args.json_out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
