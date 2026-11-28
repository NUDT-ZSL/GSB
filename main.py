#!/usr/bin/env python3
"""列式存储与查询内核入口（仅 Python 标准库）。

子命令：
  build      生成流水 -> 分区切块 -> 编码 -> 跳过索引，并落盘
  query      复用（或即时构建）布局，执行确定性查询集
  benchmark  编码档位 × 索引粒度对比与全量基准一致性验收
  verify     校验持久化清单、编码字节与索引条目
  inspect    输出列块切分、编码统计与索引条目
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

from kernel.benchmark import build_layout, run_benchmark
from kernel.config import layout_fingerprint, load_config
from kernel.errors import (
    AllBlocksExcluded,
    KernelError,
    ERR_MANIFEST_CORRUPT,
    ERR_STORE_NOT_FOUND,
)
from kernel.generator import generate_queries, generate_records
from kernel.model import COLUMN_ORDER
from kernel.query import (
    _needed_columns,
    execute_indexed_query,
    full_scan_baseline,
    validate_predicates,
)
from kernel.skipindex import verify_index_against_blocks
from kernel.store import (
    hydrate_encoded_blocks,
    load_store,
    manifest_public_view,
    save_store,
)
from kernel.tablet import describe_block, partition_records, summarize_blocks


def emit(payload: dict[str, Any], path: str | None = None) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False)
    if path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    print(text)


def _prepare(cfg: dict[str, Any]) -> tuple[list[dict[str, Optional[int]]], list]:
    records = generate_records(cfg)
    blocks = partition_records(records, cfg)
    return records, blocks


def _load_or_build(cfg: dict[str, Any], profile: str, granularity: int) -> dict[str, Any]:
    store_dir = cfg["storage"]["dir"]
    try:
        manifest, data_blob = load_store(store_dir, cfg)
        if manifest["profile"] == profile and int(manifest["granularity"]) == granularity:
            _, blocks = _prepare(cfg)
            return {
                "reused": True,
                "manifest": manifest,
                "blocks": blocks,
                "encoded_blocks": hydrate_encoded_blocks(manifest, data_blob),
                "index_entries": manifest["skip_index"],
            }
    except KernelError as exc:
        if exc.code != ERR_STORE_NOT_FOUND:
            raise

    _, blocks = _prepare(cfg)
    layout = build_layout(blocks, cfg, profile, granularity)
    save_store(
        store_dir,
        cfg,
        profile,
        granularity,
        blocks,
        layout["encoded_blocks"],
        layout["index_entries"],
        layout["encoding_summary"],
    )
    return {
        "reused": False,
        "manifest": None,
        "blocks": blocks,
        "encoded_blocks": layout["encoded_blocks"],
        "index_entries": layout["index_entries"],
    }


def cmd_build(args: argparse.Namespace, cfg: dict[str, Any]) -> dict[str, Any]:
    records, blocks = _prepare(cfg)
    profile = args.profile or cfg["encoding"]["active_profile"]
    granularity = args.granularity or cfg["skip_index"]["granularity"]
    layout = build_layout(blocks, cfg, profile, granularity)
    saved = save_store(
        cfg["storage"]["dir"],
        cfg,
        profile,
        granularity,
        blocks,
        layout["encoded_blocks"],
        layout["index_entries"],
        layout["encoding_summary"],
    )
    verify_index_against_blocks(layout["index_entries"], blocks, cfg)
    return {
        "status": "built",
        "record_count": len(records),
        "profile": profile,
        "granularity": granularity,
        "fingerprint": layout_fingerprint(cfg, profile, granularity),
        "block_overview": summarize_blocks(blocks),
        "encoding_summary": layout["encoding_summary"],
        "index_entry_count": len(layout["index_entries"]),
        "persistence": saved,
    }


def cmd_query(args: argparse.Namespace, cfg: dict[str, Any]) -> dict[str, Any]:
    records, blocks = _prepare(cfg)
    profile = args.profile or cfg["encoding"]["active_profile"]
    granularity = args.granularity or cfg["skip_index"]["granularity"]
    loaded = _load_or_build(cfg, profile, granularity)
    encoded_blocks = loaded["encoded_blocks"]
    index_entries = loaded["index_entries"]
    query_sets = generate_queries(cfg, records)

    reports: list[dict[str, Any]] = []
    invalid_reports: list[dict[str, Any]] = []
    for query in query_sets["valid"]:
        predicates = validate_predicates(query["predicates"], cfg)
        baseline = full_scan_baseline(records, predicates)
        try:
            outcome = execute_indexed_query(
                blocks, encoded_blocks, index_entries, predicates
            )
            keys = [(row["accept_time_ms"], row["txn_id"]) for row in outcome["rows"]]
            baseline_keys = [(row["accept_time_ms"], row["txn_id"]) for row in baseline]
            reports.append({
                "query_id": query["query_id"],
                "status": "ok",
                "reused_store": loaded["reused"],
                "consistent_with_baseline": keys == baseline_keys,
                "baseline_row_count": len(baseline),
                "pruning": outcome["pruning"],
                "needed_columns": outcome["needed_columns"],
                "pruned_columns": outcome["pruned_columns"],
                "scanned_rows": outcome["scanned_rows"],
                "decoded_bytes_total": outcome["decoded_bytes_total"],
                "block_decode_reports": outcome["block_decode_reports"],
                "row_count": outcome["row_count"],
                "rows_preview": outcome["rows"][: cfg["query"]["max_rows_in_output"]],
            })
        except AllBlocksExcluded as exc:
            reports.append({
                "query_id": query["query_id"],
                "status": "all_blocks_excluded",
                "error": exc.to_dict(),
                "reused_store": loaded["reused"],
                "consistent_with_baseline": not baseline,
                "baseline_row_count": len(baseline),
                "pruning": {
                    "excluded_block_ids": [block.block_id for block in blocks],
                    "exclusion_hits": exc.exclusions,
                    "candidate_block_ids": [],
                    "scanned_block_count": 0,
                },
                "needed_columns": _needed_columns(predicates),
                "pruned_columns": [
                    column for column in COLUMN_ORDER
                    if column not in _needed_columns(predicates)
                ],
                "scanned_rows": 0,
                "decoded_bytes_total": 0,
                "row_count": 0,
                "rows_preview": [],
            })

    for query in query_sets["invalid"]:
        try:
            validate_predicates(query["predicates"], cfg)
            invalid_reports.append({
                "query_id": query["query_id"],
                "status": "unexpected_valid",
            })
        except KernelError as exc:
            invalid_reports.append({
                "query_id": query["query_id"],
                "status": "rejected",
                "error": exc.to_dict(),
            })

    return {
        "status": "queried",
        "reused_store": loaded["reused"],
        "profile": profile,
        "granularity": granularity,
        "valid_query_reports": reports,
        "invalid_query_reports": invalid_reports,
        "all_consistent": all(item["consistent_with_baseline"] for item in reports),
    }


def cmd_benchmark(args: argparse.Namespace, cfg: dict[str, Any]) -> dict[str, Any]:
    records, blocks = _prepare(cfg)
    queries = generate_queries(cfg, records)["valid"]
    persist_profile = args.profile or cfg["encoding"]["active_profile"]
    persist_granularity = args.granularity or cfg["skip_index"]["granularity"]
    report = run_benchmark(
        records,
        blocks,
        cfg,
        queries,
        persist_profile=persist_profile,
        persist_granularity=persist_granularity,
    )
    report["status"] = "benchmarked"
    return report


def cmd_verify(args: argparse.Namespace, cfg: dict[str, Any]) -> dict[str, Any]:
    manifest, data_blob = load_store(cfg["storage"]["dir"], cfg)
    _, blocks = _prepare(cfg)
    encoded_blocks = hydrate_encoded_blocks(manifest, data_blob)
    verify_index_against_blocks(
        manifest["skip_index"], blocks, cfg, int(manifest["granularity"])
    )

    roundtrip_ok = []
    for block, encoded in zip(blocks, encoded_blocks):
        from kernel.codecs import decode
        for column, values in block.columns.items():
            decoded = decode(encoded[column]["blob"], block.row_count)
            if decoded != values:
                raise KernelError(
                    ERR_MANIFEST_CORRUPT,
                    f"{block.block_id}.{column} 编解码往返结果不一致",
                )
        roundtrip_ok.append(block.block_id)
    return {
        "status": "verified",
        "fingerprint": manifest["fingerprint"],
        "profile": manifest["profile"],
        "granularity": manifest["granularity"],
        "verified_blocks": roundtrip_ok,
        "verified_index_entries": len(manifest["skip_index"]),
        "manifest": manifest_public_view(manifest) if args.verbose else None,
    }


def cmd_inspect(args: argparse.Namespace, cfg: dict[str, Any]) -> dict[str, Any]:
    _, blocks = _prepare(cfg)
    profile = args.profile or cfg["encoding"]["active_profile"]
    granularity = args.granularity or cfg["skip_index"]["granularity"]
    layout = build_layout(blocks, cfg, profile, granularity)
    block_views = []
    for block, encoded in zip(blocks, layout["encoded_blocks"]):
        view = describe_block(block)
        view["encoding"] = {
            column: {
                key: value
                for key, value in item.items()
                if key != "blob"
            }
            for column, item in encoded.items()
        }
        block_views.append(view)
    return {
        "status": "inspected",
        "profile": profile,
        "granularity": granularity,
        "block_overview": summarize_blocks(blocks),
        "blocks": block_views,
        "skip_index_entries": layout["index_entries"],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="本地列式存储与查询内核")
    parser.add_argument("--config", default="config.json", help="配置文件路径")
    parser.add_argument("--out", help="JSON 报告同时写入的文件路径")
    sub = parser.add_subparsers(dest="command", required=True)

    build_p = sub.add_parser("build", help="构建并持久化列块与索引")
    build_p.add_argument("--profile")
    build_p.add_argument("--granularity", type=int)

    query_p = sub.add_parser("query", help="执行确定性查询集")
    query_p.add_argument("--profile")
    query_p.add_argument("--granularity", type=int)

    bench_p = sub.add_parser("benchmark", help="多参数组合对比与一致性验收")
    bench_p.add_argument("--profile")
    bench_p.add_argument("--granularity", type=int)

    verify_p = sub.add_parser("verify", help="校验持久化产物与索引")
    verify_p.add_argument("--verbose", action="store_true")

    inspect_p = sub.add_parser("inspect", help="输出切分、编码与索引明细")
    inspect_p.add_argument("--profile")
    inspect_p.add_argument("--granularity", type=int)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "build": cmd_build,
        "query": cmd_query,
        "benchmark": cmd_benchmark,
        "verify": cmd_verify,
        "inspect": cmd_inspect,
    }
    try:
        cfg = load_config(args.config)
        payload = handlers[args.command](args, cfg)
        emit(payload, args.out)
        return 0
    except KernelError as exc:
        emit({"status": "error", **exc.to_dict()}, args.out)
        return 2
    except Exception as exc:  # pragma: no cover - 防御性兜底
        emit({
            "status": "error",
            "code": "E9999_UNEXPECTED",
            "message": "未预期的内核异常",
            "detail": repr(exc),
        }, args.out)
        return 3


if __name__ == "__main__":
    sys.exit(main())
