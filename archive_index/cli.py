"""archive_index 命令行入口。

子命令：
    generate        生成固定种子、可复现的档案目录
    parse-catalog   解析目录并输出词项统计 / 无效原因 JSON
    build           构建压缩块索引 + 跳跃表 + 核算 CSV
    validate-index  校验跳跃表与压缩层一致性（损坏输出 E_INDEX）
    search          执行一次检索（跳跃 + 全量对照 + 账目落盘）
    report          从访问账目导出按查询 / 按主题词报告
    demo            端到端演示（含损坏注入演练）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .catalog import catalog_stats_dict, parse_catalog
from .demo import run_demo
from .errors import ArchiveIndexError
from .generator import GeneratorConfig, generate_catalog
from .index import build_index, load_index, validate_index
from .ledger import AccessLedger
from .pipeline import execute_and_record
from .query import SearchQuery
from .report import export_reports


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _split_csv(value: str | None) -> list[str] | None:
    if value is None:
        return None
    return [part.strip() for part in value.replace("，", ",").split(",") if part.strip()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="archive_index",
        description="公共档案馆开放审核内核：差值分块压缩 + 块级跳跃 + 全量一致性对照",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="生成确定性档案目录")
    gen.add_argument("--out", required=True, help="输出目录文件路径")
    gen.add_argument("--config", help="GeneratorConfig JSON 文件（其余参数覆盖配置）")
    gen.add_argument("--seed", type=int, default=None)
    gen.add_argument("--records", type=int, default=None)
    gen.add_argument("--terms", help="逗号分隔主题词，默认内置 12 词")
    gen.add_argument("--year-min", type=int, default=None)
    gen.add_argument("--year-max", type=int, default=None)
    gen.add_argument("--year-mode", choices=["uniform", "ordered"], default=None)
    gen.add_argument("--id-width", type=int, default=None)
    gen.add_argument("--public-ratio", type=float, default=None, help="公开密级权重比例")

    parse_cmd = sub.add_parser("parse-catalog", help="解析目录并输出统计")
    parse_cmd.add_argument("--catalog", required=True)
    parse_cmd.add_argument("--out", help="统计 JSON 输出路径（默认打印到 stdout）")

    build_cmd = sub.add_parser("build", help="构建索引")
    build_cmd.add_argument("--catalog", required=True)
    build_cmd.add_argument("--index", required=True)
    build_cmd.add_argument("--block-size", type=int, default=32)

    validate_cmd = sub.add_parser("validate-index", help="校验索引双层一致性")
    validate_cmd.add_argument("--index", required=True)
    validate_cmd.add_argument("--deep", action="store_true", help="逐块解压做深度校验")

    search_cmd = sub.add_parser("search", help="执行检索并核对一致性")
    search_cmd.add_argument("--catalog", required=True)
    search_cmd.add_argument("--index", required=True)
    search_cmd.add_argument("--terms", required=True, help="逗号分隔查询主题词")
    search_cmd.add_argument("--year-from", type=int, default=None)
    search_cmd.add_argument("--year-to", type=int, default=None)
    search_cmd.add_argument("--levels", default="public", help="逗号分隔允许密级，默认 public")
    search_cmd.add_argument("--combine", choices=["intersect", "union"], default="intersect")
    search_cmd.add_argument("--doc-from", type=int, default=None)
    search_cmd.add_argument("--doc-to", type=int, default=None)
    search_cmd.add_argument("--query-id", default=None)
    search_cmd.add_argument("--ledger", help="访问账目 JSONL 路径（追加）")
    search_cmd.add_argument("--no-fallback", action="store_true", help="不一致时不回退全量答案")

    report_cmd = sub.add_parser("report", help="导出统计报告")
    report_cmd.add_argument("--ledger", required=True)
    report_cmd.add_argument("--outdir", required=True)

    demo_cmd = sub.add_parser("demo", help="端到端演示与损坏演练")
    demo_cmd.add_argument("--workdir", default="data/demo")
    demo_cmd.add_argument("--seed", type=int, default=20261204)
    demo_cmd.add_argument("--records", type=int, default=12000)
    demo_cmd.add_argument("--block-size", type=int, default=32)

    return parser


def _cmd_generate(args: argparse.Namespace) -> int:
    if args.config:
        config = GeneratorConfig.from_dict(json.loads(Path(args.config).read_text(encoding="utf-8")))
    else:
        config = GeneratorConfig()
    if args.seed is not None:
        config.seed = args.seed
    if args.records is not None:
        config.record_count = args.records
    if args.year_min is not None:
        config.year_min = args.year_min
    if args.year_max is not None:
        config.year_max = args.year_max
    if args.year_mode is not None:
        config.year_mode = args.year_mode
    if args.id_width is not None:
        config.id_width = args.id_width
    if args.terms:
        config.terms = _split_csv(args.terms) or config.terms
    if args.public_ratio is not None:
        weights = dict(config.security_weights)
        total_other = sum(weight for level, weight in weights.items() if level != "public")
        weights["public"] = args.public_ratio
        if args.public_ratio <= 1.0 and total_other > 0:
            scale = (1.0 - args.public_ratio) / total_other
            for level in weights:
                if level != "public":
                    weights[level] = round(weights[level] * scale, 6)
        config.security_weights = weights
    result = generate_catalog(args.out, config)
    _print_json(result.to_dict())
    return 0


def _cmd_parse_catalog(args: argparse.Namespace) -> int:
    catalog = parse_catalog(args.catalog)
    stats = catalog_stats_dict(catalog)
    if args.out:
        Path(args.out).write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"统计已写入 {args.out}")
    else:
        _print_json(
            {
                "source_catalog": stats["source_catalog"],
                "catalog_sha256": stats["catalog_sha256"],
                "valid_record_count": stats["valid_record_count"],
                "invalid_entry_count": stats["invalid_entry_count"],
                "duplicate_replicas": stats["duplicate_replicas"],
                "invalid_reason_counts": stats["invalid_reason_counts"],
                "term_count": stats["term_count"],
                "terms": [
                    {"term": item["term"], "term_frequency": item["term_frequency"], "list_length": item["list_length"]}
                    for item in stats["terms"]
                ],
            }
        )
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    catalog = parse_catalog(args.catalog)
    report = build_index(catalog, args.index, block_size=args.block_size)
    validation = validate_index(load_index(args.index), deep=False)
    _print_json(
        {
            "build": report.to_dict(),
            "validation": validation,
            "catalog_valid_records": len(catalog.valid_records),
            "catalog_invalid_entries": len(catalog.invalid),
            "invalid_reason_counts": catalog.invalid_reason_counts,
        }
    )
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    store = load_index(args.index)
    try:
        result = validate_index(store, deep=args.deep)
    except ArchiveIndexError as exc:
        _print_json({"ok": False, **exc.to_dict()})
        return 2
    finally:
        store.close()
    _print_json(result)
    return 0 if result.get("code") == "OK" or result.get("deep_ok", True) else 2


def _cmd_search(args: argparse.Namespace) -> int:
    catalog = parse_catalog(args.catalog)
    store = load_index(args.index)
    try:
        query = SearchQuery.create(
            _split_csv(args.terms) or [args.terms],
            year_from=args.year_from,
            year_to=args.year_to,
            levels=_split_csv(args.levels),
            combine=args.combine,
            doc_from=args.doc_from,
            doc_to=args.doc_to,
            query_id=args.query_id,
        )
        ledger = AccessLedger(args.ledger) if args.ledger else None
        outcome = execute_and_record(
            catalog,
            store,
            query,
            ledger,
            allow_fallback=not args.no_fallback,
            index_dir=args.index,
        )
    except ArchiveIndexError as exc:
        _print_json({"ok": False, **exc.to_dict()})
        return 2
    finally:
        store.close()

    report = outcome.report
    payload = {
        "ok": True,
        "query_id": query.query_id,
        "terms": list(query.terms),
        "year_window": [query.year_from, query.year_to],
        "levels": list(query.levels),
        "combine": query.combine,
        "jump_window": outcome.jump.jump_window.as_list(),
        "jump_window_source": outcome.jump.jump_window.source,
        "hits": outcome.final_hits,
        "delivered_hit_count": len(outcome.final_hits),
        "jump_hit_count": len(outcome.jump.hits),
        "reference_hit_count": len(outcome.reference.hits),
        "blocks_decompressed": outcome.jump.block_counts()["decompressed_blocks"],
        "blocks_total": outcome.jump.block_counts()["total_blocks"],
        "skipped_blocks": outcome.jump.block_counts()["skipped_blocks"],
        "compressed_bytes_read": outcome.jump.byte_totals()["compressed_bytes_read"],
        "decompressed_raw_bytes": outcome.jump.byte_totals()["decompressed_raw_bytes"],
        "fallback": outcome.fallback,
        "fallback_reason": outcome.fallback_reason,
        "consistency": {
            "status": report.to_dict()["status"],
            "matches": report.matches,
            "category": report.category,
            "diff_count": report.diff_count,
            "first_diff_doc": report.first_diff_doc,
            "diagnoses": [item.to_dict() for item in report.diagnoses],
            "failure_categories": report.failure_categories,
        },
        "ledger_seq": outcome.ledger_entry.get("seq") if outcome.ledger_entry else None,
    }
    _print_json(payload)
    return 0 if report.matches else 3


def _cmd_report(args: argparse.Namespace) -> int:
    paths = export_reports(args.ledger, args.outdir)
    _print_json(paths)
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    result = run_demo(args.workdir, seed=args.seed, record_count=args.records, block_size=args.block_size)
    _print_json(
        {
            "workdir": result["workdir"],
            "reproducible_byte_identical": result["reproducible_byte_identical"],
            "catalog": result["catalog"],
            "index": {k: result["index"][k] for k in ("term_count", "block_count", "comp_total_bytes", "raw_total_bytes")},
            "queries": [
                {"query_id": q["query_id"], "hits": q["hits"], "consistent": q["consistent"], "ratio": q["ratio"]}
                for q in result["queries"]
            ],
            "handcheck_all_match": result["handcheck"]["all_match"],
            "drills_passed": {
                "jump": result["drills"]["jump_corruption"]["passed"],
                "decode": result["drills"]["decode_corruption"]["passed"],
            },
            "summary_md": str(Path(result["workdir"]) / "demo_summary.md"),
            "result_json": str(Path(result["workdir"]) / "demo_result.json"),
            "reports": result["reports"],
        }
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "generate": _cmd_generate,
        "parse-catalog": _cmd_parse_catalog,
        "build": _cmd_build,
        "validate-index": _cmd_validate,
        "search": _cmd_search,
        "report": _cmd_report,
        "demo": _cmd_demo,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
