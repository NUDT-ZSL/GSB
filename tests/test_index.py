"""业务要求 2、3：索引布局、逐块核算对齐与 E_INDEX 损坏检测。"""

from __future__ import annotations

import csv
import json

import pytest

from archive_index.accounting import reconcile_offsets
from archive_index.errors import IndexCorruptionError
from archive_index.index import (
    decode_all_blocks,
    load_index,
    validate_index,
    validate_structure,
)

from tests.factories import build_fixture_index


def test_block_layout_offsets_and_max_doc(tmp_path):
    lines = [f"{archive_id}|甲|2010|公开" for archive_id in range(1, 21)]
    catalog, store, index_dir, _catalog_path, report = build_fixture_index(
        tmp_path, lines, block_size=4
    )

    assert len(catalog.postings["甲"]) == 20
    term = store.terms["甲"]
    assert [frame.block_index for frame in term.frames] == list(range(5))
    assert [frame.doc_min for frame in term.frames] == [1, 5, 9, 13, 17]
    assert [frame.doc_max for frame in term.frames] == [4, 8, 12, 16, 20]
    assert all(frame.doc_count == 4 for frame in term.frames)

    reconciliation = reconcile_offsets([frame.to_dict() for frame in term.frames])
    assert reconciliation["ok"] is True
    blob_size = (index_dir / term.blob_name).stat().st_size
    assert blob_size == sum(frame.comp_bytes for frame in term.frames)
    assert term.frames[-1].offset + term.frames[-1].comp_bytes == blob_size

    with open(report.accounting_csv, encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 5
    assert [int(row["doc_max"]) for row in rows] == [4, 8, 12, 16, 20]

    checks = decode_all_blocks(store)
    assert all(check.ok for check in checks)
    assert validate_index(store, deep=True)["deep_ok"] is True
    store.close()


def test_tail_block_is_separate_and_shorter(tmp_path):
    lines = [f"{archive_id}|甲|2010|公开" for archive_id in range(1, 22)]
    _catalog, store, _index_dir, _path, _report = build_fixture_index(
        tmp_path, lines, block_size=4
    )
    term = store.terms["甲"]
    assert len(term.frames) == 6
    tail = term.frames[-1]
    assert tail.block_index == 5
    assert tail.doc_count == 1
    assert tail.doc_min == tail.doc_max == 21
    assert validate_index(store, deep=True)["deep_ok"] is True
    store.close()


def test_jump_table_fields_match_compression_layer(tmp_path):
    lines = [f"{archive_id}|甲|2010|公开" for archive_id in range(1, 13)]
    _catalog, store, index_dir, _path, _report = build_fixture_index(
        tmp_path, lines, block_size=4
    )
    jump_path = index_dir / "jump" / "term_00000.json"
    jump_doc = json.loads(jump_path.read_text(encoding="utf-8"))
    assert jump_doc["format"] == "archive-jump/1"
    assert [block["block_index"] for block in jump_doc["blocks"]] == [0, 1, 2]
    for jump in jump_doc["blocks"]:
        frame = store.terms["甲"].frames_by_index[jump["block_index"]]
        assert jump["offset"] == frame.offset
        assert jump["comp_bytes"] == frame.comp_bytes
        assert jump["doc_min"] == frame.doc_min
        assert jump["doc_max"] == frame.doc_max
    assert validate_structure(store) == []
    store.close()


def test_tampered_jump_max_raises_e_index(tmp_path):
    lines = [f"{archive_id}|甲|2010|公开" for archive_id in range(1, 21)]
    _catalog, _store, index_dir, _path, _report = build_fixture_index(
        tmp_path, lines, block_size=4
    )
    jump_path = index_dir / "jump" / "term_00000.json"
    jump_doc = json.loads(jump_path.read_text(encoding="utf-8"))
    jump_doc["blocks"][2]["doc_max"] = 999
    jump_path.write_text(json.dumps(jump_doc), encoding="utf-8")

    corrupted = load_index(index_dir)
    with pytest.raises(IndexCorruptionError) as exc_info:
        validate_structure(corrupted)
    assert exc_info.value.code == "E_INDEX"
    assert "E_INDEX" in str(exc_info.value)
    assert exc_info.value.term == "甲"
    assert exc_info.value.block_index == 2
    corrupted.close()


def test_tampered_jump_offset_raises_e_index(tmp_path):
    lines = [f"{archive_id}|甲|2010|公开" for archive_id in range(1, 21)]
    _catalog, _store, index_dir, _path, _report = build_fixture_index(
        tmp_path, lines, block_size=4
    )
    jump_path = index_dir / "jump" / "term_00000.json"
    jump_doc = json.loads(jump_path.read_text(encoding="utf-8"))
    jump_doc["blocks"][1]["offset"] += 11
    jump_path.write_text(json.dumps(jump_doc), encoding="utf-8")

    corrupted = load_index(index_dir)
    with pytest.raises(IndexCorruptionError) as exc_info:
        validate_structure(corrupted)
    assert exc_info.value.code == "E_INDEX"
    corrupted.close()


def test_tampered_blob_byte_is_decode_failure_not_structure(tmp_path):
    lines = [f"{archive_id}|甲|2010|公开" for archive_id in range(1, 21)]
    _catalog, store, index_dir, _path, _report = build_fixture_index(
        tmp_path, lines, block_size=4
    )
    term = store.terms["甲"]
    frame = term.frames[1]
    blob_path = index_dir / term.blob_name
    data = bytearray(blob_path.read_bytes())
    data[frame.offset + 1] ^= 0xFF
    blob_path.write_bytes(bytes(data))
    store.close()

    corrupted = load_index(index_dir)
    assert validate_structure(corrupted) == []
    result = validate_index(corrupted, deep=True)
    assert result["code"] == "E_DECODE"
    assert result["decode_failures"][0]["block_index"] == 1
    corrupted.close()


def test_missing_manifest_raises_e_index(tmp_path):
    with pytest.raises(IndexCorruptionError) as exc_info:
        load_index(tmp_path / "does_not_exist")
    assert exc_info.value.code == "E_INDEX"
