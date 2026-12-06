"""命令行入口：python -m audio_lab <command>。

无参数等价于 ``all``：生成语料 -> 校验/心理声学/RDO/编码/质量/敏感再分配
-> 事件增量场景 -> 验收核对，全部产物写入 output/ 与 data/。
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional

from . import config as C


def _ensure_corpus() -> None:
    if not C.MANIFEST_PATH.exists():
        from . import generator as G
        print("[cli] 未发现语料，先用固定种子生成 ...")
        G.generate_and_write()


def cmd_generate(_args: argparse.Namespace) -> int:
    from . import generator as G
    bundle = G.generate_and_write()
    print(f"[generate] 已生成 {len(bundle.manifest['segments'])} 段 -> {C.DATA_DIR}")
    return 0


def cmd_validate(_args: argparse.Namespace) -> int:
    from . import validate as V
    _ensure_corpus()
    report, _waves, results = V.validate_corpus()
    V.write_validation_report(report)
    print(f"[validate] 主刺激段 {report['n_stimulus_segments']}，"
          f"全部校验通过={report['all_main_segments_ok']}，对齐={report['all_aligned']}")
    for r in results:
        flag = "OK " if r.ok else "BAD"
        print(f"  [{flag}] {r.segment_id:16s} {r.condition:16s} "
              f"n={r.pcm_n_samples} dur={r.duration_s:.3f}s "
              f"ann={len(r.annotations_accepted)}+{len(r.annotations_rejected)}")
    for case in report["invalid_annotation_fixture"]:
        print(f"  夹具 {case['case_id']:28s} handled={case['handled_as_expected']} "
              f"rejected={len(case['rejected'])}")
    return 0 if report["all_main_segments_ok"] and report["fixture_all_handled"] else 1


def cmd_analyze(_args: argparse.Namespace) -> int:
    from .pipeline import run_analysis
    _ensure_corpus()
    result = run_analysis(write=True)
    acc = json.load(open(C.ACCOUNTS_PATH, encoding="utf-8"))
    print(f"[analyze] 完成，用时 {result.elapsed_s}s；预算 {acc['budget_total_bits']}，"
          f"分配 {acc['total_allocated_bits']}（{acc['budget_usage_pct']}%），"
          f"状态 {acc['allocator_status']}")
    for s in acc["segments"]:
        print(f"  {s['segment_id']:16s} {s['condition']:16s} bits={s['allocated_bits']:7d} "
              f"Q={s['quality_score']:.4f} floor={s['quality_floor']:.2f} "
              f"pass={s['passed']} cause={s['attribution']['primary_cause']}")
    below = [s["segment_id"] for s in acc["segments"] if not s["passed"]]
    print(f"[analyze] 低于质量下限: {below or '无'}")
    return 0


def cmd_events(_args: argparse.Namespace) -> int:
    from .events import run_event_scenarios
    _ensure_corpus()
    report = run_event_scenarios(write_report=True)
    print(f"[events] {report['n_steps']} 个步骤；overall_all_match={report['overall_all_match']}；"
          f"first_mismatch={report['first_mismatch']}")
    for step in report["steps"]:
        cmp = step.get("comparison", {})
        print(f"  {step['step_id']:22s} match={cmp.get('all_match')} "
              f"closure={step.get('dependency_closure')}")
    print(f"[events] 报告 -> {C.EVENTS_PATH}")
    return 0 if report["overall_all_match"] else 1


def cmd_query(args: argparse.Namespace) -> int:
    from .view import load_view_payload, filter_rows, print_table
    payload = load_view_payload()
    rows = payload["rows"]
    passed: Optional[bool] = None
    if args.passed is not None:
        passed = args.passed.lower() in ("true", "1", "yes", "y")
    filtered = filter_rows(rows, condition=args.condition, passed=passed, stage=args.stage)
    if args.format == "json":
        print(json.dumps(filtered, ensure_ascii=False, indent=2))
        return 0
    print(f"查询条件 condition={args.condition or 'ALL'} passed={passed if passed is not None else 'ALL'} "
          f"stage={args.stage} -> {len(filtered)} 行（与 {C.VIEW_JSON_PATH.name} 一致）")
    print_table(filtered, stage=args.stage)
    cs = payload["condition_summary"]
    print(f"\n预算压力定位: {cs['budget_pressure_condition']}；"
          f"质量风险定位: {cs['quality_risk_condition']}")
    for cond, info in cs["by_condition"].items():
        print(f"  {cond:16s} bits={info['allocated_bits']:7d} share={info['bits_share_pct']:5.2f}% "
              f"avgQ_final={info['avg_quality_final']:.4f} fail_base={info['base_fail_count']} "
              f"fail_final={info['final_fail_count']} pressure={info['pressure_index']}")
    return 0


def cmd_verify(_args: argparse.Namespace) -> int:
    from .verify import run_verify
    report = run_verify()
    return 0 if report["ok"] else 1


def cmd_all(_args: argparse.Namespace) -> int:
    print("=" * 72)
    print("听觉实验室声学条件码率-感知质量分析流水线（固定种子，本机可重复）")
    print("=" * 72)
    cmd_generate(argparse.Namespace())
    rc = cmd_validate(argparse.Namespace())
    if rc != 0:
        print("[all] 校验未通过，终止。")
        return rc
    rc = cmd_analyze(argparse.Namespace())
    if rc != 0:
        return rc
    rc = cmd_events(argparse.Namespace())
    if rc != 0:
        print("[all] 事件增量比对发现不一致，继续运行验收以定位。")
    print("\n" + "=" * 72)
    print("验收核对")
    print("=" * 72)
    vreport = None
    from .verify import run_verify
    vreport = run_verify()
    print("\n[all] 产物目录:", C.OUTPUT_DIR)
    print("[all] 关键报告:")
    for p in (C.VALIDATION_PATH, C.PSYCHO_PATH, C.ACCOUNTS_PATH,
              C.ACCOUNTS_RECOMMENDED_PATH, C.QUALITY_PATH, C.SENSITIVE_PATH,
              C.VIEW_JSON_PATH, C.EVENTS_PATH, C.VERIFY_PATH):
        print("   -", p.relative_to(C.ROOT) if p.is_relative_to(C.ROOT) else p)
    return 0 if vreport["ok"] and rc == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audio_lab",
        description="声学条件刺激段的心理声学/RDO/整数MDCT编码/质量诊断/增量事件分析")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("generate", help="用固定种子生成语料与 PCM")
    sub.add_parser("validate", help="解析并校验语料与标注")
    sub.add_parser("analyze", help="运行完整分析并落盘账目/报告/码流")
    sub.add_parser("events", help="运行预算/标注/标签事件与增量-全量比对")
    q = sub.add_parser("query", help="逐段诊断视图筛选查询")
    q.add_argument("--condition", choices=list(C.CONDITIONS) + ["all"], default=None)
    q.add_argument("--passed", choices=["true", "false"], default=None,
                  help="按最终（建议后）达标状态筛选；--stage base 时按基线")
    q.add_argument("--stage", choices=["final", "base"], default="final")
    q.add_argument("--format", choices=["table", "json"], default="table")
    sub.add_parser("verify", help="运行全部验收核对")
    sub.add_parser("all", help="一键运行 generate+validate+analyze+events+verify")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        return cmd_all(args)
    handlers = {
        "generate": cmd_generate,
        "validate": cmd_validate,
        "analyze": cmd_analyze,
        "events": cmd_events,
        "query": cmd_query,
        "verify": cmd_verify,
        "all": cmd_all,
    }
    handler = handlers.get(args.command)
    if handler is None:
        parser.print_help()
        return 2
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
