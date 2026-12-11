#!/usr/bin/env python3
"""Independent row-level oracle for the fish short-track review ledger."""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Tuple


ACTIVE_SHARE_THRESHOLD = 0.30


@dataclass
class FishState:
    segments: Dict[int, Tuple[int, int, int, int, int]] = field(default_factory=dict)


@dataclass
class CellState:
    pool_id: str
    slot_id: str
    fish: Dict[str, FishState] = field(default_factory=dict)
    raw_rows: int = 0
    duplicate_rows: int = 0
    padding_rows: int = 0
    invalid_mask_rows: int = 0
    bad_segments: int = 0
    min_segment: int = 0
    max_segment: int = 0


def marker_state(token: str) -> str:
    value = token.strip()
    if value in {"", "NA", "na", "N/A", "null", "NULL", "-"}:
        return "missing"
    try:
        number = int(value)
    except ValueError:
        if value in {"C", "complete", "COMPLETE", "true", "TRUE"}:
            return "valid"
        return "contradictory"
    if number == 1:
        return "valid"
    if number == 0:
        return "missing"
    return "contradictory"


def split_line(line: str) -> List[str]:
    stripped = line.strip()
    for delimiter in ("\t", ",", ";", "|"):
        if delimiter in stripped:
            return [part.strip() for part in stripped.split(delimiter)]
    return stripped.split()


def quality(state: Tuple[int, int, int, int, int]) -> int:
    valid_mask, padding, activity, marker, _ = state
    score = 0
    if marker == 1:
        score += 100
    elif marker == 0:
        score += 10
    if valid_mask:
        score += 20
    if padding == 0:
        score += 5
    return score


def aggregate_ledger(path: Path) -> Dict[Tuple[str, str], CellState]:
    cells: Dict[Tuple[str, str], CellState] = {}
    with path.open("r", encoding="utf-8", errors="replace") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            values = split_line(line)
            if len(values) < 10:
                raise ValueError(f"short row at line {line_number}")
            if line_number == 1 and "fish" in values[0].lower():
                continue
            fish_id, pool_id, slot_id = values[0], values[1], values[2]
            segment = int(values[3])
            valid_mask = int(values[8]) != 0
            padding = int(values[9])
            marker_text = values[10] if len(values) >= 11 else "1"
            marker_name = marker_state(marker_text)
            marker_code = {"valid": 1, "missing": 0}.get(marker_name, 2)
            key = (pool_id, slot_id)
            cell = cells.get(key)
            if cell is None:
                cell = CellState(pool_id=pool_id, slot_id=slot_id)
                cells[key] = cell
            cell.raw_rows += 1
            cell.min_segment = segment if cell.min_segment == 0 else min(cell.min_segment, segment)
            cell.max_segment = max(cell.max_segment, segment)
            if padding > 0:
                cell.padding_rows += 1
            if not valid_mask:
                cell.invalid_mask_rows += 1
            if marker_name != "valid":
                cell.bad_segments += 1
            fish = cell.fish.setdefault(fish_id, FishState())
            incoming = (1 if valid_mask else 0, padding, int(values[7]), marker_code, segment)
            previous = fish.segments.get(segment)
            if previous is not None:
                cell.duplicate_rows += 1
                if quality(incoming) > quality(previous):
                    fish.segments[segment] = incoming
            else:
                fish.segments[segment] = incoming
    return cells


def cell_counts(cell: CellState) -> Dict[str, int]:
    total = 0
    active = 0
    zero = 0
    single = 0
    for fish in cell.fish.values():
        valid_segments = 0
        active_segments = 0
        for valid_mask, padding, activity, marker, _ in fish.segments.values():
            if marker != 1 or not valid_mask or padding != 0:
                continue
            valid_segments += 1
            if activity > 0:
                active_segments += 1
        if valid_segments == 0:
            continue
        total += 1
        if active_segments == 0:
            zero += 1
        if valid_segments == 1:
            single += 1
        if active_segments / valid_segments >= ACTIVE_SHARE_THRESHOLD:
            active += 1
    return {"total_fish": total, "active_fish": active, "zero": zero, "single": single}


def load_dimensions(path: Path) -> List[Tuple[str, str]]:
    dimensions: List[Tuple[str, str]] = []
    with path.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        for row in reader:
            if not row or row[0].lstrip().startswith("#"):
                continue
            if len(row) >= 2 and row[0].lower().startswith("pool"):
                continue
            if len(row) >= 2:
                dimensions.append((row[0].strip(), row[1].strip()))
    return dimensions


def write_facts(
    cells: Dict[Tuple[str, str], CellState],
    dimensions: Iterable[Tuple[str, str]],
    path: Path,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            ["pool_id", "slot_id", "total_fish", "active_fish", "proportion", "inadmissible"]
        )
        for pool_id, slot_id in dimensions:
            cell = cells.get((pool_id, slot_id))
            if cell is None:
                writer.writerow([pool_id, slot_id, 0, 0, "0.000000000000", 1])
                continue
            counts = cell_counts(cell)
            total = counts["total_fish"]
            active = counts["active_fish"]
            proportion = active / total if total else 0.0
            inadmissible = 1 if cell.bad_segments > 0 or total == 0 else 0
            writer.writerow(
                [pool_id, slot_id, total, active, f"{proportion:.12f}", inadmissible]
            )


def summarize(cells: Dict[Tuple[str, str], CellState]) -> dict:
    summary = {
        "rows": 0,
        "zero_active_fish": 0,
        "single_segment_fish": 0,
        "bad_segments": 0,
        "cells": {},
    }
    for (pool_id, slot_id), cell in sorted(cells.items()):
        counts = cell_counts(cell)
        summary["rows"] += cell.raw_rows
        summary["zero_active_fish"] += counts["zero"]
        summary["single_segment_fish"] += counts["single"]
        summary["bad_segments"] += cell.bad_segments
        summary["cells"][f"{pool_id}/{slot_id}"] = {
            "total_fish": counts["total_fish"],
            "active_fish": counts["active_fish"],
            "zero_active_fish": counts["zero"],
            "single_segment_fish": counts["single"],
            "duplicate_rows": cell.duplicate_rows,
            "bad_segments": cell.bad_segments,
        }
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--dimensions")
    parser.add_argument("--facts")
    parser.add_argument("--summary")
    args = parser.parse_args()
    cells = aggregate_ledger(Path(args.ledger))
    dimensions = (
        load_dimensions(Path(args.dimensions))
        if args.dimensions
        else sorted(cells.keys())
    )
    if args.facts:
        write_facts(cells, dimensions, Path(args.facts))
    if args.summary:
        import json

        Path(args.summary).write_text(
            json.dumps(summarize(cells), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

