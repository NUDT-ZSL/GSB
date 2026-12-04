#!/usr/bin/env python3
"""验收独立复核脚本（仅用 Python 标准库，不导入 archive_index）。

用法：python3 scripts/acceptance_check.py [data/demo]

对演示工作目录逐项核对验收三件事：
1. 以最朴素的全量目录扫描重算每个查询的命中文档集合，与账目里的跳跃结果
   / 交付结果逐条比对；
2. 用 index/block_accounting.csv 的块边界与最大文档号，按
   ``max < lo => 跳过`` / ``min > hi => 跳过`` 手算跳块范围，与账目记录的
   解压块清单、跳过块范围逐块比对；
3. 混块密级不串：交付命中的每条记录密级必须属于查询允许密级。
损坏演练条目（query_id 以 DRILL 开头）预期不一致，核对其根因类别与回退标记。
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

SECURITY_ALIASES = {
    "公开": "public", "public": "public", "open": "public",
    "内部": "internal", "internal": "internal",
    "秘密": "secret", "secret": "secret",
    "机密": "confidential", "confidential": "confidential",
    "绝密": "top_secret", "top_secret": "top_secret", "topsecret": "top_secret",
}


def load_catalog(path: Path):
    records = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        archive_no, terms_raw, year_raw, level_raw = line.split("|")
        if not archive_no.isdigit():
            continue
        terms = {part.strip() for part in terms_raw.replace("，", ",").replace("；", ",").split(",") if part.strip()}
        records[int(archive_no)] = {
            "terms": terms,
            "year": int(year_raw),
            "level": SECURITY_ALIASES[level_raw.strip()],
        }
    return records


def naive_scan(records, entry):
    terms = set(entry["terms"])
    yf, yt = entry["year_window"]
    levels = set(entry["levels"])
    df, dt = entry["doc_window"]
    combine = entry["combine"]
    hits = []
    for doc_id, rec in sorted(records.items()):
        if yf is not None and rec["year"] < yf:
            continue
        if yt is not None and rec["year"] > yt:
            continue
        if rec["level"] not in levels:
            continue
        if df is not None and doc_id < df:
            continue
        if dt is not None and doc_id > dt:
            continue
        present = [term in rec["terms"] for term in terms]
        term_ok = all(present) if combine == "intersect" else any(present)
        if term_ok:
            hits.append(doc_id)
    return hits


def resolve_window(records, entry):
    df, dt = entry["doc_window"]
    if df is not None or dt is not None:
        return df, dt, "explicit"
    yf, yt = entry["year_window"]
    lo = hi = None
    for doc_id, rec in records.items():
        if yf is not None and rec["year"] < yf:
            continue
        if yt is not None and rec["year"] > yt:
            continue
        lo = doc_id if lo is None else min(lo, doc_id)
        hi = doc_id if hi is None else max(hi, doc_id)
    return lo, hi, "year_envelope"


def load_csv_blocks(csv_path: Path):
    by_term = {}
    with csv_path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            by_term.setdefault(row["term"], []).append(row)
    for blocks in by_term.values():
        blocks.sort(key=lambda row: int(row["block_index"]))
        offsets = [int(row["offset"]) for row in blocks]
        comps = [int(row["comp_bytes"]) for row in blocks]
        expected = []
        cursor = 0
        for comp in comps:
            expected.append(cursor)
            cursor += comp
        assert offsets == expected, "CSV 偏移与压缩长度前缀和不一致"
    return by_term


def main() -> int:
    work = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data/demo")
    catalog_path = work / "catalog" / "archive_catalog.txt"
    ledger_path = work / "ledger" / "access_ledger.jsonl"
    csv_path = work / "index" / "block_accounting.csv"

    records = load_catalog(catalog_path)
    csv_blocks = load_csv_blocks(csv_path)
    entries = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    failures = []
    checked_queries = 0
    checked_terms = 0

    for entry in entries:
        qid = entry["query_id"]
        expected_hits = naive_scan(records, entry)

        if qid.startswith("DRILL"):
            consistency = entry["consistency"]
            if not entry["fallback"]:
                failures.append(f"{qid}: 损坏演练应标记 fallback=true")
            expected_category = "jump_range_error" if "JUMP" in qid else "decode_error"
            if consistency["category"] != expected_category:
                failures.append(f"{qid}: 根因类别 {consistency['category']} != {expected_category}")
            if consistency["matches"] is not False:
                failures.append(f"{qid}: 损坏演练应报告不一致")
            print(f"[DRILL] {qid}: category={consistency['category']} fallback={entry['fallback']} "
                  f"first_diff={consistency['first_diff_doc']} -> 符合预期")
            continue

        checked_queries += 1
        jump_hits = entry["jump_hit_doc_ids"]
        delivered = entry["delivered_hit_doc_ids"]
        if jump_hits != expected_hits:
            failures.append(f"{qid}: 跳跃结果 {len(jump_hits)} 条 != 朴素扫描 {len(expected_hits)} 条")
        if delivered != expected_hits:
            failures.append(f"{qid}: 交付结果与朴素扫描不一致")
        if entry["consistency"]["matches"] is not True:
            failures.append(f"{qid}: 账目一致性结论应为一致")

        # 密级不串：交付命中逐条核对。
        allowed = set(entry["levels"])
        for doc_id in delivered:
            if records[doc_id]["level"] not in allowed:
                failures.append(f"{qid}: 文档 {doc_id} 密级 {records[doc_id]['level']} 不在 {allowed}")

        # 跳块范围手算核对（按主题词）。
        lo, hi, source = resolve_window(records, entry)
        read_by_term = {}
        for block in entry["blocks_read"]:
            read_by_term.setdefault(block["term"], []).append(block)
        skipped_by_term = {}
        for block in entry["skipped_blocks"]:
            skipped_by_term.setdefault(block["term"], []).append(block)

        for term in entry["terms"]:
            checked_terms += 1
            rows = csv_blocks.get(term, [])
            expected_candidates, expected_skipped = [], []
            for row in rows:
                doc_min, doc_max = int(row["doc_min"]), int(row["doc_max"])
                reason = None
                if lo is not None and doc_max < lo:
                    reason = "before_window"
                elif hi is not None and doc_min > hi:
                    reason = "after_window"
                if reason is None:
                    expected_candidates.append(row["block_id"])
                else:
                    expected_skipped.append((row["block_id"], reason))
            actual_candidates = [b["block_id"] for b in read_by_term.get(term, [])]
            actual_skipped = [(b["block_id"], b["reason"]) for b in skipped_by_term.get(term, [])]
            if actual_candidates != expected_candidates:
                failures.append(
                    f"{qid}/{term}: 候选块不符 手算={expected_candidates} 账目={actual_candidates}"
                )
            if actual_skipped != expected_skipped:
                failures.append(
                    f"{qid}/{term}: 跳过块不符 手算={expected_skipped} 账目={actual_skipped}"
                )

        # 字节核算汇总对齐。
        ledger_comp = sum(b["comp_bytes"] for b in entry["blocks_read"])
        ledger_raw = sum(b["raw_bytes"] for b in entry["blocks_read"])
        if ledger_comp != entry["compressed_bytes_read"]:
            failures.append(f"{qid}: 压缩字节汇总不符")
        if ledger_raw != entry["decompressed_raw_bytes"]:
            failures.append(f"{qid}: 解压字节汇总不符")
        print(
            f"[OK] {qid}: 命中 {len(delivered)}，窗口 {[lo, hi]}({source})，"
            f"解压块 {entry['block_counts']['decompressed_blocks']}/{entry['block_counts']['total_blocks']}，"
            f"跳过 {entry['skipped_block_count']}，压缩 {entry['compressed_bytes_read']}B"
        )

    print("-" * 72)
    print(f"严格核对查询 {checked_queries} 个、查询×主题词 {checked_terms} 项、演练条目 2 个")
    if failures:
        print("验收失败：")
        for item in failures:
            print("  -", item)
        return 1
    print("验收通过：全量扫描逐条一致、跳块范围手算一致、混块密级未串、字节核算对齐。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
