"""Command-line entry points and artifact serialization."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .audit import run_audit
from .diagnostics import assign_diagnostic_ids, summarize_diagnostics
from .generator import generate_dataset, load_dataset, write_dataset
from .io_utils import sha256_file, write_json
from .normalization import flatten_provenance, normalize_documents
from .verifier import verify_audit


def _diagnostics_artifact(
    diagnostics: list[dict[str, Any]]
) -> dict[str, Any]:
    assigned = assign_diagnostic_ids(diagnostics)
    return {
        "diagnostic_schema": "quant-audit-diagnostic/v1",
        "summary": summarize_diagnostics(assigned),
        "diagnostics": assigned,
    }


def _write_audit_artifacts(
    out_dir: Path,
    dataset: dict[str, Any],
    normalized_output: dict[str, Any],
    audit_result: dict[str, Any],
    verification: dict[str, Any],
) -> dict[str, Any]:
    data_dir = out_dir / "data"
    data_files = write_dataset(dataset, data_dir)
    write_json(out_dir / "normalized_model.json", normalized_output)
    write_json(
        out_dir / "normalized_fields.json",
        {
            "field_count": len(flatten_provenance(normalized_output)),
            "fields": flatten_provenance(normalized_output),
        },
    )
    write_json(
        out_dir / "normalization_report.json",
        normalized_output["normalization_report"],
    )
    write_json(
        out_dir / "calibration_plan.json",
        {
            "valid_plan_count": len(audit_result["calibration_plans"]),
            "invalid_plan_count": len(
                audit_result["invalid_calibration_plans"]
            ),
            "plans": audit_result["calibration_plans"],
            "invalid_plans": audit_result["invalid_calibration_plans"],
        },
    )
    write_json(
        out_dir / "request_results.json",
        {
            "request_count": len(audit_result["request_results"]),
            "processed_count": len(audit_result["request_results"])
            - len(audit_result["skipped_requests"]),
            "skipped_count": len(audit_result["skipped_requests"]),
            "failed_tolerance_count": len(audit_result["failed_requests"]),
            "results": audit_result["request_results"],
        },
    )
    write_json(
        out_dir / "failed_requests.json",
        {
            "count": len(audit_result["failed_requests"]),
            "requests": audit_result["failed_requests"],
        },
    )
    write_json(
        out_dir / "attributions.json",
        {
            "count": len(audit_result["attributions"]),
            "attributions": audit_result["attributions"],
        },
    )
    write_json(
        out_dir / "incremental_report.json",
        audit_result["incremental_report"],
    )
    write_json(
        out_dir / "accuracy_summary.json",
        audit_result["accuracy_summary"],
    )
    diagnostics_artifact = _diagnostics_artifact(audit_result["diagnostics"])
    write_json(out_dir / "diagnostics.json", diagnostics_artifact)
    write_json(out_dir / "verification_report.json", verification)

    artifact_names = [
        "normalized_model.json",
        "normalized_fields.json",
        "normalization_report.json",
        "calibration_plan.json",
        "request_results.json",
        "failed_requests.json",
        "attributions.json",
        "incremental_report.json",
        "accuracy_summary.json",
        "diagnostics.json",
        "verification_report.json",
    ]
    file_hashes = {
        name: sha256_file(out_dir / name) for name in artifact_names
    }
    for name, path_text in sorted(data_files.items()):
        file_hashes[f"data/{name}.json"] = sha256_file(Path(path_text))
    file_hashes["data/dataset_manifest.json"] = sha256_file(
        data_dir / "dataset_manifest.json"
    )
    manifest = {
        "artifact_version": "quant-audit-artifacts/v1",
        "kernel_version": __version__,
        "seed": dataset["seed"],
        "dataset_sha256": dataset["dataset_sha256"],
        "model_id": dataset["model_id"],
        "event_count": len(dataset["events"]),
        "request_count": len(dataset["requests"]),
        "processed_request_count": len(audit_result["request_results"])
        - len(audit_result["skipped_requests"]),
        "skipped_request_count": len(audit_result["skipped_requests"]),
        "failed_tolerance_request_count": len(
            audit_result["failed_requests"]
        ),
        "incremental_consistent": audit_result["incremental_report"][
            "consistent"
        ],
        "verification_passed": verification["passed"],
        "artifact_sha256": dict(sorted(file_hashes.items())),
    }
    write_json(out_dir / "audit_manifest.json", manifest)
    return manifest


def _run_full_pipeline(args: argparse.Namespace) -> int:
    out_dir = Path(args.out).resolve()
    dataset = generate_dataset(args.seed, include_events=not args.no_events)
    try:
        normalized_output, _, normalization_diagnostics = normalize_documents(
            dataset["inference_schemas"]
        )
    except ValueError as exc:
        print(f"normalization failed: {exc}", file=sys.stderr)
        return 2
    audit_result = run_audit(
        dataset, normalized_output, normalization_diagnostics
    )
    verification = verify_audit(dataset, normalized_output, audit_result)
    manifest = _write_audit_artifacts(
        out_dir,
        dataset,
        normalized_output,
        audit_result,
        verification,
    )
    print(
        f"seed={dataset['seed']} requests={manifest['request_count']} "
        f"processed={manifest['processed_request_count']} "
        f"skipped={manifest['skipped_request_count']} "
        f"tolerance_failures={manifest['failed_tolerance_request_count']}"
    )
    print(
        f"incremental_consistent={str(manifest['incremental_consistent']).lower()} "
        f"verification={'PASSED' if verification['passed'] else 'FAILED'}"
    )
    if not verification["passed"]:
        for failure in verification["failures"][:10]:
            print(
                f"  FAIL {failure['check']}: {failure['message']}",
                file=sys.stderr,
            )
        if verification["failure_count"] > 10:
            print(
                f"  ... {verification['failure_count'] - 10} more failures",
                file=sys.stderr,
            )
    print(f"artifacts={out_dir}")
    return 0 if verification["passed"] else 1


def _run_generate(args: argparse.Namespace) -> int:
    out_dir = Path(args.out).resolve()
    dataset = generate_dataset(args.seed, include_events=not args.no_events)
    data_dir = out_dir / "data"
    write_dataset(dataset, data_dir)
    print(
        f"seed={dataset['seed']} requests={len(dataset['requests'])} "
        f"events={len(dataset['events'])} data={data_dir}"
    )
    return 0


def _run_audit_only(args: argparse.Namespace) -> int:
    out_dir = Path(args.out).resolve()
    data_dir = out_dir / "data"
    if not (data_dir / "requests.json").exists():
        print(
            f"dataset not found under {data_dir}; run the generate or all command first",
            file=sys.stderr,
        )
        return 2
    dataset = load_dataset(data_dir)
    try:
        normalized_output, _, normalization_diagnostics = normalize_documents(
            dataset["inference_schemas"]
        )
    except ValueError as exc:
        print(f"normalization failed: {exc}", file=sys.stderr)
        return 2
    audit_result = run_audit(
        dataset, normalized_output, normalization_diagnostics
    )
    verification = verify_audit(dataset, normalized_output, audit_result)
    manifest = _write_audit_artifacts(
        out_dir,
        dataset,
        normalized_output,
        audit_result,
        verification,
    )
    print(
        f"seed={dataset['seed']} requests={manifest['request_count']} "
        f"verification={'PASSED' if verification['passed'] else 'FAILED'}"
    )
    print(f"artifacts={out_dir}")
    return 0 if verification["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pipeline-quant-audit",
        description=(
            "Deterministic offline audit for a low-bit pipeline inference gateway."
        ),
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=("all", "generate", "audit", "verify"),
        default="all",
        help="pipeline stage to execute (default: all)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=20261130,
        help="fixed generation seed (default: 20261130)",
    )
    parser.add_argument(
        "--out",
        default="out",
        help="output directory (default: out)",
    )
    parser.add_argument(
        "--no-events",
        action="store_true",
        help="generate no media/calibration events; useful for incremental identity check",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        return _run_generate(args)
    if args.command in {"all", "verify"}:
        return _run_full_pipeline(args)
    if args.command == "audit":
        return _run_audit_only(args)
    parser.error(f"unsupported command {args.command}")
    return 2

