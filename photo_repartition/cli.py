"""命令行入口：生成样本、运行流水线、查询结果与复现核对。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import (
    DEFAULT_DATA_DIR,
    DEFAULT_MIN_SAMPLE,
    DEFAULT_NODE_COUNT,
    DEFAULT_SAMPLE_RATE,
    DEFAULT_SEED,
    DEFAULT_SKEW_THRESHOLD,
    DEFAULT_STORE_DIR,
)
from .persistence import ResultStore
from .pipeline import PipelineConfig, run_pipeline
from .synthesize import generate_dataset


def _print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="photo-repartition",
        description="摄影档案库副本采样评估、加盐拆分与重分区工具",
    )
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--store-dir", type=Path, default=DEFAULT_STORE_DIR)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="固定种子合成样本数据")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--nodes", type=int, default=DEFAULT_NODE_COUNT)

    run = subparsers.add_parser("run", help="运行评估、拆分、分配与核对全流程")
    run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run.add_argument("--sample-rate", type=float, default=DEFAULT_SAMPLE_RATE)
    run.add_argument("--min-sample", type=int, default=DEFAULT_MIN_SAMPLE)
    run.add_argument("--skew-threshold", type=float, default=DEFAULT_SKEW_THRESHOLD)

    query_replica = subparsers.add_parser(
        "query-replica", help="按副本标识查询当前节点与子分区"
    )
    query_replica.add_argument("replica_id")

    query_node = subparsers.add_parser("query-node", help="按节点查询承载副本清单")
    query_node.add_argument("node")

    subparsers.add_parser("report", help="打印持久化的 Markdown 报告")
    subparsers.add_parser("verify", help="重复运行并逐条比对持久化内容一致性")
    return parser


def _config_from_args(args: argparse.Namespace) -> PipelineConfig:
    return PipelineConfig(
        data_dir=args.data_dir,
        store_dir=args.store_dir,
        seed=args.seed,
        sample_rate=args.sample_rate,
        min_sample=args.min_sample,
        skew_threshold=args.skew_threshold,
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "generate":
        manifest = generate_dataset(
            data_dir=args.data_dir, seed=args.seed, node_count=args.nodes
        )
        _print_json(
            {
                "data_dir": str(args.data_dir),
                "expected_valid_records": manifest["expected_valid_records"],
                "expected_rejected_records": manifest["expected_rejected_records"],
                "seed": manifest["seed"],
            }
        )
        return 0

    if args.command == "run":
        bundle = run_pipeline(_config_from_args(args))
        summary = {
            "accepted": bundle["parse_summary"]["accepted_count"],
            "rejected": bundle["parse_summary"]["rejected_count"],
            "before_ratio": bundle["balance_comparison"]["before_byte_max_avg_ratio"],
            "after_ratio": bundle["balance_comparison"]["after_byte_max_avg_ratio"],
            "strictly_improved": bundle["balance_comparison"]["strictly_improved"],
            "uniqueness": bundle["uniqueness_check"]["exactly_once"],
            "split_conservation": bundle["split_conservation"]["all_conserved"],
            "byte_conservation": bundle["byte_conservation"]["conserved"],
            "store": str(args.store_dir),
        }
        _print_json(summary)
        return 0

    store = ResultStore(args.store_dir)
    if args.command == "query-replica":
        result = store.query_replica(args.replica_id)
        if result is None:
            parser.error(f"未找到副本标识: {args.replica_id}")
        _print_json(result)
        return 0

    if args.command == "query-node":
        result = store.query_node(args.node)
        if not result:
            parser.error(f"节点不存在或没有承载副本: {args.node}")
        _print_json({"node": args.node, "replica_count": len(result), "replica_ids": result})
        return 0

    if args.command == "report":
        print(store.path("report.md").read_text(encoding="utf-8"))
        return 0

    if args.command == "verify":
        before = store.fingerprints()
        if not before:
            parser.error("仓库中还没有持久化结果，请先执行 run")
        run_pipeline(
            PipelineConfig(
                data_dir=args.data_dir,
                store_dir=args.store_dir,
                seed=DEFAULT_SEED,
                sample_rate=DEFAULT_SAMPLE_RATE,
                min_sample=DEFAULT_MIN_SAMPLE,
                skew_threshold=DEFAULT_SKEW_THRESHOLD,
            )
        )
        after = store.fingerprints()
        same = before == after
        changed_files = sorted(
            name
            for name in set(before) | set(after)
            if before.get(name) != after.get(name)
        )
        _print_json(
            {
                "file_count": len(after),
                "byte_for_byte_identical": same,
                "changed_files": changed_files,
                "fingerprints": after,
            }
        )
        return 0 if same else 1

    parser.error(f"未知命令: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
