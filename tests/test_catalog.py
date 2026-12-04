"""业务要求 1：目录解析、无效裁决、归集排序与词项统计。"""

from __future__ import annotations

import hashlib

import pytest

from archive_index.catalog import (
    catalog_stats_dict,
    parse_catalog,
    parse_catalog_text,
)

from tests.factories import write_catalog


SAMPLE_LINES = [
    "100001|经济,合同|2018|公开",
    "100002|人事|2015|内部",
    "100001|经济,合同|2018|公开",  # 完全相同的重复副本
    "100003|财务|1899|秘密",       # 开放年份越界（下界外）
    "|财务|2019|公开",            # 档案号缺失
    "100004|基建|2020|绝密",
    "100005|司法|2021|未知密级",   # 密级无法识别
    "100006|教育|2010|公开",
    "100006|教育,医疗|2011|公开",  # 同号字段不一致 -> 整组冲突无效
    "not-an-id|医疗|2012|公开",    # 档案号非数字
    "100007|交通|2101|内部",       # 开放年份越界（上界外）
    "100008|经济，民生；教育、医疗|2022|机密",  # 混合分隔符 + 中文密级别名
    "100009|缺少年份|abc|公开",
    "100010|只有三列|2020",
]


@pytest.fixture
def parsed(tmp_path):
    path = write_catalog(tmp_path / "catalog.txt", SAMPLE_LINES)
    return parse_catalog(path), path


def test_valid_records_and_duplicate_replica(parsed):
    catalog, _ = parsed
    assert [record.archive_id for record in catalog.valid_records] == [
        100001,
        100002,
        100004,
        100008,
    ]
    assert catalog.duplicate_replicas == 1
    assert catalog.records[100008].security == "confidential"
    assert set(catalog.records[100008].terms) == {"经济", "民生", "教育", "医疗"}


def test_invalid_entries_and_reason_counts(parsed):
    catalog, _ = parsed
    reasons = catalog.invalid_reason_counts
    assert reasons["year_out_of_range"] == 2
    assert reasons["missing_archive_id"] == 1
    assert reasons["bad_archive_id"] == 1
    assert reasons["invalid_security"] == 1
    assert reasons["duplicate_conflict"] == 2
    assert reasons["bad_open_year"] == 1
    assert reasons["malformed_fields"] == 1
    assert len(catalog.invalid) == 9

    conflict_entries = [entry for entry in catalog.invalid if "duplicate_conflict" in entry.reasons]
    assert len(conflict_entries) == 2
    assert {entry.archive_no for entry in conflict_entries} == {"100006"}


def test_postings_sorted_dedup_and_invalid_excluded(parsed):
    catalog, _ = parsed
    assert catalog.postings["经济"] == [100001, 100008]
    assert catalog.postings["医疗"] == [100008]
    assert catalog.postings["教育"] == [100008]
    assert catalog.postings["合同"] == [100001]
    assert all(ids == sorted(set(ids)) for ids in catalog.postings.values())


def test_term_stats_frequency_length_and_invalid_refs(parsed):
    catalog, _ = parsed
    econ = catalog.term_stats["经济"]
    assert econ.term_frequency == 2
    assert econ.list_length == 2

    medical = catalog.term_stats["医疗"]
    assert medical.list_length == 1
    assert medical.invalid_refs == {
        "duplicate_conflict": 1,
        "bad_archive_id": 1,
    }

    stats = catalog_stats_dict(catalog)
    assert stats["valid_record_count"] == 4
    assert stats["invalid_entry_count"] == 9
    economic = next(term for term in stats["terms"] if term["term"] == "经济")
    assert economic["doc_ids"] == [100001, 100008]


def test_catalog_sha256_matches_file(parsed):
    catalog, path = parsed
    assert catalog.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()


def test_custom_year_bounds_reject_and_accept():
    text = "# archive-catalog/1\n1|词|1999|公开\n2|词|2001|公开\n"
    strict = parse_catalog_text(text, year_min=2000, year_max=2020)
    assert [r.archive_id for r in strict.valid_records] == [2]
    assert "year_out_of_range" in strict.invalid_reason_counts

    loose = parse_catalog_text(text, year_min=1900, year_max=2100)
    assert len(loose.valid_records) == 2


def test_empty_and_comment_only_catalog(tmp_path):
    path = write_catalog(tmp_path / "empty.txt", [], header=["# archive-catalog/1"])
    catalog = parse_catalog(path)
    assert catalog.valid_records == []
    assert catalog.postings == {}
    assert catalog.invalid == []
