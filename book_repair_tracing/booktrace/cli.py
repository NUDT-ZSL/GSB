from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .config import DB_PATH, SEED, TARGET_PAGE_ID
from .diagnostics import render_diagnostic_markdown
from .generator import generate_dataset
from .pipeline import load_current_dataset, run_pipeline
from .storage import (
    annotate_version_drift,
    connect,
    list_batches,
    load_batch_bundle,
    load_stored_attribution,
    load_stored_influence,
    latest_batch_id,
)
from .verify import run_verification


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _drift_banner(drift: dict[str, Any] | None) -> str:
    if not drift:
        return ""
    if drift.get("any_changed"):
        return (
            "\n⚠️ 版本差异警告：该批次结论依据的样本集指纹与当前工作区文件不一致。\n"
            f"  - v1 stored={drift.get('stored_fingerprint_v1')} current={drift.get('current_fingerprint_v1')} "
            f"changed={drift.get('v1_changed')}\n"
            f"  - v2 stored={drift.get('stored_fingerprint_v2')} current={drift.get('current_fingerprint_v2')} "
            f"changed={drift.get('v2_changed')}\n"
            "  以下影响排序、共现簇与归因均属于旧版本样本集批次，不能直接当作当前样本集结论。\n"
        )
    return (
        "\n✅ 版本指纹一致：该批次可复现当前工作区样本集的排序与归因。\n"
        f"  v1={drift.get('current_fingerprint_v1')}, v2={drift.get('current_fingerprint_v2')}\n"
    )


