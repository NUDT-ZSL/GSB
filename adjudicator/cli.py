"""Command-line entrypoint for the adjudication component.

Subcommands:
  generate        从零生成固定种子片段集、到达快照与全精度真值
  scenario NAME   运行单个场景 (matrix/coverage/injection/perf/arrival/steps/det)
  verify          读取全部证据并独立裁决，写 acceptance_summary.json / .md
  error-selftest  校验可区分业务码与 fail-fast 诊断
  window          回看某个窗口的完整账目（可按班级/学员过滤）
  all             编排完整验收流水线（等价于仓库根目录 run_acceptance.py）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import torch

from . import COMPONENT_NAME, __version__
from .config import (MASTER_SEED, default_data_dir, default_reports_dir,
                     validate_seed)
from .errors import BizCode, BusinessError
from .io_utils import read_json, read_jsonl, write_json


def _seed_arg(value: str) -> int:
    try:
        return validate_seed(int(value))
    except ValueError as exc:
        raise BusinessError(BizCode.SEED_OUT_OF_RANGE,
                            f"种子参数必须是整数，收到 {value!r}。", received=value) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m adjudicator.cli",
        description="口语朗读片段混合精度训练裁决组件")
    parser.add_argument("--version", action="version", version=f"{COMPONENT_NAME} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="生成数据与全精度真值")
    p_gen.add_argument("--data", default=str(default_data_dir()))
    p_gen.add_argument("--seed", type=str, default=str(MASTER_SEED))

    p_sc = sub.add_parser("scenario", help="运行单个验收场景")
    p_sc.add_argument("name", choices=sorted([
        "matrix", "coverage", "injection", "perf", "arrival", "steps", "det"]))
    p_sc.add_argument("--data", default=str(default_data_dir()))
    p_sc.add_argument("--out", default=None)
    p_sc.add_argument("--seed", type=str, default=str(MASTER_SEED))
    p_sc.add_argument("--limit", type=int, default=None, help="仅用于开发调试的截断")

    p_ver = sub.add_parser("verify", help="汇总证据并执行全部裁决检查")
    p_ver.add_argument("--data", default=str(default_data_dir()))
    p_ver.add_argument("--reports", default=str(default_reports_dir()))

    p_err = sub.add_parser("error-selftest", help="业务码契约自检")
    p_err.add_argument("--reports", default=str(default_reports_dir()))

    p_win = sub.add_parser("window", help="回看窗口账目")
    p_win.add_argument("--ledger", required=True)
    p_win.add_argument("--index", type=int, default=None, help="0-based 窗口索引")
    p_win.add_argument("--no", type=int, default=None, help="1-based 窗口号")
    p_win.add_argument("--class", dest="class_id", default=None)
    p_win.add_argument("--student", dest="student_id", default=None)
    p_win.add_argument("--data", default=str(default_data_dir()),
                       help="用于把 clip_id 映射到班级/学员")

    p_run = sub.add_parser("run", help="按任意 B/W/输入方案运行一次裁决流程")
    p_run.add_argument("--data", default=str(default_data_dir()))
    p_run.add_argument("--out", default=None)
    p_run.add_argument("--seed", type=str, default=str(MASTER_SEED))
    p_run.add_argument("--B", "--microbatch", dest="microbatch", type=int, default=4)
    p_run.add_argument("--W", "--accum-window", dest="accum_window", type=int, default=4)
    p_run.add_argument("--arrival", choices=["snapshot", "shuffled"], default="snapshot")
    p_run.add_argument("--step-order", choices=["canonical", "shuffled"], default="canonical")
    p_run.add_argument("--reduction", choices=["sequence", "length_sorted"], default="sequence")
    p_run.add_argument("--dataset", choices=["main", "stress"], default="main")
    p_run.add_argument("--inject-spikes", action="store_true")
    p_run.add_argument("--limit", type=int, default=None)

    sub.add_parser("all", help="运行完整验收编排")
    return parser


def _cmd_generate(args) -> int:
    from .data_gen import generate_all

    seed = _seed_arg(args.seed)
    manifest = generate_all(args.data, seed=seed)
    print(f"[generate] 种子={seed} 主片段={manifest['n_main_clips']} "
          f"压力片段={manifest['n_stress_clips']} 覆盖片段={manifest['n_coverage']}")
    print(f"[generate] 真值: {manifest['truth']}")
    print(f"[generate] 数据目录: {Path(args.data).resolve()}")
    return 0


def _cmd_scenario(args) -> int:
    from .scenarios import run_scenario

    seed = _seed_arg(args.seed)
    out = args.out or str(Path(default_reports_dir()) / "runs" / args.name)
    result = run_scenario(args.name, args.data, out, seed=seed, limit=args.limit)
    if args.name == "matrix":
        for cfg in result["configs"]:
            print(f"[matrix] {cfg['name']}: windows={cfg['window_count']} "
                  f"updates={cfg['update_count']} grad_max_rel={cfg['grad_max_rel_dev']:.3e} "
                  f"skips={len(cfg['skip_windows'])} batched_mismatch={cfg['batched_mismatch_count']}")
    elif args.name == "coverage":
        t = result["timing"]
        print(f"[coverage] clips={result['coverage_clip_count']} "
              f"pad_ratio_time={t['completion_ratio_heavy_over_straight']:.3f}")
        for cfg in result["configs"]:
            print(f"[coverage] {cfg['name']}: tail_decl={cfg['declared_tail_samples']} "
                  f"tail_act={cfg['actual_tail_samples']} match={cfg['tail_match']} "
                  f"grad_max={cfg['grad_max_rel_dev']:.3e} acct_mismatch={cfg['ledger_account_mismatch']}")
    elif args.name == "injection":
        print(f"[injection] windows={result['window_count']} overflow={result['overflow_windows']} "
              f"skips={result['skip_windows']} updates={result['update_count']} "
              f"skip_ratio={result['skip_ratio']:.4f} grad_max={result['grad_max_rel_dev']:.3e}")
    elif args.name == "perf":
        r = result["resources"]
        print(f"[perf] clips={result['clip_count']} elapsed={result['elapsed_seconds']:.2f}s "
              f"peak_rss={r['peak_rss_mb_ru_maxrss']:.1f}MB updates={result['update_count']} "
              f"grad_max={result['grad_max_rel_dev']:.3e}")
    elif args.name == "arrival":
        for name, p in result["passes"].items():
            print(f"[arrival:{name}] elapsed={p['elapsed_seconds']:.2f}s "
                  f"own_mismatch={p['ownership_mismatch_count']} grad_max={p['grad_max_rel_dev']:.3e}")
        print(f"[arrival] invariance={result['reduction_invariance']}")
    elif args.name == "steps":
        print(f"[steps] own_mismatch={result['ownership_mismatch_count']} "
              f"grad_max={result['grad_max_rel_dev']:.3e} elapsed={result['elapsed_seconds']:.2f}s")
    elif args.name == "det":
        print(f"[det] out={result['out_dir']} updates={result['update_count']} windows={result['window_count']}")
    print(f"[scenario:{args.name}] 产物目录: {Path(out).resolve()}")
    return 0


def _cmd_verify(args) -> int:
    from .verify import run_verification

    summary = run_verification(args.data, args.reports)
    print(f"[verify] overall_pass={summary['overall_pass']}")
    for check_id, check in summary["checks"].items():
        flag = "PASS" if check.get("pass") else "FAIL"
        print(f"  {flag} {check_id}: {check.get('summary', '')}")
    print(f"[verify] 报告: {Path(args.reports).resolve() / 'acceptance_report.md'}")
    return 0 if summary["overall_pass"] else 5


def _cmd_error_selftest(args) -> int:
    from .error_contract import run_error_contract_checks

    summary = run_error_contract_checks(args.reports)
    for check in summary["checks"]:
        print(f"[error-contract] {'PASS' if check['passed'] else 'FAIL'} "
              f"{check['name']} exit={check['observed_exit']}")
    return 0 if summary["all_passed"] else 5


def _cmd_window(args) -> int:
    ledger = Path(args.ledger)
    if not ledger.exists():
        raise BusinessError(BizCode.DATA_MISSING, f"账目文件缺失: {ledger}")
    records = read_jsonl(ledger)
    clip_meta: dict[str, dict] = {}
    if args.class_id or args.student_id:
        clips_path = Path(args.data) / "clips.jsonl"
        if clips_path.exists():
            for clip in read_jsonl(clips_path):
                clip_meta[clip["clip_id"]] = clip

    selected = records
    if args.index is not None:
        selected = [r for r in records if r["window_index"] == args.index]
    elif args.no is not None:
        selected = [r for r in records if r["window_no"] == args.no]
    if args.class_id or args.student_id:
        wanted = []
        for record in selected:
            meta_hit = any(
                clip_meta.get(cid, {}).get("class_id") == args.class_id
                and (not args.student_id or
                     clip_meta.get(cid, {}).get("student_id") == args.student_id)
                for cid in record["clip_ids"])
            if meta_hit:
                wanted.append(record)
        selected = wanted
    if not selected:
        print("没有匹配的窗口账目。")
        return 0
    for record in selected:
        print(json.dumps(record, ensure_ascii=False, indent=2))
    return 0


def _cmd_run(args) -> int:
    from .scenarios import run_custom

    seed = _seed_arg(args.seed)
    out = args.out or str(Path(default_reports_dir()) / "custom" /
                          f"B{args.microbatch}_W{args.accum_window}_{args.arrival}_{args.step_order}")
    summary = run_custom(
        args.data, out, microbatch=args.microbatch, accum_window=args.accum_window,
        arrival=args.arrival, step_order=args.step_order,
        reduction_order=args.reduction, seed=seed, limit=args.limit,
        inject_spikes=args.inject_spikes, dataset=args.dataset)
    print(f"[run] {summary['run_id']}: clips={summary['clip_count']} "
          f"windows={summary['window_count']} updates={summary['update_count']} "
          f"grad_max_rel={summary['grad_max_rel_dev']:.3e} "
          f"skips={len(summary['skip_windows'])} ownership_mm={summary['ownership_mismatch_count']} "
          f"elapsed={summary['elapsed_seconds']:.2f}s")
    print(f"[run] 产物目录: {Path(out).resolve()}（ledger.jsonl / run_result.json / scores.csv / determinism_fields.json）")
    return 0


def _cmd_all(_args) -> int:
    from .orchestrator import run_all

    return run_all()


def main(argv: list[str] | None = None) -> int:
    # Single-threaded CPU execution keeps reduction ordering bitwise stable for
    # the two independent determinism runs; the model is tiny so speed is ample.
    try:
        torch.set_num_threads(1)
    except Exception:
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            return _cmd_generate(args)
        if args.command == "scenario":
            return _cmd_scenario(args)
        if args.command == "verify":
            return _cmd_verify(args)
        if args.command == "error-selftest":
            return _cmd_error_selftest(args)
        if args.command == "window":
            return _cmd_window(args)
        if args.command == "run":
            return _cmd_run(args)
        if args.command == "all":
            return _cmd_all(args)
        parser.error(f"未知子命令: {args.command}")
    except BusinessError as exc:
        print(f"[业务码 {exc.code}] 终止: {exc.message}", file=sys.stderr)
        if exc.details:
            print(f"诊断细节: {json.dumps(exc.details, ensure_ascii=False, default=str)[:1200]}",
                  file=sys.stderr)
        return exc.exit_code
    except KeyError as exc:
        print(f"[业务码 {BizCode.FORMAT_INVALID}] 场景或数据字段缺失: {exc}", file=sys.stderr)
        return 3
    return 1


if __name__ == "__main__":
    sys.exit(main())
