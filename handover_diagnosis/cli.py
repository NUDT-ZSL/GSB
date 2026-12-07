from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import Sequence

from .acceptance import all_checks_passed, generator_reproducibility_check
from .config import load_config
from .engine import run_diagnosis
from .jsonutils import canonical_sha256, read_json, write_json
from .paths import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_DB_PATH,
    DEFAULT_JSON_PATH,
    DEFAULT_REPORT_PATH,
    DEFAULT_STREAM_PATH,
    PROJECT_ROOT,
)
from .persistence import load_latest_run, save_diagnosis, verify_relational_roundtrip
from .reporting import render_console_summary, render_markdown_report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="handover-diagnosis",
        description="样本交接事务流可见性、锁等待环与裁决诊断内核",
    )
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser("generate", help="按固定种子生成事务流 JSON")
    generate.add_argument("--seed", type=int, default=None)
    generate.add_argument("--batch-id", default=None)
    generate.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    generate.add_argument("--output", default=str(DEFAULT_STREAM_PATH))

    analyze = subparsers.add_parser("analyze", help="运行完整诊断并写入报告/SQLite")
    analyze.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    analyze.add_argument("--stream", default=str(DEFAULT_STREAM_PATH))
    analyze.add_argument("--db", default=str(DEFAULT_DB_PATH))
    analyze.add_argument("--json", dest="json_path", default=str(DEFAULT_JSON_PATH))
    analyze.add_argument("--report", dest="report_path", default=str(DEFAULT_REPORT_PATH))
    analyze.add_argument("--no-save", action="store_true", help="不写入 SQLite")
    analyze.add_argument("--no-report", action="store_true", help="不写 Markdown 报告")

    verify = subparsers.add_parser("verify", help="运行内置验收断言和种子复现检查")
    verify.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    verify.add_argument("--stream", default=str(DEFAULT_STREAM_PATH))

    db_check = subparsers.add_parser("db-check", help="回读 SQLite 并逐项核对裁决/明细")
    db_check.add_argument("--db", default=str(DEFAULT_DB_PATH))

    gui = subparsers.add_parser("gui", help="启动 tkinter 管理员诊断视图")
    gui.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    gui.add_argument("--stream", default=str(DEFAULT_STREAM_PATH))
    gui.add_argument("--db", default=str(DEFAULT_DB_PATH))

    subparsers.add_parser("selftest", help="运行仓库单元测试")
    return parser


def cmd_generate(args: argparse.Namespace) -> int:
    from .generator import build_scenario

    config = load_config(args.config)
    seed = args.seed if args.seed is not None else int(config.get("seed", 20261208))
    batch_id = args.batch_id or config.get("batch_id") or "BATCH-QC-20261208"
    scenario = build_scenario(seed=seed, batch_id=batch_id)
    output = Path(args.output)
    write_json(output, scenario)
    print(f"generated seed={seed} batch={batch_id} events={len(scenario['events'])} -> {output}")
    print(f"fingerprint={canonical_sha256(scenario)}")
    return 0


def _load_inputs(args: argparse.Namespace) -> tuple[dict, dict]:
    config = load_config(args.config)
    stream = read_json(args.stream)
    return config, stream


def cmd_analyze(args: argparse.Namespace) -> int:
    config, stream = _load_inputs(args)
    result = run_diagnosis(stream, config)
    roundtrip = None
    if not args.no_save:
        save_diagnosis(args.db, result)
        roundtrip = verify_relational_roundtrip(args.db, result)
    write_json(args.json_path, result)
    if not args.no_report:
        report_path = Path(args.report_path)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(render_markdown_report(result), encoding="utf-8")
    print(render_console_summary(result, roundtrip))
    print(f"JSON: {args.json_path}")
    if not args.no_report:
        print(f"Report: {args.report_path}")
    if not args.no_save:
        print(f"SQLite: {args.db}")
    if roundtrip is not None and not roundtrip["ok"]:
        print("SQLITE_ROUNDTRIP_FAIL", file=sys.stderr)
        return 3
    if not all_checks_passed(result["acceptance_checks"]):
        print("ACCEPTANCE_FAIL", file=sys.stderr)
        return 2
    print("DIAGNOSIS_OK")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    config, stream = _load_inputs(args)
    result = run_diagnosis(stream, config)
    checks = list(result["acceptance_checks"])
    seed_check = generator_reproducibility_check(int(stream.get("seed", config.get("seed", 0))))
    checks.append(seed_check)
    for check in checks:
        marker = "PASS" if check["passed"] else "FAIL"
        print(f"[{marker}] {check['id']} {check['name']} :: {check['detail']}")
    if not all_checks_passed(checks):
        return 2
    print("ACCEPTANCE_ALL_PASS")
    return 0


def cmd_db_check(args: argparse.Namespace) -> int:
    result = load_latest_run(args.db)
    if result is None:
        print(f"NO_RUN_IN_DB {args.db}", file=sys.stderr)
        return 4
    roundtrip = verify_relational_roundtrip(args.db, result)
    print(roundtrip)
    return 0 if roundtrip["ok"] else 3


def cmd_gui(args: argparse.Namespace) -> int:
    from .tk_bootstrap import bootstrap_tkinter

    bootstrap_tkinter()
    from .gui import launch_gui
    launch_gui(
        db_path=args.db,
        stream_path=args.stream,
        config_path=args.config,
    )
    return 0


def cmd_selftest(_args: argparse.Namespace) -> int:
    tests_dir = PROJECT_ROOT / "tests"
    command = [sys.executable, "-m", "unittest", "discover", "-s", str(tests_dir), "-v"]
    return subprocess.run(command, cwd=str(PROJECT_ROOT), check=False).returncode


def main(argv: Sequence[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        argv = ["analyze"]
    parser = build_parser()
    args = parser.parse_args(list(argv))
    handlers = {
        "generate": cmd_generate,
        "analyze": cmd_analyze,
        "verify": cmd_verify,
        "db-check": cmd_db_check,
        "gui": cmd_gui,
        "selftest": cmd_selftest,
    }
    handler = handlers.get(args.command)
    if handler is None:
        parser.print_help()
        return 1
    return int(handler(args))
