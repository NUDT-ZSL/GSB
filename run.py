#!/usr/bin/env python3
"""冰川边界候选多路相似度融合裁决算子 — 命令行入口。

用法:
    python3 run.py                 一键：生成固定种子样本 -> 全量/分块运算 -> 内嵌真值核对
    python3 run.py generate        仅生成 input/ 下样本、配置、真值与异常夹具
    python3 run.py run -i INPUT    处理单个输入文件或批量文件（或输入目录）
    python3 run.py test            运行 tests/ 下的 unittest 回归
"""
from __future__ import annotations

import argparse
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from glacier_operator import generate as generate_mod  # noqa: E402
from glacier_operator import pipeline, report, verify  # noqa: E402
from glacier_operator.codes import CaseValidationError  # noqa: E402
from glacier_operator.validate import load_input  # noqa: E402

DEFAULT_BATCH = os.path.join("input", f"glacier_batch_seed{generate_mod.FIXED_SEED}.json")
DEFAULT_SINGLE = os.path.join("input", "single_case_demo.json")
DEFAULT_TRUTH = os.path.join("input", "embedded_truth.json")
DEFAULT_FIXTURE_DIR = os.path.join("input", "invalid")


def _print_banner(text: str) -> None:
    print(f"\n=== {text} ===")


def cmd_generate(args: argparse.Namespace) -> int:
    paths = generate_mod.generate_all(base_dir=args.base_dir, seed=args.seed)
    print(f"[generate] 种子={args.seed}")
    print(f"[generate] 批量样本: {paths['batch']}（{len(generate_mod.CASE_SPECS)} 个用例）")
    print(f"[generate] 单文件演示: {paths['single']}")
    print(f"[generate] 内嵌真值: {paths['truth']}")
    print(f"[generate] 异常夹具: {paths['fixture_dir']}（{len(paths['fixtures'])} 个）")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    try:
        bundle = load_input(args.input)
    except CaseValidationError as exc:
        out_root = args.output or "output"
        report.write_error_report(out_root, exc)
        print(f"[校验失败] business_code={exc.code} ({exc.code_name}): {exc.message}", file=sys.stderr)
        print(f"BUSINESS_CODE={exc.code}", file=sys.stderr)
        return exc.code

    if args.chunk_size is not None:
        for case in bundle["cases"]:
            case["chunk_size"] = int(args.chunk_size)

    if bundle["kind"] == "batch":
        out_root = args.output or os.path.join(ROOT, "output")
        res_root = args.results or os.path.join(ROOT, "results")
        result = pipeline.process_batch(bundle, out_root=out_root, res_root=res_root)
        print(f"[run] 批量处理 {len(result['runs'])} 个用例完成")
        print(f"[run] 分组统计: {result['stats_csv_path']}")
        print(f"[run] 清单: {result['manifest_path']}")
        print(f"[run] 摘要: {result['summary_path']}")
        failed = [r["case"]["case_id"] for r in result["runs"] if not r["parity"]["passed"]]
        if failed:
            print(f"[run] 全量/分块不一致: {failed}", file=sys.stderr)
            return 99
        return 0

    case = bundle["cases"][0]
    out_dir = args.output or os.path.join(ROOT, "output", case["case_id"])
    traj_dir = args.results or os.path.join(ROOT, "results", "trajectory", case["case_id"])
    run = pipeline.process_case(case, out_dir=out_dir, traj_dir=traj_dir)
    group_paths = pipeline.write_case_group_statistics(run, out_dir)
    decision = run["full"]["decision"]
    print(f"[run] 用例 {case['case_id']} N={len(case['candidate_ids'])} K={case['k']}")
    print(f"[run] 冲突程度: {decision['conflict_level']} / {decision['conflict_label']}")
    print(f"[run] 入选: {', '.join(decision['selected_ids'])}")
    print(f"[run] 边界落选: {', '.join(decision['boundary_candidate_ids']) or '（无）'}")
    print(f"[run] 截断理由: {decision['reason']}")
    print(f"[run] 产物目录: {out_dir}")
    print(f"[run] 逐候选轨迹: {traj_dir}")
    print(f"[run] 分组统计: {group_paths['csv']}")
    if not run["parity"]["passed"]:
        print(f"[run] 全量/分块一致性检查失败: {run['parity']}", file=sys.stderr)
        return 99
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    _print_banner("步骤 1/4 固定种子生成样本与配置")
    paths = generate_mod.generate_all(base_dir=args.base_dir, seed=args.seed)

    _print_banner("步骤 2/4 批量用例：全量 + 分块双路径运算")
    batch_bundle = load_input(paths["batch"])
    out_root = os.path.join(ROOT, "output")
    res_root = os.path.join(ROOT, "results")
    batch_result = pipeline.process_batch(batch_bundle, out_root=out_root, res_root=res_root)
    for run in batch_result["runs"]:
        decision = run["full"]["decision"]
        parity_ok = "OK" if run["parity"]["passed"] else "FAIL"
        print(
            f"  - {run['case']['case_id']}: N={len(run['case']['candidate_ids'])} "
            f"K={run['case']['k']} level={decision['conflict_level']} "
            f"tie={decision['tie_group_size']} boundary={len(decision['boundary_candidate_ids'])} "
            f"parity={parity_ok}"
        )

    _print_banner("步骤 3/4 单文件输入路径演示")
    single_bundle = load_input(paths["single"])
    single_case = single_bundle["cases"][0]
    single_run = pipeline.process_case(
        single_case,
        out_dir=os.path.join(out_root, "single_case_demo"),
        traj_dir=os.path.join(res_root, "single_case_demo"),
    )
    pipeline.write_case_group_statistics(
        single_run, os.path.join(out_root, "single_case_demo")
    )
    print(
        f"  - {single_case['case_id']}: selected={single_run['full']['decision']['selected_ids']} "
        f"parity={single_run['parity']['passed']}"
    )

    _print_banner("步骤 4/4 内嵌真值核对 + 业务码回归")
    fixture_checks = verify.check_error_code_fixtures(
        paths["fixture_dir"],
        os.path.join(ROOT, "run.py"),
        os.path.join(ROOT, "output"),
    )
    for item in fixture_checks:
        flag = "PASS" if item["passed"] else "FAIL"
        print(f"  [{flag}] {item['fixture']}: expected={item['expected_code']} "
              f"actual={item['actual_exit_code']}")

    report_path = os.path.join(out_root, "verification_report.json")
    verification = verify.build_verification_report(
        batch_result,
        paths["truth"],
        single_run,
        os.path.join(res_root, "single_case_demo"),
        fixture_checks,
        report_path,
        res_root=res_root,
    )
    summary = verification["summary"]
    print(
        f"\n核对汇总: checks_total={summary['checks_total']} "
        f"failed={summary['checks_failed']} "
        f"error_codes={summary['error_code_checks_passed']}/{summary['error_code_fixtures']}"
    )
    print(f"核对报告: {os.path.abspath(report_path)}")
    print(f"分组统计: {os.path.abspath(batch_result['stats_csv_path'])}")
    print(f"运行摘要: {os.path.abspath(batch_result['summary_path'])}")

    if verification["passed"]:
        print("\n[DEMO] 全部核对通过：归一化/融合/排序与内嵌真值一致，分块与全量逐项一致，业务码正确。")
        return 0
    print("\n[DEMO] 存在未通过核对项，详见 output/verification_report.json", file=sys.stderr)
    return 1


