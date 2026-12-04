"""检索统计报告导出（业务要求 8）。

从访问账目 JSONL 重新汇总：
- 按查询报告：命中条数、解压块占比、压缩后总字节、与全量扫描差异条数、
  失败案例的密级 / 年份边界类别、回退与一致性结论；
- 按主题词报告：跨查询聚合解压块占比、压缩字节、词项过滤命中、差异条数
  与失败分类。

输出 ``query_report.json`` / ``query_report.md`` / ``term_summary.csv`` /
``term_summary.md`` 四个本地文件。
"""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .ledger import read_ledger

QUERY_JSON_NAME = "query_report.json"
QUERY_MD_NAME = "query_report.md"
TERM_CSV_NAME = "term_summary.csv"
TERM_MD_NAME = "term_summary.md"


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 6) if denominator else 0.0


def query_report_rows(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for entry in entries:
        counts = entry.get("block_counts", {})
        consistency = entry.get("consistency", {})
        failure = consistency.get("failure_categories", {})
        rows.append(
            {
                "seq": entry.get("seq"),
                "recorded_at": entry.get("recorded_at"),
                "query_id": entry.get("query_id"),
                "terms": entry.get("terms", []),
                "year_window": entry.get("year_window", [None, None]),
                "levels": entry.get("levels", []),
                "combine": entry.get("combine"),
                "jump_window": entry.get("jump_window", [None, None]),
                "jump_window_source": entry.get("jump_window_source"),
                "delivered_hit_count": entry.get("delivered_hit_count", entry.get("hit_count", 0)),
                "jump_hit_count": entry.get("jump_hit_count", entry.get("hit_count", 0)),
                "reference_hit_count": entry.get("reference_hit_count"),
                "decompressed_blocks": counts.get("decompressed_blocks", 0),
                "total_blocks": counts.get("total_blocks", 0),
                "decompressed_block_ratio": counts.get(
                    "ratio",
                    _ratio(counts.get("decompressed_blocks", 0), counts.get("total_blocks", 0)),
                ),
                "skipped_blocks": entry.get("skipped_block_count", counts.get("skipped_blocks", 0)),
                "compressed_bytes_read": entry.get("compressed_bytes_read", 0),
                "decompressed_raw_bytes": entry.get("decompressed_raw_bytes", 0),
                "diff_count": consistency.get("diff_count", 0),
                "consistency_status": consistency.get("status", "unknown"),
                "consistency_category": consistency.get("category"),
                "first_diff_doc": consistency.get("first_diff_doc"),
                "fallback": entry.get("fallback", False),
                "fallback_reason": entry.get("fallback_reason"),
                "failure_by_security": failure.get("by_security", {}),
                "failure_by_year_boundary": failure.get("by_year_boundary", {}),
            }
        )
    return rows


def term_summary_rows(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    accumulators: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "query_count": 0,
            "total_block_slots": 0,
            "decompressed_blocks": 0,
            "skipped_blocks": 0,
            "compressed_bytes_total": 0,
            "decompressed_raw_bytes_total": 0,
            "term_filtered_hits_sum": 0,
            "diff_count": 0,
            "diagnosis_categories": Counter(),
            "failure_by_security": Counter(),
            "failure_by_year_boundary": Counter(),
        }
    )
    for entry in entries:
        diagnoses = {
            diagnosis.get("term"): diagnosis
            for diagnosis in entry.get("consistency", {}).get("diagnoses", [])
        }
        for term, outcome in entry.get("term_outcomes", {}).items():
            acc = accumulators[term]
            acc["query_count"] += 1
            acc["total_block_slots"] += int(outcome.get("total_blocks", 0))
            acc["decompressed_blocks"] += int(outcome.get("decompressed_blocks", 0))
            acc["skipped_blocks"] += int(outcome.get("skipped_blocks", 0))
            acc["compressed_bytes_total"] += int(outcome.get("comp_bytes_read", 0))
            acc["decompressed_raw_bytes_total"] += int(outcome.get("decompressed_raw_bytes", 0))
            acc["term_filtered_hits_sum"] += int(outcome.get("filtered_hit_count", 0))
            diagnosis = diagnoses.get(term)
            if diagnosis:
                acc["diff_count"] += int(diagnosis.get("diff_count", 0))
                acc["diagnosis_categories"][diagnosis.get("category", "unknown")] += 1
                for level, count in diagnosis.get("failure_categories", {}).get("by_security", {}).items():
                    acc["failure_by_security"][level] += int(count)
                for boundary, count in diagnosis.get("failure_categories", {}).get("by_year_boundary", {}).items():
                    acc["failure_by_year_boundary"][boundary] += int(count)

    rows: list[dict[str, Any]] = []
    for term in sorted(accumulators):
        acc = accumulators[term]
        rows.append(
            {
                "term": term,
                "query_count": acc["query_count"],
                "total_block_slots": acc["total_block_slots"],
                "decompressed_blocks": acc["decompressed_blocks"],
                "skipped_blocks": acc["skipped_blocks"],
                "decompressed_block_ratio": _ratio(acc["decompressed_blocks"], acc["total_block_slots"]),
                "compressed_bytes_total": acc["compressed_bytes_total"],
                "decompressed_raw_bytes_total": acc["decompressed_raw_bytes_total"],
                "term_filtered_hits_sum": acc["term_filtered_hits_sum"],
                "consistency_diff_count": acc["diff_count"],
                "diagnosis_categories": dict(sorted(acc["diagnosis_categories"].items())),
                "failure_by_security": dict(sorted(acc["failure_by_security"].items())),
                "failure_by_year_boundary": dict(sorted(acc["failure_by_year_boundary"].items())),
            }
        )
    return rows


