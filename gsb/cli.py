from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .generator import DEFAULT_SEED, generate_project
from .reporting import build_report, write_reports
from .service import NetworkService
from .verification import run_verification


DEFAULT_PROJECT = Path("data/network_project")
DEFAULT_DB = Path("data/gsb.sqlite3")


def command_generate(args: argparse.Namespace) -> int:
    output = generate_project(args.out, seed=args.seed, force=args.force)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    print(json.dumps({"project": str(output), "seed": args.seed, "counts": manifest["counts"]}, ensure_ascii=False, indent=2))
    return 0


def command_run(args: argparse.Namespace) -> int:
    project = Path(args.project)
    if not (project / "manifest.json").exists():
        generate_project(project, seed=args.seed, force=False)
    os.environ["GSB_PROJECT_DIR"] = str(project.resolve())
    os.environ["GSB_DB_PATH"] = str(Path(args.db).resolve())
    import uvicorn

    uvicorn.run(
        "gsb.api:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


def command_report(args: argparse.Namespace) -> int:
    service = NetworkService(args.project, args.db)
    output_dir = Path(args.out)
    json_path, markdown_path = write_reports(service, output_dir)
    report = build_report(service)
    print(
        json.dumps(
            {
                "json": str(json_path),
                "markdown": str(markdown_path),
                "coverage": report["uncertainty_coverage"],
                "outliers": report["outlier_rejection"],
                "anomaly_count": report["counts"]["detected_link_anomalies"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    service.close()
    return 0


def command_verify(args: argparse.Namespace) -> int:
    result = run_verification(args.project, split_sequence=args.split_sequence)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return 0 if result["passed"] else 1


def command_replay(args: argparse.Namespace) -> int:
    service = NetworkService(args.project, args.db)
    data = service.replay(
        args.terminal,
        start_us=args.start_us,
        end_us=args.end_us,
        include_truth=args.truth,
    )
    output = json.dumps(data, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(output + "\n", encoding="utf-8")
    else:
        print(output)
    service.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gsb",
        description="机场地面保障网络时钟偏差与单向时延估计工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="生成固定种子工程")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--out", default=str(DEFAULT_PROJECT))
    generate_parser.add_argument("--force", action="store_true")
    generate_parser.set_defaults(func=command_generate)

    run_parser = subparsers.add_parser("run", help="启动本地 HTTP 服务")
    run_parser.add_argument("--project", default=str(DEFAULT_PROJECT))
    run_parser.add_argument("--db", default=str(DEFAULT_DB))
    run_parser.add_argument("--host", default="127.0.0.1")
    run_parser.add_argument("--port", type=int, default=8000)
    run_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run_parser.add_argument("--reload", action="store_true")
    run_parser.set_defaults(func=command_run)

    report_parser = subparsers.add_parser("report", help="生成验收报表")
    report_parser.add_argument("--project", default=str(DEFAULT_PROJECT))
    report_parser.add_argument("--db", default=str(DEFAULT_DB))
    report_parser.add_argument("--out", default="artifacts")
    report_parser.set_defaults(func=command_report)

    verify_parser = subparsers.add_parser("verify", help="验证确定性、续算与增量等价")
    verify_parser.add_argument("--project", default=str(DEFAULT_PROJECT))
    verify_parser.add_argument("--split-sequence", type=int, default=60)
    verify_parser.add_argument("--out", default="artifacts/verification.json")
    verify_parser.set_defaults(func=command_verify)

    replay_parser = subparsers.add_parser("replay", help="导出终端估计与真值回放")
    replay_parser.add_argument("--project", default=str(DEFAULT_PROJECT))
    replay_parser.add_argument("--db", default=str(DEFAULT_DB))
    replay_parser.add_argument("--terminal", required=True)
    replay_parser.add_argument("--start-us", type=int)
    replay_parser.add_argument("--end-us", type=int)
    replay_parser.add_argument("--truth", action="store_true")
    replay_parser.add_argument("--out")
    replay_parser.set_defaults(func=command_replay)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
