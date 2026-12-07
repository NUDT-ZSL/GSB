"""Tests for half-open interval matching, overlap, switch points, fingerprint."""

from __future__ import annotations

import json

from legal_verify.intervals import (
    VersionIndex,
    canonical_registry_fingerprint,
    day_ordinal,
)


def _versions():
    return [
        {"doc_id": "D", "version_no": "v1", "effective_from": "2020-01-01", "effective_to": "2021-01-01"},
        {"doc_id": "D", "version_no": "v2", "effective_from": "2021-01-01", "effective_to": None},
    ]


def test_half_open_boundary_belongs_to_new_version():
    index = VersionIndex("D", _versions())
    assert index.match("2020-12-31")["version_no"] == "v1"
    assert index.match("2021-01-01")["version_no"] == "v2"
    assert index.match("2030-01-01")["version_no"] == "v2"


def test_time_in_gap_matches_nothing():
    versions = [
        {"doc_id": "G", "version_no": "v1", "effective_from": "2009-07-01", "effective_to": "2014-07-01"},
        {"doc_id": "G", "version_no": "v2", "effective_from": "2016-07-01", "effective_to": None},
    ]
    index = VersionIndex("G", versions)
    assert index.match("2015-09-01") is None
    assert index.match("2014-07-01") is None
    assert index.match("2016-07-01")["version_no"] == "v2"


def test_switch_pairs_detects_shared_boundary():
    index = VersionIndex("D", _versions())
    pairs = index.switch_pairs_at("2021-01-01")
    assert pairs == [{"ending_version": "v1", "starting_version": "v2"}]
    assert index.switch_pairs_at("2020-06-01") == []


def test_overlap_is_half_open():
    index = VersionIndex("D", _versions())
    start = day_ordinal("2021-01-01")
    end = day_ordinal("2021-06-01")
    mask = index.overlap_mask(start, end)
    assert mask.tolist() == [False, True]


def test_nearest_gap_reports_facing_endpoints():
    versions = [
        {"doc_id": "G", "version_no": "v1", "effective_from": "2009-07-01", "effective_to": "2014-07-01"},
        {"doc_id": "G", "version_no": "v2", "effective_from": "2016-07-01", "effective_to": None},
    ]
    index = VersionIndex("G", versions)
    gap = index.nearest_gap(day_ordinal("2015-03-01"), day_ordinal("2015-11-01"))
    assert gap is not None
    assert gap["conflict_start"] in ("2014-07-01", "2015-11-01")
    assert gap["conflict_end"] in ("2016-07-01", "2015-03-01")


def test_fingerprint_stable_and_sensitive_to_set_change():
    records = _versions()
    fp1 = canonical_registry_fingerprint(records)
    fp2 = canonical_registry_fingerprint([dict(record) for record in reversed(records)])
    assert fp1 == fp2
    changed = [dict(record) for record in records]
    changed[1]["effective_from"] = "2021-06-01"
    assert canonical_registry_fingerprint(changed) != fp1
    with_text = [dict(record) for record in records]
    with_text[0]["provisions"] = [{"locator": "第一款", "text": "新增正文"}]
    assert canonical_registry_fingerprint(with_text) != fp1
    assert len(fp1) == 64
    json.dumps({"fp": fp1}, ensure_ascii=False)
