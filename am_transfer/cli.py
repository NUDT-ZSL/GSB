"""命令行入口：generate / pipeline / verify / all / demo / tk-check。"""

from __future__ import annotations

import argparse
import sys

from .logutil import get_logger

LOG = get_logger("cli")


def cmd_generate(_args) -> int:
    from .data_generator import generate_all

    truth = generate_all(force=True)
    print(f"已生成 {len(truth['scenarios'])} 个批次到 data/raw，真值写入 data/ground_truth/shift_truth.json")
    return 0


def cmd_pipeline(args) -> int:
    from .pipeline import run_pipeline

    run_pipeline(regenerate_data=not args.no_generate,
                 run_independent_compare=not args.no_independent)
    print("管线执行完成，产物见 artifacts/")
    return 0


def cmd_verify(_args) -> int:
    from .acceptance import main as acceptance_main

    return acceptance_main()


def cmd_all(_args) -> int:
    from .acceptance import run_acceptance
    from .pipeline import run_pipeline

    run_pipeline(regenerate_data=True, run_independent_compare=True)
    ok, checks = run_acceptance()
    print("\n================ 验收核对 ================")
    for c in checks:
        mark = "PASS" if c.ok else "FAIL"
        print(f"[{mark}] {c.name} :: {c.detail}")
    print(f"\n验收结果：{'全部通过' if ok else '存在失败项'}（{sum(c.ok for c in checks)}/{len(checks)}）")
    return 0 if ok else 1


def cmd_demo(args) -> int:
    from .tk_bootstrap import tk_selftest

    if args.check:
        return tk_selftest()
    if args.selftest:
        from .tk_demo import run_selftest

        return run_selftest()
    from .tk_demo import launch

    launch()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="am_transfer",
        description="金属增材制造跨批次层间缺陷判定迁移分析（确定性可复核）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("generate", help="重新生成确定性本地样本与偏移真值")

    p_pipe = sub.add_parser("pipeline", help="运行需求 1-8 全流程（默认重新生成样本）")
    p_pipe.add_argument("--no-generate", action="store_true", help="复用 data/raw 现有样本")
    p_pipe.add_argument("--no-independent", action="store_true", help="跳过独立对照实现")

    sub.add_parser("verify", help="运行验收核对并输出报告")
    sub.add_parser("all", help="生成样本+管线+独立对照+验收（一键复核）")

    p_demo = sub.add_parser("demo", help="启动 Tkinter 质检员回看演示")
    p_demo.add_argument("--selftest", action="store_true", help="无交互构建界面并切换页签后退出")
    p_demo.add_argument("--check", action="store_true", help="仅检查 Tkinter 能否初始化")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "generate": cmd_generate,
        "pipeline": cmd_pipeline,
        "verify": cmd_verify,
        "all": cmd_all,
        "demo": cmd_demo,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
