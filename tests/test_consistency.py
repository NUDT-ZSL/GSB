"""业务要求 5：逐查询全量对照，以及跳块/解码错误的定位区分。"""

from __future__ import annotations

import json

import pytest

from archive_index.consistency import evaluate_query
from archive_index.errors import IndexCorruptionError
from archive_index.generator import GeneratorConfig, generate_catalog
from archive_index.index import copy_index, load_index, validate_index, validate_structure
from archive_index.model import SECURITY_ORDER
from archive_index.pipeline import execute_and_record
from archive_index.ledger import AccessLedger

from tests.factories import make_query


@pytest.fixture
def built_index(tmp_path):
    config = GeneratorConfig(
        seed=20260101,
        record_count=1800,
        year_min=1985,
        year_max=2024,
        year_mode="uniform",
        terms=["经济", "合同", "人事", "财务", "基建", "司法"],
        min_terms=1,
        max_terms=3,
        security_weights={
            "public": 0.5,
            "internal": 0.25,
            "secret": 0.15,
            "confidential": 0.07,
            "top_secret": 0.03,
        },
    )
    catalog_path = tmp_path / "catalog.txt"
    generate_catalog(catalog_path, config)
    from archive_index.catalog import parse_catalog
    from archive_index.index import build_index

    catalog = parse_catalog(catalog_path)
    index_dir = tmp_path / "index"
    build_index(catalog, index_dir, block_size=16)
    store = load_index(index_dir)
    return catalog, store, index_dir


QUERY_SPECS = [
    dict(terms=["经济", "合同"], year_from=2000, year_to=2010, levels=["public"], combine="intersect"),
    dict(terms=["人事"], year_from=2015, year_to=2024, levels=["public", "internal"], combine="intersect"),
    dict(terms=["基建", "司法"], year_from=1990, year_to=2005, levels=["public"], combine="union"),
    dict(terms=["财务"], year_from=1985, year_to=2024, levels=list(SECURITY_ORDER), combine="intersect"),
    dict(terms=["经济", "人事", "财务"], year_from=2005, year_to=2015, levels=["public", "internal"], combine="intersect"),
    dict(terms=["合同", "基建"], year_from=2010, year_to=2020, levels=["secret", "confidential"], combine="union"),
    dict(terms=["司法"], doc_from=300, doc_to=1200, year_from=1985, year_to=2024, levels=["public"]),
    dict(terms=["经济"], doc_from=1, doc_to=200, year_from=1985, year_to=2024, levels=list(SECURITY_ORDER)),
]


@pytest.mark.parametrize("spec", QUERY_SPECS, ids=[f"Q{i+1}" for i in range(len(QUERY_SPECS))])
def test_jump_matches_full_scan_for_every_query(built_index, spec):
    catalog, store, _index_dir = built_index
    query = make_query(query_id="BATTERY", **spec)
    jump, reference, report = evaluate_query(catalog, store, query)
    assert report.matches is True, report.to_dict()
    assert jump.hits == reference.hits
    assert report.diff_count == 0
    for check in report.term_checks:
        assert check["match"] is True
    store.close()


