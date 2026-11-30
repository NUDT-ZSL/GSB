#!/usr/bin/env python3
"""Command-line entry point for the offline KG audit pipeline."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from kg_audit import AuditPipeline, PipelineConfig
from kg_audit.errors import AuditInputError


def build_parser() -> argparse.ArgumentParser:
    default_config = Path(__file__).resolve().parent / "data" / "config.json"
    parser = argparse.ArgumentParser(
        description="离线知识图谱补全候选审核：归一、训练、约束过滤、复核清单与增量比对"
    )
    parser.add_argument(
        "--config",
        default=str(default_config),
        help="配置文件路径，默认使用项目内 data/config.json",
    )
    parser.add_argument(
        "--ontology",
        dest="ontology_file",
        help="覆盖本体文件路径",
    )
    parser.add_argument(
        "--triples",
        dest="triple_files",
        action="append",
        help="覆盖三元组文件，可重复",
    )
    parser.add_argument(
        "--candidates",
        dest="candidate_files",
        action="append",
        help="覆盖候选文件，可重复",
    )
    parser.add_argument(
        "--incremental-triples",
        dest="incremental_triple_files",
        action="append",
        help="覆盖增量三元组文件，可重复",
    )
    parser.add_argument("--output-dir", help="覆盖输出目录")
    parser.add_argument("--seed", type=int, help="随机种子")
    parser.add_argument("--dim", dest="dimension", type=int, help="嵌入维度")
    parser.add_argument("--epochs", type=int, help="训练轮数")
    parser.add_argument("--learning-rate", type=float, help="学习率")
    parser.add_argument("--margin", type=float, help="间隔损失 margin")
    parser.add_argument(
        "--negatives", dest="negatives_per_positive", type=int, help="每个正例负例数"
    )
    parser.add_argument("--top-k", type=int, help="稳定 Top-K 数量")
    parser.add_argument(
        "--max-candidates", type=int, help="参与排序的候选上限"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    overrides = {
        key: value
        for key, value in vars(args).items()
        if key != "config" and value is not None
    }
    try:
        config = PipelineConfig.from_file(
            args.config,
            cwd=Path.cwd(),
            overrides=overrides,
        )
        report = AuditPipeline(config).run()
    except AuditInputError as exc:
        print(f"[{exc.code}] {exc.message}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"[E1013] {exc}", file=sys.stderr)
        return 2

    graph = report["graph"]
    candidate_stats = report["candidates"]["stats"]
    errors = report["errors"]
    incremental = report["incremental"]
    print("知识图谱审核完成")
    print(
        f"- 图谱: {graph['entity_count']} 实体, {graph['edge_count']} 边, "
        f"{len(graph['conflict_groups'])} 个冲突组"
    )
    print(
        f"- 候选: {candidate_stats['ranked_count']} 条参与排序, "
        f"{candidate_stats['passed_count']} 条通过, "
        f"{candidate_stats['blocked_count']} 条拦截, "
        f"{candidate_stats['evidence_pending_count']} 条待补证据"
    )
    if incremental.get("enabled"):
        comparison = incremental["comparison"]
        print(
            f"- 增量: {len(incremental['affected_entities'])} 个受影响实体, "
            f"{incremental['affected_candidate_count']} 条邻域候选, "
            f"一致性={'是' if comparison['consistent'] else '否'}"
        )
    print(f"- 输入错误: {errors['count']} 条（已跳过并汇总）")
    print(f"- 运行报告: {report['artifacts']['run_report']}")
    print(f"- 复核清单: {report['artifacts']['review_list']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
