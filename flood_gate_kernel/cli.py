"""Command line entry points for generation, baseline, planning and shared run."""

from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .baseline import run_baseline
from .compare import compare_results, validate_schedule
from .engine import FaultInjection, SharedScanEngine
from .generator import DEFAULT_SEED, generate_dataset
from .planner import build_plan_bundle, build_scan_tasks, load_batch, load_catalog
from .reporting import export_results_csv, render_markdown
from .storage import write_json


def _print_summary(report: dict[str, Any]) -> None:
    comparison = report.get("comparison")
    print(f"batch={report.get('batch_id')} mode={report.get('mode')}")
    account = report.get("reuse_account", {})
    if account:
        print(
            "reuse: "
            f"shared_read={account.get('shared_scan_rows_read')} "
            f"baseline_read={account.get('baseline_scan_rows_total')} "
            f"io_reuse={account.get('shared_scan_io_reuse_ratio'):.4f} "
            f"clause_reuse={account.get('predicate_fragment_reuse_ratio'):.4f}"
        )
    invariants = report.get("execution_invariants", {})
    print(
        "schedule: "
        f"entries={invariants.get('schedule_entry_count')} "
        f"peak_slots={invariants.get('observed_peak_slots')} "
        f"violations={len(invariants.get('slot_violations', []))} "
        f"retry_records={len(report.get('retry_records', []))}"
    )
    trust = report.get("trust", {})
    print(
        "trust: "
        f"trusted={len(trust.get('trusted_query_ids', []))} "
        f"untrusted={len(trust.get('untrusted_queries', []))}"
    )
    if comparison:
        print(
            "comparison: "
            f"{comparison.get('status')} differences={comparison.get('difference_count')} "
            f"groups={comparison.get('compared_groups')}"
        )
        if comparison.get("first_difference"):
            print(f"first_difference={json.dumps(comparison['first_difference'], ensure_ascii=False)}")


def cmd_generate(args: argparse.Namespace) -> int:
    catalog = generate_dataset(args.root, args.seed, args.corrupt)
    print(
        f"generated {args.root}: telemetry={catalog['sources']['telemetry']['total_rows']} "
        f"rows/{catalog['sources']['telemetry']['partition_count']} partitions; "
        f"opening={catalog['sources']['opening']['total_rows']} rows/"
        f"{catalog['sources']['opening']['partition_count']} partitions"
    )
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    batch = load_batch(args.root)
    bundle = build_plan_bundle(batch)
    catalog = load_catalog(args.root)
    tasks, stages = build_scan_tasks(catalog, args.slots, args.scan_target_rows)
    payload = {
        "root": args.root,
        "batch_id": batch.get("batch_id"),
        "physical_plan_bundle": bundle,
        "scan_stage_plans": stages,
        "scan_tasks": tasks,
        "catalog_summary": {
            source: {
                "partition_count": catalog["sources"][source]["partition_count"],
                "total_rows": catalog["sources"][source]["total_rows"],
            }
            for source in ("telemetry", "opening")
        },
    }
    write_json(args.output, payload)
    print(f"wrote physical plan: {args.output}")
    print(f"queries={bundle['query_count']} scan_tasks={len(tasks)}")
    return 0