def test_jump_table_tamper_localized_as_jump_range_error(built_index, tmp_path):
    catalog, store, index_dir = built_index
    corrupt_dir = copy_index(index_dir, tmp_path / "corrupt_jump")
    probe = load_index(corrupt_dir)
    term = "经济"
    term_index = probe.terms[term]
    target = term_index.jumps[len(term_index.jumps) // 2]
    manifest_entry = next(item for item in probe.manifest["terms"] if item["term"] == term)
    jump_path = corrupt_dir / manifest_entry["jump_table"]
    jump_doc = json.loads(jump_path.read_text(encoding="utf-8"))
    for block in jump_doc["blocks"]:
        if block["block_index"] == target.block_index:
            block["doc_max"] = 0
    jump_path.write_text(json.dumps(jump_doc, ensure_ascii=False), encoding="utf-8")
    probe.close()

    with pytest.raises(IndexCorruptionError) as exc_info:
        validate_structure(load_index(corrupt_dir))
    assert exc_info.value.code == "E_INDEX"

    corrupt_store = load_index(corrupt_dir)
    query = make_query(
        [term],
        query_id="CJ",
        doc_from=target.doc_min,
        doc_to=target.doc_max,
        year_from=1900,
        year_to=2100,
        levels=list(SECURITY_ORDER),
    )
    _jump, _ref, report = evaluate_query(catalog, corrupt_store, query)
    assert report.matches is False
    assert report.category == "jump_range_error"
    diagnosis = report.diagnoses[0]
    assert diagnosis.term == term
    assert diagnosis.block_index == target.block_index
    assert diagnosis.block_range == [target.doc_min, target.doc_max]
    assert report.first_diff_doc == target.doc_min
    assert diagnosis.first_diff_doc == target.doc_min
    corrupt_store.close()
    store.close()


def test_decode_corruption_localized_as_decode_error(built_index, tmp_path):
    catalog, store, index_dir = built_index
    corrupt_dir = copy_index(index_dir, tmp_path / "corrupt_decode")
    probe = load_index(corrupt_dir)
    term = "人事"
    term_index = probe.terms[term]
    frame = term_index.frames[2] if len(term_index.frames) > 2 else term_index.frames[0]
    blob_path = probe.blob_path(term_index)
    data = bytearray(blob_path.read_bytes())
    corrupt_position = frame.offset + min(1, frame.comp_bytes - 1)
    data[corrupt_position] ^= 0xFF
    blob_path.write_bytes(bytes(data))
    probe.close()

    deep_result = validate_index(load_index(corrupt_dir), deep=True)
    assert deep_result["code"] == "E_DECODE"
    assert deep_result["decode_failures"][0]["block_index"] == frame.block_index

    corrupt_store = load_index(corrupt_dir)
    query = make_query(
        [term],
        query_id="CD",
        doc_from=frame.doc_min,
        doc_to=frame.doc_max,
        year_from=1900,
        year_to=2100,
        levels=list(SECURITY_ORDER),
    )
    _jump, _ref, report = evaluate_query(catalog, corrupt_store, query)
    assert report.matches is False
    assert report.category == "decode_error"
    diagnosis = report.diagnoses[0]
    assert diagnosis.term == term
    assert diagnosis.category == "decode_error"
    assert diagnosis.block_index == frame.block_index
    corrupt_store.close()
    store.close()


def test_corrupted_query_falls_back_and_ledgers_conclusion(built_index, tmp_path):
    catalog, store, index_dir = built_index
    corrupt_dir = copy_index(index_dir, tmp_path / "corrupt_fallback")
    probe = load_index(corrupt_dir)
    term = "财务"
    term_index = probe.terms[term]
    target = term_index.jumps[1] if len(term_index.jumps) > 1 else term_index.jumps[0]
    manifest_entry = next(item for item in probe.manifest["terms"] if item["term"] == term)
    jump_path = corrupt_dir / manifest_entry["jump_table"]
    jump_doc = json.loads(jump_path.read_text(encoding="utf-8"))
    jump_doc["blocks"][target.block_index]["doc_max"] = 0
    jump_path.write_text(json.dumps(jump_doc, ensure_ascii=False), encoding="utf-8")
    probe.close()

    ledger = AccessLedger(tmp_path / "ledger.jsonl")
    corrupt_store = load_index(corrupt_dir)
    query = make_query(
        [term],
        query_id="FB",
        doc_from=target.doc_min,
        doc_to=target.doc_max,
        year_from=1900,
        year_to=2100,
        levels=list(SECURITY_ORDER),
    )
    outcome = execute_and_record(catalog, corrupt_store, query, ledger, index_dir=corrupt_dir)
    assert outcome.fallback is True
    assert outcome.fallback_reason == "jump_range_error"
    assert outcome.final_hits == outcome.reference.hits
    from archive_index.ledger import read_ledger

    entries = read_ledger(ledger.path)
    entry = entries[-1]
    assert entry["fallback"] is True
    assert entry["consistency"]["category"] == "jump_range_error"
    assert entry["compressed_bytes_read"] >= 0
    assert len(entry["blocks_read"]) >= 0
    assert entry["skipped_block_count"] >= 1
    # 失败案例分类覆盖差异文档的密级与年份边界。
    categories = entry["consistency"]["failure_categories"]
    assert set(categories) == {"by_security", "by_year_boundary"}
    corrupt_store.close()
    store.close()
