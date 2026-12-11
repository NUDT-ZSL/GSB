#!/usr/bin/env python3
"""Deterministic benchmark corpus for the glacier reachability kernel.

The generated graph deliberately mixes long chains, layered meshes, blocked
segments and directed cycles.  Query truth is recorded while the graph is
constructed, so every submitted row has an independently known disposition.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class Scale:
    name: str
    chains: int
    meshes: int
    rings: int
    self_cycles: int
    queries: int
    batches: int
    seed: int

    chain_length: int = 320
    mesh_rows: int = 20
    mesh_cols: int = 50


SCALES = {
    "base": Scale("base", 1000, 80, 120, 30, 200_000, 200, 0x1336),
    "triple": Scale("triple", 3000, 240, 360, 90, 600_000, 600, 0x31336),
}


def chain_id(chain: int, pos: int) -> str:
    return f"C{chain:05d}-{pos:04d}"


def mesh_id(mesh: int, row: int, col: int, scale: Scale) -> str:
    return f"M{mesh:04d}-{row:02d}-{col:02d}"


def ring_id(ring: int, pos: int) -> str:
    return f"K{ring:05d}-{pos}"


def self_id(index: int) -> str:
    return f"Z{index:05d}"


def ring_length(ring: int) -> int:
    return 2 + ring % 4


def chain_zero(scale: Scale, chain: int, pos: int) -> bool:
    return (chain * scale.chain_length + pos) % 997 == 0


def chain_missing(scale: Scale, chain: int, pos: int) -> bool:
    ordinal = chain * scale.chain_length + pos
    return ordinal % 1499 == 0 and not chain_zero(scale, chain, pos)


def chain_blocked(scale: Scale, chain: int, pos: int) -> bool:
    return chain_zero(scale, chain, pos) or chain_missing(scale, chain, pos)


def write_chunks(path: Path, chunks: Iterable[str], every: int = 8192) -> None:
    buffer: list[str] = []
    with path.open("w", encoding="utf-8", newline="") as output:
        for chunk in chunks:
            buffer.append(chunk)
            if len(buffer) >= every:
                output.write("".join(buffer))
                buffer.clear()
        if buffer:
            output.write("".join(buffer))


def segment_rows(scale: Scale) -> Iterable[str]:
    yield (
        "segment_id\tobservation_start\tobservation_end\tupstream_refs\t"
        "downstream_refs\tvalid_weight\tmissing_flag\n"
    )
    for chain in range(scale.chains):
        for pos in range(scale.chain_length):
            node = chain_id(chain, pos)
            upstream = ""
            downstream = ""
            # Every chain edge is declared exactly once, alternating the side.
            if pos % 2 == 0 and pos + 1 < scale.chain_length:
                downstream = chain_id(chain, pos + 1)
            if pos > 0 and (pos - 1) % 2 == 1:
                upstream = chain_id(chain, pos - 1)
            zero = chain_zero(scale, chain, pos)
            missing = chain_missing(scale, chain, pos)
            weight = "0" if zero else str(1 + (chain + pos) % 13)
            missing_flag = "1" if missing else "0"
            start = pos * 10
            end = start + 9
            yield (
                f"{node}\t{start}\t{end}\t{upstream}\t{downstream}\t"
                f"{weight}\t{missing_flag}\n"
            )
    for mesh in range(scale.meshes):
        for row in range(scale.mesh_rows):
            for col in range(scale.mesh_cols):
                node = mesh_id(mesh, row, col, scale)
                upstream = ""
                downstream = ""
                # Horizontal edges use downstream; vertical edges use upstream.
                if col + 1 < scale.mesh_cols:
                    downstream = mesh_id(mesh, row, col + 1, scale)
                if row > 0:
                    upstream = mesh_id(mesh, row - 1, col, scale)
                start = (row * scale.mesh_cols + col) * 10
                yield (
                    f"{node}\t{start}\t{start + 9}\t{upstream}\t{downstream}\t"
                    f"{2 + (row + col) % 11}\t0\n"
                )
    for ring in range(scale.rings):
        length = ring_length(ring)
        for pos in range(length):
            node = ring_id(ring, pos)
            downstream = ring_id(ring, (pos + 1) % length)
            yield f"{node}\t0\t9\t\t{downstream}\t1\t0\n"
    for index in range(scale.self_cycles):
        node = self_id(index)
        yield f"{node}\t0\t9\t\t{node}\t1\t0\n"


def cycle_rows(scale: Scale) -> Iterable[str]:
    yield "cycle_id\tsegment_sequence\n"
    for ring in range(scale.rings):
        length = ring_length(ring)
        sequence = [ring_id(ring, pos) for pos in range(length)]
        sequence.append(sequence[0])
        yield f"R{ring:05d}\t{'->'.join(sequence)}\n"
    for index in range(scale.self_cycles):
        node = self_id(index)
        yield f"S{index:05d}\t{node}\n"


def displacement_rows(scale: Scale, rng: random.Random) -> Iterable[str]:
    yield "segment_id\tsample_time\tscaled_displacement\tvalid_sample_mask\n"
    for chain in range(scale.chains):
        for pos in range(scale.chain_length):
            node = chain_id(chain, pos)
            blocked = chain_blocked(scale, chain, pos)
            for sample in range(2):
                displacement = rng.randint(-500, 500)
                mask = 0 if blocked else 1
                yield f"{node}\t{sample * 10}\t{displacement}\t{mask}\n"
    for mesh in range(scale.meshes):
        for row in range(scale.mesh_rows):
            for col in range(scale.mesh_cols):
                node = mesh_id(mesh, row, col, scale)
                for sample in range(2):
                    displacement = rng.randint(-500, 500)
                    yield f"{node}\t{sample * 10}\t{displacement}\t1\n"
    for ring in range(scale.rings):
        for pos in range(ring_length(ring)):
            node = ring_id(ring, pos)
            yield f"{node}\t0\t{rng.randint(-500, 500)}\t1\n"
    for index in range(scale.self_cycles):
        yield f"{self_id(index)}\t0\t{rng.randint(-500, 500)}\t1\n"


def blocked_points(scale: Scale) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for chain in range(scale.chains):
        for pos in range(scale.chain_length):
            if chain_blocked(scale, chain, pos):
                result.append((chain, pos))
    return result


def clean_chains(scale: Scale) -> list[int]:
    result: list[int] = []
    for chain in range(scale.chains):
        if not any(chain_blocked(scale, chain, pos)
                   for pos in range(scale.chain_length)):
            result.append(chain)
    return result


def has_blocked_between(scale: Scale, chain: int, first: int,
                        last: int) -> bool:
    return any(chain_blocked(scale, chain, pos)
               for pos in range(first, last + 1))


@dataclass
class QueryRow:
    source: str
    target: str | None
    code: str

    def text(self) -> str:
        if self.target is None:
            return self.source + "\n"
        return f"{self.source}\t{self.target}\n"


def make_query(scale: Scale, rng: random.Random,
               blocked: list[tuple[int, int]],
               clean: list[int]) -> QueryRow:
    sample = rng.random()
    if sample < 0.55:
        for _ in range(80):
            chain = rng.randrange(scale.chains)
            first = rng.randrange(scale.chain_length - 1)
            last = rng.randrange(first + 1, scale.chain_length)
            if not has_blocked_between(scale, chain, first, last):
                return QueryRow(chain_id(chain, first),
                                chain_id(chain, last), "R_CHAIN")
        chain = clean[rng.randrange(len(clean))]
        first = rng.randrange(scale.chain_length - 1)
        last = rng.randrange(first + 1, scale.chain_length)
        return QueryRow(chain_id(chain, first), chain_id(chain, last),
                        "R_CHAIN")
    if sample < 0.67:
        mesh = rng.randrange(scale.meshes)
        row = rng.randrange(scale.mesh_rows)
        col = rng.randrange(scale.mesh_cols)
        if row == scale.mesh_rows - 1 and col == scale.mesh_cols - 1:
            row -= 1
        dr = rng.randrange(0, scale.mesh_rows - row)
        dc = rng.randrange(0, scale.mesh_cols - col)
        if dr == 0 and dc == 0:
            dc = 1 if col + 1 < scale.mesh_cols else 0
            dr = 1 if dc == 0 else 0
        return QueryRow(mesh_id(mesh, row, col, scale),
                        mesh_id(mesh, row + dr, col + dc, scale),
                        "R_MESH")
    if sample < 0.74:
        mesh = rng.randrange(scale.meshes)
        row = rng.randrange(1, scale.mesh_rows)
        col = rng.randrange(1, scale.mesh_cols)
        target_row = rng.randrange(row)
        target_col = rng.randrange(col)
        return QueryRow(mesh_id(mesh, row, col, scale),
                        mesh_id(mesh, target_row, target_col, scale),
                        "U_MESH_BACKWARD")
    if sample < 0.81:
        chain = rng.randrange(scale.chains)
        pos = rng.randrange(scale.chain_length)
        mesh = rng.randrange(scale.meshes)
        return QueryRow(chain_id(chain, pos),
                        mesh_id(mesh, rng.randrange(scale.mesh_rows),
                                rng.randrange(scale.mesh_cols), scale),
                        "U_CROSS_COMPONENT")
    if sample < 0.87:
        chain, pos = blocked[rng.randrange(len(blocked))]
        first = max(0, pos - 3)
        last = min(scale.chain_length - 1, pos + 3)
        return QueryRow(chain_id(chain, first), chain_id(chain, last),
                        "U_BLOCK_TRANSIT")
    if sample < 0.91:
        chain, pos = blocked[rng.randrange(len(blocked))]
        node = chain_id(chain, pos)
        return QueryRow(node, node, "U_BLOCK_ENDPOINT")
    if sample < 0.96:
        ring = rng.randrange(scale.rings)
        length = ring_length(ring)
        first = rng.randrange(length)
        second = rng.randrange(length)
        return QueryRow(ring_id(ring, first), ring_id(ring, second),
                        "I_CYCLE")
    if sample < 0.985:
        chain = rng.randrange(scale.chains)
        pos = rng.randrange(scale.chain_length)
        unknown = f"UNKNOWN-{rng.randrange(1_000_000_000):09d}"
        if rng.random() < 0.5:
            return QueryRow(unknown, chain_id(chain, pos), "I_UNKNOWN")
        return QueryRow(chain_id(chain, pos), unknown, "I_UNKNOWN")
    if sample < 0.995:
        chain = clean[rng.randrange(len(clean))]
        pos = rng.randrange(scale.chain_length)
        node = chain_id(chain, pos)
        return QueryRow(node, node, "R_SINGLE_SEGMENT")
    return QueryRow(chain_id(rng.randrange(scale.chains), 0), None,
                    "I_MALFORMED")


def generate_queries(scale: Scale, output: Path) -> tuple[int, list[QueryRow]]:
    rng = random.Random(scale.seed ^ 0x51A7)
    blocked = blocked_points(scale)
    clean = clean_chains(scale)
    if not clean:
        raise RuntimeError("corpus has no blocked-free chain")
    rows: list[QueryRow] = []
    for index in range(scale.queries):
        if index > 50 and index % 37 == 0:
            rows.append(rows[rng.randrange(len(rows))])
        else:
            rows.append(make_query(scale, rng, blocked, clean))
    query_dir = output / "queries"
    query_dir.mkdir(parents=True, exist_ok=True)
    truth_lines: list[str] = []
    cursor = 0
    for batch_index in range(scale.batches):
        path = (query_dir / f"{batch_index:05d}.tsv").resolve()
        batch_rows = rows[cursor:cursor + scale.queries // scale.batches]
        cursor += len(batch_rows)
        write_chunks(path, (row.text() for row in batch_rows))
        for line_number, row in enumerate(batch_rows, start=1):
            truth_lines.append(f"{path}\t{line_number}\t{row.code}\n")
    if cursor != len(rows):
        raise RuntimeError("query distribution did not consume every row")
    empty_path = (query_dir / f"{scale.batches:05d}.empty.tsv").resolve()
    empty_path.write_text("", encoding="utf-8")
    (output / "truth.tsv").write_text("".join(truth_lines), encoding="utf-8")
    return len(rows), rows


def write_variant(scale: Scale, output: Path, name: str,
                  rows: list[QueryRow], seed: int, reverse: bool) -> None:
    rng = random.Random(seed)
    shuffled = list(reversed(rows)) if reverse else list(rows)
    if not reverse:
        rng.shuffle(shuffled)
    query_dir = output / name
    query_dir.mkdir(parents=True, exist_ok=True)
    widths = [97, 103, 251, 509, 997, 2000]
    truth: list[str] = []
    cursor = 0
    batch_index = 0
    while cursor < len(shuffled):
        width = widths[batch_index % len(widths)]
        batch = shuffled[cursor:cursor + width]
        cursor += len(batch)
        path = (query_dir / f"{batch_index:05d}.tsv").resolve()
        write_chunks(path, (row.text() for row in batch))
        for line_number, row in enumerate(batch, start=1):
            truth.append(f"{path}\t{line_number}\t{row.code}\n")
        batch_index += 1
    (query_dir / f"{batch_index:05d}.empty.tsv").write_text("", encoding="utf-8")
    (output / f"truth_{name}.tsv").write_text("".join(truth), encoding="utf-8")


def expected_cycle_segments(scale: Scale) -> set[str]:
    result: set[str] = set()
    for ring in range(scale.rings):
        for pos in range(ring_length(ring)):
            result.add(ring_id(ring, pos))
    for index in range(scale.self_cycles):
        result.add(self_id(index))
    return result


def generate_scale(scale: Scale, root: Path, variants: bool) -> dict:
    output = (root / scale.name).resolve()
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    rng = random.Random(scale.seed)
    write_chunks(output / "segments.tsv", segment_rows(scale), every=4096)
    write_chunks(output / "displacements.tsv",
                 displacement_rows(scale, rng), every=4096)
    write_chunks(output / "cycles.tsv", cycle_rows(scale), every=1024)
    query_count, rows = generate_queries(scale, output)
    if variants:
        write_variant(scale, output, "queries_alt", rows,
                      scale.seed ^ 0xA17, reverse=False)
        write_variant(scale, output, "queries_reverse", rows,
                      scale.seed ^ 0x5EED, reverse=True)
    segment_count = (
        scale.chains * scale.chain_length
        + scale.meshes * scale.mesh_rows * scale.mesh_cols
        + sum(ring_length(ring) for ring in range(scale.rings))
        + scale.self_cycles
    )
    manifest = {
        "scale": scale.name,
        "seed": scale.seed,
        "segments": segment_count,
        "queries": query_count,
        "batches": scale.batches,
        "empty_batches": 1,
        "chain_components": scale.chains,
        "mesh_components": scale.meshes,
        "ring_components": scale.rings,
        "self_cycle_components": scale.self_cycles,
        "registered_cycles": scale.rings + scale.self_cycles,
        "cyclic_segments": len(expected_cycle_segments(scale)),
        "blocked_chain_points": len(blocked_points(scale)),
        "segments_file": str(output / "segments.tsv"),
        "displacements_file": str(output / "displacements.tsv"),
        "cycles_file": str(output / "cycles.tsv"),
        "queries_dir": str(output / "queries"),
        "truth_file": str(output / "truth.tsv"),
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("artifacts/corpus"))
    parser.add_argument("--scales", nargs="+", choices=sorted(SCALES),
                        default=["base", "triple"])
    parser.add_argument("--no-variants", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    all_manifests = {}
    for name in args.scales:
        manifest = generate_scale(SCALES[name], args.out, not args.no_variants)
        all_manifests[name] = manifest
        print(json.dumps(manifest, ensure_ascii=False))
    (args.out / "manifest.json").write_text(
        json.dumps(all_manifests, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
