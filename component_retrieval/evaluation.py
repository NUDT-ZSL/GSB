"""Offline relevance evaluation: hit rate, NDCG, sources and failure classes."""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from .service import ROUTE_NAMES, RetrievalService


def load_queries(path: str | Path) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        payload = payload.get("queries", [])
    if not isinstance(payload, list):
        raise ValueError("query file must contain a list or a {'queries': [...]} object")
    return payload


def dcg_at_k(
    ranked_ids: Iterable[str], relevance: dict[str, int], k: int
) -> float:
    total = 0.0
    for index, component_id in enumerate(list(ranked_ids)[:k]):
        grade = max(0, int(relevance.get(component_id, 0)))
        total += (2**grade - 1) / math.log2(index + 2)
    return total


def ndcg_at_k(
    ranked_ids: Iterable[str], relevance: dict[str, int], k: int
) -> float:
    ideal_grades = sorted(
        [max(0, int(grade)) for grade in relevance.values()], reverse=True
    )[:k]
    ideal = sum(
        (2**grade - 1) / math.log2(index + 2)
        for index, grade in enumerate(ideal_grades)
    )
    if ideal <= 0:
        return 0.0
    return min(1.0, dcg_at_k(ranked_ids, relevance, k) / ideal)


def evaluate(
    service: RetrievalService,
    queries: list[dict[str, Any]],
    enabled_routes: Iterable[str] = ROUTE_NAMES,
    k: int = 10,
) -> dict[str, Any]:
    routes = tuple(enabled_routes)
    evaluation_queries = [_prepare_query(query, k) for query in queries]
    batch = service.search_batch(evaluation_queries, enabled_routes=routes)
    per_query = []
    evaluated_count = 0
    hit_count = 0
    ndcg_sum = 0.0
    reciprocal_rank_sum = 0.0
    route_topk_counts: Counter[str] = Counter()
    route_recall_counts: Counter[str] = Counter()
    failure_counts: Counter[str] = Counter()

    for query, response in zip(evaluation_queries, batch["results"]):
        relevance = _normalise_relevance(query.get("relevance", {}))
        query_id = str(query.get("query_id") or query.get("id") or "")
        if not response.get("ok"):
            reason = "INPUT_ERROR"
            failure_counts[reason] += 1
            per_query.append(
                {
                    "query_id": query_id,
                    "status": "error",
                    "error": response.get("error"),
                    "hit": False,
                    "ndcg": 0.0,
                    "reciprocal_rank": 0.0,
                    "failure_reason": reason,
                    "recall_source_distribution": _empty_source_distribution(
                        routes, len(relevance)
                    ),
                }
            )
            continue

        result_ids = [item["component_id"] for item in response["results"]]
        top_grades = [relevance.get(component_id, 0) for component_id in result_ids[:k]]
        hit = any(grade > 0 for grade in top_grades)
        ndcg = ndcg_at_k(result_ids, relevance, k)
        reciprocal_rank = 0.0
        for index, component_id in enumerate(result_ids[:k], start=1):
            if relevance.get(component_id, 0) > 0:
                reciprocal_rank = 1.0 / index
                break
        evaluated_count += 1
        if hit:
            hit_count += 1
        ndcg_sum += ndcg
        reciprocal_rank_sum += reciprocal_rank

        merged_ids = {
            item["component_id"]
            for item in response["recall"]["merged_candidates"]
        }
        source_distribution = _source_distribution(
            response, result_ids[:k], routes
        )
        for route in routes:
            route_recall_counts[route] += source_distribution[route][
                "recalled_candidate_count"
            ]
            route_topk_counts[route] += source_distribution[route]["topk_count"]

        failure_reason, failure_detail = _classify_failure(
            response=response,
            result_ids=result_ids[:k],
            top_grades=top_grades,
            relevance=relevance,
            merged_ids=merged_ids,
        )
        if failure_reason:
            failure_counts[failure_reason] += 1
        per_query.append(
            {
                "query_id": query_id,
                "status": "ok",
                "query_type": response["query"]["query_type"],
                "fallback_path": response["ranking"]["fallback_path"],
                "hit": hit,
                "ndcg": round(ndcg, 6),
                "reciprocal_rank": round(reciprocal_rank, 6),
                "top1_relevance": top_grades[0] if top_grades else 0,
                "failure_reason": failure_reason,
                "failure_detail": failure_detail,
                "top_results": [
                    {
                        "rank": rank,
                        "component_id": item["component_id"],
                        "score": item["score"],
                        "relevance_grade": relevance.get(item["component_id"], 0),
                        "sources": item["evidence"]["participating_routes"],
                        "score_decomposition": (
                            item["score_decomposition"] if rank == 1 else None
                        ),
                    }
                    for rank, item in enumerate(response["results"][:k], start=1)
                ],
                "recall_source_distribution": source_distribution,
            }
        )

    evaluated = evaluated_count or 1
    return {
        "route_flags": sorted(routes),
        "evaluation_k": k,
        "input_query_count": len(queries),
        "evaluated_query_count": evaluated_count,
        "error_query_count": len(queries) - evaluated_count,
        "top_k_hit_rate": round(hit_count / evaluated, 6) if evaluated_count else 0.0,
        "mean_ndcg": round(ndcg_sum / evaluated, 6) if evaluated_count else 0.0,
        "mean_reciprocal_rank": (
            round(reciprocal_rank_sum / evaluated, 6) if evaluated_count else 0.0
        ),
        "route_aggregate": {
            route: {
                "recalled_candidates_sum": route_recall_counts[route],
                "topk_participation_sum": route_topk_counts[route],
            }
            for route in routes
        },
        "failure_reason_counts": dict(sorted(failure_counts.items())),
        "per_query": per_query,
    }


