"""命令行入口：generate / plan / run / compare / selftest。"""

import argparse
import os
import sys

from .accounting import summarize_accounting
from .compare import compare_states
from .constants import MODE_FULL, MODE_LOCAL
from .engine import run_simulation
from .generator import SCENARIOS, generate_workspace
from .io_utils import fingerprint_files, read_json
from .planner import plan_batches, validate_plan
from .report import (
    write_accounting_report,
    write_comparison_report,
    write_plan_report,
    write_recovery_report,
)
from .state import StateVersionError, load_state


def _paths(workdir, scenario):
    base = os.path.join(workdir, scenario)
    return {
        "base": base,
        "shards": os.path.join(base, "shards.json"),
        "resources": os.path.join(base, "resources.json"),
        "events": os.path.join(base, "events.json"),
        "state": os.path.join(base, "state.local.json"),
        "state_full": os.path.join(base, "state.full.json"),
        "plan": os.path.join(base, "plan_report.md"),
        "recovery": os.path.join(base, "recovery_report.md"),
        "accounting": os.path.join(base, "accounting_report.md"),
        "comparison": os.path.join(base, "comparison_report.md"),
    }


def _load_inputs(paths):
    shard_doc = read_json(paths["shards"])
    resources = read_json(paths["resources"])
    event_doc = read_json(paths["events"])
    return shard_doc["shards"], resources, event_doc["events"]


def cmd_generate(args):
    written = generate_workspace(args.workdir, seed=args.seed)
    print(f"已生成 {len(written)} 个输入文件（种子 {args.seed}）:")
    for path in written:
        print(f"  - {path}")
    return 0


def cmd_plan(args):
    paths = _paths(args.workdir, args.scenario)
    shards, resources, _ = _load_inputs(paths)
    plan = plan_batches(shards, resources)
    issues = validate_plan(plan, resources)
    write_plan_report(plan, issues, paths["plan"])
    print(f"计划已写出: {paths['plan']}（批次 {len(plan['batches'])}，核对问题 {len(issues)}）")
    for warning in plan["warnings"]:
        print(f"  告警 [{warning['type']}]: {warning['detail']}")
    return 0


def _run_one(paths, shards, resources, events, mode, fresh):
    state_path = paths["state"] if mode == MODE_LOCAL else paths["state_full"]
    fingerprint = fingerprint_files([paths["shards"], paths["resources"], paths["events"]])
    state = None if fresh else load_state(state_path, fingerprint)
    if state is not None:
        print(f"  载入既有状态 {state_path}，从批次 {state['next_batch_index']} 继续编排")
    state = run_simulation(
        paths["base"],
        shards,
        resources,
        events,
        state_path,
        mode=mode,
        state=state,
        input_fingerprint=fingerprint,
    )
    return state


def cmd_run(args):
    paths = _paths(args.workdir, args.scenario)
    shards, resources, events = _load_inputs(paths)
    plan = plan_batches(shards, resources)
    local_state = _run_one(paths, shards, resources, events, MODE_LOCAL, args.fresh)
    full_state = _run_one(paths, shards, resources, events, MODE_FULL, args.fresh)
    write_recovery_report(local_state, paths["recovery"])
    summary = summarize_accounting(local_state, plan)
    write_accounting_report(summary, paths["accounting"])
    comparison = compare_states(local_state, full_state)
    write_comparison_report(comparison, paths["comparison"])
    print(f"恢复记录: {paths['recovery']}")
    print(f"槽时账目: {paths['accounting']}")
    print(f"局部/全量比对: {paths['comparison']} consistent={comparison['consistent']}")
    return 0 if comparison["consistent"] else 2


def cmd_compare(args):
    paths = _paths(args.workdir, args.scenario)
    local_state = read_json(paths["state"])
    full_state = read_json(paths["state_full"])
    comparison = compare_states(local_state, full_state)
    write_comparison_report(comparison, paths["comparison"])
    print(f"consistent={comparison['consistent']}，报告: {paths['comparison']}")
    return 0 if comparison["consistent"] else 2


def cmd_selftest(args):
    from .tests import run_all

    result = run_all(args.workdir, seed=args.seed)
    return 0 if result else 1


def build_parser():
    parser = argparse.ArgumentParser(
        prog="radio-scheduler",
        description="射电望远镜阵列分片调度、抢占恢复与检查点裁决系统（纯标准库）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="固定种子生成三类场景输入文件")
    gen.add_argument("--workdir", default="workspace")
    gen.add_argument("--seed", type=int, default=20261205)
    gen.set_defaults(func=cmd_generate)

    plan = sub.add_parser("plan", help="生成并核对 GPU 配额批次调度计划")
    plan.add_argument("--workdir", default="workspace")
    plan.add_argument("--scenario", choices=SCENARIOS, default="double_preempt")
    plan.set_defaults(func=cmd_plan)

    run = sub.add_parser("run", help="执行局部恢复与全量重跑模拟并持久化状态")
    run.add_argument("--workdir", default="workspace")
    run.add_argument("--scenario", choices=SCENARIOS, default="double_preempt")
    run.add_argument("--fresh", action="store_true", help="忽略既有状态，从头模拟")
    run.set_defaults(func=cmd_run)

    compare = sub.add_parser("compare", help="读取两份状态做逐分片一致性比对")
    compare.add_argument("--workdir", default="workspace")
    compare.add_argument("--scenario", choices=SCENARIOS, default="double_preempt")
    compare.set_defaults(func=cmd_compare)

    selftest = sub.add_parser("selftest", help="内置验收自测（确定性、闭包、淘汰、持久化）")
    selftest.add_argument("--workdir", default="workspace_selftest")
    selftest.add_argument("--seed", type=int, default=20261205)
    selftest.set_defaults(func=cmd_selftest)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except StateVersionError as exc:
        print(f"状态版本错误，拒绝继续编排: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
