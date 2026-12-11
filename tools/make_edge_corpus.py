#!/usr/bin/env python3
"""Build a small adversarial corpus and an independent BFS truth ledger."""

from __future__ import annotations

import argparse
import random
from pathlib import Path

import oracle


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("artifacts/edge"))
    args = parser.parse_args()
    out: Path = args.out.resolve()
    (out / "queries").mkdir(parents=True, exist_ok=True)
    rng = random.Random(0xE036)
    ids: list[str] = []
    rows: list[tuple[str, str, str, str, str]] = []

    def add(name: str, downstream: str = "", upstream: str = "",
            weight: str = "1", missing: str = "0") -> None:
        ids.append(name)
        rows.append((name, upstream, downstream, weight, missing))

    for chain in range(4):
        for pos in range(18):
            name = f"E-C{chain}-{pos:02d}"
            downstream = f"E-C{chain}-{pos + 1:02d}" if pos + 1 < 18 else ""
            if chain == 1 and pos == 7:
                add(name, downstream, weight="0")
            elif chain == 2 and pos == 11:
                add(name, downstream, missing="1")
            else:
                add(name, downstream)
    for mesh in range(3):
        for row in range(6):
            for col in range(7):
                name = f"E-M{mesh}-{row}-{col}"
                up = f"E-M{mesh}-{row - 1}-{col}" if row > 0 else ""
                right = f"E-M{mesh}-{row}-{col + 1}" if col + 1 < 7 else ""
                add(name, downstream=right, upstream=up)
    ring_a = ["E-R-A0", "E-R-A1", "E-R-A2"]
    for index, name in enumerate(ring_a):
        add(name, downstream=ring_a[(index + 1) % len(ring_a)])
    add("E-R-B0", downstream="E-R-B1")
    add("E-R-B1", downstream="E-R-B0")
    add("E-SELF", downstream="E-SELF")
    add("E-SINGLE")
    add("E-BLOCK-TAIL", downstream="E-BLOCK-MID")
    add("E-BLOCK-MID", downstream="E-BLOCK-END", weight="0")
    add("E-BLOCK-END")

    with (out / "segments.tsv").open("w", encoding="utf-8", newline="") as handle:
        handle.write("segment_id\tobservation_start\tobservation_end\t"
                     "upstream_refs\tdownstream_refs\tvalid_weight\tmissing_flag\n")
        for index, (name, upstream, downstream, weight, missing) in enumerate(rows):
            handle.write(f"{name}\t{index}\t{index + 1}\t{upstream}\t"
                         f"{downstream}\t{weight}\t{missing}\n")
    with (out / "displacements.tsv").open("w", encoding="utf-8",
                                          newline="") as handle:
        handle.write("segment_id\tsample_time\tscaled_displacement\t"
                     "valid_sample_mask\n")
        for index, name in enumerate(ids):
            handle.write(f"{name}\t0\t{index % 101 - 50}\t"
                         f"{0 if name in {'E-C1-07', 'E-C2-11', 'E-BLOCK-MID'} else 1}\n")
    with (out / "cycles.tsv").open("w", encoding="utf-8", newline="") as handle:
        handle.write("cycle_id\tsegment_sequence\n")
        handle.write("A\tE-R-A0->E-R-A1->E-R-A2->E-R-A0\n")
        handle.write("B\tE-R-B0->E-R-B1->E-R-B0\n")
        handle.write("S\tE-SELF\n")

    chain_ids = [name for name in ids if name.startswith("E-C")]
    mesh_ids = [name for name in ids if name.startswith("E-M")]
    cycle_ids = [name for name in ids if name.startswith("E-R") or name == "E-SELF"]
    pivots: list[tuple[str, str | None]] = []
    for _ in range(600):
        chain = rng.randrange(4)
        pos = rng.randrange(17)
        pivots.append((f"E-C{chain}-{pos:02d}",
                       f"E-C{chain}-{rng.randrange(pos + 1, 18):02d}"))
    for _ in range(500):
        mesh = rng.randrange(3)
        row = rng.randrange(6)
        col = rng.randrange(7)
        dr = rng.randrange(6 - row)
        dc = rng.randrange(7 - col)
        if dr == 0 and dc == 0:
            if col < 6:
                dc = 1
            elif row < 5:
                dr = 1
            else:
                row -= 1
                dr = 1
        pivots.append((f"E-M{mesh}-{row}-{col}",
                       f"E-M{mesh}-{row + dr}-{col + dc}"))
    for _ in range(300):
        pivots.append((rng.choice(chain_ids), rng.choice(mesh_ids)))
    for _ in range(300):
        pivots.append((rng.choice(cycle_ids), rng.choice(cycle_ids)))
    for _ in range(200):
        pivots.append(("E-BLOCK-TAIL", "E-BLOCK-END"))
    for _ in range(100):
        pivots.append(("E-SINGLE", "E-SINGLE"))
    for _ in range(100):
        pivots.append((rng.choice(ids), "MISSING-SEGMENT"))
    for _ in range(50):
        pivots.append((rng.choice(chain_ids), None))
    rng.shuffle(pivots)
    batch_size = 100
    for batch_index in range(0, len(pivots), batch_size):
        path = out / "queries" / f"{batch_index // batch_size:04d}.tsv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            for source, target in pivots[batch_index:batch_index + batch_size]:
                if target is None:
                    handle.write(source + "\n")
                else:
                    handle.write(f"{source}\t{target}\n")
    (out / "queries" / "9999-empty.tsv").write_text("", encoding="utf-8")

    graph = oracle.parse_graph(out / "segments.tsv")
    with (out / "oracle.tsv").open("w", encoding="utf-8", newline="") as handle:
        handle.write("batch\tquery_line\tsource\ttarget\tverdict\treason\n")
        for path in sorted((out / "queries").iterdir()):
            with path.open(encoding="utf-8", newline="") as source:
                for line_number, raw in enumerate(source, start=1):
                    fields = raw.rstrip("\r\n").split("\t")
                    if len(fields) != 2 or not fields[0] or not fields[1]:
                        verdict, reason = "invalid", "malformed_query"
                        first = fields[0] if fields else ""
                        second = fields[1] if len(fields) > 1 else ""
                    else:
                        first, second = fields
                        verdict, reason = oracle.query(graph, first, second)
                    handle.write(f"{path.name}\t{line_number}\t{first}\t{second}\t"
                                 f"{verdict}\t{reason}\n")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