def evaluate_comparison(
    service: RetrievalService,
    queries: list[dict[str, Any]],
    k: int = 10,
) -> dict[str, Any]:
    fusion = evaluate(service, queries, enabled_routes=ROUTE_NAMES, k=k)
    text_only = evaluate(service, queries, enabled_routes=("text",), k=k)
    fusion_rows = {row["query_id"]: row for row in fusion["per_query"]}
    text_rows = {row["query_id"]: row for row in text_only["per_query"]}
    per_query_comparison = []
    for query in queries:
        query_id = str(query.get("query_id") or query.get("id") or "")
        fusion_row = fusion_rows.get(query_id, {})
        text_row = text_rows.get(query_id, {})
        per_query_comparison.append(
            {
                "query_id": query_id,
                "fusion_hit": fusion_row.get("hit", False),
                "text_only_hit": text_row.get("hit", False),
                "fusion_ndcg": fusion_row.get("ndcg", 0.0),
                "text_only_ndcg": text_row.get("ndcg", 0.0),
                "fusion_failure_reason": fusion_row.get("failure_reason"),
                "text_only_failure_reason": text_row.get("failure_reason"),
            }
        )
    return {
        "comparison": "three_route_fusion_vs_text_only",
        "evaluation_k": k,
        "fusion": fusion,
        "text_only": text_only,
        "delta": {
            "top_k_hit_rate": round(
                fusion["top_k_hit_rate"] - text_only["top_k_hit_rate"], 6
            ),
            "mean_ndcg": round(fusion["mean_ndcg"] - text_only["mean_ndcg"], 6),
            "mean_reciprocal_rank": round(
                fusion["mean_reciprocal_rank"]
                - text_only["mean_reciprocal_rank"],
                6,
            ),
        },
        "per_query_comparison": per_query_comparison,
    }


def summary_markdown(report: dict[str, Any], ingestion_errors: list[dict[str, Any]]) -> str:
    fusion = report["fusion"]
    text_only = report["text_only"]
    lines = [
        "# 组件检索离线评价报告",
        "",
        "## 汇总",
        "",
        "| 模式 | Top-k 命中率 | Mean NDCG | MRR | 有效查询 | 错误查询 |",
        "|---|---:|---:|---:|---:|---:|",
        (
            f"| 三路融合 | {fusion['top_k_hit_rate']:.4f} | "
            f"{fusion['mean_ndcg']:.4f} | {fusion['mean_reciprocal_rank']:.4f} | "
            f"{fusion['evaluated_query_count']} | {fusion['error_query_count']} |"
        ),
        (
            f"| 仅文本 | {text_only['top_k_hit_rate']:.4f} | "
            f"{text_only['mean_ndcg']:.4f} | {text_only['mean_reciprocal_rank']:.4f} | "
            f"{text_only['evaluated_query_count']} | {text_only['error_query_count']} |"
        ),
        "",
        (
            f"融合相较文本单路：命中率 {report['delta']['top_k_hit_rate']:+.4f}，"
            f"NDCG {report['delta']['mean_ndcg']:+.4f}，"
            f"MRR {report['delta']['mean_reciprocal_rank']:+.4f}。"
        ),
        "",
        "## 逐条查询",
        "",
        "| 查询 | 融合命中 | 文本命中 | 融合 NDCG | 文本 NDCG | 融合失败分类 | 文本失败分类 |",
        "|---|---|---:|---:|---:|---|---|",
    ]
    for row in report["per_query_comparison"]:
        lines.append(
            f"| {row['query_id']} | {row['fusion_hit']} | {row['text_only_hit']} | "
            f"{row['fusion_ndcg']:.4f} | {row['text_only_ndcg']:.4f} | "
            f"{row['fusion_failure_reason'] or '-'} | "
            f"{row['text_only_failure_reason'] or '-'} |"
        )
    lines.extend(
        [
            "",
            "## 组件装载错误",
            "",
            "| 行号/组件 | 错误码 | 原因 |",
            "|---|---|---|",
        ]
    )
    if ingestion_errors:
        for error in ingestion_errors:
            details = error.get("details", {})
            lines.append(
                f"| {details.get('line', '-')} / {details.get('component_id', '-')} | "
                f"{error['code']} | {details.get('reason', error['message'])} |"
            )
    else:
        lines.append("| - | - | 无 |")
    lines.extend(
        [
            "",
            "## 错误查询",
            "",
            "| 查询 | 错误码 | 原因 |",
            "|---|---|---|",
        ]
    )
    error_rows = [
        row
        for row in fusion["per_query"]
        if row.get("status") == "error"
    ]
    if error_rows:
        for row in error_rows:
            error = row.get("error") or {}
            lines.append(
                f"| {row['query_id']} | {error.get('code')} | "
                f"{error.get('details', {}).get('reason', error.get('message', '-'))} |"
            )
    else:
        lines.append("| - | - | 无 |")
    return "\n".join(lines) + "\n"


