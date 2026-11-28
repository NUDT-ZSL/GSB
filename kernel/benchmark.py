"""多编码档位与索引粒度的对比运行和一致性验收。"""

from __future__ import annotations

from typing import Any, Optional

from .errors import AllBlocksExcluded
from .model import COLUMN_ORDER
from .query import (
    _needed_columns,
    build_encoded_blocks,
    execute_indexed_query,
    full_scan_baseline,
    validate_predicates,
)
from .skipindex import build_skip_index, verify_index_against_blocks
from .stats import summarize_encoding
from .store import save_store
from .tablet import describe_block, summarize_blocks


def build_layout(
    blocks: list, cfg: dict[str, Any], profile: str, granularity: int
) -> dict[str, Any]:
    profile_rules = cfg["encoding"]["profiles"][profile]
    encoded_blocks = build_encoded_blocks(blocks, profile_rules)
    index_entries = build_skip_index(blocks, cfg, granularity)
    summaries = [summarize_encoding(encoded) for encoded in encoded_blocks]
    raw_total = sum(item["raw_bytes_total"] for item in summaries)
    enc_total = sum(item["encoded_bytes_total"] for item in summaries)
    return {
        "profile": profile,
        "granularity": granularity,
        "encoded_blocks": encoded_blocks,
        "index_entries": index_entries,
        "encoding_summary": {
            "raw_bytes_total": raw_total,
            "encoded_bytes_total": enc_total,
            "overall_ratio": round(enc_total / raw_total, 6) if raw_total else 0.0,
            "per_block": summaries,
        },
    }


def _baseline_metrics(
    records: list[dict[str, Optional[int]]], predicates: list[dict[str, Any]]
) -> dict[str, Any]:
    baseline_rows = full_scan_baseline(records, predicates)
    full_raw_bytes = len(records) * 8 * len(records[0]) if records else 0
    return {
        "rows": baseline_rows,
        "scanned_blocks": "all",
        "scanned_rows": len(records),
        "decoded_bytes": full_raw_bytes,
        "result_keys": [
            (row["accept_time_ms"], row["txn_id"]) for row in baseline_rows
        ],
    }


def run_query_suite(
    records: list[dict[str, Optional[int]]],
    blocks: list,
    cfg: dict[str, Any],
    queries: list[dict[str, Any]],
    profile: str,
    granularity: int,
) -> dict[str, Any]:
    layout = build_layout(blocks, cfg, profile, granularity)
    query_reports: list[dict[str, Any]] = []
    all_consistent = True
    for query in queries:
        predicates = validate_predicates(query["predicates"], cfg)
        baseline = _baseline_metrics(records, predicates)
        report: dict[str, Any] = {
            "query_id": query["query_id"],
            "baseline_row_count": len(baseline["rows"]),
        }
        try:
            outcome = execute_indexed_query(
                blocks,
                layout["encoded_blocks"],
                layout["index_entries"],
                predicates,
            )
            result_keys = [
                (row["accept_time_ms"], row["txn_id"]) for row in outcome["rows"]
            ]
            consistent = result_keys == baseline["result_keys"]
            report.update({
                "status": "ok",
                "consistent_with_baseline": consistent,
                "scanned_block_count": outcome["pruning"]["scanned_block_count"],
                "excluded_block_count": len(outcome["pruning"]["excluded_block_ids"]),
                "index_entry_count": outcome["pruning"]["index_entry_count"],
                "scanned_rows": outcome["scanned_rows"],
                "decoded_bytes": outcome["decoded_bytes_total"],
                "row_count": outcome["row_count"],
                "pruned_columns": outcome["pruned_columns"],
                "exclusion_hits": outcome["pruning"]["exclusion_hits"],
                "rows_preview": outcome["rows"][: cfg["query"]["max_rows_in_output"]],
            })
        except AllBlocksExcluded as exc:
            consistent = not baseline["rows"]
            report.update({
                "status": "all_blocks_excluded",
                "error": exc.to_dict(),
                "consistent_with_baseline": consistent,
                "scanned_block_count": 0,
                "excluded_block_count": len(blocks),
                "index_entry_count": len(layout["index_entries"]),
                "scanned_rows": 0,
                "decoded_bytes": 0,
                "row_count": 0,
                "pruned_columns": [
                    column for column in COLUMN_ORDER if column not in _needed_columns(predicates)
                ],
                "exclusion_hits": exc.exclusions,
                "rows_preview": [],
            })
        all_consistent = all_consistent and report["consistent_with_baseline"]
        query_reports.append(report)

    total_decoded = sum(item["decoded_bytes"] for item in query_reports)
    total_scanned_blocks = sum(item["scanned_block_count"] for item in query_reports)
    return {
        "profile": profile,
        "granularity": granularity,
        "all_results_consistent": all_consistent,
        "aggregate_decoded_bytes": total_decoded,
        "aggregate_scanned_blocks": total_scanned_blocks,
        "encoding_summary": layout["encoding_summary"],
        "queries": query_reports,
        "_layout": layout,
    }


def run_benchmark(
    records: list[dict[str, Optional[int]]],
    blocks: list,
    cfg: dict[str, Any],
    queries: list[dict[str, Any]],
    persist_profile: str | None = None,
    persist_granularity: int | None = None,
) -> dict[str, Any]:
    combos: list[dict[str, Any]] = []
    saved: dict[str, Any] | None = None
    for profile in cfg["benchmark"]["profiles"]:
        for granularity in cfg["benchmark"]["granularities"]:
            suite = run_query_suite(
                records, blocks, cfg, queries, profile, int(granularity)
            )
            layout = suite.pop("_layout")
            combos.append(suite)
            if profile == persist_profile and int(granularity) == int(persist_granularity):
                saved = save_store(
                    cfg["storage"]["dir"],
                    cfg,
                    profile,
                    int(granularity),
                    blocks,
                    layout["encoded_blocks"],
                    layout["index_entries"],
                    layout["encoding_summary"],
                )
                verify_index_against_blocks(
                    layout["index_entries"], blocks, cfg, int(granularity)
                )

    ranked = sorted(
        combos,
        key=lambda item: (item["aggregate_decoded_bytes"], item["aggregate_scanned_blocks"]),
    )
    return {
        "block_overview": summarize_blocks(blocks),
        "block_layout": [describe_block(block) for block in blocks],
        "combo_count": len(combos),
        "combos": combos,
        "ranking": [
            {
                "profile": item["profile"],
                "granularity": item["granularity"],
                "aggregate_decoded_bytes": item["aggregate_decoded_bytes"],
                "aggregate_scanned_blocks": item["aggregate_scanned_blocks"],
                "all_results_consistent": item["all_results_consistent"],
            }
            for item in ranked
        ],
        "persisted": saved,
    }
