#!/usr/bin/env python3
"""Deterministic GLZ1 corpus generator for the glaze prefix-family kernel.

The generator only creates input corpora and a provenance manifest.  The
independent oracle is tools/reference.py and never imports this module's
generation logic.
"""

from __future__ import annotations

import argparse
import json
import random
import struct
import statistics
from pathlib import Path
from typing import Any

MAGIC = b"GLZ1"
HEADER_STRUCT = struct.Struct("<4sHHIIQQQQ")
RECORD_STRUCT = struct.Struct("<QII")
HEADER_SIZE = 64

PROFILES: dict[str, dict[str, int | float]] = {
    "smoke": {
        "batches": 48,
        "families": 6,
        "trunk_min": 4,
        "trunk_max": 10,
        "tail_min": 1,
        "tail_max": 12,
        "dup_rate": 0.35,
        "long_probability": 0.0,
        "max_length": 64,
    },
    "edge": {
        "batches": 128,
        "families": 16,
        "trunk_min": 4,
        "trunk_max": 12,
        "tail_min": 1,
        "tail_max": 40,
        "dup_rate": 0.45,
        "long_probability": 0.08,
        "max_length": 20000,
    },
    "correctness": {
        "batches": 320,
        "families": 32,
        "trunk_min": 8,
        "trunk_max": 64,
        "tail_min": 1,
        "tail_max": 500,
        "dup_rate": 0.32,
        "long_probability": 0.10,
        "max_length": 20000,
    },
    "order": {
        "batches": 240,
        "families": 24,
        "trunk_min": 8,
        "trunk_max": 48,
        "tail_min": 1,
        "tail_max": 240,
        "dup_rate": 0.30,
        "long_probability": 0.0,
        "max_length": 2000,
    },
    "perf": {
        "batches": 1600,
        "families": 64,
        "trunk_min": 16,
        "trunk_max": 1024,
        "tail_min": 1,
        "tail_max": 512,
        "dup_rate": 0.25,
        "long_probability": 0.0,
        "max_length": 4096,
    },
    "memory": {
        "batches": 1000,
        "families": 100,
        "trunk_min": 2000,
        "trunk_max": 12000,
        "tail_min": 1,
        "tail_max": 2000,
        "dup_rate": 0.90,
        "long_probability": 0.0,
        "max_length": 20000,
    },
}


def positive_int(value: str, option: str, minimum: int = 1) -> int:
    try:
        result = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{option} must be an integer") from exc
    if result < minimum:
        raise argparse.ArgumentTypeError(f"{option} must be >= {minimum}")
    return result


def write_glz(path: Path, records: list[dict[str, Any]], seed: int, cutoff: int) -> None:
    total_codes = sum(len(record["codes"]) for record in records)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        header = HEADER_STRUCT.pack(
            MAGIC,
            1,
            HEADER_SIZE,
            0,
            cutoff,
            seed & 0xFFFFFFFFFFFFFFFF,
            len(records),
            total_codes,
            0,
        )
        assert len(header) == 48
        handle.write(header + b"\x00" * (HEADER_SIZE - len(header)))
        for record in records:
            codes = record["codes"]
            handle.write(RECORD_STRUCT.pack(record["batch_id"], len(codes), 0))
            handle.write(struct.pack(f"<{len(codes)}I", *codes))


def length_histogram(lengths: list[int]) -> dict[str, int]:
    bins = [
        ("2-4", 2, 4),
        ("5-16", 5, 16),
        ("17-64", 17, 64),
        ("65-256", 65, 256),
        ("257-1024", 257, 1024),
        ("1025-4096", 1025, 4096),
        ("4097-20000", 4097, 20000),
    ]
    return {
        name: sum(low <= length <= high for length in lengths)
        for name, low, high in bins
    }


