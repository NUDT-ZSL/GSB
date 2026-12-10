#!/usr/bin/env python3
"""Generate deterministic phytoplankton count ledgers and boundary variants."""

from __future__ import annotations

import argparse
import csv
import json
import random
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

HEADER = [
    "station",
    "voyage",
    "category",
    "length_bin",
    "effective_length",
    "count",
    "duplicate",
    "missing",
    "length_version",
]

BASE_CATEGORIES = [f"C{i:02d}" for i in range(1, 7)]
TRIPLE_CATEGORIES = [f"C{i:02d}" for i in range(1, 9)]
CATEGORY_WEIGHTS = [0.42, 0.22, 0.14, 0.09, 0.065, 0.035, 0.02, 0.01]
BOUNDARIES = [100, 500, 1000, 5000]


@dataclass(frozen=True)
class Row:
    station: str
    voyage: str
    category: str
    length_bin: str
    effective_length: str
    count: int
    duplicate: int = 0
    missing: int = 0
    length_version: str = "effective-length-v1"


def length_bin(length: Decimal) -> str:
    if length < Decimal("100"):
        return "0-100"
    if length < Decimal("500"):
        return "100-500"
    if length < Decimal("1000"):
        return "500-1000"
    if length < Decimal("5000"):
        return "1000-5000"
    return "5000-extreme"


def deterministic_rows(scale: int, include_boundary_voyage: bool = False) -> list[Row]:
    stations = [f"S{i:02d}" for i in range(1, 13)] if scale == 3 else [
        f"S{i:02d}" for i in range(1, 9)
    ]
    voyages = [f"V{i:02d}" for i in range(1, 7)] if scale == 3 else [
        f"V{i:02d}" for i in range(1, 5)
    ]
    categories = TRIPLE_CATEGORIES if scale == 3 else BASE_CATEGORIES
    base_observations = 120 if scale == 1 else 360
    rows: list[Row] = []

    for s_index, station in enumerate(stations, start=1):
        for v_index, voyage in enumerate(voyages, start=1):
            for c_index, category in enumerate(categories, start=1):
                if station == "S03":
                    # Dedicated one-sequence station: exactly one row, count=1.
                    if v_index == 1 and c_index == 1:
                        rows.append(
                            Row(
                                station,
                                voyage,
                                category,
                                "0-100",
                                "37",
                                1,
                            )
                        )
                    continue

                if station == "S02" and category == categories[-1]:
                    count = 0
                else:
                    weight = CATEGORY_WEIGHTS[(c_index - 1) % len(CATEGORY_WEIGHTS)]
                    wave = 1 + ((s_index * 3 + v_index * 5 + c_index * 7) % 11) / 100.0
                    count = max(0, int(base_observations * weight * wave))
                    if station == "S07" and category == categories[-1]:
                        count = 1 if v_index in (1, 3) else 0
                    if scale == 3:
                        count = count * 3

                if station == "S04":
                    length = Decimal("250")
                else:
                    length = Decimal(80 + (v_index * 37 + c_index * 53 + s_index * 11) % 1700)
                    if category == categories[-1]:
                        length = Decimal(900 + s_index * 13)
                missing = 1 if station == "S05" and (v_index + c_index) % 7 == 0 else 0
                rows.append(
                    Row(
                        station,
                        voyage,
                        category,
                        length_bin(length),
                        str(length),
                        count,
                        missing=missing,
                    )
                )

                if station == "S06" and (v_index + c_index) % 5 == 0 and count > 0:
                    # A conflicting duplicate return: same count, deliberately
                    # changed effective length. It must not alter the primary.
                    rows.append(
                        Row(
                            station,
                            voyage,
                            category,
                            length_bin(length),
                            str(length * 3),
                            count,
                            duplicate=1,
                            missing=missing,
                        )
                    )

    if include_boundary_voyage:
        for s_index, station in enumerate(stations, start=1):
            for c_index, category in enumerate(categories, start=1):
                if station == "S03":
                    continue
                length = Decimal(1000) if c_index == len(categories) - 1 else Decimal(
                    180 + (s_index * 19 + c_index * 31) % 700
                )
                count = 1000 if c_index == len(categories) else 40 + c_index
                rows.append(
                    Row(
                        station,
                        "V_BOUNDARY",
                        category,
                        "500-1000" if length == 1000 else length_bin(length),
                        str(length),
                        count,
                    )
                )
            if station != "S03":
                rows.append(
                    Row(
                        station,
                        "V_BOUNDARY",
                        categories[-1],
                        "5000-extreme",
                        "1000000000",
                        1,
                    )
                )
    return rows


