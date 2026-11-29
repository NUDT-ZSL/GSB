"""命令行入口：generate / run / incremental / selftest。"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .generator import SEED
from .incremental import run_incremental
from .io_utils import load_policy, load_scenario, write_generated_input
from .model import Policy
from .pipeline import run_pipeline
from .reporting import write_incremental_bundle, write_run_bundle


def build_parser():
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="高校实验室采集链路确定性队列推演（仅标准库）")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="按固定种子生成输入台账与序列")
    gen.add_argument("--input-dir", required=True)
    gen.add_argument("--seed", type=int, default=SEED)

    run = sub.add_parser("run", help="执行全量推演并输出账目报告")
    run.add_argument("--input-dir", required=True)
    run.add_argument("--policy", required=True)
    run.add_argument("--output-dir", required=True)

    inc = sub.add_parser("incremental", help="策略变更增量重算并与全量重算比对")
    inc.add_argument("--input-dir", required=True)
    inc.add_argument("--policy", required=True)
    inc.add_argument("--output-dir", required=True)

    sub.add_parser("selftest", help="运行内置 unittest 测试套件")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "generate":
        write_generated_input(args.input_dir, args.seed)
        print(f"已生成固定种子输入：{args.input_dir}")
        return 0

    if args.command == "selftest":
        return _run_selftest()

    scenario, errors = load_scenario(args.input_dir)
    policy = load_policy(args.policy)
    if scenario is None:
        print("台账存在结构性错误，无法推演：", json.dumps(errors, ensure_ascii=False),
              file=sys.stderr)
        return 2
    if errors:
        print(f"台账校验发现 {len(errors)} 处不一致，已跳过问题对象继续推演")

    if args.command == "run":
        result = run_pipeline(scenario, _strip_tweaks(policy))
        write_run_bundle(args.output_dir, scenario, errors, result)
        print(f"推演完成，报告目录：{args.output_dir}")
        print(f"守恒校验：{'通过' if result['conservation']['all_balanced'] else '失败'}")
        return 0 if result["conservation"]["all_balanced"] else 1

    if args.command == "incremental":
        base_policy = _strip_tweaks(policy)
        incremental = run_incremental(scenario, base_policy, list(policy.tweaks_dict()))
        write_run_bundle(os.path.join(args.output_dir, "baseline"), scenario, errors,
                         incremental["incremental_result"])
        write_incremental_bundle(args.output_dir, incremental)
        print(f"增量比对完成，首个差异：{incremental['first_difference']}")
        return 0 if incremental["identical"] else 1
    return 0


def _strip_tweaks(policy: Policy) -> Policy:
    return Policy(
        switch_window=policy.switch_window,
        retransmit_window=policy.retransmit_window,
        surge_ratio=policy.surge_ratio,
        health_floor=policy.health_floor,
        health_window=policy.health_window,
        baseline_window=policy.baseline_window,
        overrides={gid: dict(ov) for gid, ov in policy.overrides.items()},
        tweaks=(),
    )


def _run_selftest():
    import unittest

    loader = unittest.TestLoader()
    suite = loader.discover(os.path.join(os.path.dirname(__file__), "..", "tests"),
                            pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1

