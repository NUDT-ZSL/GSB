"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict, Optional

from .acceptance import run_acceptance
from .audit import audit_request, write_audit
from .compare import compare_directory
from .errors import BatchInputError
from .generate import generate_all
from .kernel import RunConfig, peak_rss_mib, process_batch, write_outputs
from .schema import (
    discover_file,
    load_labels,
    load_params,
    load_reference,
    load_requests,
)


def _autodiscover_dataset(root: Optional[str]) -> Dict[str, Optional[Path]]:
    base = Path(root or "data/base")
    if not base.exists() and (base.parent / "requests.tsv").exists():
        base = base.parent
    if not base.exists():
        base = Path("data")
    params = discover_file(base, ("matcher_params.npz", "params.npz", "weights.npz"))
    labels = discover_file(base, ("labels.tsv", "labels.csv", "vocab.tsv", "labels.json"))
    requests = discover_file(base, ("requests.tsv", "requests.csv", "requests.jsonl", "samples.tsv"))
    reference = discover_file(base / "reference", ("reference_outputs.npz", "reference.npz", "reference.jsonl"))
    if reference is None:
        reference = discover_file(base, ("reference_outputs.npz", "reference.npz"))
    return {"base": base, "params": params, "labels": labels, "requests": requests, "reference": reference}


def _load_inputs(args: argparse.Namespace):
    if args.root:
        discovered = _autodiscover_dataset(args.root)
    else:
        discovered = {"params": None, "labels": None, "requests": None, "reference": None}
    params_path = Path(args.params) if args.params else discovered["params"]
    labels_path = Path(args.labels) if args.labels else discovered["labels"]
    requests_path = Path(args.requests) if args.requests else discovered["requests"]
    if params_path is None or requests_path is None:
        raise BatchInputError(
            "could not discover matcher parameters/requests; pass --params and --requests "
            "(or --root pointing at a dataset directory)"
        )
    params = load_params(params_path)
    labels, token_map = load_labels(labels_path, params.n_labels)
    if params.fragment_vocab:
        for index, token in enumerate(params.fragment_vocab):
            token_map.setdefault(str(token), index)
    table = load_requests(
        requests_path, vocab_size=params.vocab_size, token_map=token_map,
        max_fragments=args.max_fragments,
    )
    return params, labels, table


