"""Command-line entry point."""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from typing import Any, Dict, List

from .reporting import (
    build_outputs,
    make_manifest,
    serialised_documents,
    stable_json_bytes,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic urban fire dispatch incremental replanning demo"
    )
    parser.add_argument("--seed", type=int, default=20261130, help="deterministic seed")
    parser.add_argument(
        "--batches", type=int, default=3, help="number of incident batches (1-50)"
    )
    parser.add_argument(
        "--output",
        default="samples",
        help="sample output directory (default: samples)",
    )
    parser.add_argument(
        "--skip-repro-check",
        action="store_true",
        help="skip the second in-memory run used for byte reproducibility proof",
    )
    return parser


def _combined_hash(serialised: Dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for name in sorted(serialised):
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(serialised[name])
        digest.update(b"\0")
    return digest.hexdigest()


def _attach_repro_check(
    documents: Dict[str, Any],
    first_serialised: Dict[str, bytes],
    second_serialised: Dict[str, bytes],
) -> None:
    first_hash = _combined_hash(first_serialised)
    second_hash = _combined_hash(second_serialised)
    identical = first_serialised == second_serialised
    validation = documents["validation.json"]
    validation["reproducibility"] = {
        "second_run_performed": True,
        "byte_identical": identical,
        "first_combined_sha256": first_hash,
        "second_combined_sha256": second_hash,
    }
    validation["checks"].append(
        {
            "name": "byte_reproducibility",
            "passed": identical,
            "detail": "相同种子与批次数两次运行的全部输出逐字节一致",
        }
    )
    validation["check_count"] = len(validation["checks"])
    validation["failed_count"] = sum(
        1 for item in validation["checks"] if not item["passed"]
    )
    validation["passed"] = validation["failed_count"] == 0


def _set_skipped_repro(documents: Dict[str, Any]) -> None:
    validation = documents["validation.json"]
    validation["reproducibility"] = {
        "second_run_performed": False,
        "byte_identical": None,
        "first_combined_sha256": None,
        "second_combined_sha256": None,
    }


def _write_outputs(output_dir: str, documents: Dict[str, Any]) -> List[str]:
    serialised = serialised_documents(documents)
    manifest = make_manifest(serialised)
    os.makedirs(output_dir, exist_ok=True)
    written: List[str] = []
    for name in sorted(serialised):
        path = os.path.join(output_dir, name)
        with open(path, "wb") as handle:
            handle.write(serialised[name])
        written.append(path)
    manifest_path = os.path.join(output_dir, "manifest.json")
    with open(manifest_path, "wb") as handle:
        handle.write(stable_json_bytes(manifest))
    written.append(manifest_path)
    return written


def main(argv: Any = None) -> int:
    args = _parser().parse_args(argv)
    if args.seed < 0:
        print("error: --seed must be non-negative", file=sys.stderr)
        return 2
    if args.batches < 1 or args.batches > 50:
        print("error: --batches must be in [1, 50]", file=sys.stderr)
        return 2

    documents = build_outputs(args.seed, args.batches)
    first_serialised = serialised_documents(documents)
    if not args.skip_repro_check:
        replay_documents = build_outputs(args.seed, args.batches)
        second_serialised = serialised_documents(replay_documents)
        _attach_repro_check(documents, first_serialised, second_serialised)
    else:
        _set_skipped_repro(documents)
    written = _write_outputs(args.output, documents)

    validation = documents["validation.json"]
    conflict_document = documents["conflicts.json"]
    consistency = documents["consistency_report.json"]
    occupancy = documents["occupancy_curve.json"]
    print(
        "seed=%d batches=%d incidents=%d events=%d"
        % (
            args.seed,
            args.batches,
            documents["incidents.json"]["incident_count"],
            documents["events.json"]["event_count"],
        )
    )
    print(
        "validation=%s conflicts=%d occupancy_overloads=%d"
        % (
            "PASS" if validation["passed"] else "FAIL",
            conflict_document["total"],
            occupancy["overload_count"],
        )
    )
    first_difference = consistency["final_plan_comparison"]["first_difference"]
    print(
        "final_incremental_vs_full=%s first_difference=%s"
        % (
            "SAME"
            if consistency["final_plan_comparison"]["all_same"]
            else "DIVERGENT",
            "-" if first_difference is None else first_difference["incident_id"],
        )
    )
    print("output=%s files=%d" % (os.path.abspath(args.output), len(written)))
    return 0 if validation["passed"] else 1
