"""端到端演示与验收演练（可被 CLI ``demo`` 与 tests 调用）。

在 ``workdir`` 下产出全套本地工件：

    catalog/archive_catalog.txt        固定种子生成的目录
    samples/catalog_invalid_sample.txt 含各类无效行的小样例
    index/                             正式压缩索引 + 跳跃表 + 核算 CSV
    corrupt_jump_index/               跳跃表损坏副本（E_INDEX / 跳块错误演练）
    corrupt_decode_index/              压缩字节损坏副本（E_DECODE / 解码错误演练）
    ledger/access_ledger.jsonl        全部检索访问账目
    reports/                           按查询 / 按主题词报告
    jump_handcheck.md                  用 block_accounting.csv 手算核对跳块范围
    demo_summary.md / demo_result.json
"""

from __future__ import annotations

import csv
import json
import platform
import shutil
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from .catalog import catalog_stats_dict, parse_catalog
from .consistency import CATEGORY_DECODE, CATEGORY_JUMP_RANGE
from .errors import IndexCorruptionError
from .generator import GeneratorConfig, generate_catalog, generate_catalog_text
from .index import build_index, copy_index, load_index, validate_index
from .ledger import AccessLedger
from .model import SECURITY_ORDER
from .pipeline import PipelineOutcome, execute_and_record
from .query import SearchQuery, resolve_jump_window, skip_reason
from .report import export_reports

DIRTY_SAMPLE = """# archive-catalog/1
# seed: demo-dirty-sample
# fields: archive_id|terms|open_year|security
100001|经济,合同|2018|公开
100002|人事|2015|内部
|财务|2019|公开
100003|财务|1899|秘密
100004|基建|2020|绝密
100005|司法|2021|未知密级
100006|教育|2010|公开
100006|教育,医疗|2011|公开
not-an-id|医疗|2012|公开
100007|交通|2101|内部
"""


def build_demo_queries() -> list[SearchQuery]:
    return [
        SearchQuery.create(
            ["经济", "合同"], year_from=2000, year_to=2010, levels=["public"],
            combine="intersect", query_id="Q01-经济合同-年份窗口",
        ),
        SearchQuery.create(
            ["人事"], year_from=2015, year_to=2024, levels=["public", "internal"],
            combine="intersect", query_id="Q02-人事-近年公开内部",
        ),
        SearchQuery.create(
            ["基建", "交通"], year_from=1990, year_to=2005, levels=["public"],
            combine="union", query_id="Q03-基建交通-早年并集",
        ),
        SearchQuery.create(
            ["医疗"], doc_from=6000, doc_to=9000, year_from=1985, year_to=2024,
            levels=["public"], query_id="Q04-医疗-档案号区间跳跃",
        ),
        SearchQuery.create(
            ["教育", "民生", "司法"], year_from=2005, year_to=2015, levels=["public"],
            combine="intersect", query_id="Q05-教育民生司法-三词交集",
        ),
        SearchQuery.create(
            ["能源", "财务"], year_from=1985, year_to=2024, levels=list(SECURITY_ORDER),
            combine="union", query_id="Q06-能源财务-全密级并集",
        ),
    ]


def hand_check_jump_ranges(
    catalog: Any,
    outcomes: list[PipelineOutcome],
    accounting_csv: str | Path,
) -> list[dict[str, Any]]:
    """用落盘的 block_accounting.csv（压缩层核算表）独立重算跳块范围并对账。"""
    rows_by_term: dict[str, list[dict[str, str]]] = defaultdict(list)
    with Path(accounting_csv).open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            rows_by_term[row["term"]].append(row)

    checks: list[dict[str, Any]] = []
    for outcome in outcomes:
        query = outcome.query
        window = resolve_jump_window(query, catalog)
        for term in query.terms:
            csv_rows = sorted(rows_by_term.get(term, []), key=lambda row: int(row["block_index"]))
            expected_candidates: list[str] = []
            expected_skipped: list[list[Any]] = []
            for row in csv_rows:
                doc_min, doc_max = int(row["doc_min"]), int(row["doc_max"])
                reason = skip_reason(doc_min, doc_max, window)
                if reason is None:
                    expected_candidates.append(row["block_id"])
                else:
                    expected_skipped.append([row["block_id"], reason, doc_min, doc_max])
            actual = outcome.jump.per_term.get(term)
            actual_candidates = [block.block_id for block in actual.candidate_blocks] if actual else []
            actual_skipped = (
                [[block.block_id, block.reason, block.doc_min, block.doc_max] for block in actual.skipped_blocks]
                if actual
                else []
            )
            checks.append(
                {
                    "query_id": query.query_id,
                    "term": term,
                    "window": window.as_list(),
                    "window_source": window.source,
                    "expected_candidate_blocks": expected_candidates,
                    "actual_candidate_blocks": actual_candidates,
                    "expected_skipped_blocks": expected_skipped,
                    "actual_skipped_blocks": actual_skipped,
                    "match": expected_candidates == actual_candidates and expected_skipped == actual_skipped,
                }
            )
    return checks