def write_ledger(path: Path, rows: list[Row], *, shuffle_seed: int | None = None) -> None:
    output_rows = list(rows)
    if shuffle_seed is not None:
        random.Random(shuffle_seed).shuffle(output_rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(HEADER)
        for row in output_rows:
            writer.writerow(
                [
                    row.station,
                    row.voyage,
                    row.category,
                    row.length_bin,
                    row.effective_length,
                    row.count,
                    row.duplicate,
                    row.missing,
                    row.length_version,
                ]
            )


def write_half_scale(path: Path, rows: list[Row]) -> None:
    halved = [
        Row(
            row.station,
            row.voyage,
            row.category,
            row.length_bin,
            str(Decimal(row.effective_length) / Decimal(2)),
            row.count,
            row.duplicate,
            row.missing,
            row.length_version,
        )
        for row in rows
    ]
    write_ledger(path, halved)


def write_duplicate_variant(path: Path, rows: list[Row]) -> None:
    variants = list(rows)
    for index, row in enumerate(rows):
        if index % 7 == 0:
            variants.append(
                Row(
                    row.station,
                    row.voyage,
                    row.category,
                    row.length_bin,
                    str(Decimal(row.effective_length) * Decimal("1.75")),
                    row.count,
                    duplicate=1,
                    missing=row.missing,
                )
            )
    write_ledger(path, variants)


def write_dense_variant(path: Path, rows: list[Row], repeat: int = 100) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(HEADER)
        for _ in range(repeat):
            for row in rows:
                writer.writerow(
                    [
                        row.station,
                        row.voyage,
                        row.category,
                        row.length_bin,
                        row.effective_length,
                        row.count,
                        row.duplicate,
                        row.missing,
                        row.length_version,
                    ]
                )


def write_specs(out: Path, categories: list[str]) -> None:
    (out / "taxonomy.txt").write_text(
        "version=category-v1\n"
        "description=本地类别体系；每行一个浮游生物类别标签\n"
        + "\n".join(f"category={category}" for category in categories)
        + "\n",
        encoding="utf-8",
    )
    (out / "length_spec.txt").write_text(
        "version=effective-length-v1\n"
        "basis=count_times_effective_sequence_length\n"
        "description=类别占比=Σ(观测计数×有效序列长度)/同站全部类别加权长度\n"
        "missing_length=1\n"
        "extreme_length=500000\n"
        "bin_boundaries=100,500,1000,5000\n"
        "boundary_labels=5000-extreme\n"
        "note=观测计数与有效长度完整记录即使缺测标记为1也保留；重复回传标记记录不得进入主分母。\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("artifacts/corpus"))
    parser.add_argument("--seed", type=int, default=20261211)
    args = parser.parse_args()
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)

    base = deterministic_rows(1)
    triple = deterministic_rows(3)
    target_triple_rows = len(base) * 3
    while len(triple) > target_triple_rows:
        removable = next(
            (index for index in range(len(triple) - 1, -1, -1) if triple[index].duplicate),
            len(triple) - 1,
        )
        triple.pop(removable)
    filler_index = 0
    while len(triple) < target_triple_rows:
        source = base[filler_index % len(base)]
        triple.append(
            Row(
                source.station,
                source.voyage,
                source.category,
                source.length_bin,
                source.effective_length,
                source.count,
                duplicate=1,
                missing=source.missing,
            )
        )
        filler_index += 1
    boundary = deterministic_rows(1, include_boundary_voyage=True)

    write_ledger(out / "base" / "ledger.csv", base)
    write_ledger(out / "base" / "ledger_shuffled.csv", base, shuffle_seed=args.seed)
    write_half_scale(out / "half" / "ledger.csv", base)
    write_duplicate_variant(out / "duplicate" / "ledger.csv", base)
    write_ledger(out / "boundary" / "ledger_without.csv", base)
    write_ledger(out / "boundary" / "ledger_with.csv", boundary)
    write_ledger(out / "triple" / "ledger.csv", triple)
    write_ledger(out / "triple" / "ledger_shuffled.csv", triple, shuffle_seed=args.seed + 1)
    write_dense_variant(out / "perf" / "base" / "ledger.csv", base)
    write_dense_variant(out / "perf" / "triple" / "ledger.csv", triple)
    write_specs(out, TRIPLE_CATEGORIES)

    manifest = {
        "base_rows": len(base),
        "triple_rows": len(triple),
        "triple_ratio": len(triple) / len(base),
        "boundary_rows": len(boundary),
        "perf_base_rows": len(base) * 100,
        "perf_triple_rows": len(triple) * 100,
        "seed": args.seed,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(manifest, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
