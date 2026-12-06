#!/usr/bin/env python3
"""游泳片段检索账目工具 —— 命令行入口。

典型流程（在仓库根目录执行）：
  python3 swim_search.py generate                 # 固定种子生成 data/ 数据集
  python3 swim_search.py load                     # 装载并归一 data/swim_clips.json
  python3 swim_search.py parse-query --text "..."  # 解析单条教练描述
  python3 swim_search.py run                      # 装载+检索+评估+落盘+SQLite
  python3 swim_search.py query --query-id Q03    # 从 SQLite 回看单查询账目
  python3 swim_search.py metrics                  # 查看逐查询指标汇总
  python3 swim_search.py verify                   # 进程内验收核对
  python3 scripts/verify_acceptance.py            # 独立脚本复算指标/低置信/方向/归因
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from swimret import DEFAULT_SEED, DEFAULT_TOP_K  # noqa: E402
from swimret.components import compute_components  # noqa: E402
from swimret.generator import write_dataset  # noqa: E402
from swimret.metrics import summarize_metrics  # noqa: E402
from swimret.normalize import FieldLoadError, normalize_document, normalize_file  # noqa: E402
from swimret.pipeline import run_pipeline, write_json  # noqa: E402
from swimret.queryparse import parse_query_text  # noqa: E402
from swimret.ranking import build_ranking_account  # noqa: E402
from swimret.storage import load_query_account  # noqa: E402
from swimret.verify import run_acceptance_verification  # noqa: E402
from swimret.weights import WeightError, compute_weights  # noqa: E402


def print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_generate(args: argparse.Namespace) -> int:
    manifest = write_dataset(args.data_dir, seed=args.seed, force=args.force)
    print_json({"ok": True, "command": "generate", **manifest})
    return 0


def cmd_load(args: argparse.Namespace) -> int:
    input_path = Path(args.input) if args.input else Path(args.data_dir) / "swim_clips.json"
    report = normalize_file(input_path)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_json(out_dir / "normalization_report.json", report)
    summary = {
        "ok": report["status"] == "ok",
        "command": "load",
        "input": str(input_path),
        "output": str(out_dir / "normalization_report.json"),
        "clip_count": report["clip_count"],
        "accepted_count": report["accepted_count"],
        "error_count": report["error_count"],
        "field_coverage": report["field_coverage"],
        "errors": report["errors"],
    }
    print_json(summary)
    return 0 if report["status"] == "ok" else 3


def cmd_parse_query(args: argparse.Namespace) -> int:
    parsed = parse_query_text(args.text, query_id=args.query_id)
    print_json(parsed)
    return 0 if parsed["status"] == "ok" else 2


def cmd_score_query(args: argparse.Namespace) -> int:
    if args.clips:
        report = normalize_file(args.clips)
    else:
        data_path = Path(args.data_dir)
        if not (data_path / "swim_clips.json").exists():
            write_dataset(data_path, seed=args.seed)
        report = normalize_file(data_path / "swim_clips.json")
    if report["errors"]:
        print_json({"ok": False, "error": {"code": "E_FIELD", "errors": report["errors"]}})
        return 3
    parsed = parse_query_text(args.text, query_id=args.query_id or "ADHOC")
    if parsed["status"] == "E_QUERY":
        print_json(parsed)
        return 2
    bundle = compute_components(report["records"], parsed, seed=args.seed,
                                bootstrap_repeats=args.bootstrap)
    try:
        weights = compute_weights(bundle)
    except WeightError as error:
        print_json(error.envelope())
        return 4
    ranking = build_ranking_account(parsed, bundle, weights, args.top_k)
    account = {"ok": True, "query": parsed, "weights": weights, "ranking": ranking,
               "components": bundle}
    if args.out:
        write_json(args.out, account)
    print_json({
        "ok": True,
        "query_id": parsed["query_id"],
        "residual": parsed["residual"],
        "weights": weights["weight_map"],
        "top_k": [{"rank": row["rank"], "clip_id": row["clip_id"],
                   "total_score": row["total_score"]} for row in ranking["top_k"]],
        "shift_count": ranking["shift_count"],
        "full_account": str(args.out) if args.out else None,
    })
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    try:
        account = run_pipeline(
            data_dir=args.data_dir, out_dir=args.out_dir, seed=args.seed,
            top_k=args.top_k, bootstrap_repeats=args.bootstrap,
            force_generate=args.force_generate,
        )
    except FieldLoadError as error:
        print_json(error.report and {
            "ok": False,
            "error": {
                "code": "E_FIELD",
                "message": "片段元数据归一失败",
                "errors": error.report["errors"],
                "normalization_report": str(Path(args.out_dir) / "normalization_report.json"),
            },
        })
        return 3
    metrics_path = Path(args.out_dir) / "metrics.json"
    metrics_doc = json.loads(metrics_path.read_text(encoding="utf-8"))
    run_account = account["run_account"]
    print_json({
        "ok": True,
        "command": "run",
        "run_id": account["run_id"],
        "out_dir": str(Path(args.out_dir).resolve()),
        "database": str((Path(args.out_dir) / run_account["database"]).resolve()),
        "counts": run_account["counts"],
        "summary": metrics_doc["summary"],
        "low_confidence_queries": [
            {"query_id": item["query_id"], "top1_clip_id": item["top1_clip_id"],
             "top1_grade": item["top1_grade"], "best_grade": item["best_grade"],
             "dominant_field": item["dominant_field"]}
            for item in metrics_doc["low_confidence_queries"]
        ],
        "artifacts": run_account["artifacts"][:6],
    })
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    db_path = Path(args.db) if args.db else Path(args.out_dir) / "swim_retrieval.sqlite3"
    account = load_query_account(db_path, args.query_id)
    if account is None:
        print_json({"ok": False, "error": {"code": "E_QUERY_LOOKUP",
                                            "message": f"数据库中找不到查询 {args.query_id}",
                                            "db": str(db_path)}})
        return 5
    out_path = Path(args.out_dir) / f"query_lookback_{args.query_id}.json"
    write_json(out_path, account)
    ranking = account.get("ranking") or {}
    metrics = account.get("metrics")
    lc = account.get("low_confidence")
    print_json({
        "ok": True,
        "query_id": args.query_id,
        "status": account.get("status"),
        "raw_text": account.get("raw_text"),
        "weights": (account.get("weights") or {}).get("weight_map"),
        "top_k": [{"rank": row["rank"], "clip_id": row["clip_id"],
                   "total_score": row["total_score"]} for row in ranking.get("top_k", [])],
        "metrics": metrics,
        "low_confidence": (None if not lc else {
            "reasons": lc["reasons"], "top1_clip_id": lc["top1_clip_id"],
            "top1_grade": lc["top1_grade"], "best_grade": lc["best_grade"],
            "dominant_field": lc["dominant_field"],
            "dominant_component_top1": lc["dominant_component_top1"]}),
        "lookback_file": str(out_path.resolve()),
    })
    return 0


def cmd_metrics(args: argparse.Namespace) -> int:
    metrics_path = Path(args.out_dir) / "metrics.json"
    if not metrics_path.exists():
        print_json({"ok": False, "error": {"code": "E_NO_ACCOUNT",
                                            "message": f"缺少 {metrics_path}，请先运行 run"}})
        return 5
    doc = json.loads(metrics_path.read_text(encoding="utf-8"))
    rows = []
    for row in doc["per_query"]:
        rows.append({
            "query_id": row["query_id"], "status": row["status"], "evaluated": row["evaluated"],
            "metrics": row.get("metrics"), "low_confidence": row["low_confidence"],
        })
    print_json({"ok": True, "summary": doc["summary"], "per_query": rows,
                "low_confidence_queries": doc["low_confidence_queries"]})
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    report = run_acceptance_verification(data_dir=args.data_dir, out_dir=args.out_dir,
                                         seed=args.seed)
    write_json(Path(args.out_dir) / "acceptance_report.json", report)
    print_json({
        "ok": report["summary"]["passed"],
        "command": "verify",
        "summary": report["summary"],
        "failed_check_ids": report["summary"]["failed_check_ids"],
        "report": str((Path(args.out_dir) / "acceptance_report.json").resolve()),
    })
    return 0 if report["summary"]["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="swim_search.py",
        description="水下训练片段泳姿/周期/计时异常检索与字段证据账目工具")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default="data", help="数据集目录（默认 data）")
    common.add_argument("--out-dir", default="output", help="账目输出目录（默认 output）")
    common.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定种子（默认 20261207）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", parents=[common], help="生成固定种子数据集")
    p_gen.add_argument("--force", action="store_true", help="覆盖重新生成")
    p_gen.set_defaults(func=cmd_generate)

    p_load = sub.add_parser("load", parents=[common], help="装载并归一片段元数据")
    p_load.add_argument("--input", default=None, help="元数据文件（默认 <data-dir>/swim_clips.json）")
    p_load.set_defaults(func=cmd_load)

    p_parse = sub.add_parser("parse-query", parents=[common], help="解析单条教练检索描述")
    p_parse.add_argument("--text", required=True, help="检索描述原文")
    p_parse.add_argument("--query-id", default=None)
    p_parse.set_defaults(func=cmd_parse_query)

    p_score = sub.add_parser("score-query", parents=[common], help="对单条描述执行完整分量/权重/排序")
    p_score.add_argument("--text", required=True)
    p_score.add_argument("--query-id", default=None)
    p_score.add_argument("--clips", default=None, help="自定义片段元数据文件")
    p_score.add_argument("--top-k", type=int, default=DEFAULT_TOP_K)
    p_score.add_argument("--bootstrap", type=int, default=64)
    p_score.add_argument("--out", default=None, help="完整账目 JSON 输出路径")
    p_score.set_defaults(func=cmd_score_query)

    p_run = sub.add_parser("run", parents=[common], help="执行装载/检索/评估/持久化全流程")
    p_run.add_argument("--top-k", type=int, default=DEFAULT_TOP_K)
    p_run.add_argument("--bootstrap", type=int, default=64)
    p_run.add_argument("--force-generate", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_query = sub.add_parser("query", parents=[common], help="按查询标识从 SQLite 回看账目")
    p_query.add_argument("--query-id", required=True)
    p_query.add_argument("--db", default=None)
    p_query.set_defaults(func=cmd_query)

    p_metrics = sub.add_parser("metrics", parents=[common], help="输出逐查询指标与汇总")
    p_metrics.set_defaults(func=cmd_metrics)

    p_verify = sub.add_parser("verify", parents=[common], help="运行进程内验收核对")
    p_verify.set_defaults(func=cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