def _cmd_generate(args: argparse.Namespace) -> int:
    result = generate_dataset(seed=args.seed)
    gt = result["ground_truth"]
    print(f"Generated {gt['dataset_counts']['all_pages']} pages with seed={args.seed}")
    for name, path in result["paths"].items():
        print(f"- {name}: {path}")
    print(f"v1 declared train: {gt['dataset_counts']['v1_training_declared']}")
    print(f"v2 declared train: {gt['dataset_counts']['v2_training_declared']}")
    print(f"removed in v2: {len(gt['dataset_counts']['removed_in_v2'])}")
    print(f"added in v2: {len(gt['dataset_counts']['added_in_v2'])}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    bundle = run_pipeline(persist=not args.no_db, seed=args.seed)
    comp = bundle["attribution"]["prediction_comparison"]
    print("Pipeline complete.")
    print(f"batch_id: {bundle['batch_id']}")
    print(
        f"target {bundle['target_page_id']}: "
        f"v1={comp['v1']['predicted_label']} P(water)={comp['v1']['water_probability']:.4f}; "
        f"v2={comp['v2']['predicted_label']} P(water)={comp['v2']['water_probability']:.4f}"
    )
    anchor_rank = bundle["influence"]["v1"]["influence_records"][0]
    anchor = next(
        row for row in bundle["influence"]["v1"]["influence_records"]
        if row["sample_id"] == "TR-WATER-ANCHOR-001"
    )
    print(f"anchor rank v1={anchor['rank']}, abs influence={anchor['abs_influence']:.4f}")
    print(f"diagnostic: outputs/diagnostic_{TARGET_PAGE_ID}.md")
    if args.verify:
        report = run_verification()
        print("\nVerification:")
        for check in report["checks"]:
            print(f"[{'PASS' if check['ok'] else 'FAIL'}] {check['name']} — {check['detail']}")
        if not report["ok"]:
            print("Verification failed; see outputs/verification_report.json", file=sys.stderr)
            return 2
    return 0


def _load_query_bundle(args: argparse.Namespace) -> tuple[dict[str, Any], str]:
    conn = connect(DB_PATH)
    try:
        batch_id = args.batch or latest_batch_id(conn)
        if not batch_id:
            raise SystemExit("No SQLite batch found. Run `python run.py run` first.")
        bundle = load_batch_bundle(conn, batch_id)
        context = load_current_dataset()
        annotate_version_drift(bundle, context["v1_records"], context["v2_records"])
        return bundle, batch_id
    finally:
        conn.close()


def _cmd_query(args: argparse.Namespace) -> int:
    bundle, batch_id = _load_query_bundle(args)
    if args.page == TARGET_PAGE_ID:
        diagnostic = bundle["diagnostic"]
        if args.format == "json":
            _print_json(
                {
                    "batch_id": batch_id,
                    "page_id": args.page,
                    "version_drift": bundle.get("version_drift"),
                    "diagnostic": diagnostic,
                }
            )
            return 0
        print(_drift_banner(bundle.get("version_drift")))
        print(render_diagnostic_markdown(diagnostic))
        return 0

    views = {}
    for version in ("v1", "v2"):
        page = next(
            (
                item
                for item in bundle["holdout"][version]["per_page"]
                if item["page_id"] == args.page
            ),
            None,
        )
        if page is None:
            print(f"Page {args.page} is not in stored holdout predictions for batch {batch_id}.")
            return 1
        views[version] = page
    payload = {
        "batch_id": batch_id,
        "page_id": args.page,
        "version_drift": bundle.get("version_drift"),
        "predictions": views,
        "note": "Full influence/attribution trace is computed for the configured flip target "
        f"{TARGET_PAGE_ID}; use that page for the complete diagnostic view.",
    }
    if args.format == "json":
        _print_json(payload)
    else:
        print(_drift_banner(bundle.get("version_drift")))
        for version, page in views.items():
            print(f"[{version}] {page['page_id']} true={page['true_label']} "
                  f"pred={page['predicted_label']} confidence={page['confidence']:.4f}")
            print("  probabilities: " + ", ".join(
                f"{label}={value:.4f}" for label, value in page["probabilities"].items()
            ))
    return 0


def _cmd_batches(_args: argparse.Namespace) -> int:
    conn = connect(DB_PATH)
    try:
        batches = list_batches(conn)
        if not batches:
            print("No batches in SQLite. Run `python run.py run` first.")
            return 0
        print(f"Database: {DB_PATH}")
        for item in batches:
            counts = item["dataset_counts"]
            print(
                f"- {item['batch_id']} | {item['created_at']} | target={item['target_page_id']} "
                f"| v1={counts['v1']['record_count']} ({item['dataset_fingerprint_v1']}) "
                f"| v2={counts['v2']['record_count']} ({item['dataset_fingerprint_v2']})"
            )
        return 0
    finally:
        conn.close()


def _cmd_show_batch(args: argparse.Namespace) -> int:
    conn = connect(DB_PATH)
    try:
        batch_id = args.batch_id
        bundle = load_batch_bundle(conn, batch_id)
        context = load_current_dataset()
        annotate_version_drift(bundle, context["v1_records"], context["v2_records"])
        if args.format == "json":
            _print_json({"batch_id": batch_id, "version_drift": bundle["version_drift"], "bundle": bundle})
            return 0
        print(_drift_banner(bundle["version_drift"]))
        print(f"Batch {batch_id} created {bundle['created_at']}")
        comp = bundle["attribution"]["prediction_comparison"]
        print(
            f"Target {bundle['target_page_id']}: v1={comp['v1']['predicted_label']} "
            f"Pwater={comp['v1']['water_probability']:.4f}; v2={comp['v2']['predicted_label']} "
            f"Pwater={comp['v2']['water_probability']:.4f}"
        )
        for version in ("v1", "v2"):
            stored = load_stored_influence(conn, batch_id, version)
            print(f"\nStored influence ordering {version} (SQLite):")
            for row in stored[:10]:
                print(
                    f"  {row['rank']:>3}. {row['sample_id']} {row['influence_delta']:+.4f} "
                    f"abs={row['abs_influence']:.4f} dominant={bool(row['is_dominant'])} "
                    f"source={row['source_id']}"
                )
        attr = load_stored_attribution(conn, batch_id)
        print("\nStored attribution ordering (SQLite):")
        for row in attr[:10]:
            print(
                f"  {row['attribution_rank']:>3}. {row['sample_id']} [{row['component']}] "
                f"alloc={row['allocated_contribution']:+.4f} source={row['source_id']}"
            )
        print("\n" + render_diagnostic_markdown(bundle["diagnostic"]))
        return 0
    finally:
        conn.close()


def _cmd_verify(_args: argparse.Namespace) -> int:
    report = run_verification()
    for check in report["checks"]:
        print(f"[{'PASS' if check['ok'] else 'FAIL'}] {check['name']} — {check['detail']}")
    print(f"\nOverall: {'PASS' if report['ok'] else 'FAIL'}")
    print("Report: outputs/verification_report.json")
    return 0 if report["ok"] else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="booktrace",
        description="Offline ancient-book page encoding, ensemble classification, influence and flip tracing.",
    )
    parser.add_argument("--seed", type=int, default=SEED, help="fixed generator/split seed")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_generate = subparsers.add_parser("generate", help="generate deterministic sample files")
    p_generate.set_defaults(func=_cmd_generate)

    p_run = subparsers.add_parser("run", help="run full analysis and write a SQLite batch")
    p_run.add_argument("--no-db", action="store_true", help="do not write SQLite batch")
    p_run.add_argument("--verify", action="store_true", help="run embedded-truth verification after run")
    p_run.set_defaults(func=_cmd_run)

    p_query = subparsers.add_parser("query", help="query a page diagnostic from the latest SQLite batch")
    p_query.add_argument("--page", default=TARGET_PAGE_ID, help="page ID")
    p_query.add_argument("--batch", help="specific batch ID")
    p_query.add_argument("--format", choices=["text", "json"], default="text")
    p_query.set_defaults(func=_cmd_query)

    p_batches = subparsers.add_parser("batches", help="list SQLite batches")
    p_batches.set_defaults(func=_cmd_batches)

    p_show = subparsers.add_parser("show-batch", help="read and reconstruct one batch")
    p_show.add_argument("batch_id")
    p_show.add_argument("--format", choices=["text", "json"], default="text")
    p_show.set_defaults(func=_cmd_show_batch)

    p_verify = subparsers.add_parser("verify", help="verify outputs against embedded truth and SQLite")
    p_verify.set_defaults(func=_cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