def build_records(config: dict[str, int | float], seed: int, profile: str):
    rng = random.Random(seed)
    batch_count = int(config["batches"])
    family_count = int(config["families"])
    records: list[dict[str, Any]] = []
    families: list[dict[str, Any]] = []
    next_batch_id = 1

    base_count = batch_count // family_count
    remainder = batch_count % family_count

    for family_index in range(family_count):
        family_rng = random.Random(seed * 1_000_003 + family_index + 17)
        count = base_count + (1 if family_index < remainder else 0)
        marker = 100_000 + family_index * 1009
        trunk_len = family_rng.randint(int(config["trunk_min"]), int(config["trunk_max"]))
        trunk = [marker]
        trunk.extend(family_rng.randint(0, 0xFFFFFFFF) for _ in range(trunk_len - 1))

        family_codes: list[list[int]] = []
        family_ids: list[int] = []
        duplicate_batches = 0
        for local_index in range(count):
            is_duplicate = bool(family_codes) and rng.random() < float(config["dup_rate"])
            if is_duplicate:
                codes = list(rng.choice(family_codes))
                kind = "exact_duplicate"
                duplicate_batches += 1
            else:
                long_tail = rng.random() < float(config["long_probability"])
                if long_tail:
                    tail_max = max(1, int(config["max_length"]) - trunk_len)
                    tail_len = family_rng.randint(
                        max(1, int(config["tail_max"])), tail_max
                    )
                else:
                    tail_len = family_rng.randint(
                        int(config["tail_min"]), int(config["tail_max"])
                    )
                tail_len = min(tail_len, max(0, int(config["max_length"]) - trunk_len))
                codes = list(trunk)
                codes.extend(family_rng.randint(0, 0xFFFFFFFF) for _ in range(tail_len))
                kind = "original_prefix_family"

            batch_id = next_batch_id
            next_batch_id += 1
            records.append(
                {
                    "batch_id": batch_id,
                    "codes": codes,
                    "intended_family": f"SEED-F{family_index + 1:03d}",
                    "kind": kind,
                }
            )
            family_codes.append(codes)
            family_ids.append(batch_id)

        lengths = [len(codes) for codes in family_codes]
        families.append(
            {
                "intended_family": f"SEED-F{family_index + 1:03d}",
                "marker_code": marker,
                "shared_trunk_length": trunk_len,
                "batch_count": count,
                "batch_ids": family_ids,
                "length_min": min(lengths),
                "length_max": max(lengths),
                "length_mean": round(statistics.fmean(lengths), 3),
                "first_common_prefix_sample": trunk[: min(16, trunk_len)],
                "exact_duplicate_batches": duplicate_batches,
            }
        )

    special: list[dict[str, Any]] = []
    if profile in {"edge", "smoke", "correctness"}:
        special_sequences = [
            [0x7EEEE001, 1, 2],
            [0x7EEEE001, 1, 2, 3],
            [0x7EEEE001, 1, 2, 3, 4],
            [0x7EEEE002, 9],
            [0x7EEEE002, 9],
            [0x00000000, 0x00000000, 0x00000000],
            [0xFFFFFFFF, 0x00000000],
            [0x00000000, 0xFFFFFFFF],
            [0x12345678, 0x9ABCDEF0, 0x00000001],
            [0x12345678, 0x9ABCDEF0, 0x00000002],
        ]
        for codes in special_sequences:
            batch_id = next_batch_id
            next_batch_id += 1
            record = {
                "batch_id": batch_id,
                "codes": codes,
                "intended_family": "SEED-SPECIAL",
                "kind": "boundary_fixture",
            }
            records.append(record)
            special.append(
                {"batch_id": batch_id, "codes": codes, "kind": record["kind"]}
            )

    return records, families, special


