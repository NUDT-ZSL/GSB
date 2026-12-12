from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from .generator import generate_dataset_files, write_update_fixture
from .loader import load_dataset
from .engine import evaluate_dataset
from .storage import assert_readback_matches, read_result, write_result
from .utils import canonical_hash


def _rss_mib() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def run_pipeline(input_path: str | Path, db_path: str | Path, summary_path: str | Path | None = None,
                 *, write_summary: bool = True) -> tuple[dict[str, Any], dict[str, int]]:
    started_ns = time.perf_counter_ns()
    dataset = load_dataset(input_path)
    result = evaluate_dataset(dataset)
    result["metrics"] = {"elapsed_seconds": 0.0, "peak_rss_mib": _rss_mib()}
    record_counts = write_result(db_path, result)
    assert_readback_matches(db_path, result)

    elapsed_ms = round((time.perf_counter_ns() - started_ns) / 1_000_000)
    result["metrics"] = {"elapsed_seconds": elapsed_ms / 1000.0, "peak_rss_mib": _rss_mib()}
    record_counts = write_result(db_path, result)
    assert_readback_matches(db_path, result)

    summary = build_summary(result, record_counts)
    if write_summary and summary_path is not None:
        summary_path = Path(summary_path)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    result["_summary"] = summary
    return result, record_counts


def build_summary(result: dict[str, Any], record_counts: dict[str, int] | None = None) -> dict[str, Any]:
    category_counts = Counter(item["category"] for item in result.get("attributions", []))
    return {
        "metrics": result.get("metrics", {}),
        "counts": result.get("counts", {}),
        "record_counts": record_counts or {},
        "attribution_category_counts": dict(sorted(category_counts.items())),
        "declarations": [
            {
                "declaration_key": item["declaration_key"],
                "status": item["status"],
                "satisfiable": item["satisfiable"],
                "hard_constraints_satisfiable": item["hard_constraints_satisfiable"],
                "pod_count": item["pod_count"],
                "placed_count": item["placed_count"],
                "unplaced_count": item["unplaced_count"],
                "hard_violation_count": item["hard_violation_count"],
                "hard_max_skew": item["hard_max_skew"],
                "soft_max_skew": item["soft_max_skew"],
                "degradation_count": item["degradation_count"],
                "conflict_rule_ids": sorted({rule_id for conflict in item.get("conflicts", []) for rule_id in conflict.get("rule_ids", [])}),
            }
            for item in result.get("declarations", [])
        ],
    }


def _cmd_run(args: argparse.Namespace) -> int:
    result, counts = run_pipeline(args.input, args.db, args.summary)
    summary = result.pop("_summary", build_summary(result, counts))
    payload = {
        "ok": result["counts"]["hard_violations"] == 0,
        "input": str(Path(args.input).resolve()),
        "database": str(Path(args.db).resolve()),
        "summary": str(Path(args.summary).resolve()) if args.summary else None,
        "metrics": result["metrics"],
        "counts": result["counts"],
        "record_counts": counts,
        "attribution_category_counts": summary["attribution_category_counts"],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if payload["ok"] else 2


def _cmd_generate(args: argparse.Namespace) -> int:
    if args.fixture == "update":
        expectations = write_update_fixture(args.out, seed=args.seed)
    else:
        expectations = generate_dataset_files(args.out, seed=args.seed, scale=args.scale)
    print(json.dumps({"out": str(Path(args.out).resolve()), "expectations": expectations}, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _cmd_verify_db(args: argparse.Namespace) -> int:
    reread = read_result(args.db)
    payload = {
        "database": str(Path(args.db).resolve()),
        "metrics": reread.get("metrics"),
        "counts": reread.get("counts"),
        "tables": {
            "pod_decisions": len(reread.get("pods", [])),
            "declaration_results": len(reread.get("declarations", [])),
            "attributions": len(reread.get("attributions", [])),
        },
        "canonical_hash": canonical_hash(
            reread.get("pods", []) + reread.get("declarations", []) + reread.get("attributions", [])
        ),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="placement-kernel", description="多版本拓扑分布放置可行域裁决内核")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="加载输入并执行整批裁决、审计与 SQLite 归档")
    run_parser.add_argument("--input", "-i", required=True, help="输入目录或单个 JSON/YAML 文件")
    run_parser.add_argument("--db", "-d", default="artifacts/placement.db", help="SQLite 数据库路径")
    run_parser.add_argument("--summary", "-s", default="artifacts/placement-summary.json", help="运行摘要 JSON 路径")
    run_parser.set_defaults(func=_cmd_run)

    generate_parser = subparsers.add_parser("generate", help="生成确定性演示或全规模验收数据")
    generate_parser.add_argument("--out", "-o", default="data/demo", help="输出目录")
    generate_parser.add_argument("--seed", type=int, default=20261212)
    generate_parser.add_argument("--scale", choices=("smoke", "full"), default="full")
    generate_parser.add_argument("--fixture", choices=("dataset", "update"), default="dataset")
    generate_parser.set_defaults(func=_cmd_generate)

    verify_parser = subparsers.add_parser("verify-db", help="回读 SQLite 并打印记录与指标")
    verify_parser.add_argument("--db", "-d", required=True)
    verify_parser.set_defaults(func=_cmd_verify_db)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