def render_query_markdown(rows: list[dict[str, Any]]) -> str:
    lines = ["# 按查询检索统计报告", "", "| 查询 | 主题词 | 年份窗口 | 密级 | 合并 | 交付命中 | 跳跃/参考 | 解压块/总块 | 解压占比 | 压缩字节 | 跳过块 | 差异 | 一致性 | 回退 |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for row in rows:
        years = f"{row['year_window'][0]}~{row['year_window'][1]}"
        terms = ",".join(row["terms"])
        status = "一致" if row["consistency_status"] == "consistent" else f"不一致({row['consistency_category']})"
        fallback = f"是:{row['fallback_reason']}" if row["fallback"] else "否"
        lines.append(
            f"| {row['query_id']} | {terms} | {years} | {','.join(row['levels'])} | {row['combine']} "
            f"| {row['delivered_hit_count']} | {row['jump_hit_count']}/{row['reference_hit_count']} "
            f"| {row['decompressed_blocks']}/{row['total_blocks']} | {row['decompressed_block_ratio']:.2%} "
            f"| {row['compressed_bytes_read']} | {row['skipped_blocks']} | {row['diff_count']} "
            f"| {status} | {fallback} |"
        )
    lines.append("")
    lines.append("## 失败案例分类（差异文档）")
    for row in rows:
        if row["diff_count"]:
            lines.append(
                f"- `{row['query_id']}` 差异 {row['diff_count']} 条，首差文档 `{row['first_diff_doc']}`；"
                f"密级分布 {row['failure_by_security']}；年份边界分布 {row['failure_by_year_boundary']}"
            )
    if not any(row["diff_count"] for row in rows):
        lines.append("- 全部查询与全量扫描逐条一致，无失败案例分类。")
    lines.append("")
    return "\n".join(lines)


def render_term_markdown(rows: list[dict[str, Any]]) -> str:
    lines = [
        "# 按主题词汇总检索统计报告",
        "",
        "| 主题词 | 查询次数 | 解压块/总块 | 解压占比 | 跳过块 | 压缩字节 | 词项过滤命中合计 | 差异条数 | 诊断类别 | 失败密级 | 年份边界 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row['term']} | {row['query_count']} | {row['decompressed_blocks']}/{row['total_block_slots']} "
            f"| {row['decompressed_block_ratio']:.2%} | {row['skipped_blocks']} "
            f"| {row['compressed_bytes_total']} | {row['term_filtered_hits_sum']} "
            f"| {row['consistency_diff_count']} | {row['diagnosis_categories']} "
            f"| {row['failure_by_security']} | {row['failure_by_year_boundary']} |"
        )
    lines.append("")
    return "\n".join(lines)


def export_reports(ledger_path: str | Path, out_dir: str | Path) -> dict[str, str]:
    """从账目文件导出全部报告，返回产物路径字典。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    entries = read_ledger(ledger_path)
    query_rows = query_report_rows(entries)
    term_rows = term_summary_rows(entries)
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    query_json = out / QUERY_JSON_NAME
    query_json.write_text(
        json.dumps(
            {"generated_at": generated_at, "ledger": str(Path(ledger_path)), "entry_count": len(entries), "queries": query_rows},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (out / QUERY_MD_NAME).write_text(render_query_markdown(query_rows), encoding="utf-8")

    csv_path = out / TERM_CSV_NAME
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "term",
                "query_count",
                "total_block_slots",
                "decompressed_blocks",
                "skipped_blocks",
                "decompressed_block_ratio",
                "compressed_bytes_total",
                "decompressed_raw_bytes_total",
                "term_filtered_hits_sum",
                "consistency_diff_count",
                "diagnosis_categories",
                "failure_by_security",
                "failure_by_year_boundary",
            ]
        )
        for row in term_rows:
            writer.writerow(
                [
                    row["term"],
                    row["query_count"],
                    row["total_block_slots"],
                    row["decompressed_blocks"],
                    row["skipped_blocks"],
                    row["decompressed_block_ratio"],
                    row["compressed_bytes_total"],
                    row["decompressed_raw_bytes_total"],
                    row["term_filtered_hits_sum"],
                    row["consistency_diff_count"],
                    json.dumps(row["diagnosis_categories"], ensure_ascii=False),
                    json.dumps(row["failure_by_security"], ensure_ascii=False),
                    json.dumps(row["failure_by_year_boundary"], ensure_ascii=False),
                ]
            )
    (out / TERM_MD_NAME).write_text(render_term_markdown(term_rows), encoding="utf-8")

    return {
        "query_report_json": str(query_json),
        "query_report_md": str(out / QUERY_MD_NAME),
        "term_summary_csv": str(csv_path),
        "term_summary_md": str(out / TERM_MD_NAME),
        "entry_count": len(entries),
        "term_count": len(term_rows),
    }


def load_query_report(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