def write_notes(path: Path, manifest: dict[str, Any]) -> None:
    lines = [
        "# GLZ1 试制批次语料说明",
        "",
        f"- Profile: `{manifest['profile']}`",
        f"- Seed: `{manifest['seed']}`",
        f"- Prefix policy cutoff: `{manifest['cutoff']}`",
        f"- Batches: {manifest['batch_count']}",
        f"- Encoding codes: {manifest['total_codes']}",
        f"- Length range: {manifest['length_min']}..{manifest['length_max']}",
        f"- Length histogram: `{json.dumps(manifest['length_histogram'], ensure_ascii=False)}`",
        "",
        "## 种子前缀族",
        "",
        "| 种子族 | 标记码 | 共享主干长度 | 批次数 | 长度范围 | 完全重复批次 | 批次号 |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for family in manifest["families"]:
        lines.append(
            f"| {family['intended_family']} | {family['marker_code']} | "
            f"{family['shared_trunk_length']} | {family['batch_count']} | "
            f"{family['length_min']}..{family['length_max']} | "
            f"{family['exact_duplicate_batches']} | "
            f"{', '.join(map(str, family['batch_ids'][:12]))}"
            + (" ..." if len(family["batch_ids"]) > 12 else "")
            + " |"
        )
    if manifest.get("special_fixtures"):
        lines.extend(["", "## 边界夹具", ""])
        for item in manifest["special_fixtures"]:
            lines.append(f"- Batch `{item['batch_id']}`: `{item['codes']}`")
    lines.extend(
        [
            "",
            "## 复现方式",
            "",
            "```bash",
            f"python3 tools/generate_corpus.py --profile {manifest['profile']} "
            f"--out-dir {manifest['out_dir']} --seed {manifest['seed']}",
            "python3 tools/reference.py --input corpus.glz --output reference.json",
            "```",
            "",
            "The kernel never reads this manifest or the seed family labels; grouping is "
            "derived solely from the unsigned integer sequences in `corpus.glz`.",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=sorted(PROFILES), default="smoke")
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--cutoff", type=positive_int, default=4)
    parser.add_argument("--batches", type=lambda x: positive_int(x, "--batches"))
    parser.add_argument("--families", type=lambda x: positive_int(x, "--families"))
    parser.add_argument("--dup-rate", type=float)
    parser.add_argument("--shard-count", type=lambda x: positive_int(x, "--shard-count"), default=8)
    parser.add_argument(
        "--variants",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="also write shuffled, reversed, and shard variants",
    )
    args = parser.parse_args()

    config = dict(PROFILES[args.profile])
    if args.batches is not None:
        config["batches"] = args.batches
    if args.families is not None:
        config["families"] = args.families
    if args.dup_rate is not None:
        if not 0.0 <= args.dup_rate <= 1.0:
            parser.error("--dup-rate must be in [0, 1]")
        config["dup_rate"] = args.dup_rate
    if int(config["families"]) > int(config["batches"]):
        parser.error("--families cannot exceed --batches")

    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    records, families, special = build_records(config, args.seed, args.profile)
    lengths = [len(record["codes"]) for record in records]

    write_glz(out_dir / "corpus.glz", records, args.seed, args.cutoff)

    variant_files = ["corpus.glz"]
    if args.variants:
        shuffle_rng = random.Random(args.seed ^ 0x51A7E)
        shuffled = list(records)
        shuffle_rng.shuffle(shuffled)
        write_glz(out_dir / "shuffled.glz", shuffled, args.seed, args.cutoff)
        write_glz(out_dir / "reversed.glz", list(reversed(records)), args.seed, args.cutoff)

        shard_dir = out_dir / "shards"
        shard_dir.mkdir(exist_ok=True)
        round_robin: list[list[dict[str, Any]]] = [[] for _ in range(args.shard_count)]
        for index, record in enumerate(records):
            round_robin[index % args.shard_count].append(record)
        for index, shard_records in enumerate(round_robin):
            write_glz(
                shard_dir / f"round-robin-{index:03d}.glz",
                shard_records,
                args.seed,
                args.cutoff,
            )

        range_count = 4
        chunk_size = (len(records) + range_count - 1) // range_count
        for index in range(range_count):
            chunk = records[index * chunk_size : (index + 1) * chunk_size]
            write_glz(shard_dir / f"range-{index:03d}.glz", chunk, args.seed, args.cutoff)
        variant_files.extend(
            [
                "shuffled.glz",
                "reversed.glz",
                f"shards/round-robin-000..{args.shard_count - 1:03d}.glz",
                "shards/range-000..003.glz",
            ]
        )

    manifest = {
        "schema": "glaze-corpus-manifest/v1",
        "profile": args.profile,
        "out_dir": str(out_dir),
        "seed": args.seed,
        "cutoff": args.cutoff,
        "generator": "tools/generate_corpus.py",
        "batch_count": len(records),
        "family_count": len(families),
        "total_codes": sum(lengths),
        "length_min": min(lengths),
        "length_max": max(lengths),
        "length_mean": round(statistics.fmean(lengths), 3),
        "length_histogram": length_histogram(lengths),
        "families": families,
        "special_fixtures": special,
        "variant_files": variant_files,
    }
    (out_dir / "corpus-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_notes(out_dir / "corpus-notes.md", manifest)
    print(
        f"generated {len(records)} batches / {manifest['total_codes']} codes "
        f"in {out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
