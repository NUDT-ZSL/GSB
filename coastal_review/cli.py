"""Command line interface for the coastal review kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import CLASS_ZH, RANDOM_SEED, __version__
from .contracts import canonical_label
from .evaluation import evaluate_output_dir
from .generator import generate_dataset
from .invariance import run_invariance_check
from .pipeline import export_review_summary, run_pipeline
from .storage import ReviewStore


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _resource_gate(resource: dict[str, Any]) -> dict[str, bool]:
    elapsed = float(resource.get("elapsed_seconds", 0.0))
    rss = float(resource.get("peak_rss_mib_self", 0.0))
    primary = elapsed <= 360.0 and rss <= 480.0
    low_memory = rss <= 320.0 and elapsed <= 600.0
    fast_time = elapsed <= 180.0 and rss <= 640.0
    return {
        "primary_6min_480mib": bool(primary),
        "low_memory_320mib_10min": bool(low_memory),
        "fast_3min_640mib": bool(fast_time),
        "any_allowed_combination": bool(primary or low_memory or fast_time),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="coastal-review",
        description="海岸剖面多模型融合判别、分歧识别、复核排序与缺测归因内核",
    )
    parser.add_argument("--version", action="version", version=f"coastal-review {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成确定性本地基准数据集")
    generate.add_argument("--out", required=True)
    generate.add_argument("--segments", type=int, default=2500)
    generate.add_argument("--quarters", type=int, default=12)
    generate.add_argument("--seed", type=int, default=RANDOM_SEED)
    generate.add_argument("--holdout-ratio", type=float, default=0.25)

    run = subparsers.add_parser("run", help="运行全量多模型判别与归因")
    run.add_argument("--input", required=True, help="本地岸段观测与标签目录")
    run.add_argument("--output", required=True, help="结果输出目录")
    run.add_argument("--db", default=None, help="SQLite 归档路径（默认输出目录/coastal_review.db）")
    run.add_argument("--holdout-ids-file", default=None, help="显式留出岸段编号清单，每行一个")
    run.add_argument("--seed", type=int, default=RANDOM_SEED)
    run.add_argument("--no-db", action="store_true", help="不写 SQLite")

    check = subparsers.add_parser("check", help="读取输出并计算题面验收指标")
    check.add_argument("--input", required=True)
    check.add_argument("--output", required=True)

    invariance = subparsers.add_parser("invariance", help="列序、季次乱序和切块一致性检验")
    invariance.add_argument("--input", required=True)
    invariance.add_argument("--workdir", required=True)
    invariance.add_argument("--baseline-output", default=None)
    invariance.add_argument("--seed", type=int, default=RANDOM_SEED)

    verify = subparsers.add_parser("verify", help="生成满规模基准、运行验收并做一致性检验")
    verify.add_argument("--workdir", default="artifacts/selfcheck")
    verify.add_argument("--segments", type=int, default=2500)
    verify.add_argument("--quarters", type=int, default=12)
    verify.add_argument("--seed", type=int, default=RANDOM_SEED)
    verify.add_argument("--regenerate", action="store_true")
    verify.add_argument("--skip-invariance", action="store_true")

    review = subparsers.add_parser("review", help="岸段回看与复核结论回写")
    review_sub = review.add_subparsers(dest="review_command", required=True)
    writeback = review_sub.add_parser("writeback", help="追加一条现场复核结论")
    writeback.add_argument("--db", required=True)
    writeback.add_argument("--segment-id", required=True)
    writeback.add_argument("--conclusion", required=True, help="侵蚀/淤积/稳定/疑似人工改造或英文代码")
    writeback.add_argument("--reviewer", default="field-analyst")
    writeback.add_argument("--note", default="")
    writeback.add_argument("--summary-output", default=None)

    show = review_sub.add_parser("show", help="回看概率、融合结论、分歧历史与复核历史")
    show.add_argument("--db", required=True)
    show.add_argument("--segment-id", required=True)

    summary = review_sub.add_parser("summary", help="从 SQLite 导出含最新复核结论的汇总表")
    summary.add_argument("--db", required=True)
    summary.add_argument("--output", required=True)
    return parser


def _cmd_generate(args: argparse.Namespace) -> int:
    summary = generate_dataset(
        args.out,
        segments=args.segments,
        quarters=args.quarters,
        seed=args.seed,
        holdout_ratio=args.holdout_ratio,
    )
    _print_json({"ok": True, "command": "generate", "output": args.out, "summary": summary})
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    result = run_pipeline(
        args.input,
        args.output,
        db_path=args.db,
        explicit_holdout_file=args.holdout_ids_file,
        seed=args.seed,
        write_db=not args.no_db,
    )
    metrics = result["metrics"]
    payload = {
        "ok": bool(metrics.get("passes")),
        "command": "run",
        "run_id": result["run_id"],
        "output_dir": result["output_dir"],
        "passes": metrics.get("passes"),
        "checks": metrics.get("checks"),
        "holdout_segments": metrics.get("holdout_segments"),
        "macro_f1": metrics.get("classification", {}).get("macro_f1"),
        "erosion_recall": metrics.get("classification", {}).get("erosion_recall"),
        "stable_recall": metrics.get("classification", {}).get("stable_recall"),
        "disagreement": metrics.get("disagreement"),
        "ranking": {
            "top_error_coverage": metrics.get("ranking", {}).get("top_error_coverage_all_errors_ceil"),
            "top_half_ratio": metrics.get("ranking", {}).get("top_half_ratio_ceil"),
        },
        "attribution": {
            "consistency": metrics.get("attribution", {}).get("consistency"),
            "high_missing_cause_counts": metrics.get("attribution", {}).get("high_missing_cause_counts"),
        },
        "resource": result["resource"],
        "resource_gate": _resource_gate(result["resource"]),
    }
    _print_json(payload)
    return 0 if payload["ok"] else 2


def _cmd_check(args: argparse.Namespace) -> int:
    metrics = evaluate_output_dir(args.input, args.output)
    output_path = Path(args.output) / "acceptance.json"
    output_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    payload = {
        "ok": bool(metrics.get("passes")),
        "acceptance_path": str(output_path),
        "passes": metrics.get("passes"),
        "checks": metrics.get("checks"),
        "macro_f1": metrics.get("classification", {}).get("macro_f1"),
        "erosion_recall": metrics.get("classification", {}).get("erosion_recall"),
        "stable_recall": metrics.get("classification", {}).get("stable_recall"),
    }
    _print_json(payload)
    return 0 if metrics.get("passes") else 2


def _cmd_invariance(args: argparse.Namespace) -> int:
    report = run_invariance_check(args.input, args.workdir, args.baseline_output, args.seed)
    _print_json({"ok": report["all_passed"], "report": report})
    return 0 if report["all_passed"] else 3


def _cmd_verify(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir)
    data_dir = workdir / "data"
    baseline_dir = workdir / "run"
    if args.regenerate or not (data_dir / "labels.csv").exists():
        generation = generate_dataset(
            data_dir,
            segments=args.segments,
            quarters=args.quarters,
            seed=args.seed,
        )
    else:
        generation = {"reused": str(data_dir)}
    baseline = run_pipeline(
        data_dir,
        baseline_dir,
        db_path=workdir / "coastal_review.db",
        seed=args.seed,
        write_db=True,
    )
    metrics = baseline["metrics"]
    invariance = None
    if not args.skip_invariance:
        invariance = run_invariance_check(
            data_dir,
            workdir / "invariance",
            baseline_output=baseline_dir,
            seed=args.seed,
        )
    resource_gate = _resource_gate(baseline["resource"])
    verification = {
        "ok": bool(metrics.get("passes")) and (invariance is None or invariance["all_passed"]) and resource_gate["any_allowed_combination"],
        "generation": generation,
        "baseline": {
            "output_dir": baseline_dir,
            "metrics": metrics,
            "resource": baseline["resource"],
            "resource_gate": resource_gate,
        },
        "invariance": invariance,
    }
    (workdir / "verification.json").write_text(json.dumps(verification, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    _print_json({
        "ok": verification["ok"],
        "verification_path": str(workdir / "verification.json"),
        "metrics_passed": metrics.get("passes"),
        "invariance_passed": None if invariance is None else invariance["all_passed"],
        "resource_gate": resource_gate,
        "macro_f1": metrics.get("classification", {}).get("macro_f1"),
        "erosion_recall": metrics.get("classification", {}).get("erosion_recall"),
        "stable_recall": metrics.get("classification", {}).get("stable_recall"),
    })
    return 0 if verification["ok"] else 4


def _cmd_review(args: argparse.Namespace) -> int:
    if args.review_command == "writeback":
        code = canonical_label(args.conclusion) or "other"
        zh = CLASS_ZH.get(code, args.conclusion)
        store = ReviewStore(args.db)
        try:
            review_id = store.add_review(args.segment_id, code, zh, args.reviewer, args.note)
            summary_output = args.summary_output or str(Path(args.db).parent / "current_review_summary.csv")
            summary_path = export_review_summary(args.db, summary_output)
        finally:
            store.close()
        _print_json({
            "ok": True,
            "review_id": review_id,
            "segment_id": args.segment_id,
            "conclusion_code": code,
            "conclusion_zh": zh,
            "summary_output": str(summary_path),
        })
        return 0
    if args.review_command == "show":
        store = ReviewStore(args.db)
        try:
            history = store.segment_history(args.segment_id)
        finally:
            store.close()
        _print_json({"ok": True, "history": history})
        return 0
    if args.review_command == "summary":
        path = export_review_summary(args.db, args.output)
        _print_json({"ok": True, "summary_output": str(path)})
        return 0
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            return _cmd_generate(args)
        if args.command == "run":
            return _cmd_run(args)
        if args.command == "check":
            return _cmd_check(args)
        if args.command == "invariance":
            return _cmd_invariance(args)
        if args.command == "verify":
            return _cmd_verify(args)
        if args.command == "review":
            return _cmd_review(args)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        _print_json({"ok": False, "error": type(exc).__name__, "message": str(exc)})
        return 1
    parser.error(f"未知命令: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