def cmd_baseline(args: argparse.Namespace) -> int:
    baseline = run_baseline(args.root)
    write_json(args.output, baseline)
    print(f"wrote independent baseline: {args.output}")
    print(
        f"queries={baseline['query_count']} "
        f"baseline_scan_rows={baseline['baseline_scan_rows_total']} "
        f"parse_incidents={len(baseline['parse_incidents'])} "
        f"untrusted={len(baseline['untrusted_queries'])}"
    )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    faults = FaultInjection.from_json_list(args.fault)
    baseline = None
    if args.compare_baseline:
        baseline = json.loads(Path(args.compare_baseline).read_text(encoding="utf-8"))
    elif args.compare_internal:
        baseline = run_baseline(args.root)

    engine = SharedScanEngine(
        args.root,
        slots=args.slots,
        retry_limit=args.retry_limit,
        scan_target_rows=args.scan_target_rows,
        agg_target_rows=args.agg_target_rows,
        faults=faults,
    )
    report = engine.run(compare_baseline=baseline)
    report["schedule_audit"] = validate_schedule(
        report["schedule_sequence"], args.slots, report.get("stages")
    )
    write_json(args.output, report)
    if args.results_csv:
        export_results_csv(report, args.results_csv)
        print(f"wrote results CSV: {args.results_csv}")
    if args.report_md:
        Path(args.report_md).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report_md).write_text(render_markdown(report), encoding="utf-8")
        print(f"wrote Markdown report: {args.report_md}")
    print(f"wrote shared run: {args.output}")
    _print_summary(report)
    comparison = report.get("comparison")
    if comparison and comparison.get("status") != "match":
        return 2
    if report["schedule_audit"] and not report["schedule_audit"]["valid"]:
        return 3
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    shared = json.loads(Path(args.shared).read_text(encoding="utf-8"))
    comparison = compare_results(baseline, shared)
    schedule_audit = None
    if "schedule_sequence" in shared:
        schedule_audit = validate_schedule(
            shared["schedule_sequence"],
            shared.get("config", {}).get("slots", 4),
            shared.get("stages"),
        )
    payload = {"comparison": comparison, "schedule_audit": schedule_audit}
    write_json(args.output, payload)
    print(
        f"comparison={comparison['status']} differences={comparison['difference_count']} "
        f"groups={comparison['compared_groups']}"
    )
    if comparison["first_difference"]:
        print(json.dumps(comparison["first_difference"], ensure_ascii=False, indent=2))
    if schedule_audit and not schedule_audit["valid"]:
        print(f"schedule violations: {schedule_audit['violations']}")
        return 3
    return 0 if comparison["status"] == "match" else 2


def cmd_report(args: argparse.Namespace) -> int:
    report = json.loads(Path(args.shared).read_text(encoding="utf-8"))
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(render_markdown(report), encoding="utf-8")
    print(f"wrote Markdown report: {args.output}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flood-gate-kernel",
        description="Stdlib-only shared scan, scheduling, retry and aggregation kernel",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    gen = subparsers.add_parser("generate", help="generate deterministic sample batch")
    gen.add_argument("--root", default="samples/flood_batch")
    gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    gen.add_argument("--corrupt", action="store_true")
    gen.set_defaults(func=cmd_generate)

    plan = subparsers.add_parser("plan", help="parse queries and write physical plan")
    plan.add_argument("--root", default="samples/flood_batch")
    plan.add_argument("--output", default="artifacts/flood_kernel/plan.json")
    plan.add_argument("--slots", type=int, default=4)
    plan.add_argument("--scan-target-rows", type=int, default=800)
    plan.set_defaults(func=cmd_plan)

    baseline = subparsers.add_parser("baseline", help="run independent per-query full scans")
    baseline.add_argument("--root", default="samples/flood_batch")
    baseline.add_argument("--output", default="artifacts/flood_kernel/baseline.json")
    baseline.set_defaults(func=cmd_baseline)

    run = subparsers.add_parser("run", help="run shared scan kernel")
    run.add_argument("--root", default="samples/flood_batch")
    run.add_argument("--output", default="artifacts/flood_kernel/shared.json")
    run.add_argument("--slots", type=int, default=4)
    run.add_argument("--retry-limit", type=int, default=2)
    run.add_argument("--scan-target-rows", type=int, default=800)
    run.add_argument("--agg-target-rows", type=int, default=500)
    run.add_argument("--fault", action="append", help="fault JSON spec, repeatable")
    run.add_argument("--compare-baseline", help="baseline JSON to compare")
    run.add_argument("--compare-internal", action="store_true", help="run baseline in-process")
    run.add_argument("--results-csv")
    run.add_argument("--report-md")
    run.set_defaults(func=cmd_run)

    compare = subparsers.add_parser("compare", help="compare baseline and shared JSON")
    compare.add_argument("--baseline", required=True)
    compare.add_argument("--shared", required=True)
    compare.add_argument("--output", default="artifacts/flood_kernel/comparison.json")
    compare.set_defaults(func=cmd_compare)

    report = subparsers.add_parser("report", help="render Markdown from shared run JSON")
    report.add_argument("--shared", required=True)
    report.add_argument("--output", required=True)
    report.set_defaults(func=cmd_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:  # noqa: BLE001 - CLI top-level diagnostic
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
