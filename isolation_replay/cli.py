"""Command line interface for generating, replaying, and querying evidence."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from .config import load_config
from .engine import run_experiment, write_artifacts
from .generator import generate_dataset
from .store import EvidenceStore


def _json_print(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="isolation-replay",
        description="离线保障事件影子通道隔离准入回放",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="按固定种子生成样本输入")
    generate.add_argument(
        "--config", default="config/experiment.json", help="实验 JSON 配置路径"
    )
    generate.add_argument(
        "--output-dir", help="生成到指定目录；省略时写入配置中的 data 路径"
    )

    run = subparsers.add_parser("run", help="执行准入裁决、投递、报告与持久化")
    run.add_argument(
        "--config", default="config/experiment.json", help="实验 JSON 配置路径"
    )
    run.add_argument("--db", help="覆盖配置中的 SQLite 数据库路径")
    run.add_argument(
        "--no-persist", action="store_true", help="仅生成内存结果和 JSON 产物"
    )

    query = subparsers.add_parser("query", help="按请求标识或班组回查证据链")
    query.add_argument(
        "--config", default="config/experiment.json", help="实验 JSON 配置路径"
    )
    query.add_argument("--db", help="覆盖配置中的 SQLite 数据库路径")
    query.add_argument("--run-id", help="限定运行标识")
    group = query.add_mutually_exclusive_group(required=True)
    group.add_argument("--request-id", help="请求标识")
    group.add_argument("--team", help="班组标识")

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            config = load_config(args.config)
            paths = generate_dataset(config, args.output_dir)
            _json_print(
                {
                    "seed": config.seed,
                    "team_count": config.team_count,
                    "team_size": config.team_size,
                    "request_count": config.request_count,
                    "generated": {key: str(path) for key, path in paths.items()},
                }
            )
            return 0

        if args.command == "run":
            config = load_config(args.config)
            result = run_experiment(
                args.config,
                database_path=args.db,
                persist=not args.no_persist,
            )
            artifacts = write_artifacts(result)
            _json_print(
                {
                    "run_id": result.run_id,
                    "seed": config.seed,
                    "summary": result.report["summary"],
                    "recommendation": result.report["recommendation"],
                    "recommendation_code": result.report["recommendation_code"],
                    "reconciliation_ok": result.report["reconciliation"]["ok"],
                    "database": str(
                        Path(args.db) if args.db else config.database_path
                    ),
                    "artifacts": {key: str(path) for key, path in artifacts.items()},
                }
            )
            return 0

        if args.command == "query":
            config = load_config(args.config)
            db_path = Path(args.db) if args.db else config.database_path
            store = EvidenceStore(db_path)
            if args.request_id:
                evidence = store.get_request_evidence(
                    args.request_id, run_id=args.run_id
                )
            else:
                evidence = store.get_team_evidence(args.team, run_id=args.run_id)
            if evidence is None:
                print("未找到匹配的持久化证据", file=sys.stderr)
                return 1
            _json_print(evidence)
            return 0
    except (FileNotFoundError, ValueError, PermissionError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    return 0
