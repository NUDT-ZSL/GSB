"""Command-line entry point for the film repair SLI pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .checks import run_acceptance_suite
from .generator import DEFAULT_SEED, write_generated_files
from .analysis import analyze_dataset
from .reconcile import reconcile_dataset
from .reporter import export_ascii_audit_jsonl, render_report, write_text_file, dump_json
from .storage import AuditStore


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data" / "generated"
DEFAULT_DB_PATH = PROJECT_ROOT / "audit" / "film_sli_audit.sqlite3"
DEFAULT_REPORT_PATH = PROJECT_ROOT / "reports" / "pipeline_report.txt"
DEFAULT_ASCII_AUDIT_PATH = PROJECT_ROOT / "reports" / "audit_records.ascii.jsonl"
DEFAULT_ACCEPTANCE_PATH = PROJECT_ROOT / "reports" / "acceptance_report.json"
MAIN_RUN_ID = f"MAIN-FIXED-SEED-{DEFAULT_SEED}"
BOUNDARY_RUN_ID = "BOUNDARY-SUITE"


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="film_sli_budget",
        description="逐帧修复批次 SLI、错误预算、阶段裁决与再分配流水线（仅标准库）",
    )
    subparsers = parser.add_subparsers(dest="command")

    generate_parser = subparsers.add_parser("generate", help="按固定种子生成事件与配置")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--out", type=Path, default=DEFAULT_DATA_DIR)

    run_parser = subparsers.add_parser("run", help="生成/读取数据并执行完整流水线")
    run_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    run_parser.add_argument("--dataset", type=Path, default=None, help="默认读取 data-dir/main_dataset.json")
    run_parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    run_parser.add_argument("--report", type=Path, default=DEFAULT_REPORT_PATH)
    run_parser.add_argument("--ascii-audit", type=Path, default=DEFAULT_ASCII_AUDIT_PATH)
    run_parser.add_argument("--acceptance", type=Path, default=DEFAULT_ACCEPTANCE_PATH)
    run_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run_parser.add_argument("--no-generate", action="store_true", help="不重新生成数据，直接读取已有 JSON")
    run_parser.add_argument("--no-persist", action="store_true", help="只输出报告，不写 SQLite")

    check_parser = subparsers.add_parser("check", help="运行三类边界样本、真值与对账验收")
    check_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    check_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    check_parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    return parser


def cmd_generate(args: argparse.Namespace) -> int:
    files = write_generated_files(args.out, args.seed)
    print("Generated deterministic film pipeline data:")
    for name, path in files.items():
        print(f"- {name}: {path}")
    print(f"seed={args.seed}")
    return 0


def execute_run(args: argparse.Namespace) -> int:
    if not args.no_generate:
        generated_files = write_generated_files(args.data_dir, args.seed)
    else:
        generated_files = None

    dataset_path = args.dataset or (args.data_dir / "main_dataset.json")
    if not dataset_path.exists():
        print(f"dataset not found: {dataset_path}; run generate first or omit --no-generate", file=sys.stderr)
        return 2
    dataset = _load_json(dataset_path)

    result = analyze_dataset(dataset, run_id=MAIN_RUN_ID)
    reconciliation = reconcile_dataset(dataset)
    acceptance = run_acceptance_suite(dataset, result, reconciliation)

    rollback_rows: list[dict[str, Any]] = []
    if not args.no_persist:
        with AuditStore(args.db) as store:
            store.persist_analysis(
                result,
                reconciliation=reconciliation,
                mode="main-fixed-seed",
                dataset_id=dataset.get("dataset_id"),
            )
            store.persist_boundary_checks(BOUNDARY_RUN_ID, acceptance["boundary_checks"])
            rollback_rows = store.rollback_top_batches(MAIN_RUN_ID)
            export_ascii_audit_jsonl(store, args.ascii_audit)

    report = render_report(
        dataset,
        result,
        reconciliation=reconciliation,
        acceptance=acceptance,
        db_path=args.db if not args.no_persist else None,
        ascii_audit_path=args.ascii_audit if not args.no_persist else None,
        rollback_rows=rollback_rows,
        generated_files=generated_files,
    )
    write_text_file(args.report, report)
    dump_json(args.acceptance, acceptance)
    print(report)

    print(f"\n[OK] report written: {args.report}")
    if not args.no_persist:
        print(f"[OK] sqlite audit written: {args.db}")
        print(f"[OK] ascii audit jsonl written: {args.ascii_audit}")
    print(f"[OK] acceptance json written: {args.acceptance}")

    if not acceptance["passed"]:
        print("[FAIL] acceptance checks failed", file=sys.stderr)
        return 1
    if not reconciliation["passed"]:
        print("[FAIL] incremental/full reconciliation failed", file=sys.stderr)
        return 1
    if not result["allocation"]["conservation_ok"]:
        print("[FAIL] allocation conservation failed", file=sys.stderr)
        return 1
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    files = write_generated_files(args.data_dir, args.seed)
    dataset = _load_json(files["main_dataset"])
    result = analyze_dataset(dataset, run_id="MAIN-CHECK")
    reconciliation = reconcile_dataset(dataset)
    acceptance = run_acceptance_suite(dataset, result, reconciliation)

    if args.db is not None:
        with AuditStore(args.db) as store:
            store.persist_boundary_checks(BOUNDARY_RUN_ID, acceptance["boundary_checks"])

    for check in acceptance["boundary_checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"[{mark}] {check['sample_id']} {check['title']}: {check['conclusion']}")
    truth = acceptance["truth_check"]
    print(f"[{'PASS' if truth['passed'] else 'FAIL'}] TRUTH: {truth['conclusion']}")
    recon = acceptance["reconciliation"]
    print(f"[{'PASS' if recon['passed'] else 'FAIL'}] RECONCILE: {recon['conclusion']}")
    print(f"OVERALL={'PASS' if acceptance['passed'] else 'FAIL'}")
    return 0 if acceptance["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args = parser.parse_args(["run"])
    if args.command == "generate":
        return cmd_generate(args)
    if args.command == "run":
        return execute_run(args)
    if args.command == "check":
        return cmd_check(args)
