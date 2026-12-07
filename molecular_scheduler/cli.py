from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .api import serve
from .generator import DEFAULT_SEED, write_dataset
from .pipeline import DEFAULT_DB_PATH, DEFAULT_INPUT_DIR, DEFAULT_SNAPSHOT_PATH, run_input
from .storage import get_job_account, list_runs


def _write_json(path: str | Path, payload: Any) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False, default=str), encoding="utf-8")


def _print_json(payload: Any) -> None:
    json.dump(payload, sys.stdout, ensure_ascii=False, indent=2, sort_keys=False, default=str)
    sys.stdout.write("\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="molecular-scheduler", description="分子计算作业确定性调度内核")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="按固定种子生成输入目录")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--input-dir", default=str(DEFAULT_INPUT_DIR))

    run = subparsers.add_parser("run", help="读取输入目录并执行调度、模拟、记账和持久化")
    run.add_argument("--input-dir", default=str(DEFAULT_INPUT_DIR))
    run.add_argument("--db", default=str(DEFAULT_DB_PATH))
    run.add_argument("--output", default=str(DEFAULT_SNAPSHOT_PATH))
    run.add_argument("--hunger-threshold", type=float, default=300.0)
    run.add_argument("--no-save", action="store_true")
    run.add_argument("--no-output", action="store_true")

    serve_cmd = subparsers.add_parser("serve", help="启动本机回环 HTTP 业务接口")
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8765)
    serve_cmd.add_argument("--input-dir", default=str(DEFAULT_INPUT_DIR))
    serve_cmd.add_argument("--db", default=str(DEFAULT_DB_PATH))

    query_job = subparsers.add_parser("query-job", help="按批次和作业回查分配原因与等待构成")
    query_job.add_argument("--batch", required=True)
    query_job.add_argument("--job", required=True)
    query_job.add_argument("--db", default=str(DEFAULT_DB_PATH))

    query_batch = subparsers.add_parser("query-batch", help="列出批次的调度运行记录")
    query_batch.add_argument("--batch", required=True)
    query_batch.add_argument("--db", default=str(DEFAULT_DB_PATH))

    verify = subparsers.add_parser("verify", help="运行固定种子验收检查")
    verify.add_argument("--seed", type=int, default=DEFAULT_SEED)
    verify.add_argument("--update-golden", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        path = write_dataset(args.input_dir, args.seed)
        print(f"已生成种子 {args.seed} 的确定性输入到 {path}")
        return 0
    if args.command == "run":
        result = run_input(
            args.input_dir,
            db_path=args.db,
            persist=not args.no_save,
            hunger_threshold_seconds=args.hunger_threshold,
        )
        if not args.no_output:
            _write_json(args.output, result)
        summary = result["summary"]
        print(f"run_id={result['run_id']}")
        print(f"batch={result['batch_id']} seed={result['seed']}")
        print(f"jobs={summary['job_total']} nodes={summary['node_total']} events={summary['event_total']}")
        print(f"status={summary['job_status_counts']}")
        print(f"violations={summary['capacity_violation_total']} rejections={summary['capacity_rejection_total']} hunger={summary['hunger_job_total']}")
        print(f"issues={summary['validation_issue_total']} db={args.db}")
        if not args.no_output:
            print(f"snapshot={args.output}")
        return 0 if summary["capacity_violation_total"] == 0 else 2
    if args.command == "serve":
        serve(host=args.host, port=args.port, input_dir=args.input_dir, db_path=args.db)
        return 0
    if args.command == "query-job":
        account = get_job_account(args.db, args.batch, args.job)
        if account is None:
            print(f"未找到 {args.batch}/{args.job}")
            return 1
        _print_json(account)
        return 0
    if args.command == "query-batch":
        runs = list_runs(args.db, batch_id=args.batch)
        _print_json(runs)
        return 0
    if args.command == "verify":
        from .acceptance import run_acceptance_check

        return run_acceptance_check(seed=args.seed, update_golden=args.update_golden)
    parser.error(f"未知命令 {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
