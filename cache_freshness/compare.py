"""缓存运行结果与全回源基准的逐篇比对。

比对粒度：

- 文献号集合（``doc_set``）：基准与实际候选的 doc_id 集合差异；
- 排序位置（``order``）：集合相同但有序序列不同，给出每篇文献的位置对照；
- 融合分（``score``）：位置与集合都一致时校验分数漂移（容差 1e-9）。

报告首个不一致查询的缓存键与具体差异字段，并按语种对汇总
命中数、回源数、失效条目数、淘汰条目数与不一致查询数。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

SCORE_TOL = 1e-9


def load_run_result(path: str | Path) -> Dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _position_map(doc_ids: Sequence[str]) -> Dict[str, int]:
    return {doc_id: index for index, doc_id in enumerate(doc_ids)}


def compare_records(
    baseline: Dict[str, Any], actual: Dict[str, Any]
) -> Dict[str, Any]:
    base_by_id: Dict[str, Dict[str, Any]] = {
        str(r.get("query_id")): r for r in baseline.get("records", [])
    }
    actual_records = actual.get("records", [])

    mismatches: List[Dict[str, Any]] = []
    per_pair: Dict[str, Dict[str, Any]] = {}

    # 事件导致的失效/淘汰按语种对汇总（来自实际运行的事件与淘汰明细）。
    invalidated_by_pair: Dict[str, int] = {}
    for event in actual.get("events_applied", []):
        for item in event.get("invalidated", []):
            pair = item.get("pair", "?")
            invalidated_by_pair[pair] = invalidated_by_pair.get(pair, 0) + 1
    evicted_by_pair: Dict[str, int] = {}
    for item in actual.get("evictions", []):
        pair = item.get("pair", "?")
        evicted_by_pair[pair] = evicted_by_pair.get(pair, 0) + 1

    def pair_bucket(pair: str) -> Dict[str, Any]:
        if pair not in per_pair:
            per_pair[pair] = {
                "pair": pair,
                "queries": 0,
                "hit_count": 0,
                "source_count": 0,
                "invalidated_entries": invalidated_by_pair.get(pair, 0),
                "evicted_entries": evicted_by_pair.get(pair, 0),
                "mismatch_query_count": 0,
            }
        return per_pair[pair]

    for record in actual_records:
        query_id = str(record.get("query_id", ""))
        pair = str(record.get("pair", "?"))
        bucket = pair_bucket(pair)
        bucket["queries"] += 1
        if record.get("decision") == "hit":
            bucket["hit_count"] += 1
        elif record.get("decision") == "source":
            bucket["source_count"] += 1

        base = base_by_id.get(query_id)
        if base is None:
            mismatch = {
                "query_id": query_id,
                "cache_key": record.get("cache_key"),
                "pair": pair,
                "queried_at": record.get("queried_at"),
                "fields": ["missing_baseline"],
                "details": {"message": "基准结果中缺少该查询"},
            }
            mismatches.append(mismatch)
            bucket["mismatch_query_count"] += 1
            continue

        base_ids = [str(c.get("doc_id")) for c in base.get("candidates", [])]
        actual_ids = [str(c.get("doc_id")) for c in record.get("candidates", [])]
        fields: List[str] = []
        details: Dict[str, Any] = {}

        base_set, actual_set = set(base_ids), set(actual_ids)
        if base_set != actual_set:
            fields.append("doc_set")
            details["doc_set"] = {
                "missing_from_actual": sorted(base_set - actual_set),
                "extra_in_actual": sorted(actual_set - base_set),
                "baseline_ids": base_ids,
                "actual_ids": actual_ids,
            }

        if base_ids != actual_ids and "doc_set" not in fields:
            fields.append("order")
            base_pos = _position_map(base_ids)
            actual_pos = _position_map(actual_ids)
            position_diffs = []
            for doc_id in sorted(base_set | actual_set):
                bp, ap = base_pos.get(doc_id), actual_pos.get(doc_id)
                if bp != ap:
                    position_diffs.append({
                        "doc_id": doc_id,
                        "baseline_position": bp,
                        "actual_position": ap,
                    })
            details["order"] = {
                "baseline_ids": base_ids,
                "actual_ids": actual_ids,
                "position_diffs": position_diffs,
            }
        elif base_ids != actual_ids:
            details["order_note"] = "集合不同导致序列不同，详见 doc_set"

        score_diffs = []
        base_scores = {
            str(c.get("doc_id")): float(c.get("fused_score", 0.0))
            for c in base.get("candidates", [])
        }
        actual_scores = {
            str(c.get("doc_id")): float(c.get("fused_score", 0.0))
            for c in record.get("candidates", [])
        }
        for doc_id in sorted(base_set & actual_set):
            if abs(base_scores[doc_id] - actual_scores[doc_id]) > SCORE_TOL:
                score_diffs.append({
                    "doc_id": doc_id,
                    "baseline_score": base_scores[doc_id],
                    "actual_score": actual_scores[doc_id],
                })
        if score_diffs:
            fields.append("score")
            details["score"] = score_diffs

        if fields:
            mismatch = {
                "query_id": query_id,
                "cache_key": record.get("cache_key"),
                "baseline_cache_key": base.get("cache_key"),
                "pair": pair,
                "queried_at": record.get("queried_at"),
                "index_version": record.get("index_version"),
                "baseline_index_version": base.get("index_version"),
                "decision": record.get("decision"),
                "source_reason": record.get("source_reason"),
                "fields": fields,
                "details": details,
            }
            mismatches.append(mismatch)
            bucket["mismatch_query_count"] += 1

    # 基准中存在但实际运行缺失的查询（理论上不应发生）。
    actual_ids = {str(r.get("query_id")) for r in actual_records}
    for query_id, base in base_by_id.items():
        if query_id not in actual_ids:
            mismatches.append({
                "query_id": query_id,
                "cache_key": base.get("cache_key"),
                "pair": base.get("pair"),
                "fields": ["missing_actual"],
                "details": {"message": "实际运行结果中缺少该查询"},
            })

    pair_summary = [per_pair[key] for key in sorted(per_pair)]
    first_mismatch = mismatches[0] if mismatches else None
    report = {
        "baseline_run_id": baseline.get("run_id"),
        "actual_run_id": actual.get("run_id"),
        "baseline_mode": baseline.get("mode"),
        "actual_mode": actual.get("mode"),
        "total_queries": len(actual_records),
        "baseline_queries": len(baseline.get("records", [])),
        "mismatch_queries": len(mismatches),
        "first_mismatch": first_mismatch,
        "mismatches": mismatches,
        "per_pair": pair_summary,
        "passed": len(mismatches) == 0,
    }
    return report


def compare_files(baseline_path: str | Path, actual_path: str | Path) -> Dict[str, Any]:
    return compare_records(load_run_result(baseline_path), load_run_result(actual_path))


def write_report(report: Dict[str, Any], output_path: str | Path) -> None:
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def format_console_summary(report: Dict[str, Any]) -> str:
    lines = []
    status = "PASS（全部查询与基准一致）" if report["passed"] else "FAIL（存在不一致）"
    lines.append(
        f"比对完成：{report['total_queries']} 条查询，"
        f"不一致 {report['mismatch_queries']} 条 -> {status}"
    )
    if report["first_mismatch"]:
        first = report["first_mismatch"]
        lines.append(
            f"首个不一致：query={first['query_id']} key={first['cache_key']} "
            f"fields={','.join(first['fields'])}"
        )
    lines.append("按语种对汇总：")
    lines.append(
        f"  {'pair':<10} {'queries':>7} {'hits':>5} {'sources':>8} "
        f"{'invalid':>8} {'evicted':>7} {'mismatch':>9}"
    )
    for row in report["per_pair"]:
        lines.append(
            f"  {row['pair']:<10} {row['queries']:>7} {row['hit_count']:>5} "
            f"{row['source_count']:>8} {row['invalidated_entries']:>8} "
            f"{row['evicted_entries']:>7} {row['mismatch_query_count']:>9}"
        )
    return "\n".join(lines)
