"""命令行入口：生成、运行/恢复、查询、核对。"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .generator import DEFAULT_SEED, write_workspace
from .kernel import HandoffKernel, TxnInjectedError
from .loader import build_actions, load_injections, load_ledger
from .reference import verify
from .reports import sample_history
from .runner import run
from .storage import connect


def _paths(workdir: str) -> dict[str, str]:
    return {
        "input": os.path.join(workdir, "input"),
        "db": os.path.join(workdir, "handoff.db"),
        "reports": os.path.join(workdir, "reports"),
    }


def cmd_generate(args: argparse.Namespace) -> int:
    paths = _paths(args.workdir)
    written = write_workspace(paths["input"], seed=args.seed)
    print(json.dumps({"seed": args.seed, "files": written},
                     ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _load_context(workdir: str):
    paths = _paths(workdir)
    container_state, sample_loc = load_ledger(
        os.path.join(paths["input"], "ledger.json"))
    injections = load_injections(
        os.path.join(paths["input"], "injections.json"))
    actions = build_actions(
        os.path.join(paths["input"], "actions.json"),
        set(container_state))
    return paths, actions, injections, container_state, sample_loc


def cmd_run(args: argparse.Namespace) -> int:
    paths, actions, injections, container_state, sample_loc = \
        _load_context(args.workdir)
    kernel = HandoffKernel(paths["db"], injections,
                           container_state, sample_loc)
    try:
        summary = run(paths["db"], actions, kernel, paths["reports"],
                      mode=args.mode, pause_after=args.pause_after,
                      pause_seconds=args.pause_seconds)
    except TxnInjectedError as exc:
        kernel.close()
        print(f"[注入失败] {exc}", file=sys.stderr)
        return 2
    finally:
        kernel.close()
    print(json.dumps({
        "run_id": summary["run_id"],
        "reports": summary["reports"],
        "repairs": summary["recovery"]["repairs"],
        "partial_after_repair":
            summary["recovery"]["partial_after_repair"],
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    paths = _paths(args.workdir)
    conn = connect(paths["db"])
    try:
        result = sample_history(conn, args.barcode)
    except KeyError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    paths = _paths(args.workdir)
    result = verify(paths["input"], paths["reports"])
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m handoff",
        description="样本容器交接事务提交内核（两阶段提交/恢复/审计）")
    parser.add_argument("--workdir", default=".",
                        help="工作区目录（默认当前目录）")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="固定种子生成输入文件")
    gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    gen.set_defaults(func=cmd_generate)

    runner = sub.add_parser("run", help="执行交接（同一入口可重复调用做恢复）")
    runner.add_argument("--mode", default="RUN", choices=["RUN", "RECOVER"])
    runner.add_argument("--pause-after", type=int, default=None,
                        help="恢复后仅处理 N 个动作即退出，便于外部发信号")
    runner.add_argument("--pause-seconds", type=float, default=0.0,
                        help="暂停点睡眠秒数，供外部 SIGTERM 中断")
    runner.set_defaults(func=cmd_run)

    recover = sub.add_parser("recover", help="以恢复模式重启同一入口")
    recover.set_defaults(func=lambda a: cmd_run(
        argparse.Namespace(**{**vars(a), "mode": "RECOVER",
                              "pause_after": None, "pause_seconds": 0.0})))

    query = sub.add_parser("query", help="按样本条码查询位置与交接路径")
    query.add_argument("barcode")
    query.set_defaults(func=cmd_query)

    check = sub.add_parser("verify", help="独立参考实现核对账目与总账")
    check.set_defaults(func=cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

