#!/usr/bin/env python3
"""冰川观测裁决系统命令行入口。

用法：
    python3 run.py all [--seed 20240715] [--force]
    python3 run.py generate  [--seed N] [--force] [--indexes config/index_declarations.json]
    python3 run.py adjudicate [--indexes ...]
    python3 run.py verify
    python3 run.py reevaluate [--indexes ...]
    python3 run.py history [--query Q01-...] [--batch-no 6] [--json]

退出码：0 成功；2 参数错误（argparse）；3 种子非法；4 索引声明非法；
5 状态/运行错误；6 验收核对失败。
不带子命令时等价于 `all`，即一条命令跑完四个阶段。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys

from glacier import pipeline
from glacier.config import (
    DEFAULT_DATA_DIR,
    DEFAULT_INDEXES_PATH,
    DEFAULT_REPORT_DIR,
    DEFAULT_SEED,
)
from glacier.errors import CliError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="高山冰川站点冰温剖面观测：固定种子样本生成、复合索引裁决、"
        "顺序扫描核对、迟到批次重估与诊断检索。",
    )
    subparsers = parser.add_subparsers(dest="command")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR),
                        help=f"样本与诊断 SQLite 所在目录（默认 {DEFAULT_DATA_DIR}）")
    common.add_argument("--report-dir", default=str(DEFAULT_REPORT_DIR),
                        help=f"阶段 JSON 报告输出目录（默认 {DEFAULT_REPORT_DIR}）")
    common.add_argument("--indexes", default=str(DEFAULT_INDEXES_PATH),
                        help="候选复合索引声明 JSON 路径")

    generate = subparsers.add_parser(
        "generate", parents=[common], help="阶段1：生成固定种子样本并建库建索引"
    )
    generate.add_argument("--seed", default=str(DEFAULT_SEED),
                          help=f"随机种子（非负整数，默认 {DEFAULT_SEED}）")
    generate.add_argument(
        "--force", action="store_true", default=True,
        help="按固定种子幂等重建样本库（默认开启；保留参数兼容）",
    )

    subparsers.add_parser(
        "adjudicate", parents=[common],
        help="阶段2：谓词展开、覆盖判定、代价裁决并按选定路径执行",
    )
    subparsers.add_parser(
        "verify", parents=[common],
        help="阶段3：以顺序扫描为基准逐条核对命中集合与排序",
    )
    subparsers.add_parser(
        "reevaluate", parents=[common],
        help="阶段4：迟到批次入库、受影响查询重估并与全量重算比对",
    )

    history = subparsers.add_parser(
        "history", help="按查询与批次号检索历史裁决记录（adj_run）"
    )
    history.add_argument("--query", default=None, help="query_id 精确过滤")
    history.add_argument("--batch-no", type=int, default=None,
                         help="快照批次水位（如 6=初始，8=迟到后）")
    history.add_argument("--json", dest="as_json", action="store_true",
                        help="以 JSON 数组输出")
    history.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))

    all_parser = subparsers.add_parser(
        "all", parents=[common],
        help="依次执行 generate(--force) -> adjudicate -> verify -> reevaluate",
    )
    all_parser.add_argument("--seed", default=str(DEFAULT_SEED),
                            help=f"随机种子（非负整数，默认 {DEFAULT_SEED}）")
    all_parser.add_argument("--force", action="store_true", default=True,
                            help="一键流程默认重建样本（保留参数兼容）")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "all"

    if args.command is None:
        # 无参数入口：等价于使用默认种子与默认目录一键执行四阶段。
        return pipeline.run_all(
            DEFAULT_SEED, DEFAULT_INDEXES_PATH, DEFAULT_DATA_DIR, DEFAULT_REPORT_DIR, True
        )

    try:
        if command == "generate":
            return pipeline.stage_generate(
                args.seed, args.indexes, args.data_dir, args.report_dir, args.force
            )
        if command == "adjudicate":
            return pipeline.stage_adjudicate(args.indexes, args.data_dir, args.report_dir)
        if command == "verify":
            return pipeline.stage_verify(args.data_dir, args.report_dir)
        if command == "reevaluate":
            return pipeline.stage_reevaluate(args.indexes, args.data_dir, args.report_dir)
        if command == "history":
            return pipeline.stage_history(
                args.query, args.batch_no, args.as_json, args.data_dir
            )
        if command == "all":
            return pipeline.run_all(
                args.seed, args.indexes, args.data_dir, args.report_dir, args.force
            )
        parser.error(f"未知子命令：{command}")
    except CliError as exc:
        print(f"拒绝执行（退出码 {exc.exit_code}）：{exc.message}", file=sys.stderr)
        return exc.exit_code
    except sqlite3.Error as exc:
        print(f"数据库错误（退出码 5）：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 5
    except BrokenPipeError:
        return 0
    except Exception as exc:  # noqa: BLE001 - 顶层兜底，保证整数退出码与可读诊断
        print(f"运行失败（退出码 5）：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 5
    return 0


if __name__ == "__main__":
    sys.exit(main())
