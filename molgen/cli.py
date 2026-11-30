"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Sequence

from .errors import E_INTERNAL, MolGenError
from .pipeline import generate_batch, replay_task
from .store import query_task


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="molgen",
        description="从二维分子图与性质文本确定性生成并核验三维构象",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成一批候选构象")
    generate.add_argument(
        "--molecules",
        nargs="+",
        required=True,
        help="一个或多个候选分子 JSON 文件，或包含 candidates 数组的批量 JSON",
    )
    generate.add_argument("--properties", required=True, help="性质文本 JSON 或纯文本文件")
    generate.add_argument("--out", required=True, help="结果输出目录")
    generate.add_argument("--db", default=None, help="SQLite 快照路径，默认 <out>/snapshots.sqlite3")
    generate.add_argument("--seed", type=int, default=42, help="固定随机种子")
    generate.add_argument("--steps", type=int, default=8, help="固定宏观生成步数")
    generate.add_argument("--inner-iterations", type=int, default=80, help="每步几何优化迭代数")
    generate.add_argument(
        "--deviation-limit",
        type=float,
        default=0.75,
        help="单个性质约束允许的归一化偏差上限",
    )

    query = subparsers.add_parser("query", help="按任务标识查询快照或结果")
    query.add_argument("--db", required=True, help="SQLite 快照路径")
    query.add_argument("--task-id", required=True, help="任务/快照标识")
    query.add_argument(
        "--what",
        choices=["all", "snapshot", "results", "conditions"],
        default="all",
        help="查询内容",
    )
    query.add_argument("--candidate", default=None, help="仅查询指定候选的条件")

    replay = subparsers.add_parser("replay", help="从快照回读参数并逐坐标核验")
    replay.add_argument("--db", required=True, help="SQLite 快照路径")
    replay.add_argument("--task-id", required=True, help="任务/快照标识")
    replay.add_argument("--out", required=True, help="回放输出目录")
    return parser


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            result = generate_batch(
                args.molecules,
                args.properties,
                args.out,
                db_path=args.db,
                seed=args.seed,
                steps=args.steps,
                inner_iterations=args.inner_iterations,
                deviation_limit=args.deviation_limit,
            )
            _print_json(result)
            return 0
        if args.command == "query":
            result = query_task(
                args.db,
                args.task_id,
                what=args.what,
                candidate_id=args.candidate,
            )
            _print_json(result)
            return 0
        if args.command == "replay":
            result = replay_task(args.db, args.task_id, args.out)
            _print_json(result)
            return 0 if result.get("ok") else 1
    except MolGenError as exc:
        _print_json(exc.as_response())
        return exc.exit_code
    except Exception as exc:  # Never leak a traceback to the business caller.
        response = MolGenError(
            code=E_INTERNAL,
            message=f"未预期内部错误: {type(exc).__name__}: {exc}",
            details={},
            exit_code=1,
        )
        _print_json(response.as_response())
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
