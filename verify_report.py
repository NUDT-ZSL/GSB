"""Standalone acceptance checker for a generated workbench report."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path


def _load(path: str | Path) -> tuple[dict, bytes]:
    report_path = Path(path)
    raw = report_path.read_bytes()
    return json.loads(raw.decode("utf-8")), raw


def verify(report: dict) -> list[str]:
    failures: list[str] = []
    config = report["config"]
    chunking = report["chunking"]
    sequence_length = int(config["sequence_length"])
    chunk_size = int(config["chunk_size"])
    blocks = chunking["boundaries"]
    expected_blocks = math.ceil(sequence_length / chunk_size)
    coverage = [0] * sequence_length

    if len(blocks) != expected_blocks:
        failures.append(
            f"expected {expected_blocks} blocks, report contains {len(blocks)}"
        )
    for expected_index, block in enumerate(blocks):
        if int(block["block_index"]) != expected_index:
            failures.append(f"non-sequential block index at position {expected_index}")
        start = int(block["start_residue"])
        end = int(block["end_residue_exclusive"])
        if not (0 <= start < end <= sequence_length):
            failures.append(f"invalid boundary [{start}, {end}) in block {expected_index}")
            continue
        for residue in range(start, end):
            coverage[residue] += 1

    if any(count != 1 for count in coverage):
        failures.append("residues are not covered exactly once")
    if blocks and int(blocks[0]["start_residue"]) != 0:
        failures.append("partition does not start at residue zero")
    if blocks and int(blocks[-1]["end_residue_exclusive"]) != sequence_length:
        failures.append("partition does not end at the sequence length")

    remainder = sequence_length % chunk_size
    has_tail = remainder != 0
    if bool(chunking["has_tail_remainder"]) != has_tail:
        failures.append("has_tail_remainder does not match sequence_length % chunk_size")
    if has_tail:
        if not bool(blocks[-1]["is_tail_remainder"]):
            failures.append("final remainder block is not marked as a tail block")
        if int(blocks[-1]["length"]) != remainder:
            failures.append("tail block length does not equal the integer remainder")
        tail = report["tail_validation"]
        if int(tail["actual_tail_length"]) != remainder:
            failures.append("tail_validation actual_tail_length is incorrect")
        if not bool(tail["marked_in_activation_comparison"]):
            failures.append("tail is not marked in the activation comparison")
        if not bool(tail["marked_in_transpose_comparison"]):
            failures.append("tail is not marked in the transpose comparison")
        if len(tail["tail_activation_values"]) != remainder:
            failures.append("tail activation values do not match the tail length")
    else:
        if any(bool(block["is_tail_remainder"]) for block in blocks):
            failures.append("a block is marked as tail although there is no remainder")

    activation_comparison = report["comparisons"]["activation"]
    transpose_comparison = report["comparisons"]["transpose"]
    tolerance = float(config["comparison_tolerance"])
    for name, comparison in (
        ("activation", activation_comparison),
        ("transpose", transpose_comparison),
    ):
        maximum = float(comparison["max_abs_error"])
        if maximum > tolerance:
            location = comparison["max_abs_error_location"]
            failures.append(
                f"{name} max_abs_error exceeds tolerance: {maximum!r} at "
                f"block {location['block_index']} residue {location['residue']}"
            )
        if int(comparison["mismatch_count_above_tolerance"]) != 0:
            failures.append(f"{name} has elements above the comparison tolerance")
        for block in comparison["per_block"]:
            if float(block["max_abs_error"]) > tolerance:
                failures.append(
                    f"{name} block {block['block_index']} max_abs_error "
                    f"{block['max_abs_error']!r} exceeds tolerance"
                )

    transpose_result = report["transpose_result"]
    if not bool(transpose_result["c_contiguous"]):
        failures.append("chunked transpose result is not C-contiguous")
    provenance = transpose_result["provenance"]
    if not bool(provenance["residue_block_assignment_is_unique"]):
        failures.append("residue-to-block assignment is not unique")
    if not bool(provenance["target_flat_index_runs_are_non_overlapping"]):
        failures.append("target-layout write runs overlap or do not cover the tensor")

    summary = report["result_summary"]
    if not bool(summary["partition_covers_sequence_once"]):
        failures.append("result summary does not confirm full sequence coverage")
    if not bool(summary["target_c_contiguous"]):
        failures.append("result summary does not confirm contiguous target layout")
    if float(summary["activation_max_abs_error"]) != float(
        activation_comparison["max_abs_error"]
    ):
        failures.append("activation summary error disagrees with comparison section")
    if float(summary["transpose_max_abs_error"]) != float(
        transpose_comparison["max_abs_error"]
    ):
        failures.append("transpose summary error disagrees with comparison section")

    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", help="path to workbench report JSON")
    parser.add_argument(
        "--compare",
        help="second report expected to be byte-identical for the same deterministic input",
    )
    args = parser.parse_args(argv)

    report, raw = _load(args.report)
    failures = verify(report)

    if args.compare:
        _, other_raw = _load(args.compare)
        if raw != other_raw:
            failures.append("the two reports are not byte-identical")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1

    summary = report["result_summary"]
    tail = report["tail_validation"]
    print(
        "PASS: "
        f"chunks={summary['chunk_count']} "
        f"tail={summary['tail_actual_length'] if tail['present'] else 'none'} "
        f"activation_max_abs_error={summary['activation_max_abs_error']!r} "
        f"transpose_max_abs_error={summary['transpose_max_abs_error']!r} "
        f"target_c_contiguous={summary['target_c_contiguous']}"
    )
    if args.compare:
        print("PASS: reports are byte-identical")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