def _drill_jump_corruption(work: Path, catalog: Any, ledger: AccessLedger) -> dict[str, Any]:
    """副本中篡改跳跃表 max 文档号，验证 E_INDEX 与 jump_range_error 定位。"""
    src_index = work / "index"
    corrupt_dir = copy_index(src_index, work / "corrupt_jump_index")
    store = load_index(corrupt_dir)
    term = "经济"
    term_index = store.terms[term]
    target = term_index.jumps[len(term_index.jumps) // 2]
    jump_path = corrupt_dir / store.manifest["terms"][[t["term"] for t in store.manifest["terms"]].index(term)]["jump_table"]
    jump_doc = json.loads(jump_path.read_text(encoding="utf-8"))
    for block in jump_doc["blocks"]:
        if block["block_index"] == target.block_index:
            block["doc_max"] = 0
    jump_path.write_text(json.dumps(jump_doc, ensure_ascii=False, indent=2), encoding="utf-8")

    e_index_code = None
    try:
        validate_index(load_index(corrupt_dir))
    except IndexCorruptionError as exc:
        e_index_code = exc.code

    store_corrupt = load_index(corrupt_dir)
    query = SearchQuery.create(
        [term],
        doc_from=target.doc_min,
        doc_to=target.doc_max,
        year_from=1985,
        year_to=2024,
        levels=list(SECURITY_ORDER),
        query_id="DRILL-JUMP-跳跃表max篡改",
    )
    outcome = execute_and_record(catalog, store_corrupt, query, ledger, index_dir=corrupt_dir)
    diagnosis = outcome.report.diagnoses[0]
    store_corrupt.close()
    return {
        "name": "jump_table_max_tamper",
        "index_dir": str(corrupt_dir),
        "term": term,
        "block_index": target.block_index,
        "block_id": target.block_id,
        "true_block_range": [target.doc_min, target.doc_max],
        "e_index_code": e_index_code,
        "consistency_status": outcome.report.to_dict()["status"],
        "category": outcome.report.category,
        "first_diff_doc": outcome.report.first_diff_doc,
        "diagnosis_block": diagnosis.block_index,
        "diagnosis_category": diagnosis.category,
        "fallback": outcome.fallback,
        "jump_hit_count": len(outcome.jump.hits),
        "reference_hit_count": len(outcome.reference.hits),
        "ledger_seq": outcome.ledger_entry["seq"],
        "passed": e_index_code == "E_INDEX"
        and outcome.report.category == CATEGORY_JUMP_RANGE
        and diagnosis.block_index == target.block_index
        and outcome.fallback,
    }


def _drill_decode_corruption(work: Path, catalog: Any, ledger: AccessLedger) -> dict[str, Any]:
    """副本中翻转压缩帧字节，验证 E_DECODE 与 decode_error 定位。"""
    corrupt_dir = copy_index(work / "index", work / "corrupt_decode_index")
    store = load_index(corrupt_dir)
    term = "医疗"
    term_index = store.terms[term]
    frame = term_index.frames[2] if len(term_index.frames) > 2 else term_index.frames[0]
    blob_path = store.blob_path(term_index)
    data = bytearray(blob_path.read_bytes())
    corrupt_pos = frame.offset + min(1, frame.comp_bytes - 1)
    data[corrupt_pos] ^= 0xFF
    blob_path.write_bytes(bytes(data))

    deep = validate_index(load_index(corrupt_dir), deep=True)
    decode_code = deep["code"]

    store_corrupt = load_index(corrupt_dir)
    query = SearchQuery.create(
        [term],
        doc_from=frame.doc_min,
        doc_to=frame.doc_max,
        year_from=1985,
        year_to=2024,
        levels=list(SECURITY_ORDER),
        query_id="DRILL-DECODE-压缩字节翻转",
    )
    outcome = execute_and_record(catalog, store_corrupt, query, ledger, index_dir=corrupt_dir)
    diagnosis = outcome.report.diagnoses[0]
    store_corrupt.close()
    return {
        "name": "compressed_frame_byte_flip",
        "index_dir": str(corrupt_dir),
        "term": term,
        "block_index": frame.block_index,
        "block_id": frame.block_id,
        "true_block_range": [frame.doc_min, frame.doc_max],
        "corrupt_byte_position": corrupt_pos,
        "deep_check_code": decode_code,
        "consistency_status": outcome.report.to_dict()["status"],
        "category": outcome.report.category,
        "first_diff_doc": outcome.report.first_diff_doc,
        "diagnosis_block": diagnosis.block_index,
        "diagnosis_category": diagnosis.category,
        "fallback": outcome.fallback,
        "jump_hit_count": len(outcome.jump.hits),
        "reference_hit_count": len(outcome.reference.hits),
        "ledger_seq": outcome.ledger_entry["seq"],
        "passed": decode_code == "E_DECODE"
        and outcome.report.category == CATEGORY_DECODE
        and diagnosis.block_index == frame.block_index
        and outcome.fallback,
    }


def _write_handcheck_md(path: Path, checks: list[dict[str, Any]]) -> None:
    lines = [
        "# 跳块范围手算核对",
        "",
        "独立依据：`block_accounting.csv` 中每块 `doc_min/doc_max/offset` 与查询解析出的",
        "跳跃窗口，按 `max < lo => before_window`、`min > hi => after_window` 手工规则重算，",
        "再与检索引擎实际产出的候选块 / 跳过块逐条比对。",
        "",
        "| 查询 | 主题词 | 跳跃窗口 | 来源 | 候选块数(手算/实际) | 跳过块数(手算/实际) | 结论 |",
        "|---|---|---|---|---|---|---|",
    ]
    for check in checks:
        lines.append(
            f"| {check['query_id']} | {check['term']} | {check['window']} | {check['window_source']} "
            f"| {len(check['expected_candidate_blocks'])}/{len(check['actual_candidate_blocks'])} "
            f"| {len(check['expected_skipped_blocks'])}/{len(check['actual_skipped_blocks'])} "
            f"| {'一致' if check['match'] else '不一致'} |"
        )
    lines.append("")
    lines.append("## 逐条块范围明细（前 3 个核对项）")
    for check in checks[:3]:
        lines.append(f"### {check['query_id']} / {check['term']}")
        lines.append(f"- 窗口：{check['window']}（{check['window_source']}）")
        lines.append(f"- 手算候选块：{check['expected_candidate_blocks']}")
        lines.append(f"- 实际候选块：{check['actual_candidate_blocks']}")
        lines.append(f"- 手算跳过块：{[[item[0], item[1]] for item in check['expected_skipped_blocks']]}")
        lines.append(f"- 实际跳过块：{[[item[0], item[1]] for item in check['actual_skipped_blocks']]}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def run_demo(
    workdir: str | Path = "data/demo",
    *,
    seed: int = 20261204,
    record_count: int = 12000,
    block_size: int = 32,
) -> dict[str, Any]:
    work = Path(workdir)
    catalog_dir = work / "catalog"
    sample_dir = work / "samples"
    index_dir = work / "index"
    ledger_path = work / "ledger" / "access_ledger.jsonl"
    report_dir = work / "reports"
    for directory in (catalog_dir, sample_dir, work / "ledger", report_dir):
        directory.mkdir(parents=True, exist_ok=True)

    # 1. 生成可复现目录，并立即二次生成验证逐字节一致。
    config = GeneratorConfig(
        seed=seed,
        record_count=record_count,
        id_width=6,
        year_min=1985,
        year_max=2024,
        year_mode="ordered",
    )
    catalog_path = catalog_dir / "archive_catalog.txt"
    generation = generate_catalog(catalog_path, config)
    regenerated = generate_catalog_text(config).encode("utf-8")
    reproducible = regenerated == catalog_path.read_bytes()

    # 2. 解析正式目录 + 无效样本。
    catalog = parse_catalog(catalog_path)
    catalog_stats = catalog_stats_dict(catalog)
    statistics_path = catalog_dir / "term_statistics.json"
    statistics_path.write_text(
        json.dumps(catalog_stats, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    dirty_path = sample_dir / "catalog_invalid_sample.txt"
    dirty_path.write_text(DIRTY_SAMPLE, encoding="utf-8")
    dirty_catalog = parse_catalog(dirty_path)
    dirty_stats = catalog_stats_dict(dirty_catalog)

    # 3. 构建索引并深度校验。
    build_report = build_index(catalog, index_dir, block_size=block_size)
    store = load_index(index_dir)
    deep_validation = validate_index(store, deep=True)
    if not deep_validation.get("deep_ok"):
        raise RuntimeError(f"正式索引深度校验失败: {deep_validation['decode_failures']}")

    # 4. 查询电池 + 账目（演示工作目录可重复运行：重置演示账目，避免条目累积）。
    if ledger_path.exists():
        ledger_path.unlink()
    ledger = AccessLedger(ledger_path)
    outcomes: list[PipelineOutcome] = []
    for query in build_demo_queries():
        outcome = execute_and_record(catalog, store, query, ledger, index_dir=index_dir)
        outcomes.append(outcome)
        if not outcome.report.matches:
            raise RuntimeError(
                f"演示查询 {query.query_id} 与全量扫描不一致: {outcome.report.category} "
                f"first_diff={outcome.report.first_diff_doc}"
            )

    # 5. 手算核对跳块范围（依据 CSV 核算表）。
    handchecks = hand_check_jump_ranges(catalog, outcomes, build_report.accounting_csv)
    handcheck_ok = all(check["match"] for check in handchecks)
    handcheck_md = work / "jump_handcheck.md"
    _write_handcheck_md(handcheck_md, handchecks)
    if not handcheck_ok:
        raise RuntimeError("跳块范围手算核对存在不一致")

    # 6. 损坏注入演练（在副本上）。
    drill_jump = _drill_jump_corruption(work, catalog, ledger)
    drill_decode = _drill_decode_corruption(work, catalog, ledger)
    if not drill_jump["passed"]:
        raise RuntimeError(f"跳跃损坏演练未通过: {drill_jump}")
    if not drill_decode["passed"]:
        raise RuntimeError(f"解码损坏演练未通过: {drill_decode}")
    store.close()

    # 7. 导出报告（含演练账目）。
    report_paths = export_reports(ledger_path, report_dir)

    query_rows = [
        {
            "query_id": outcome.query.query_id,
            "terms": list(outcome.query.terms),
            "year_window": [outcome.query.year_from, outcome.query.year_to],
            "levels": list(outcome.query.levels),
            "combine": outcome.query.combine,
            "hits": len(outcome.final_hits),
            "jump_hits": len(outcome.jump.hits),
            "reference_hits": len(outcome.reference.hits),
            "blocks_decompressed": outcome.jump.block_counts()["decompressed_blocks"],
            "blocks_total": outcome.jump.block_counts()["total_blocks"],
            "ratio": outcome.jump.block_counts()["ratio"],
            "compressed_bytes": outcome.jump.byte_totals()["compressed_bytes_read"],
            "skipped_blocks": outcome.jump.block_counts()["skipped_blocks"],
            "consistent": outcome.report.matches,
        }
        for outcome in outcomes
    ]

    result = {
        "workdir": str(work),
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "numpy": np.__version__,
        },
        "generation": generation.to_dict(),
        "reproducible_byte_identical": reproducible,
        "catalog": {
            "valid_records": len(catalog.valid_records),
            "invalid_entries": len(catalog.invalid),
            "terms": len(catalog.postings),
            "invalid_reason_counts": catalog.invalid_reason_counts,
            "term_statistics_json": str(statistics_path),
        },
        "dirty_sample": {
            "path": str(dirty_path),
            "valid_records": len(dirty_catalog.valid_records),
            "invalid_entries": len(dirty_catalog.invalid),
            "invalid_reason_counts": dirty_catalog.invalid_reason_counts,
            "invalid_lines": [
                {
                    "line_no": entry["line_no"],
                    "archive_no": entry["archive_no"],
                    "terms": entry["terms"],
                    "reasons": entry["reasons"],
                }
                for entry in dirty_stats["invalid_entries"]
            ],
        },
        "index": build_report.to_dict() | {"deep_validation_code": deep_validation["code"], "block_size": block_size},
        "queries": query_rows,
        "handcheck": {"total": len(handchecks), "all_match": handcheck_ok, "report": str(handcheck_md)},
        "drills": {"jump_corruption": drill_jump, "decode_corruption": drill_decode},
        "reports": report_paths,
        "ledger": str(ledger_path),
    }
    (work / "demo_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_summary_md(work / "demo_summary.md", result)
    return result


def _write_summary_md(path: Path, result: dict[str, Any]) -> None:
    gen = result["generation"]
    cat = result["catalog"]
    dirty = result["dirty_sample"]
    index = result["index"]
    dirty_detail = "; ".join(
        f"第{item['line_no']}行(档案号={item['archive_no']})->{','.join(item['reasons'])}"
        for item in dirty["invalid_lines"]
    )
    lines = [
        "# 档案开放审核内核 —— 端到端演示报告",
        "",
        f"- 运行环境：Python {result['environment']['python']} / NumPy {result['environment']['numpy']} / {result['environment']['platform']}",
        f"- 工作目录：`{result['workdir']}`",
        f"- 目录文件：`{gen['path']}`（{gen['byte_size']} 字节，sha256 `{gen['sha256'][:16]}…`）",
        f"- 种子 {gen['seed']}，记录数 {gen['record_count']}；重复生成逐字节相同：**{result['reproducible_byte_identical']}**",
        "",
        "## 1. 目录解析（要求 1）",
        f"- 正式目录：合法记录 {cat['valid_records']} 条，无效 {cat['invalid_entries']} 条，主题词 {cat['terms']} 个；无效原因 {cat['invalid_reason_counts']}",
        f"- 无效小样例 `{dirty['path']}`：合法 {dirty['valid_records']}，无效 {dirty['invalid_entries']}，原因计数 {dirty['invalid_reason_counts']}",
        f"- 无效行裁决明细：{dirty_detail}",
        f"- 词项文档号序列/频次/列表长度完整输出：`{cat['term_statistics_json']}`",
        "",
        "## 2. 压缩索引与字节核算（要求 2、3）",
        f"- 主题词 {index['term_count']} 个，压缩块 {index['block_count']} 个，块长 {index['block_size']}",
        f"- 压缩总字节 {index['comp_total_bytes']}，原始差值字节 {index['raw_total_bytes']}，压缩率 {index['comp_total_bytes'] / max(1, index['raw_total_bytes']):.2%}",
        f"- 逐块核算表：`{index['accounting_csv']}`；深度校验码：`{index['deep_validation_code']}`",
        "",
        "## 3. 查询电池与全量扫描一致性（要求 4、5）",
        "",
        "| 查询 | 主题词 | 年份窗口 | 合并 | 命中 | 解压块/总块 | 占比 | 压缩字节 | 跳过块 | 一致 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for q in result["queries"]:
        years = f"{q['year_window'][0]}~{q['year_window'][1]}"
        lines.append(
            f"| {q['query_id']} | {','.join(q['terms'])} | {years} | {q['combine']} | {q['hits']} "
            f"| {q['blocks_decompressed']}/{q['blocks_total']} | {q['ratio']:.2%} "
            f"| {q['compressed_bytes']} | {q['skipped_blocks']} | {'是' if q['consistent'] else '否'} |"
        )
    lines += [
        "",
        f"## 4. 跳块范围手算核对（验收项）",
        f"- 共 {result['handcheck']['total']} 个“查询×主题词”核对项，全部与 `block_accounting.csv` 手算规则一致：**{result['handcheck']['all_match']}**",
        f"- 明细见 `{result['handcheck']['report']}`",
        "",
        "## 5. 损坏注入与根因定位演练（要求 5、7）",
        f"- 跳跃表 max 篡改：业务码 `{result['drills']['jump_corruption']['e_index_code']}`，"
        f"一致性类别 `{result['drills']['jump_corruption']['category']}`，"
        f"定位 {result['drills']['jump_corruption']['term']} 块 "
        f"#{result['drills']['jump_corruption']['block_index']}（区间 {result['drills']['jump_corruption']['true_block_range']}），"
        f"首差文档 `{result['drills']['jump_corruption']['first_diff_doc']}`，回退={result['drills']['jump_corruption']['fallback']}，通过={result['drills']['jump_corruption']['passed']}",
        f"- 压缩字节翻转：深度校验码 `{result['drills']['decode_corruption']['deep_check_code']}`，"
        f"一致性类别 `{result['drills']['decode_corruption']['category']}`，"
        f"定位 {result['drills']['decode_corruption']['term']} 块 "
        f"#{result['drills']['decode_corruption']['block_index']}（区间 {result['drills']['decode_corruption']['true_block_range']}），"
        f"首差文档 `{result['drills']['decode_corruption']['first_diff_doc']}`，回退={result['drills']['decode_corruption']['fallback']}，通过={result['drills']['decode_corruption']['passed']}",
        "",
        "## 6. 访问账目与统计报告（要求 7、8）",
        f"- 访问账目：`{result['ledger']}`（JSONL，含块标识/偏移长度/字节/跳过/回退/一致性）",
        f"- 查询报告：`{result['reports']['query_report_md']}`",
        f"- 主题词汇总 CSV：`{result['reports']['term_summary_csv']}`",
        "",
        "## 7. 复现实验",
        "```bash",
        "python run_demo.py data/demo",
        "python -m pytest tests/ -q",
        "```",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