def cmd_test(_args: argparse.Namespace) -> int:
    loader = unittest.TestLoader()
    test_dir = os.path.join(ROOT, "tests")
    suite = loader.discover(start_dir=test_dir, pattern="test_*.py", top_level_dir=ROOT)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="冰川边界候选多路相似度归一融合、稳定排序与 K 截断裁决算子",
    )
    sub = parser.add_subparsers(dest="command")

    demo_parser = sub.add_parser("demo", help="生成样本并运行完整流水线与核对（默认）")
    demo_parser.add_argument("--base-dir", default=ROOT, help="工作根目录（默认脚本所在目录）")
    demo_parser.add_argument("--seed", type=int, default=generate_mod.FIXED_SEED)
    demo_parser.set_defaults(func=cmd_demo)

    gen_parser = sub.add_parser("generate", help="按固定种子生成输入样本/配置/真值/异常夹具")
    gen_parser.add_argument("--base-dir", default=ROOT)
    gen_parser.add_argument("--seed", type=int, default=generate_mod.FIXED_SEED)
    gen_parser.set_defaults(func=cmd_generate)

    run_parser = sub.add_parser("run", help="处理输入文件（单用例/批量/目录）")
    run_parser.add_argument("-i", "--input", required=True, help="输入 JSON 路径或目录")
    run_parser.add_argument("-o", "--output", default=None, help="输出根目录或单用例产物目录")
    run_parser.add_argument("-r", "--results", default=None, help="本地轨迹结果目录")
    run_parser.add_argument("--chunk-size", type=int, default=None, help="覆盖输入中的分块大小")
    run_parser.set_defaults(func=cmd_run)

    test_parser = sub.add_parser("test", help="运行 unittest 回归测试")
    test_parser.set_defaults(func=cmd_test)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "func", None) is None:
        return cmd_demo(argparse.Namespace(base_dir=ROOT, seed=generate_mod.FIXED_SEED))
    try:
        return args.func(args)
    except CaseValidationError as exc:
        print(f"[校验失败] business_code={exc.code} ({exc.code_name}): {exc.message}", file=sys.stderr)
        print(f"BUSINESS_CODE={exc.code}", file=sys.stderr)
        return exc.code
    except Exception as exc:  # noqa: BLE001 - 入口兜底，给出内部业务码
        print(f"[内部错误] business_code=99: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        print("BUSINESS_CODE=99", file=sys.stderr)
        raise


if __name__ == "__main__":
    sys.exit(main())
