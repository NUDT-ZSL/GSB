"""命令行入口。

子命令:
  db-ping     验证 SQLite 可写入与查询
  generate    生成人工构造曝光日志 (含已知生成概率与脏数据)
  run         全量训练/校准/评估
  incremental 追加批次, 自动选择快速/全量重训路径
"""

from __future__ import annotations

import argparse
import json
import sys

from . import db as dbmod
from .config import Config
from .errors import PipelineError, emit_fatal
from .incremental import run_incremental
from .pipeline import run_full_pipeline
from .sample_data import generate_sample_log


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rec-pipeline",
        description="教育推荐位 CTR/CVR 负采样-校准-评估流水线",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ping = sub.add_parser("db-ping", help="验证 SQLite 写入/查询")
    p_ping.add_argument("--db", required=True)

    p_gen = sub.add_parser("generate", help="生成人工构造样本")
    p_gen.add_argument("--out", required=True)
    p_gen.add_argument("--n", type=int, default=900)
    p_gen.add_argument("--seed", type=int, default=7)
    p_gen.add_argument("--inject-errors", action="store_true")

    p_run = sub.add_parser("run", help="全量流水线")
    p_run.add_argument("--log", required=True)
    p_run.add_argument("--db", required=True)
    p_run.add_argument("--out", required=True)
    p_run.add_argument("--config", default=None)
    p_run.add_argument("--batch-id", default="batch-0001")

    p_inc = sub.add_parser("incremental", help="增量追加并选择快/慢路径")
    p_inc.add_argument("--log", required=True)
    p_inc.add_argument("--db", required=True)
    p_inc.add_argument("--out", required=True)
    p_inc.add_argument("--config", default=None)
    p_inc.add_argument("--batch-id", required=True)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "db-ping":
            print(json.dumps(dbmod.ping(args.db), ensure_ascii=False, indent=2))
            return 0

        if args.command == "generate":
            path = generate_sample_log(
                args.out, n=args.n, seed=args.seed, inject_errors=args.inject_errors
            )
            print(json.dumps({"generated": str(path), "n": args.n}, ensure_ascii=False))
            return 0

        config = Config.load(args.config)
        if args.command == "run":
            result = run_full_pipeline(
                log_path=args.log,
                db_path=args.db,
                out_dir=args.out,
                batch_id=args.batch_id,
                config=config,
            )
            print(json.dumps(
                {
                    "status": result["status"],
                    "run_id": result["run_id"],
                    "timing_seconds": result["timing_seconds"],
                    "out_dir": args.out,
                },
                ensure_ascii=False,
                indent=2,
            ))
            return 0

        if args.command == "incremental":
            result = run_incremental(
                log_path=args.log,
                db_path=args.db,
                out_dir=args.out,
                batch_id=args.batch_id,
                config=config,
            )
            path_name = result.get("incremental", {}).get("path", result.get("path"))
            print(json.dumps(
                {
                    "status": result["status"],
                    "path": path_name,
                    "out_dir": args.out,
                },
                ensure_ascii=False,
                indent=2,
            ))
            return 0
    except PipelineError as err:
        emit_fatal(err)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
