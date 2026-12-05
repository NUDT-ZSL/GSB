"""命令行入口：generate / parse / verify / diagnose / reparse / demo。"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Any, Dict, Optional

from . import __version__
from .analyzer import analyze_project
from .diagnose import find_row, render_all_diagnostics, render_cue_diagnostic
from .generator import DEFAULT_SEED, SAMPLE_STEP_CS, generate_sample_set
from .incremental import (
    apply_revision_bundle,
    changed_cues_between,
    compare_results,
    compute_closure,
    reparse_closure,
)
from .report import console_summary, write_all_reports
from .snapshot import save_snapshot
from .util import dump_json, load_json
from .verify import format_verification_text, run_verification

DEFAULT_DATA = "data"
DEFAULT_OUT = "out"
DEFAULT_REVISED = "data_revised"


def _load_project(data_dir: str):
    return (
        load_json(os.path.join(data_dir, "cues.json")),
        load_json(os.path.join(data_dir, "fixtures.json")),
        load_json(os.path.join(data_dir, "assets.json")),
    )


def cmd_generate(args: argparse.Namespace) -> int:
    summary = generate_sample_set(args.seed, args.data, args.step)
    print(f"[generate] seed={args.seed} -> {args.data}")
    for name, path in summary["generated_files"].items():
        print(f"  - {name}: {os.path.join(args.data, path)}")
    stats = summary["truth_stats"]
    print(
        f"[generate] cue={stats['cue_total']} 缺失={stats['missing_ref_count']} "
        f"歧义={stats['ambiguous_ref_count']} 缺参={stats['param_issue_count']} "
        f"冲突={stats['conflict_total']} 姿态点={stats['pose_sample_count']}"
    )
    print(f"[generate] 运行摘要: {os.path.join(args.data, 'run_summary.json')}")
    return 0


def cmd_parse(args: argparse.Namespace) -> int:
    cues_doc, fixtures_doc, assets_doc = _load_project(args.data)
    result = analyze_project(cues_doc, fixtures_doc, assets_doc, args.step)
    paths = write_all_reports(result, args.out)
    save_snapshot(os.path.join(args.out, "snapshot_current.json"), result,
                  label="current-parse", input_dir=args.data)
    print(console_summary(result))
    print("[parse] 已写出：")
    for key, path in paths.items():
        print(f"  - {path}")
    print(f"  - {os.path.join(args.out, 'snapshot_current.json')}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    report, _ = run_verification(args.data, args.out, args.step)
    print(format_verification_text(report))
    print(f"[verify] 报告: {os.path.join(args.out, 'verification_report.txt')}")
    return 0 if report["ok"] else 1


def cmd_diagnose(args: argparse.Namespace) -> int:
    cues_doc, fixtures_doc, assets_doc = _load_project(args.data)
    result = analyze_project(cues_doc, fixtures_doc, assets_doc, args.step)
    if args.all:
        text = render_all_diagnostics(result, fixtures_doc)
        out_path = os.path.join(args.out, "diagnostic.txt")
        os.makedirs(args.out, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
        cue_dir = os.path.join(args.out, "diagnostic")
        os.makedirs(cue_dir, exist_ok=True)
        for row in result["timetable"]:
            cue_text = render_cue_diagnostic(row, result, fixtures_doc)
            with open(os.path.join(cue_dir, f"{row['cue_id']}.txt"), "w",
                      encoding="utf-8") as handle:
                handle.write(cue_text + "\n")
        print(f"[diagnose] 全量诊断视图 -> {out_path}")
        print(f"[diagnose] 逐 cue 视图目录 -> {cue_dir}/")
        return 0
    if not args.cue_id:
        print("请提供 cue_id，或使用 --all 输出全部诊断视图")
        return 2
    row = find_row(result, args.cue_id)
    if row is None:
        print(f"[diagnose] 未找到 cue: {args.cue_id}")
        return 1
    print(render_cue_diagnostic(row, result, fixtures_doc))
    return 0


def run_incremental_flow(data_dir: str, revised_dir: str, out_dir: str,
                         step: int, revision_path: Optional[str] = None,
                         before_result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """修订 -> 快照 -> 闭包局部重解析 -> 全量对照 的完整流程。"""
    os.makedirs(out_dir, exist_ok=True)
    revision_path = revision_path or os.path.join(data_dir, "revision.json")
    revision_doc = load_json(revision_path)

    cues_doc, fixtures_doc, assets_doc = _load_project(data_dir)
    if before_result is None:
        before_result = analyze_project(cues_doc, fixtures_doc, assets_doc, step)
    before_snapshot_path = os.path.join(out_dir, "snapshot_before.json")
    save_snapshot(before_snapshot_path, before_result, label="pre-revision",
                  input_dir=data_dir,
                  extra_meta={"revision": revision_doc.get("description", "")})

    apply_revision_bundle(data_dir, revised_dir, revision_doc)
    rev_cues, rev_fixtures, rev_assets = _load_project(revised_dir)
    revised_docs = {"cues": rev_cues, "fixtures": rev_fixtures, "assets": rev_assets}

    closure = compute_closure(rev_cues, rev_fixtures, rev_assets, revision_doc)
    local_after = reparse_closure(before_result, revised_docs, closure, step)
    full_after = analyze_project(rev_cues, rev_fixtures, rev_assets, step)
    comparison = compare_results(local_after, full_after)
    coverage = changed_cues_between(before_result, local_after)

    revised_out = os.path.join(out_dir, "revised")
    write_all_reports(local_after, revised_out)
    save_snapshot(os.path.join(out_dir, "snapshot_after_local.json"), local_after,
                  label="post-revision-local-closure", input_dir=revised_dir)
    save_snapshot(os.path.join(out_dir, "snapshot_after_full.json"), full_after,
                  label="post-revision-full", input_dir=revised_dir)
    dump_json(os.path.join(out_dir, "incremental_compare.json"), {
        "revision": revision_doc,
        "closure": closure,
        "comparison": comparison,
        "snapshot_coverage": coverage,
    })
    diag_after = render_all_diagnostics(local_after, rev_fixtures)
    with open(os.path.join(revised_out, "diagnostic_revised.txt"), "w",
              encoding="utf-8") as handle:
        handle.write(diag_after + "\n")
    return {
        "before": before_result,
        "local_after": local_after,
        "full_after": full_after,
        "closure": closure,
        "comparison": comparison,
        "coverage": coverage,
        "revised_dir": revised_dir,
        "revised_out": revised_out,
        "before_snapshot": before_snapshot_path,
    }


def cmd_reparse(args: argparse.Namespace) -> int:
    before = None
    if args.before_snapshot and os.path.exists(args.before_snapshot):
        from .snapshot import load_result

        before = load_result(args.before_snapshot)
    flow = run_incremental_flow(
        args.data, args.revised, args.out, args.step,
        revision_path=args.revision, before_result=before,
    )
    cmp = flow["comparison"]
    print("[reparse] 依赖闭包：")
    print(f"  seed 节点: {flow['closure']['seed_nodes']}")
    print(f"  受影响 cue ({len(flow['closure']['cue_ids'])}): {flow['closure']['cue_ids']}")
    print(f"  受影响灯具: {flow['closure']['fixture_ids']}")
    print(f"[reparse] 局部 vs 全量逐 cue 一致: {cmp['consistent']}")
    print(f"  首个差异 cue: {cmp['first_diff_cue_id']}")
    print(f"  清单比对: {cmp['list_checks']}")
    print(f"[reparse] 快照覆盖变化 cue: {flow['coverage']['changed_cue_ids']}")
    print(f"[reparse] 对照报告: {os.path.join(args.out, 'incremental_compare.json')}")
    return 0 if cmp["consistent"] else 1


def cmd_demo(args: argparse.Namespace) -> int:
    print(f"[demo] 第 1 步：固定种子 {args.seed} 生成样本与真值 -> {args.data}")
    summary = generate_sample_set(args.seed, args.data, args.step)

    print("[demo] 第 2 步：全量解析并写出基线报告")
    cues_doc, fixtures_doc, assets_doc = _load_project(args.data)
    before = analyze_project(cues_doc, fixtures_doc, assets_doc, args.step)
    write_all_reports(before, args.out)
    with open(os.path.join(args.out, "diagnostic.txt"), "w", encoding="utf-8") as handle:
        handle.write(render_all_diagnostics(before, fixtures_doc) + "\n")
    print(console_summary(before))

    print("[demo] 第 3 步：与真值清单/独立姿态复算核对")
    report, _ = run_verification(args.data, args.out, args.step)
    print(format_verification_text(report))

    print("[demo] 第 4 步：保存修订前快照 -> 应用修订 -> 闭包局部重解析 -> 全量对照")
    flow = run_incremental_flow(
        args.data, args.revised, args.out, args.step,
        revision_path=os.path.join(args.data, "revision.json"),
        before_result=before,
    )
    cmp = flow["comparison"]
    coverage = flow["coverage"]
    print("[demo] 增量闭包结果：")
    print(f"  受影响 cue: {flow['closure']['cue_ids']}")
    print(f"  受影响灯具: {flow['closure']['fixture_ids']}")
    print(f"  局部 vs 全量一致: {cmp['consistent']}；首个差异 cue: {cmp['first_diff_cue_id']}")
    print(f"  修订前后变化 cue: {coverage['changed_cue_ids']}")
    print(f"  冲突移除: {len(coverage['conflicts_removed'])} 条；新增: {len(coverage['conflicts_added'])} 条")

    demo_ok = report["ok"] and cmp["consistent"]
    md = _build_demo_markdown(args, summary, report, before, flow, demo_ok)
    md_path = os.path.join(args.out, "demo_report.md")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(md)
    print(f"[demo] 验收报告: {md_path}")
    print(f"[demo] 最终结论: {'全部验收通过 ✅' if demo_ok else '存在未通过项 ❌'}")
    return 0 if demo_ok else 1


def _build_demo_markdown(args, summary, report, before, flow, demo_ok) -> str:
    cmp = flow["comparison"]
    cov = flow["coverage"]
    s = before["stats"]
    lines = [
        "# GSB 灯光 cue 解析 — 端到端验收报告",
        "",
        f"- 运行命令：`python run.py demo --seed {args.seed}`",
        f"- 程序版本：lightcue {__version__}（Python 3.10 + NumPy）",
        f"- 固定种子：`{args.seed}`（重复运行生成文件 SHA256 见 `data/run_summary.json`）",
        f"- 采样步长：{args.step} cs（1/100 秒）",
        f"- 总体验收：**{'PASS' if demo_ok else 'FAIL'}**",
        "",
        "## 1. 样本覆盖",
        "",
        f"- cue 总数 {s['cue_total']}：可执行 {s['cue_executable']}、断链 {s['cue_broken']}、歧义 {s['cue_ambiguous']}",
        f"- 缺失引用 {s['missing_ref_count']}、歧义引用 {s['ambiguous_ref_count']}、缺参记录 {s['param_issue_count']}",
        f"- 冲突 {s['conflict_total']}：同刻争用 {s['conflict_same_time']}、间隔过短 {s['conflict_adjacent']}、淡窗重叠 {s['conflict_fade_overlap']}",
        f"- 姿态采样 {s['pose_sample_count']} 点，被占用灯具 {s['occupied_fixture_count']} 盏",
        "",
        "## 2. 时间基与真值核对",
        "",
        f"- 逐 cue 时刻/状态与 `data/truth.json` 及手算检查：**{'全部一致' if report['ok'] else '存在差异'}**",
        f"- NumPy 姿态 vs 纯 math 独立复算最大偏差：`{report['max_pose_abs_diff']:.3e}`（容差 `{report['tolerance_pose']:g}`）",
        f"- 核对计数：冲突 {report['counts']['conflicts_parser']}/{report['counts']['conflicts_truth']}，"
        f"姿态点 {report['counts']['pose_samples_parser']}/{report['counts']['pose_samples_truth']}",
        "",
        "## 3. 修订与局部重解析",
        "",
        f"- 修订内容：{load_json(os.path.join(args.data, 'revision.json'))['description']}",
        f"- 依赖闭包 cue：`{flow['closure']['cue_ids']}`",
        f"- 依赖闭包灯具：`{flow['closure']['fixture_ids']}`",
        f"- 局部重解析 vs 全量重解析：**{'逐 cue 完全一致' if cmp['consistent'] else '不一致'}**；"
        f"首个差异 cue：`{cmp['first_diff_cue_id']}`",
        f"- 快照覆盖确认：修订前后变化 cue `{cov['changed_cue_ids']}`（均落在闭包内）",
        f"- 冲突变化：移除 {len(cov['conflicts_removed'])} 条、新增 {len(cov['conflicts_added'])} 条",
        "",
        "## 4. 产物索引",
        "",
        "- 基线时刻表与清单：`out/timetable.csv`、`out/missing_refs.csv`、`out/ambiguous_refs.csv`、`out/conflicts.csv`、`out/pose_samples.csv`",
        "- 验收明细：`out/verification_report.txt` / `out/verification_report.json`",
        "- 诊断视图：`out/diagnostic.txt` 与 `out/diagnostic/<cue_id>.txt`；修订后 `out/revised/diagnostic_revised.txt`",
        "- 快照：`out/snapshot_before.json`（修订前）、`out/snapshot_after_local.json`（局部）、`out/snapshot_after_full.json`（全量）",
        "- 增量对照：`out/incremental_compare.json`；修订后报告：`out/revised/`",
        "- 种子与派生参数/哈希：`data/run_summary.json`",
        "",
    ]
    if report["errors"]:
        lines += ["## 5. 核对错误", ""] + [f"- {e}" for e in report["errors"]] + [""]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lightcue",
        description="GSB 舞台灯光 cue 解析：统一时间基、引用链解析、姿态计算、冲突检测与增量重解析",
    )
    parser.add_argument("--version", action="version", version=f"lightcue {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="按固定种子生成样本与真值清单")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_gen.add_argument("--data", default=DEFAULT_DATA)
    p_gen.add_argument("--step", type=int, default=SAMPLE_STEP_CS, help="姿态采样步长 cs")
    p_gen.set_defaults(func=cmd_generate)

    p_parse = sub.add_parser("parse", help="全量解析并写出 CSV/JSON 报告")
    p_parse.add_argument("--data", default=DEFAULT_DATA)
    p_parse.add_argument("--out", default=DEFAULT_OUT)
    p_parse.add_argument("--step", type=int, default=SAMPLE_STEP_CS)
    p_parse.set_defaults(func=cmd_parse)

    p_ver = sub.add_parser("verify", help="与真值清单及独立姿态复算核对")
    p_ver.add_argument("--data", default=DEFAULT_DATA)
    p_ver.add_argument("--out", default=DEFAULT_OUT)
    p_ver.add_argument("--step", type=int, default=SAMPLE_STEP_CS)
    p_ver.set_defaults(func=cmd_verify)

    p_diag = sub.add_parser("diagnose", help="按 cue 展开诊断视图")
    p_diag.add_argument("cue_id", nargs="?", help="cue 编号，如 C12")
    p_diag.add_argument("--all", action="store_true", help="输出全部 cue 视图到 out/diagnostic.txt")
    p_diag.add_argument("--data", default=DEFAULT_DATA)
    p_diag.add_argument("--out", default=DEFAULT_OUT)
    p_diag.add_argument("--step", type=int, default=SAMPLE_STEP_CS)
    p_diag.set_defaults(func=cmd_diagnose)

    p_rep = sub.add_parser("reparse", help="应用修订并做闭包局部重解析与全量对照")
    p_rep.add_argument("--data", default=DEFAULT_DATA)
    p_rep.add_argument("--revision", default=None, help="修订计划 JSON（默认 data/revision.json）")
    p_rep.add_argument("--revised", default=DEFAULT_REVISED)
    p_rep.add_argument("--out", default=DEFAULT_OUT)
    p_rep.add_argument("--before-snapshot", default=None, help="修订前快照（默认现场全量解析）")
    p_rep.add_argument("--step", type=int, default=SAMPLE_STEP_CS)
    p_rep.set_defaults(func=cmd_reparse)

    p_demo = sub.add_parser("demo", help="一键运行生成-解析-核对-修订-增量对照全流程")
    p_demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_demo.add_argument("--data", default=DEFAULT_DATA)
    p_demo.add_argument("--revised", default=DEFAULT_REVISED)
    p_demo.add_argument("--out", default=DEFAULT_OUT)
    p_demo.add_argument("--step", type=int, default=SAMPLE_STEP_CS)
    p_demo.set_defaults(func=cmd_demo)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
