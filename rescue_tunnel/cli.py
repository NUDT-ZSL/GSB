"""命令行入口。"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Sequence

from .engine import run_engine
from .loader import load_engineering
from .model import DIAGNOSIS_LABELS
from .reporting import export_run_artifacts
from .sample_generator import DEFAULT_SEED, write_sample
from .storage import initialize_database, query_accounting_by_filters


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENGINEERING = ROOT / "data" / "rescue_tunnel_engineering.json"
DEFAULT_TRUTH = ROOT / "data" / "parser_truth.json"
DEFAULT_DB = ROOT / "artifacts" / "rescue_tunnel.sqlite3"
DEFAULT_OUTPUT = ROOT / "artifacts"


def _print_json(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _command_generate(args) -> int:
    engineering_path = Path(args.engineering)
    truth_path = Path(args.truth)
    write_sample(engineering_path, truth_path, args.seed)
    print(
        json.dumps(
            {
                "status": "ok",
                "seed": args.seed,
                "engineering": str(engineering_path),
                "truth": str(truth_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _run_verifier(engineering: Path, truth: Path, db: Path, report: Path) -> int:
    verifier = ROOT / "verify.py"
    completed = subprocess.run(
        [
            sys.executable,
            str(verifier),
            "--engineering",
            str(engineering),
            "--truth",
            str(truth),
            "--db",
            str(db),
            "--report",
            str(report),
        ],
        cwd=str(ROOT),
        check=False,
    )
    return completed.returncode


def _command_run(args) -> int:
    engineering_path = Path(args.engineering)
    truth_path = Path(args.truth)
    generated_now = False
    if not engineering_path.exists():
        write_sample(engineering_path, truth_path, args.seed)
        generated_now = True
    data = load_engineering(engineering_path)
    run_output = run_engine(data)
    db_path = initialize_database(Path(args.db), data, run_output)
    import sqlite3

    connection = sqlite3.connect(db_path)
    try:
        exports = export_run_artifacts(Path(args.output), data, run_output, connection)
    finally:
        connection.close()
    summary_path = Path(exports["summary.json"])
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    verification_report = Path(args.output) / "verification_report.json"
    verify_rc = 0
    verify_available = truth_path.exists()
    if not args.skip_verify and verify_available:
        verify_rc = _run_verifier(
            engineering_path, truth_path, db_path, verification_report
        )
    summary["database"] = str(db_path)
    summary["generated_now"] = generated_now
    summary["verification_report"] = (
        str(verification_report)
        if not args.skip_verify and verify_available
        else None
    )
    summary["verification_status"] = (
        "skipped"
        if args.skip_verify
        else (
            "skipped_truth_missing"
            if not verify_available
            else ("ok" if verify_rc == 0 else "failed")
        )
    )
    summary["diagnosis_labels"] = {
        code: DIAGNOSIS_LABELS.get(code, code)
        for code in summary["runtime_diagnosis_counts"]
    }
    _print_json(summary)
    return verify_rc


def _command_gui(args) -> int:
    db_path = Path(args.db)
    if not db_path.exists():
        print(
            f"数据库不存在: {db_path}\n请先运行 python3 app.py run",
            file=sys.stderr,
        )
        return 2
    from .gui import launch_diagnostics

    launch_diagnostics(db_path)
    return 0


def _command_accounting(args) -> int:
    db_path = Path(args.db)
    if not db_path.exists():
        print(
            f"数据库不存在: {db_path}\n请先运行 python3 app.py run",
            file=sys.stderr,
        )
        return 2
    accounting, audit = query_accounting_by_filters(
        db_path,
        terminal_id=args.terminal,
        material_type=args.material,
        from_us=args.from_us,
        to_us=args.to_us,
    )
    payload = {"accounting": accounting, "audit": audit}
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    _print_json(payload)
    return 0 if audit["status"] == "ok" else 1


def _command_verify(args) -> int:
    return _run_verifier(
        Path(args.engineering),
        Path(args.truth),
        Path(args.db),
        Path(args.report),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="山地救援离线资料回传诊断工具"
    )
    sub = parser.add_subparsers(dest="command")

    generate = sub.add_parser("generate", help="生成固定种子工程与解析真值")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument(
        "--engineering", default=str(DEFAULT_ENGINEERING)
    )
    generate.add_argument("--truth", default=str(DEFAULT_TRUTH))
    generate.set_defaults(func=_command_generate)

    run = sub.add_parser("run", help="装载、裁决、仿真并写入 SQLite")
    run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run.add_argument(
        "--engineering", default=str(DEFAULT_ENGINEERING)
    )
    run.add_argument("--truth", default=str(DEFAULT_TRUTH))
    run.add_argument("--db", default=str(DEFAULT_DB))
    run.add_argument("--output", default=str(DEFAULT_OUTPUT))
    run.add_argument("--skip-verify", action="store_true")
    run.set_defaults(func=_command_run)

    gui = sub.add_parser("gui", help="打开本机只读诊断视图")
    gui.add_argument("--db", default=str(DEFAULT_DB))
    gui.set_defaults(func=_command_gui)

    accounting = sub.add_parser("accounting", help="按终端/资料类型/时间查询账目")
    accounting.add_argument("--db", default=str(DEFAULT_DB))
    accounting.add_argument("--terminal")
    accounting.add_argument("--material")
    accounting.add_argument("--from-us", type=int)
    accounting.add_argument("--to-us", type=int)
    accounting.add_argument("--out")
    accounting.set_defaults(func=_command_accounting)

    verify = sub.add_parser("verify", help="运行独立验收核对")
    verify.add_argument(
        "--engineering", default=str(DEFAULT_ENGINEERING)
    )
    verify.add_argument("--truth", default=str(DEFAULT_TRUTH))
    verify.add_argument("--db", default=str(DEFAULT_DB))
    verify.add_argument(
        "--report",
        default=str(DEFAULT_OUTPUT / "verification_report.json"),
    )
    verify.set_defaults(func=_command_verify)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        args = parser.parse_args(["run"])
    return args.func(args)