def _cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_all(args.root)
    print(json.dumps({
        "generated": args.root,
        "scales": {
            key: {
                "n_requests": value["n_requests"],
                "total_fragments": value["total_fragments"],
                "empty_requests": value["empty_requests"],
                "low_valid_requests": value["low_valid_requests"],
                "duplicate_id_occurrences": value["duplicate_id_occurrences"],
            }
            for key, value in manifest.items()
        },
    }, ensure_ascii=False, indent=2))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    params, labels, table = _load_inputs(args)
    read_seconds = time.perf_counter() - started
    config = RunConfig(
        microbatch_size=args.microbatch_size,
        order=args.order,
        shards=args.shards,
        shard_map=getattr(args, "shard_map", None),
        candidate_limit=args.candidate_limit,
        max_fragments=args.max_fragments,
    )
    score_started = time.perf_counter()
    result = process_batch(table, params, labels, config)
    score_seconds = time.perf_counter() - score_started
    write_started = time.perf_counter()
    summary = write_outputs(result, args.out)
    write_seconds = time.perf_counter() - write_started
    total_seconds = time.perf_counter() - started
    result.peak_rss_mib = peak_rss_mib()
    summary["read_seconds"] = read_seconds
    summary["score_seconds"] = score_seconds
    summary["write_seconds"] = write_seconds
    summary["elapsed_seconds"] = total_seconds
    summary["peak_rss_mib"] = result.peak_rss_mib
    summary["processing_order_head"] = (
        [] if result.processing_order is None
        else [int(value) for value in result.processing_order[:16].tolist()]
    )
    summary["microbatch_spans"] = (
        [] if result.microbatch_spans is None
        else [[int(a), int(b)] for a, b in result.microbatch_spans[:16]]
    )
    Path(args.out, "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    comparison = None
    reference_path = Path(args.reference) if args.reference else None
    if reference_path is not None:
        reference = load_reference(reference_path)
        comparison = compare_directory(args.out, reference, table)
    print(json.dumps({
        "output": args.out,
        "n_requests": summary["n_requests"],
        "counts": summary["counts"],
        "microbatch_size": config.microbatch_size,
        "order": config.order,
        "elapsed_seconds": total_seconds,
        "score_seconds": score_seconds,
        "write_seconds": write_seconds,
        "peak_rss_mib": result.peak_rss_mib,
        "comparison": None if comparison is None else {
            "passed": comparison["passed"],
            "rank_mismatch_requests": comparison["rank_mismatch_requests"],
            "probability_mean_abs_diff": comparison["probability_mean_abs_diff"],
            "probability_max_abs_diff": comparison["probability_max_abs_diff"],
            "contribution_relative_max": comparison["contribution_relative_max"],
            "issue_count": comparison["issue_count"],
        },
    }, ensure_ascii=False, indent=2))
    return 0 if comparison is None or comparison["passed"] else 3


def _cmd_compare(args: argparse.Namespace) -> int:
    params, labels, table = _load_inputs(args)
    reference_path = Path(args.reference) if args.reference else None
    if reference_path is None:
        discovered = _autodiscover_dataset(args.root)
        reference_path = discovered.get("reference")
    if reference_path is None:
        raise BatchInputError("compare requires --reference (or --root with a reference directory)")
    reference = load_reference(reference_path)
    result = compare_directory(args.out, reference, table)
    print(json.dumps({
        "passed": result["passed"],
        "rank_mismatch_requests": result["rank_mismatch_requests"],
        "probability_mean_abs_diff": result["probability_mean_abs_diff"],
        "probability_max_abs_diff": result["probability_max_abs_diff"],
        "contribution_relative_max": result["contribution_relative_max"],
        "position_error_count": result["position_error_count"],
        "duplicate_attribution_error_count": result["duplicate_attribution_error_count"],
        "empty_candidate_error_count": result["empty_candidate_error_count"],
        "issue_count": result["issue_count"],
        "issues_head": result["issues"][:20],
    }, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 3


def _cmd_audit(args: argparse.Namespace) -> int:
    params, labels, table = _load_inputs(args)
    records = audit_request(
        table, params, labels, args.out,
        request_seq=args.request_seq,
        request_id=args.request_id,
        candidate_index=args.candidate_index,
    )
    if args.write:
        write_audit(records, args.write)
    print(json.dumps(records if len(records) != 1 else records[0], ensure_ascii=False, indent=2))
    return 0 if all(record["saved_output_consistent"] for record in records) else 3


def _cmd_acceptance(args: argparse.Namespace) -> int:
    report = run_acceptance(
        root=args.root,
        out_root=args.out,
        widths=tuple(args.widths),
        orders=tuple(args.orders),
        scales=tuple(args.scales),
        shards=args.shards,
        regenerate=args.regenerate,
        keep_runs=not args.drop_runs,
    )
    print(json.dumps({
        "passed": report["passed"],
        "correctness": report["correctness"],
        "invariance": report["invariance"],
        "resource": report["resource"],
        "resource_checks": report["resource_checks"],
        "report": str(Path(args.out).parent / "acceptance_report.json"),
    }, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="termbatch",
        description="Deterministic narrow-microbatch term candidate kernel",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate deterministic fixtures and references")
    generate.add_argument("--root", default="data")
    generate.set_defaults(func=_cmd_generate)

    def add_inputs(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--root", default=None, help="dataset directory for auto-discovery")
        sub.add_argument("--requests", default=None)
        sub.add_argument("--params", default=None)
        sub.add_argument("--labels", default=None)
        sub.add_argument("--max-fragments", type=int, default=256)

    run = subparsers.add_parser("run", help="run one batch")
    add_inputs(run)
    run.add_argument("--out", required=True)
    run.add_argument("--microbatch-size", type=int, default=8)
    run.add_argument("--order", default="ascending")
    run.add_argument("--shards", type=int, default=4)
    run.add_argument("--shard-file", default=None)
    run.add_argument("--candidate-limit", type=int, default=0)
    run.add_argument("--reference", default=None)
    run.set_defaults(func=_cmd_run)

    compare = subparsers.add_parser("compare", help="compare an existing output directory to a reference")
    add_inputs(compare)
    compare.add_argument("--out", required=True)
    compare.add_argument("--reference", default=None)
    compare.set_defaults(func=_cmd_compare)

    audit = subparsers.add_parser("audit", help="recompute and inspect one request on demand")
    add_inputs(audit)
    audit.add_argument("--out", required=True)
    audit.add_argument("--request-seq", type=int, default=None)
    audit.add_argument("--request-id", default=None)
    audit.add_argument("--candidate-index", type=int, default=None)
    audit.add_argument("--write", default=None)
    audit.set_defaults(func=_cmd_audit)

    acceptance = subparsers.add_parser("acceptance", help="run the full acceptance matrix")
    acceptance.add_argument("--root", default="data")
    acceptance.add_argument("--out", default="artifacts/acceptance")
    acceptance.add_argument("--widths", type=int, nargs="+", default=[1, 8, 32])
    acceptance.add_argument("--orders", nargs="+", default=["source", "ascending", "descending", "shards"])
    acceptance.add_argument("--scales", nargs="+", default=["base", "triple"])
    acceptance.add_argument("--shards", type=int, default=4)
    acceptance.add_argument("--regenerate", action="store_true")
    acceptance.add_argument("--drop-runs", action="store_true")
    acceptance.set_defaults(func=_cmd_acceptance)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run" and args.shard_file:
            from .kernel import load_shard_map

            args.shard_map = load_shard_map(args.shard_file)
        return int(args.func(args))
    except BatchInputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        if getattr(args, "debug", False):
            traceback.print_exc()
        return 2
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        if getattr(args, "debug", False):
            traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

