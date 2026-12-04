"""业务要求 7、8：访问账目持久化与按查询/按主题词报告汇总。"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from archive_index.generator import GeneratorConfig, generate_catalog
from archive_index.catalog import parse_catalog
from archive_index.index import build_index, load_index
from archive_index.ledger import AccessLedger, read_ledger
from archive_index.model import SECURITY_ORDER
from archive_index.pipeline import execute_and_record
from archive_index.report import export_reports, query_report_rows, term_summary_rows

from tests.factories import make_query


@pytest.fixture
def pipeline_env(tmp_path):
    config = GeneratorConfig(seed=77, record_count=900, terms=["经济", "合同", "人事"],
                              min_terms=1, max_terms=3)
    catalog_path = tmp_path / "catalog.txt"
    generate_catalog(catalog_path, config)
    catalog = parse_catalog(catalog_path)
    index_dir = tmp_path / "index"
    build_index(catalog, index_dir, block_size=16)
    store = load_index(index_dir)
    ledger_path = tmp_path / "ledger" / "access_ledger.jsonl"
    ledger = AccessLedger(ledger_path)
    return catalog, store, ledger, ledger_path, tmp_path


def test_ledger_records_full_access_accounting(pipeline_env):
    catalog, store, ledger, ledger_path, _tmp = pipeline_env
    queries = [
        make_query(["经济", "合同"], query_id="L1", year_from=2000, year_to=2015, levels=["public"]),
        make_query(["人事"], query_id="L2", year_from=2010, year_to=2024, levels=["public", "internal"]),
        make_query(
            ["经济", "人事"], query_id="L3", year_from=1985, year_to=2024,
            levels=list(SECURITY_ORDER), combine="union",
        ),
    ]
    for query in queries:
        outcome = execute_and_record(catalog, store, query, ledger, index_dir=store.index_dir)
        assert outcome.report.matches

    entries = read_ledger(ledger_path)
    assert len(entries) == 3
    assert [entry["seq"] for entry in entries] == [1, 2, 3]

    required_fields = [
        "query_id", "terms", "year_window", "levels", "combine",
        "jump_window", "jump_window_source", "blocks_read", "block_counts",
        "compressed_bytes_read", "decompressed_raw_bytes", "skipped_blocks",
        "skipped_block_count", "fallback", "fallback_reason", "consistency",
        "term_outcomes", "catalog_sha256",
    ]
    for entry in entries:
        for field in required_fields:
            assert field in entry, f"账目缺少字段 {field}"
        assert entry["consistency"]["matches"] is True
        assert entry["fallback"] is False
        for block in entry["blocks_read"]:
            assert {"block_id", "offset", "comp_bytes", "raw_bytes", "block_index", "term"} <= set(block)
            assert block["comp_bytes"] > 0
    store.close()


def test_export_query_and_term_reports(pipeline_env):
    catalog, store, ledger, ledger_path, tmp_path = pipeline_env
    execute_and_record(
        catalog,
        store,
        make_query(["经济", "合同"], query_id="R1", year_from=1995, year_to=2020, levels=["public"]),
        ledger,
    )
    execute_and_record(
        catalog,
        store,
        make_query(["人事"], query_id="R2", year_from=2000, year_to=2024, levels=["public", "internal"]),
        ledger,
    )
    report_dir = tmp_path / "reports"
    paths = export_reports(ledger_path, report_dir)

    assert Path(paths["query_report_json"]).exists()
    assert Path(paths["query_report_md"]).exists()
    assert Path(paths["term_summary_csv"]).exists()
    assert Path(paths["term_summary_md"]).exists()

    query_report = json.loads(Path(paths["query_report_json"]).read_text(encoding="utf-8"))
    assert query_report["entry_count"] == 2
    assert {row["query_id"] for row in query_report["queries"]} == {"R1", "R2"}
    r1 = next(row for row in query_report["queries"] if row["query_id"] == "R1")
    assert 0.0 <= r1["decompressed_block_ratio"] <= 1.0
    assert r1["compressed_bytes_read"] >= 0
    assert r1["diff_count"] == 0

    with Path(paths["term_summary_csv"]).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    terms = {row["term"] for row in rows}
    assert {"经济", "合同", "人事"} <= terms
    econ = next(row for row in rows if row["term"] == "经济")
    assert int(econ["query_count"]) == 1
    assert int(econ["compressed_bytes_total"]) > 0
    assert int(econ["consistency_diff_count"]) == 0
    store.close()


def test_term_aggregation_buckets_failure_categories():
    entries = [
        {
            "term_outcomes": {
                "甲": {
                    "total_blocks": 4,
                    "decompressed_blocks": 2,
                    "skipped_blocks": 2,
                    "comp_bytes_read": 100,
                    "decompressed_raw_bytes": 200,
                    "filtered_hit_count": 5,
                }
            },
            "consistency": {
                "diagnoses": [
                    {
                        "term": "甲",
                        "category": "jump_range_error",
                        "diff_count": 3,
                        "failure_categories": {
                            "by_security": {"secret": 2, "public": 1},
                            "by_year_boundary": {"upper_edge": 2, "inside_window": 1},
                        },
                    }
                ]
            },
        }
    ]
    rows = term_summary_rows(entries)
    assert len(rows) == 1
    row = rows[0]
    assert row["term"] == "甲"
    assert row["query_count"] == 1
    assert row["decompressed_block_ratio"] == 0.5
    assert row["compressed_bytes_total"] == 100
    assert row["consistency_diff_count"] == 3
    assert row["failure_by_security"] == {"secret": 2, "public": 1}
    assert row["failure_by_year_boundary"] == {"upper_edge": 2, "inside_window": 1}
    assert row["diagnosis_categories"] == {"jump_range_error": 1}

    query_rows = query_report_rows(
        [
            {
                "seq": 1,
                "query_id": "Q",
                "terms": ["甲"],
                "year_window": [2000, 2010],
                "levels": ["public"],
                "combine": "intersect",
                "jump_window": [1, 100],
                "jump_window_source": "explicit_doc_range",
                "delivered_hit_count": 3,
                "jump_hit_count": 0,
                "reference_hit_count": 3,
                "block_counts": {"decompressed_blocks": 1, "total_blocks": 4, "skipped_blocks": 3, "ratio": 0.25},
                "compressed_bytes_read": 10,
                "decompressed_raw_bytes": 32,
                "skipped_block_count": 3,
                "fallback": True,
                "fallback_reason": "jump_range_error",
                "consistency": {
                    "status": "mismatch",
                    "diff_count": 3,
                    "category": "jump_range_error",
                    "first_diff_doc": 7,
                    "failure_categories": {"by_security": {"secret": 3}, "by_year_boundary": {"lower_edge": 3}},
                },
            }
        ]
    )
    assert query_rows[0]["diff_count"] == 3
    assert query_rows[0]["failure_by_security"] == {"secret": 3}

