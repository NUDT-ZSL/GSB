"""Command-line entry points for the offline kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .generator import VARIANTS, generate_sample, load_events
from .persistence import SQLiteStore
from .report import build_trace_report
from .runner import execute_run
from .topology import load_topology
from .validation import validate_input


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _validation_failure_lines(validation: dict[str, Any]) -> list[str]:
    lines = []
    for finding in validation.get("findings", []):
        if finding.get("severity") != "error":
            continue
        locators = []
        for key in ("event_id", "edge", "node_id", "gateway_id", "event_type"):
            if finding.get(key):
                locators.append(f"{key}={finding[key]}")
        if finding.get("event_ids"):
            locators.append("event_ids=" + ",".join(finding["event_ids"]))
        lines.append(
            f"- [{finding.get('code')}] {' '.join(locators)}: {finding.get('detail', '')}"
        )
    return lines


def command_generate(args: argparse.Namespace) -> int:
    manifest = generate_sample(args.seed, args.variant, args.out)
    _print_json(manifest)
    return 0


def command_run(args: argparse.Namespace) -> int:
    run = execute_run(
        args.events,
        args.topology,
        args.out,
        seed=args.seed,
        variant=args.variant,
        window_width=args.window_width,
        threshold=args.threshold,
    )
    result = run["result"]
    print(
        "events={events} clusters={clusters} ratio={ratio:.3f}:1 "
        "mapping_complete={mapping} batch_equivalent={batch} "
        "input_ok={input_ok} run_ok={run_ok}".format(
            events=result["meta"]["event_count"],
            clusters=result["meta"]["cluster_count"],
            ratio=result["meta"]["compression_ratio"],
            mapping=run["coverage"]["complete"],
            batch=result["incremental_consistency"]["matches_batch"],
            input_ok=run["input_validation"]["ok"],
            run_ok=run["run_validation"]["ok"],
        )
    )
    print("outputs:", run["paths"]["out_dir"])
    if not args.summary_only:
        print(run["trace_report"])
    if not run["input_validation"]["ok"]:
        print("input verification failures:")
        for line in _validation_failure_lines(run["input_validation"]):
            print(line)
    if not run["run_validation"]["ok"]:
        print("run verification failures:")
        for line in _validation_failure_lines(run["run_validation"]):
            print(line)
    return 0 if run["input_validation"]["ok"] and run["run_validation"]["ok"] else 2


def command_report(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    analysis_path = run_dir / "analysis.json"
    db_path = run_dir / "analysis.sqlite"
    if not analysis_path.exists() or not db_path.exists():
        print(f"missing analysis files under {run_dir}", file=sys.stderr)
        return 1
    result = json.loads(analysis_path.read_text(encoding="utf-8"))
    input_validation = {}
    plan_validation = {}
    if (run_dir / "input_validation.json").exists():
        input_validation = json.loads(
            (run_dir / "input_validation.json").read_text(encoding="utf-8")
        )
    if (run_dir / "run_validation.json").exists():
        plan_validation = json.loads(
            (run_dir / "run_validation.json").read_text(encoding="utf-8")
        )
    with SQLiteStore(db_path) as store:
        coverage = store.coverage_report()
        report = build_trace_report(
            result,
            store,
            input_validation=input_validation,
            plan_validation=plan_validation,
            coverage=coverage,
        )
    print(report, end="")
    return 0


def command_verify(args: argparse.Namespace) -> int:
    events = load_events(args.events)
    topology = load_topology(args.topology)
    validation = validate_input(events, topology)
    variant = topology.raw.get("variant", "")
    print(
        "sample variant={variant} events={events} ok={ok}".format(
            variant=variant,
            events=len(events),
            ok=validation["ok"],
        )
    )
    if validation["ok"]:
        print("input verification: OK")
    else:
        print("input verification: FAILED")
        for line in _validation_failure_lines(validation):
            print(line)
    if args.json:
        _print_json(validation)
    return 0 if validation["ok"] else 1


def command_demo(args: argparse.Namespace) -> int:
    root = Path(args.out)
    root.mkdir(parents=True, exist_ok=True)
    samples_root = root / "samples"
    manifests = {}
    for variant in sorted(VARIANTS):
        manifest = generate_sample(args.seed, variant, samples_root / variant)
        manifests[variant] = manifest
        _print_json({"generated_variant": variant, **manifest})

    clean_run = execute_run(
        samples_root / "clean" / "events.json",
        samples_root / "clean" / "topology.json",
        root / "run",
        seed=args.seed,
        variant="clean",
    )

    variant_results = {}
    for variant in sorted(VARIANTS - {"clean"}):
        variant_run = execute_run(
            samples_root / variant / "events.json",
            samples_root / variant / "topology.json",
            root / "variants" / variant / "run",
            seed=args.seed,
            variant=variant,
        )
        variant_results[variant] = {
            "input_ok": variant_run["input_validation"]["ok"],
            "run_ok": variant_run["run_validation"]["ok"],
            "failure_lines": _validation_failure_lines(variant_run["input_validation"])
            + _validation_failure_lines(variant_run["run_validation"]),
            "out_dir": variant_run["paths"]["out_dir"],
        }
        print(
            "variant={variant} input_ok={input_ok} run_ok={run_ok} out={out}".format(
                variant=variant,
                input_ok=variant_run["input_validation"]["ok"],
                run_ok=variant_run["run_validation"]["ok"],
                out=variant_run["paths"]["out_dir"],
            )
        )
        for line in variant_results[variant]["failure_lines"]:
            print("  " + line)

    summary = {
        "seed": args.seed,
        "samples": manifests,
        "clean_run": {
            "ok": clean_run["input_validation"]["ok"] and clean_run["run_validation"]["ok"],
            "paths": clean_run["paths"],
            "mapping_complete": clean_run["coverage"]["complete"],
            "batch_equivalent": clean_run["result"]["incremental_consistency"].get(
                "matches_batch"
            ),
            "cluster_count": clean_run["result"]["meta"]["cluster_count"],
            "compression_ratio": clean_run["result"]["meta"]["compression_ratio"],
            "split_count": len(clean_run["result"]["splits"]),
            "late_event_count": len(clean_run["result"]["late_records"]),
        },
        "variants": variant_results,
    }
    (root / "demo_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print()
    print(clean_run["trace_report"], end="")
    return 0 if summary["clean_run"]["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="offline-lab-kernel",
        description="Offline fault-event compression, propagation, and traceback kernel",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate a deterministic sample")
    generate.add_argument("--seed", type=int, default=42)
    generate.add_argument("--variant", choices=sorted(VARIANTS), default="clean")
    generate.add_argument("--out", default="artifacts/sample")
    generate.set_defaults(func=command_generate)

    run = subparsers.add_parser("run", help="compress, trace, persist, and print report")
    run.add_argument("--events", required=True)
    run.add_argument("--topology", required=True)
    run.add_argument("--out", default="artifacts/run")
    run.add_argument("--seed", type=int, default=42)
    run.add_argument("--variant", default="")
    run.add_argument("--window-width", type=float, default=None)
    run.add_argument("--threshold", type=float, default=None)
    run.add_argument("--summary-only", action="store_true")
    run.set_defaults(func=command_run)

    report = subparsers.add_parser("report", help="print a saved per-cluster traceback report")
    report.add_argument("--run-dir", default="artifacts/demo/run")
    report.set_defaults(func=command_report)

    verify = subparsers.add_parser("verify", help="verify input events/topology with locators")
    verify.add_argument("--events", required=True)
    verify.add_argument("--topology", required=True)
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(func=command_verify)

    demo = subparsers.add_parser("demo", help="generate samples, run clean case, and verify variants")
    demo.add_argument("--seed", type=int, default=42)
    demo.add_argument("--out", default="artifacts/demo")
    demo.set_defaults(func=command_demo)

    all_parser = subparsers.add_parser("all", help="alias for demo")
    all_parser.add_argument("--seed", type=int, default=42)
    all_parser.add_argument("--out", default="artifacts/demo")
    all_parser.set_defaults(func=command_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
