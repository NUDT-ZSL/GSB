"""命令行入口：generate / validate / run / run-all / verify。"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional

from .generator import DEFAULT_SEED, PRESET_BUILDERS, generate_all
from .pipeline import discover_scenario_dirs, run_scenario
from .validate import load_scenario_inputs, validate_model


def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_generate(args: argparse.Namespace) -> int:
    names = args.scenario or list(PRESET_BUILDERS.keys())
    paths = generate_all(args.out, seed=args.seed, names=names)
    print("已生成 %d 个样本场景到 %s（seed=%s）：" % (len(paths), os.path.abspath(args.out), args.seed))
    for path in paths:
        print("  -", path)
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    nodes_doc, config, events = load_scenario_inputs(args.input)
    errors, _model = validate_model(nodes_doc, config, events)
    report = {"input": os.path.abspath(args.input), "ok": not errors,
              "error_count": len(errors), "errors": errors}
    _print_json(report)
    if errors:
        print("校验失败：共 %d 条结构化错误，推演已终止。" % len(errors), file=sys.stderr)
        return 2
    print("校验通过：节点—链路—分片依赖—租约配置模型有效。")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    outcome = run_scenario(args.input, records_root=args.records,
                           scenario_name=args.name)
    if not outcome["ok"]:
        print("输入校验失败，终止推演：", file=sys.stderr)
        _print_json(outcome["errors"])
        return 2
    result = outcome["result"]
    comparison = outcome["comparison"]
    cont = result["continuity"]["totals"]
    print("场景 %s 推演完成，记录目录：%s" % (outcome["scenario"], outcome["records_dir"]))
    print("  选举 %d 次；迁移 %d 行；角色轨迹 %d 条；租约轨迹 %d 条"
          % (len(result["elections"]), len(result["migrations"]),
             len(result["role_trajectory"]), len(result["lease_trajectory"])))
    print("  连续性：丢失窗口 %d 段/%d 点 %s；重复段 %d 段/%d 点 %s"
          % (cont["loss_windows"], cont["loss_points"], cont["affected_loss_shards"],
             cont["duplicate_segments"], cont["duplicate_points"],
             cont["affected_duplicate_shards"]))
    print("  参考机核对：%s（%s）" % (comparison["status"], comparison["counts"]))
    if comparison["first_divergence"]:
        diff = comparison["first_divergence"]
        print("  首个分歧：事件序号 %s %s.%s sut=%r ref=%r"
              % (diff["event_seq"], diff["component"], diff["field"],
                 diff["sut_value"], diff["reference_value"]))
        return 4
    return 0


def cmd_run_all(args: argparse.Namespace) -> int:
    paths = discover_scenario_dirs(args.inputs)
    if not paths:
        print("未在 %s 下发现场景目录（每个目录需含 nodes.json）" % args.inputs,
              file=sys.stderr)
        return 2
    failed = 0
    mismatched = 0
    for path in paths:
        name = os.path.basename(os.path.normpath(path))
        outcome = run_scenario(path, records_root=args.records)
        if not outcome["ok"]:
            failed += 1
            print("[FAIL] %s：校验错误 %d 条" % (name, len(outcome["errors"])))
            continue
        status = outcome["comparison"]["status"]
        flag = "MATCH" if status == "match" else "MISMATCH"
        if status != "match":
            mismatched += 1
        cont = outcome["result"]["continuity"]["totals"]
        print("[%s] %s：选举 %d，迁移 %d，丢失 %d 段，重复 %d 段 -> %s"
              % (flag, name, len(outcome["result"]["elections"]),
                 len(outcome["result"]["migrations"]), cont["loss_windows"],
                 cont["duplicate_segments"], outcome["records_dir"]))
    print("run-all 完成：%d 个场景，校验失败 %d，核对分歧 %d。"
          % (len(paths), failed, mismatched))
    return 0 if (failed == 0 and mismatched == 0) else 4


def cmd_verify(args: argparse.Namespace) -> int:
    from .acceptance import run_acceptance
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    passed, lines = run_acceptance(root)
    for line in lines:
        print(line)
    return 0 if passed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="carbon_sync",
        description="碳通量观测站多点位高频同步故障转移推演系统（标准库）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="生成固定种子样本输入")
    p_gen.add_argument("--out", default="inputs", help="样本根目录（默认 inputs）")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_gen.add_argument("--scenario", nargs="*", choices=list(PRESET_BUILDERS.keys()))
    p_gen.set_defaults(func=cmd_generate)

    p_val = sub.add_parser("validate", help="校验单个场景输入")
    p_val.add_argument("--input", required=True)
    p_val.set_defaults(func=cmd_validate)

    p_run = sub.add_parser("run", help="运行单个场景推演 + 参考机核对 + 落盘")
    p_run.add_argument("--input", required=True)
    p_run.add_argument("--records", default="records")
    p_run.add_argument("--name", default=None)
    p_run.set_defaults(func=cmd_run)

    p_all = sub.add_parser("run-all", help="运行 inputs 下全部场景")
    p_all.add_argument("--inputs", default="inputs")
    p_all.add_argument("--records", default="records")
    p_all.set_defaults(func=cmd_run_all)

    p_verify = sub.add_parser("verify", help="运行验收脚本（含人工样本断言）")
    p_verify.set_defaults(func=cmd_verify)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