def _prepare_query(query: dict[str, Any], k: int) -> dict[str, Any]:
    prepared = dict(query)
    top_k = prepared.get("top_k", k)
    if isinstance(top_k, int) and not isinstance(top_k, bool):
        prepared["top_k"] = max(k, top_k)
    elif "top_k" not in prepared:
        prepared["top_k"] = k
    return prepared


def _normalise_relevance(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    relevance = {}
    for component_id, grade in raw.items():
        try:
            relevance[str(component_id)] = max(0, int(grade))
        except (TypeError, ValueError):
            continue
    return relevance


def _source_distribution(
    response: dict[str, Any], top_ids: list[str], routes: Iterable[str]
) -> dict[str, Any]:
    route_names = tuple(routes)
    sources_by_id = {
        item["component_id"]: item["sources"]
        for item in response["recall"]["merged_candidates"]
    }
    result_sources = {
        item["component_id"]: item["evidence"]["participating_routes"]
        for item in response["results"]
    }
    distribution = {}
    total_top = len(top_ids) or 1
    for route in route_names:
        recalled = sum(1 for sources in sources_by_id.values() if route in sources)
        top_count = sum(
            1
            for component_id in top_ids
            if route in result_sources.get(component_id, [])
        )
        distribution[route] = {
            "recalled_candidate_count": recalled,
            "recalled_candidate_share": round(
                recalled / max(len(sources_by_id), 1), 6
            ),
            "topk_count": top_count,
            "topk_share": round(top_count / total_top, 6),
            "enabled": response["recall"]["per_route"][route]["enabled"],
        }
    return distribution


def _empty_source_distribution(
    routes: Iterable[str], relevant_count: int
) -> dict[str, Any]:
    del relevant_count
    return {
        route: {
            "recalled_candidate_count": 0,
            "recalled_candidate_share": 0.0,
            "topk_count": 0,
            "topk_share": 0.0,
            "enabled": False,
        }
        for route in routes
    }


def _classify_failure(
    response: dict[str, Any],
    result_ids: list[str],
    top_grades: list[int],
    relevance: dict[str, int],
    merged_ids: set[str],
) -> tuple[str | None, dict[str, Any]]:
    relevant_ids = {
        component_id for component_id, grade in relevance.items() if grade > 0
    }
    if not relevant_ids:
        return None, {"reason": "query_has_no_positive_relevance_labels"}
    if not result_ids:
        return "NO_RESULTS", {"relevant_count": len(relevant_ids)}
    hit = any(grade > 0 for grade in top_grades)
    if not hit:
        relevant_in_candidates = sorted(relevant_ids & merged_ids)
        if not relevant_in_candidates:
            return "RECALL_MISS", {
                "relevant_count": len(relevant_ids),
                "reason": "no positively graded component entered the merged candidate set",
            }
        fallback = response["ranking"]["fallback_path"]
        if fallback == "degraded_conflict_text_authoritative":
            return "DEGRADED_CONFLICT_MISS", {
                "relevant_in_candidates": relevant_in_candidates,
            }
        if fallback == "degraded_vision_explicitly_disabled":
            return "DEGRADED_VISION_OFF_MISS", {
                "relevant_in_candidates": relevant_in_candidates,
            }
        return "RERANK_MISS", {
            "relevant_in_candidates": relevant_in_candidates,
            "reason": "relevant candidates fetched but ranked outside top-k",
        }
    if top_grades and top_grades[0] == 0:
        return "TOP1_MISS", {
            "reason": "top-k contains relevant items but rank 1 is irrelevant"
        }
    return None, {}
