#!/usr/bin/env python3
"""法律案例跨版本引用归属工作台命令行入口。

典型用法：
  python3 generator.py                         # 生成 data/compile_input.json 与 compile_truth.json
  python3 main.py --input data/compile_input.json --output data/result.json \
                 --verify data/compile_truth.json
  python3 main.py --input data/compile_input.json --context REF-P006-01
  python3 main.py --input data/compile_input.json --summary-by-event
  python3 main.py --generate                    # 等价于先运行生成器再执行默认流水线
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from legal_compile.context_view import build_context, context_json, render_context_text
from legal_compile.pipeline import run_pipeline
from legal_compile.verify import render_report, verify_against_truth


def load_json(path: str):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def dump_json(obj, path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def print_event_summary(result: dict) -> None:
    print("=" * 78)
    print("按事件 ID 汇总：每个事件被引用的条文集合")
    print("=" * 78)
    for eid, summary in result["event_summary"].items():
        arts = summary["cited_articles"]
        print(f"\n{eid} [{summary['type']}] {summary['trigger']['raw']} "
              f"（段落 {summary['paragraph_id']}，触发偏移 "
              f"{summary['trigger']['start']}-{summary['trigger']['end']}）→ 引用 {len(arts)} 条")
        for art in arts:
            print(f"    - {art['ref_id']} {art['raw']} → {art['article_key']} "
                  f"版本={art['version_id'] or art['version_status']} 归属依据={art['basis']}")
    if result.get("ambiguous_references"):
        print("\n归属歧义引用（未计入任何事件）：")
        for ref in result["ambiguous_references"]:
            print(f"    - {ref['ref_id']} 《{ref['raw']}》 @ {ref['paragraph_id']}:{ref['start']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="跨版本法规案例引用解析、事件抽取与归属核对工作台（仅标准库）")
    parser.add_argument("--input", default="data/compile_input.json",
                        help="汇编输入 JSON（默认 data/compile_input.json）")
    parser.add_argument("--output", default="data/result.json",
                        help="抽取与归属结果输出路径（默认 data/result.json）")
    parser.add_argument("--verify", default=None,
                        help="生成器真值 compile_truth.json 路径，提供后输出核对报告")
    parser.add_argument("--verify-report", default="data/verify_report.json",
                        help="核对报告 JSON 写出路径（默认 data/verify_report.json）")
    parser.add_argument("--context", default=None, metavar="REF_ID",
                        help="输出指定引用 ID 的原始上下文回看窗口（如 REF-P006-01）")
    parser.add_argument("--context-json", action="store_true",
                        help="配合 --context 输出结构化 JSON")
    parser.add_argument("--summary-by-event", action="store_true",
                        help="在结果之外打印按事件 ID 汇总的被引条文集合")
    parser.add_argument("--generate", action="store_true",
                        help="先按固定种子运行生成器产出 data/ 下的输入与真值")
    parser.add_argument("--seed", type=int, default=20261202, help="生成器固定种子")
    parser.add_argument("--strict", action="store_true",
                        help="核对存在不匹配时以退出码 1 结束")
    args = parser.parse_args(argv)

    if args.generate:
        import generator
        input_data, truth = generator.build_dataset(args.seed)
        os.makedirs("data", exist_ok=True)
        dump_json(input_data, "data/compile_input.json")
        dump_json(truth, "data/compile_truth.json")
        print(f"[main] 已用种子 {args.seed} 生成 data/compile_input.json 与 data/compile_truth.json")
        if not args.verify:
            args.verify = "data/compile_truth.json"
        if args.input == "data/compile_input.json":
            args.input = "data/compile_input.json"

    if not os.path.exists(args.input):
        print(f"[错误] 找不到输入文件 {args.input}", file=sys.stderr)
        print("请先运行：python3 generator.py  （或使用 python3 main.py --generate）", file=sys.stderr)
        return 2

    input_data = load_json(args.input)
    result = run_pipeline(input_data)
    dump_json(result, args.output)
    print(f"[main] 完成：{result['meta']['reference_count']} 条引用、"
          f"{result['meta']['event_count']} 个事件、"
          f"{result['meta']['article_expression_count']} 个条文号表达；"
          f"结果已写入 {args.output}", file=sys.stderr)

    if args.context:
        ctx = build_context(result, args.context)
        if ctx is None:
            print(f"[错误] 未找到引用 ID：{args.context}", file=sys.stderr)
            return 2
        if args.context_json:
            print(context_json(ctx))
        else:
            print(render_context_text(ctx))

    if args.summary_by_event:
        print_event_summary(result)

    if args.verify:
        if not os.path.exists(args.verify):
            print(f"[错误] 找不到真值文件 {args.verify}", file=sys.stderr)
            return 2
        truth = load_json(args.verify)
        report = verify_against_truth(result, truth)
        dump_json(report, args.verify_report)
        print(render_report(report))
        print(f"[main] 核对明细 JSON 已写入 {args.verify_report}")
        if args.strict and not report["all_passed"]:
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
